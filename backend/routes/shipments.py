"""
ChainGuard AI — Shipments Router
----------------------------------
Endpoints for querying shipment status, anomaly scores, and updating
shipment records.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException, Response

logger = logging.getLogger("chainguard.routes.shipments")

router = APIRouter(prefix="/shipments", tags=["Shipments"])


def _rl(response: Response) -> None:
    response.headers["X-RateLimit-Remaining"] = "100"


# --------------------------------------------------------------------------- #
# GET /shipments/                                                              #
# --------------------------------------------------------------------------- #

@router.get(
    "/",
    summary="List active shipments",
)
async def list_shipments(response: Response) -> Dict[str, Any]:
    """Return all shipments that have not reached ``DELIVERED`` status."""
    logger.info("GET /shipments/")
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]

        shipments = await db.get_active_shipments()
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /shipments/: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "shipments": shipments,
        "total":     len(shipments),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# GET /shipments/anomalies  (must appear before /{shipment_id})               #
# --------------------------------------------------------------------------- #

@router.get(
    "/anomalies",
    summary="Batch anomaly scan",
)
async def get_anomalies(response: Response) -> Dict[str, Any]:
    """
    Run the anomaly detection engine across all active shipments and return
    the system-level health signal plus top anomalies.
    """
    logger.info("GET /shipments/anomalies")
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]
        from services.anomaly_service import anomaly_service  # type: ignore[import]

        shipments = await db.get_active_shipments()
        scan      = await anomaly_service.batch_anomaly_scan(shipments)
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /shipments/anomalies: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return scan


# --------------------------------------------------------------------------- #
# GET /shipments/at-risk  (must appear before /{shipment_id})                 #
# --------------------------------------------------------------------------- #

@router.get(
    "/at-risk",
    summary="Shipments at risk of significant delay",
)
async def shipments_at_risk(response: Response) -> Dict[str, Any]:
    """
    Return shipments where ``anomaly_score > 0.6`` **or**
    ``delay_hours > 4``, sorted by anomaly score descending.
    """
    logger.info("GET /shipments/at-risk")
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]
        from services.anomaly_service import anomaly_service  # type: ignore[import]

        all_shipments = await db.get_active_shipments()

        at_risk_shipments = []
        for shipment in all_shipments:
            if float(shipment.get("delay_hours", 0.0)) > 4.0:
                score_result = await anomaly_service.compute_anomaly_score(shipment)
                at_risk_shipments.append(
                    {**shipment, "anomaly": score_result}
                )
                continue
            score_result = await anomaly_service.compute_anomaly_score(shipment)
            if score_result["anomaly_score"] > 0.6:
                at_risk_shipments.append(
                    {**shipment, "anomaly": score_result}
                )

        at_risk_shipments.sort(
            key=lambda s: s["anomaly"]["anomaly_score"], reverse=True
        )

    except Exception as exc:  # noqa: BLE001
        logger.error("GET /shipments/at-risk: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "shipments": at_risk_shipments,
        "total":     len(at_risk_shipments),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# GET /shipments/{shipment_id}                                                 #
# --------------------------------------------------------------------------- #

@router.get(
    "/{shipment_id}",
    summary="Get shipment with anomaly score",
)
async def get_shipment(
    shipment_id: str,
    response: Response,
) -> Dict[str, Any]:
    """Return a specific shipment enriched with its anomaly score."""
    logger.info("GET /shipments/%s", shipment_id)
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]
        from services.anomaly_service import anomaly_service  # type: ignore[import]

        all_shipments = await db.get_active_shipments()
        shipment = next(
            (s for s in all_shipments if s.get("id") == shipment_id),
            None,
        )

        if shipment is None:
            raise HTTPException(
                status_code=404,
                detail=f"Shipment '{shipment_id}' not found.",
            )

        anomaly = await anomaly_service.compute_anomaly_score(shipment)

        return {
            "shipment":  shipment,
            "anomaly":   anomaly,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /shipments/%s: %s", shipment_id, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# PATCH /shipments/{shipment_id}                                               #
# --------------------------------------------------------------------------- #

@router.patch(
    "/{shipment_id}",
    summary="Update shipment status",
)
async def update_shipment(
    shipment_id: str,
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Partially update a shipment document.

    Permitted fields: ``status``, ``current_node_id``, ``delay_hours``,
    ``estimated_arrival``.  Unknown fields are silently ignored for safety.
    """
    logger.info(
        "PATCH /shipments/%s  fields=%s", shipment_id, list(body.keys())
    )
    _rl(response)

    _ALLOWED_FIELDS = {
        "status", "current_node_id", "delay_hours", "estimated_arrival"
    }

    updates = {k: v for k, v in body.items() if k in _ALLOWED_FIELDS}
    if not updates:
        raise HTTPException(
            status_code=422,
            detail=(
                f"No updatable fields found.  Allowed: {sorted(_ALLOWED_FIELDS)}"
            ),
        )

    updates["updated_at"] = datetime.now(timezone.utc).isoformat()

    try:
        from services.firestore_service import db  # type: ignore[import]

        await db.update_shipment_status(shipment_id, updates)
    except Exception as exc:  # noqa: BLE001
        logger.error("PATCH /shipments/%s: %s", shipment_id, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    logger.info(
        "PATCH /shipments/%s: updated fields=%s", shipment_id, list(updates.keys())
    )
    return {
        "id":        shipment_id,
        "updated":   updates,
        "timestamp": updates["updated_at"],
    }