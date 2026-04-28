"""
ChainGuard AI — Disruptions Router
------------------------------------
CRUD endpoints for supply-chain disruption events plus Gemini-powered
recommendation generation and demo injection.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4
import asyncio

from fastapi import APIRouter, Body, HTTPException, Response, BackgroundTasks

logger = logging.getLogger("chainguard.routes.disruptions")

router = APIRouter(prefix="/disruptions", tags=["Disruptions"])



async def restore_baseline(ws_manager: Any) -> None:
    """Issue 4: Simulate continuous pressure by injecting threat after 30s."""
    await asyncio.sleep(30)
    try:
        from services.news_service import generate_demo_news_event  # type: ignore[import]
        from services.firestore_service import db  # type: ignore[import]
        
        disruption = await generate_demo_news_event()
        doc_id = await db.save_disruption(disruption)
        
        await ws_manager.broadcast({
            "type": "NEW_DISRUPTION",
            "payload": disruption,
            "message": "New supply chain signal detected"
        })
        
        await _broadcast_immunity_update(ws_manager, db)
    except Exception as exc:
        logger.error("restore_baseline failed: %s", exc)

async def _broadcast_immunity_update(connection_manager: Any, db: Any) -> None:
    """Compute fresh immunity score and broadcast IMMUNITY_UPDATE to all WS clients."""
    try:
        immunity = await db.get_immunity_score()
        await connection_manager.broadcast({
            "type": "IMMUNITY_UPDATE",
            "payload": immunity,
        })
    except Exception as exc:  # noqa: BLE001
        logger.warning("_broadcast_immunity_update failed: %s", exc)


# Search by the 'id' field inside documents (Bug 3)
async def get_disruption_by_id(disruption_id: str):
    from services.firestore_service import db
    client = db._get_client()
    
    if not client:
        # Fallback to in-memory search
        all_disruptions = await db.get_active_disruptions()
        return next((d for d in all_disruptions if d.get("id") == disruption_id), None)
        
    # First try direct document lookup
    doc_ref = client.collection('disruptions').document(disruption_id)
    doc = await doc_ref.get()
    if doc.exists:
        data = doc.to_dict()
        data['id'] = doc.id
        return data
    
    # Then search by 'id' field
    query = client.collection('disruptions').where('id', '==', disruption_id)
    docs = query.stream()
    async for doc in docs:
        data = doc.to_dict()
        data['id'] = data.get('id', doc.id)
        return data
    
    return None


async def increment_resolve_counters(
    disruption: dict
):
    from services.firestore_service import db
    try:
        severity = float(disruption.get('severity', 0))
        revenue = float(disruption.get(
            'estimated_revenue_at_risk_usd', 0
        ))
        
        client = db._get_client()
        if not client:
            # Fallback for in-memory
            await db.increment_immunity_stats(
                cascades_prevented_inc=1 if severity >= 6.0 else 0,
                revenue_inc=revenue if severity >= 6.0 else 0.0,
                auto_resolve_inc=1
            )
            return

        stats_ref = client.collection('system_metrics').document('immunity_stats')
        stats_doc = await stats_ref.get()
        
        if stats_doc.exists:
            current = stats_doc.to_dict()
        else:
            current = {
                'cascades_prevented': 0,
                'auto_resolved_today': 0,
                'revenue_protected': 0.0,
                'last_reset_date': ''
            }
        
        # Reset daily counter if new day
        from datetime import date
        today = str(date.today())
        if current.get('last_reset_date') != today:
            current['auto_resolved_today'] = 0
            current['last_reset_date'] = today
        
        # Increment counters
        if severity >= 6.0:
            current['cascades_prevented'] = current.get(
                'cascades_prevented', 0
            ) + 1
            current['revenue_protected'] = current.get(
                'revenue_protected', 0.0
            ) + revenue
        
        current['auto_resolved_today'] = current.get(
            'auto_resolved_today', 0
        ) + 1
        
        await stats_ref.set(current)
        logger.info(
            f"increment_resolve_counters: cascades_prevented="
            f"{current['cascades_prevented']} "
            f"auto_resolved={current['auto_resolved_today']}"
        )
        
    except Exception as e:
        logger.error(f"increment_resolve_counters failed: {e}")


def _rl(response: Response) -> None:
    response.headers["X-RateLimit-Remaining"] = "100"


# --------------------------------------------------------------------------- #
# GET /disruptions/                                                            #
# --------------------------------------------------------------------------- #

@router.get(
    "/",
    summary="List active disruptions",
    response_description="All active disruption events ordered by severity",
)
async def list_disruptions(response: Response) -> Dict[str, Any]:
    """Return all disruptions where ``is_active == True``."""
    logger.info("GET /disruptions/")
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]

        disruptions = await db.get_active_disruptions()
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /disruptions/: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "disruptions": disruptions,
        "total":       len(disruptions),
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# GET /disruptions/at-risk (must be before /{disruption_id})                  #
# --------------------------------------------------------------------------- #

@router.get(
    "/at-risk",
    summary="Disruptions with highest revenue exposure",
    response_description="Active disruptions sorted by estimated revenue at risk",
)
async def disruptions_at_risk(response: Response) -> Dict[str, Any]:
    """
    Return active disruptions sorted by ``estimated_revenue_at_risk_usd``
    descending for the financial risk dashboard panel.
    """
    logger.info("GET /disruptions/at-risk")
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]

        disruptions = await db.get_active_disruptions()
        at_risk = sorted(
            disruptions,
            key=lambda d: float(d.get("estimated_revenue_at_risk_usd", 0.0)),
            reverse=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /disruptions/at-risk: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "disruptions": at_risk,
        "total":       len(at_risk),
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# GET /disruptions/{disruption_id}                                             #
# --------------------------------------------------------------------------- #

@router.get(
    "/{disruption_id}",
    summary="Get disruption with cascade result",
)
async def get_disruption(
    disruption_id: str,
    response: Response,
    run_cascade: bool = True,
) -> Dict[str, Any]:
    """
    Return a specific disruption event.

    When ``run_cascade=true`` (default) the cascade engine is invoked
    to compute the full downstream impact.  Set ``run_cascade=false`` for
    a fast lookup that skips the BFS simulation.
    """
    logger.info("GET /disruptions/%s  run_cascade=%s", disruption_id, run_cascade)
    _rl(response)

    try:
        # Search for the disruption robustly (Bug 3)
        disruption = await get_disruption_by_id(disruption_id)

        if disruption is None:
            raise HTTPException(
                status_code=404,
                detail=f"Disruption '{disruption_id}' not found.",
            )

        cascade_result: Optional[Dict[str, Any]] = None

        if run_cascade:
            from services.cascade_engine import cascade_engine  # type: ignore[import]

            cascade_result = await cascade_engine.propagate_disruption(
                disrupted_node_ids=disruption.get("affected_node_ids", []),
                severity=float(disruption.get("severity", 5.0)),
                disruption_type=str(disruption.get("type", "UNKNOWN")),
                duration_hours=float(disruption.get("estimated_duration_days", 1.0))
                * 24.0,
            )

        return {
            "disruption":    disruption,
            "cascade_result": cascade_result,
            "timestamp":     datetime.now(timezone.utc).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /disruptions/%s: %s", disruption_id, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# POST /disruptions/                                                           #
# --------------------------------------------------------------------------- #

@router.post(
    "/",
    summary="Create disruption manually",
    status_code=201,
)
async def create_disruption(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Manually inject a disruption event.  Useful for analyst-driven entries
    and integration testing.

    The body must include at minimum ``type``, ``severity``, and
    ``affected_node_ids``.
    """
    logger.info("POST /disruptions/  type=%s", body.get("type"))
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]

        body.setdefault("id", f"MANUAL-{uuid4().hex[:10].upper()}")
        body.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
        body.setdefault("is_active", True)
        body.setdefault("source", "Manual Entry")
        body.setdefault("confidence", 1.0)

        doc_id = await db.save_disruption(body)

        logger.info(
            "POST /disruptions/: created disruption id=%s  doc_id=%s",
            body["id"], doc_id,
        )
        return {
            "id":        body["id"],
            "doc_id":    doc_id,
            "disruption": body,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as exc:  # noqa: BLE001
        logger.error("POST /disruptions/: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# POST /disruptions/demo                                                       #
# --------------------------------------------------------------------------- #

@router.post(
    "/demo",
    summary="Inject a demo disruption",
    status_code=201,
)
async def inject_demo_disruption(
    response: Response,
    scenario_index: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Generate and persist one of the five pre-written demo disruption
    scenarios.  Pass ``scenario_index`` (0–4) to select a specific
    scenario; omit it for a random selection.
    """
    logger.info("POST /disruptions/demo  scenario_index=%s", scenario_index)
    _rl(response)

    try:
        from services.news_service import generate_demo_news_event  # type: ignore[import]
        from services.firestore_service import db  # type: ignore[import]
        from main import connection_manager  # type: ignore[import]

        disruption = await generate_demo_news_event(scenario_index=scenario_index)
        doc_id     = await db.save_disruption(disruption)

        logger.info(
            "POST /disruptions/demo: injected scenario id=%s  type=%s",
            disruption["id"], disruption.get("type"),
        )

        # FIX: Broadcast NEW_DISRUPTION so frontend updates instantly
        await connection_manager.broadcast({
            "type":    "NEW_DISRUPTION",
            "payload": disruption,
        })

        # FIX: Broadcast updated immunity score immediately
        await _broadcast_immunity_update(connection_manager, db)

        return {
            "id":        disruption["id"],
            "doc_id":    doc_id,
            "disruption": disruption,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as exc:  # noqa: BLE001
        logger.error("POST /disruptions/demo: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# DELETE /disruptions/{disruption_id}                                          #
# --------------------------------------------------------------------------- #

@router.delete(
    "/{disruption_id}",
    summary="Resolve a disruption",
)
async def resolve_disruption(
    disruption_id: str,
    response: Response,
    background_tasks: BackgroundTasks,
) -> Dict[str, Any]:
    """
    Mark a disruption as resolved by setting ``is_active = False``.
    The document is retained in Firestore for audit and ML training.
    """
    logger.info("DELETE /disruptions/%s", disruption_id)
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]
        from main import connection_manager  # type: ignore[import]

        # Fetch the disruption to check severity for metrics
        target = await get_disruption_by_id(disruption_id)
        
        resolved_at = datetime.now(timezone.utc).isoformat()

        # Update the disruption record with is_active=False.
        await db.save_disruption({
            "id":          disruption_id,
            "is_active":   False,
            "resolved_at": resolved_at,
        })

        if target:
            await increment_resolve_counters(target)

        # Record in immune memory so the AI can learn from this resolution
        await db.save_immune_memory(
            disruption_type="RESOLVED",
            severity=float(target.get("severity", 0.0)) if target else 0.0,
            response_taken="manual_resolution",
            outcome_score=1.0,
        )

        logger.info(
            "DELETE /disruptions/%s: marked resolved", disruption_id
        )

        # FIX: Broadcast AUTO_RESOLVE so frontend removes it from store
        await connection_manager.broadcast({
            "type":    "AUTO_RESOLVE",
            "payload": {"id": disruption_id},
        })

        # Check remaining threats to trigger baseline restore
        active_after = await db.get_active_disruptions()
        if len(active_after) == 0:
            background_tasks.add_task(restore_baseline, connection_manager)

        # FIX: Broadcast updated immunity score immediately
        await _broadcast_immunity_update(connection_manager, db)

        return {
            "id":          disruption_id,
            "is_active":   False,
            "resolved_at": resolved_at,
        }

    except Exception as exc:  # noqa: BLE001
        logger.error("DELETE /disruptions/%s: %s", disruption_id, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# GET /disruptions/{disruption_id}/recommendations                             #
# --------------------------------------------------------------------------- #

@router.get(
    "/{disruption_id}/recommendations",
    summary="Get AI response recommendations",
)
async def get_recommendations(
    disruption_id: str,
    response: Response,
) -> Dict[str, Any]:
    """
    Run the cascade engine for this disruption and return Gemini-generated
    ranked mitigation recommendations.
    """
    logger.info("GET /disruptions/%s/recommendations", disruption_id)
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]
        from services.cascade_engine import cascade_engine  # type: ignore[import]
        from services.gemini_service import gemini_service  # type: ignore[import]

        # Locate the disruption (Bug 3)
        disruption = await get_disruption_by_id(disruption_id)
        if disruption is None:
            raise HTTPException(
                status_code=404,
                detail=f"Disruption '{disruption_id}' not found.",
            )

        # Run cascade
        cascade_result = await cascade_engine.propagate_disruption(
            disrupted_node_ids=disruption.get("affected_node_ids", []),
            severity=float(disruption.get("severity", 5.0)),
            disruption_type=str(disruption.get("type", "UNKNOWN")),
            duration_hours=float(disruption.get("estimated_duration_days", 1.0))
            * 24.0,
        )

        # Save cascade result
        await db.save_cascade_result(
            {**cascade_result, "disruption_id": disruption_id}
        )

        # Fetch nodes for Gemini context
        nodes = await db.get_all_nodes()

        # Generate recommendations
        recommendations = await gemini_service.generate_response_recommendations(
            disruption=disruption,
            cascade_result=cascade_result,
            available_nodes=nodes,
        )

        return {
            "disruption_id":   disruption_id,
            "recommendations": recommendations,
            "cascade_summary": {
                "total_affected_shipments": cascade_result.get(
                    "total_affected_shipments", 0
                ),
                "total_revenue_at_risk": cascade_result.get(
                    "total_revenue_at_risk", 0.0
                ),
                "max_delay_hours": cascade_result.get("max_delay_hours", 0.0),
                "cascade_depth":   cascade_result.get("cascade_depth", 0),
            },
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "GET /disruptions/%s/recommendations: %s", disruption_id, exc
        )
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@router.post(
    "/{disruption_id}/auto-resolve",
    summary="Auto-resolve a disruption using AI recommendation",
)
async def auto_resolve_disruption(
    disruption_id: str,
    response: Response,
    background_tasks: BackgroundTasks,
) -> Dict[str, Any]:
    """Issue 6: Auto-resolve endpoint."""
    logger.info("POST /disruptions/%s/auto-resolve", disruption_id)
    _rl(response)

    try:
        from services.firestore_service import db  # type: ignore[import]
        from main import connection_manager  # type: ignore[import]
        from services.cascade_engine import cascade_engine
        from services.gemini_service import gemini_service
        
        active_disruptions = await db.get_active_disruptions()
        target = next((d for d in active_disruptions if d.get("id") == disruption_id), None)
        if not target:
            return {"success": False, "reason": "Disruption not active"}
            
        cascade_result = await cascade_engine.propagate_disruption(
            disrupted_node_ids=target.get("affected_node_ids", []),
            severity=float(target.get("severity", 5.0)),
            disruption_type=str(target.get("type", "UNKNOWN")),
            duration_hours=float(target.get("estimated_duration_days", 1.0)) * 24.0,
        )
        
        nodes = await db.get_all_nodes()
        recommendations = await gemini_service.generate_response_recommendations(
            disruption=target,
            cascade_result=cascade_result,
            available_nodes=nodes,
        )
        
        high_conf = next((r for r in recommendations if float(r.get("confidence", 0)) > 0.85), None)
        if not high_conf:
            return {"success": False, "reason": "No high confidence action"}

        resolved_at = datetime.now(timezone.utc).isoformat()
        await db.save_disruption({
            "id": disruption_id,
            "is_active": False,
            "resolved_at": resolved_at,
        })
        
        if float(target.get("severity", 0.0)) >= 6.0:
            rev_protected = float(target.get("severity", 0.0)) * 1000000.0
            await db.increment_immunity_stats(cascades_prevented_inc=1, revenue_inc=rev_protected, auto_resolve_inc=1)
        else:
            await db.increment_immunity_stats(auto_resolve_inc=1)
            
        await db.save_immune_memory(
            disruption_type=str(target.get("type", "UNKNOWN")),
            severity=float(target.get("severity", 0.0)),
            response_taken=high_conf.get("action_type", "auto_resolution"),
            outcome_score=1.0,
        )
        
        await connection_manager.broadcast({
            "type": "AUTO_RESOLVE",
            "payload": {
                "id": disruption_id,
                "action_taken": high_conf.get("action_type"),
                "description": high_conf.get("description"),
                "confidence": high_conf.get("confidence")
            }
        })
        
        active_after = await db.get_active_disruptions()
        if len(active_after) == 0:
            background_tasks.add_task(restore_baseline, connection_manager)
            
        await _broadcast_immunity_update(connection_manager, db)
        
        return {"success": True, "action_taken": high_conf}
    except Exception as exc:
        logger.error("auto_resolve_disruption failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc