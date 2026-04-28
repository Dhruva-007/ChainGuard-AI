"""
ChainGuard AI — Cascade Router
--------------------------------
Endpoints for running cascade simulations, fragility scoring, and
Gemini-powered narrative explanations.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, HTTPException, Response

logger = logging.getLogger("chainguard.routes.cascade")

router = APIRouter(prefix="/cascade", tags=["Cascade Analysis"])

# Simple in-process cache for the red-team analysis (refreshed hourly)
_redteam_cache: Dict[str, Any] = {}
_redteam_cached_at: float = 0.0
_REDTEAM_TTL_SECONDS: float = 3600.0


def _rl(response: Response) -> None:
    response.headers["X-RateLimit-Remaining"] = "100"


# --------------------------------------------------------------------------- #
# POST /cascade/simulate                                                       #
# --------------------------------------------------------------------------- #

@router.post(
    "/simulate",
    summary="Simulate disruption cascade",
    status_code=200,
)
async def simulate_cascade(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Run the BFS cascade propagation engine for the given seed nodes.

    Body schema::

        {
            "node_ids":        ["port_rotterdam", "port_hamburg"],
            "severity":        7.5,
            "disruption_type": "WEATHER",
            "duration_hours":  72.0
        }

    Returns the full ``CascadeResult`` dict.
    """
    node_ids        = body.get("node_ids", [])
    severity        = float(body.get("severity", 5.0))
    disruption_type = str(body.get("disruption_type", "UNKNOWN"))
    duration_hours  = float(body.get("duration_hours", 48.0))

    logger.info(
        "POST /cascade/simulate  nodes=%s  severity=%.1f  type=%s  duration=%.1fh",
        node_ids, severity, disruption_type, duration_hours,
    )
    _rl(response)

    if not node_ids:
        raise HTTPException(
            status_code=422, detail="'node_ids' must be a non-empty list."
        )
    if not (0.0 <= severity <= 10.0):
        raise HTTPException(
            status_code=422, detail="'severity' must be between 0 and 10."
        )

    try:
        from services.cascade_engine import cascade_engine  # type: ignore[import]
        from services.firestore_service import db  # type: ignore[import]

        result = await cascade_engine.propagate_disruption(
            disrupted_node_ids=node_ids,
            severity=severity,
            disruption_type=disruption_type,
            duration_hours=duration_hours,
        )

        # Persist cascade result for historical analysis
        await db.save_cascade_result(result)

    except Exception as exc:  # noqa: BLE001
        logger.error("POST /cascade/simulate: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return result


# --------------------------------------------------------------------------- #
# GET /cascade/fragility                                                       #
# --------------------------------------------------------------------------- #

@router.get(
    "/fragility",
    summary="Node fragility scores",
)
async def get_fragility(response: Response) -> Dict[str, Any]:
    """
    Stress-test every node in the graph at severity 8.0 and return the
    top 10 most fragile nodes ranked by composite impact score.
    """
    logger.info("GET /cascade/fragility")
    _rl(response)

    try:
        from services.cascade_engine import cascade_engine  # type: ignore[import]

        scores = await cascade_engine.get_fragility_scores()
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /cascade/fragility: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "fragility_scores": scores,
        "total":            len(scores),
        "timestamp":        datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# POST /cascade/explain                                                        #
# --------------------------------------------------------------------------- #

@router.post("/explain")
async def explain_cascade(request: dict):
    """
    Generate a plain-English executive briefing for a cascade result.
    Flexible schema to handle both 'cascade_result' and 'cascade' keys.
    """
    cascade_result = request.get("cascade_result") or request.get("cascade") or {}
    disruption = request.get("disruption") or {}
    
    if not cascade_result and not disruption:
        raise HTTPException(
            status_code=422,
            detail="Request must contain 'cascade_result' and 'disruption' fields"
        )
    
    try:
        from services.gemini_service import gemini_service
        explanation = await gemini_service.explain_cascade(
            cascade_result=cascade_result,
            disruption=disruption
        )
        return {
            "explanation": explanation,
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        logger.error(f"explain_cascade route error: {e}")
        from services.gemini_service import gemini_service
        return {
            "explanation": gemini_service._template_cascade_explanation(
                cascade_result, disruption
            ),
            "timestamp": datetime.utcnow().isoformat()
        }


# --------------------------------------------------------------------------- #
# GET /cascade/redteam                                                         #
# --------------------------------------------------------------------------- #

@router.get(
    "/redteam",
    summary="Red-team threat analysis",
)
async def get_redteam_analysis(
    response: Response,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Return Gemini red-team analysis — five plausible disruption scenarios
    that could materialise in the next 14 days.

    Results are cached in-process for one hour.  Pass
    ``?force_refresh=true`` to bypass the cache.
    """
    global _redteam_cache, _redteam_cached_at  # noqa: PLW0603

    logger.info("GET /cascade/redteam  force_refresh=%s", force_refresh)
    _rl(response)

    age = time.monotonic() - _redteam_cached_at
    if _redteam_cache and not force_refresh and age < _REDTEAM_TTL_SECONDS:
        logger.debug(
            "GET /cascade/redteam: cache hit (age=%.0fs)", age
        )
        return {**_redteam_cache, "cached": True, "cache_age_seconds": int(age)}

    try:
        from services.cascade_engine import cascade_engine  # type: ignore[import]
        from services.gemini_service import gemini_service  # type: ignore[import]
        from services.firestore_service import db  # type: ignore[import]

        await cascade_engine.ensure_initialized()

        # Build graph summary for Gemini context
        nodes = await db.get_all_nodes()
        edges = await db.get_all_edges()

        node_type_counts: Dict[str, int] = {}
        for n in nodes:
            t = n.get("type", "UNKNOWN")
            node_type_counts[t] = node_type_counts.get(t, 0) + 1

        high_util_edges = [
            {"id": e["id"], "utilization": e.get("capacity_utilization", 0)}
            for e in edges
            if float(e.get("capacity_utilization", 0)) > 0.8
        ]

        graph_summary = {
            "total_nodes":      len(nodes),
            "node_types":       node_type_counts,
            "total_edges":      len(edges),
            "high_util_routes": high_util_edges[:5],
            "initialized_at":   datetime.now(timezone.utc).isoformat(),
        }

        current_conditions = (
            "Current global supply chain environment: elevated geopolitical "
            "tensions in key shipping lanes, post-pandemic demand volatility, "
            "climate-related weather events increasing in frequency and intensity, "
            "labour negotiations ongoing at several major ports, and semiconductor "
            "supply remaining tight across Asia."
        )

        try:
            scenarios = await gemini_service.generate_redteam_analysis(
                graph_summary=graph_summary,
                current_conditions=current_conditions,
            )
        except Exception as e:
            logger.warning("GET /cascade/redteam: Gemini API failed: %s", e)
            scenarios = []

        FALLBACK_REDTEAM = [
            {
                "scenario_title": "Suez Canal Blockage",
                "scenario_description": "Container vessel grounding in Suez Canal would eliminate the primary Europe-Asia route, forcing all traffic around Cape of Good Hope and adding 10-14 days to transit times.",
                "probability_percent": 12,
                "severity_if_occurs": 9.5,
                "affected_node_ids": ["port_rotterdam", "port_hamburg", "hub_dubai"],
                "early_warning_signs": "Increased vessel congestion near canal entry, weather alerts in Red Sea, insurance rate spikes",
                "recommended_hedge": "Pre-position 15% additional inventory in Frankfurt and London DCs. Secure air freight contracts for critical SKUs.",
                "time_horizon_days": 14
            },
            {
                "scenario_title": "Cyber Attack on Port Operating Systems",
                "scenario_description": "Ransomware targeting terminal operating systems at Singapore or Rotterdam could halt operations for 5-7 days, affecting 30% of global container throughput.",
                "probability_percent": 18,
                "severity_if_occurs": 8.7,
                "affected_node_ids": ["port_singapore", "hub_singapore", "port_rotterdam"],
                "early_warning_signs": "Phishing attempts targeting port operators, dark web chatter mentioning maritime targets",
                "recommended_hedge": "Implement multi-port redundancy for top 50 customers. Diversify carrier mix across 4+ providers.",
                "time_horizon_days": 30
            },
            {
                "scenario_title": "US West Coast Port Strike",
                "scenario_description": "ILWU labor contract breakdown could result in coordinated strike at Los Angeles and Long Beach, the largest US container gateway handling 40% of US imports.",
                "probability_percent": 28,
                "severity_if_occurs": 7.8,
                "affected_node_ids": ["port_los_angeles", "wh_los_angeles", "dc_chicago"],
                "early_warning_signs": "Stalled contract negotiations, slowdown actions at terminals, increased grievance filings",
                "recommended_hedge": "Begin diverting 30% of West Coast volume to East Coast and Gulf ports proactively.",
                "time_horizon_days": 21
            },
            {
                "scenario_title": "Panama Canal Drought Restrictions",
                "scenario_description": "Continuing low water levels at Gatun Lake could force vessel draft restrictions, reducing canal throughput by 40% and creating multi-week backlogs.",
                "probability_percent": 35,
                "severity_if_occurs": 6.5,
                "affected_node_ids": ["port_los_angeles", "port_new_york", "port_santos"],
                "early_warning_signs": "Below-average rainfall in watershed, ACP transit slot reductions, Cape Horn routing increases",
                "recommended_hedge": "Lock in transcontinental rail capacity. Evaluate Suez routing economics for Asia-East Coast lanes.",
                "time_horizon_days": 60
            },
            {
                "scenario_title": "South China Sea Geopolitical Escalation",
                "scenario_description": "Maritime incident or naval action could close shipping lanes affecting 30% of global container traffic passing through this critical chokepoint.",
                "probability_percent": 8,
                "severity_if_occurs": 9.8,
                "affected_node_ids": ["port_shanghai", "port_singapore", "hub_singapore"],
                "early_warning_signs": "Increased naval activity, diplomatic incidents, shipping insurance rate spikes above 300%",
                "recommended_hedge": "Develop alternate routing via northern Pacific. Increase strategic inventory in regional DCs to 90-day cover.",
                "time_horizon_days": 90
            }
        ]

        if not scenarios:
            scenarios = FALLBACK_REDTEAM
            source_used = "fallback"
            logger.info("GET /cascade/redteam: using fallback")
        else:
            source_used = "gemini"
            logger.info("GET /cascade/redteam: using gemini")

        _redteam_cache = {
            "scenarios":  scenarios,
            "total":      len(scenarios),
            "timestamp":  datetime.now(timezone.utc).isoformat(),
            "source":     source_used
        }
        _redteam_cached_at = time.monotonic()

        return {**_redteam_cache, "cached": False, "cache_age_seconds": 0}

    except Exception as exc:  # noqa: BLE001
        logger.error("GET /cascade/redteam: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc