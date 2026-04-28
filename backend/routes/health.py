"""
ChainGuard AI — Health Router
------------------------------
Provides liveness / readiness probes and operational metrics endpoints.
These are the first endpoints called by load balancers, dashboards, and
CI health checks, so they are kept deliberately lightweight and never
block on slow external calls.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, Response

logger = logging.getLogger("chainguard.routes.health")

router = APIRouter(prefix="/health", tags=["Health"])


# --------------------------------------------------------------------------- #
# Helper — add rate-limit header to every response                             #
# --------------------------------------------------------------------------- #

def _rl(response: Response) -> None:
    """Attach a stub rate-limit header to *response*."""
    response.headers["X-RateLimit-Remaining"] = "100"


# --------------------------------------------------------------------------- #
# GET /health/                                                                 #
# --------------------------------------------------------------------------- #

@router.get(
    "/",
    summary="System health check",
    response_description="Overall system health, service statuses, immunity score",
)
async def health_check(response: Response) -> Dict[str, Any]:
    """
    Return a comprehensive health snapshot covering:
    - Firestore / in-memory store status
    - AI service availability (Gemini, NLP, Translation)
    - Current network immunity score
    - Anomaly engine baseline summary
    - News ingestion scheduler status
    """
    logger.info("GET /health/")
    _rl(response)

    # ── Firestore / database ─────────────────────────────────────────────
    db_status = "unknown"
    db_detail: Dict[str, Any] = {}
    try:
        from services.firestore_service import db  # type: ignore[import]

        immunity = await db.get_immunity_score()
        db_status = "healthy" if immunity else "degraded"
        db_detail = {"mode": "firestore" if db._available else "in-memory"}  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        db_status = "error"
        db_detail = {"error": str(exc)}
        immunity  = {}

    # ── AI services ──────────────────────────────────────────────────────
    try:
        from services.gemini_service import gemini_service  # type: ignore[import]

        gemini_status = "available" if gemini_service._available else "unavailable"  # type: ignore[attr-defined]
        gemini_model  = gemini_service._model_name  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        gemini_status = "error"
        gemini_model  = "unknown"

    try:
        from services.nlp_service import nlp_service  # type: ignore[import]

        nlp_status = "available" if nlp_service._available else "fallback"  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        nlp_status = "error"

    try:
        from services.translation_service import translation_service  # type: ignore[import]

        translation_status = (
            "available" if translation_service._available else "fallback"  # type: ignore[attr-defined]
        )
    except Exception:  # noqa: BLE001
        translation_status = "error"

    # ── Anomaly engine ───────────────────────────────────────────────────
    try:
        from services.anomaly_service import anomaly_service  # type: ignore[import]

        anomaly_summary = anomaly_service.get_baseline_summary()
    except Exception:  # noqa: BLE001
        anomaly_summary = {}

    # ── News scheduler ───────────────────────────────────────────────────
    try:
        from services.news_service import news_service  # type: ignore[import]

        news_stats = news_service.get_stats()
    except Exception:  # noqa: BLE001
        news_stats = {}

    # ── Cascade engine ───────────────────────────────────────────────────
    try:
        from services.cascade_engine import cascade_engine  # type: ignore[import]

        cascade_initialized = cascade_engine._initialized  # type: ignore[attr-defined]
        cascade_nodes       = len(cascade_engine.nodes)
    except Exception:  # noqa: BLE001
        cascade_initialized = False
        cascade_nodes       = 0

    # ── Overall status ───────────────────────────────────────────────────
    all_statuses = [db_status, gemini_status, nlp_status, translation_status]
    if "error" in all_statuses:
        overall = "degraded"
    elif "unavailable" in all_statuses:
        overall = "partial"
    else:
        overall = "healthy"

    return {
        "status":          overall,
        "timestamp":       datetime.now(timezone.utc).isoformat(),
        "database": {
            "status": db_status,
            **db_detail,
        },
        "ai_services": {
            "gemini": {
                "status": gemini_status,
                "model":  gemini_model,
            },
            "nlp": {
                "status": nlp_status,
            },
            "translation": {
                "status": translation_status,
            },
        },
        "cascade_engine": {
            "initialized": cascade_initialized,
            "node_count":  cascade_nodes,
        },
        "anomaly_engine":  anomaly_summary,
        "news_scheduler":  news_stats,
        "immunity_score":  immunity,
    }


# --------------------------------------------------------------------------- #
# GET /health/metrics                                                          #
# --------------------------------------------------------------------------- #

@router.get(
    "/metrics",
    summary="Network health metrics",
    response_description="On-time rate, carrier reliability, congestion, hotspots",
)
async def get_metrics(response: Response) -> Dict[str, Any]:
    """
    Return computed network health KPIs from the anomaly detection engine:
    - ``average_on_time_rate`` — percentage of shipments within 4 h of schedule
    - ``carrier_reliability``  — per-carrier reliability score
    - ``route_congestion``     — per-route capacity utilisation
    - ``anomaly_hotspots``     — nodes with the most anomalous shipments
    """
    logger.info("GET /health/metrics")
    _rl(response)

    try:
        from services.anomaly_service import anomaly_service  # type: ignore[import]

        metrics = await anomaly_service.get_network_health_metrics()
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /health/metrics: anomaly service error — %s", exc)
        metrics = {
            "average_on_time_rate": 0.0,
            "carrier_reliability":  {},
            "route_congestion":     {},
            "anomaly_hotspots":     [],
            "error":                str(exc),
        }

    metrics["timestamp"] = datetime.now(timezone.utc).isoformat()
    return metrics