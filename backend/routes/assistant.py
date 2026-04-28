"""
ChainGuard AI — Assistant Router
----------------------------------
Conversational AI assistant endpoints with supply-chain context injection,
suggested questions, and what-if scenario analysis.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, Body, HTTPException, Response

logger = logging.getLogger("chainguard.routes.assistant")

router = APIRouter(prefix="/assistant", tags=["AI Assistant"])


def _rl(response: Response) -> None:
    response.headers["X-RateLimit-Remaining"] = "100"


# Pre-defined suggested questions (refreshed with current-state context at runtime)
_BASE_SUGGESTED_QUESTIONS: List[str] = [
    "What is our current network immunity score and what does it mean?",
    "Which shipments are most at risk right now?",
    "What would happen if the Port of Shanghai closed for 72 hours?",
    "Which carrier has the best reliability score this week?",
    "How should I respond to the current highest-severity disruption?",
    "What are the top 3 fragility hotspots in our network?",
    "Can you explain the current cascade impact in plain English?",
    "What proactive steps can we take to reduce our exposure to weather events?",
]


# --------------------------------------------------------------------------- #
# POST /assistant/chat                                                         #
# --------------------------------------------------------------------------- #

@router.post(
    "/chat",
    summary="Chat with supply chain AI assistant",
)
async def chat(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Send a message to the ChainGuard AI conversational assistant.

    The assistant is injected with the current immunity score, active
    disruptions, and affected shipment count so it can give contextually
    accurate answers.

    Body schema::

        {
            "client_id": "dashboard-001",
            "message":   "What shipments are most at risk?"
        }

    Returns the assistant response and a timestamp.  If the client has
    an active WebSocket connection the response is also broadcast to it.
    """
    client_id = body.get("client_id", "api-client")
    message   = body.get("message", "")

    logger.info(
        "POST /assistant/chat  client_id=%s  message_length=%d",
        client_id, len(message),
    )
    _rl(response)

    if not message.strip():
        raise HTTPException(
            status_code=422, detail="'message' must not be empty."
        )

    try:
        from services.firestore_service import db  # type: ignore[import]
        from services.gemini_service import gemini_service  # type: ignore[import]

        # Build supply-chain context
        immunity_score     = await db.get_immunity_score()
        active_disruptions = await db.get_active_disruptions()
        active_shipments   = await db.get_active_shipments()

        supply_chain_context: Dict[str, Any] = {
            "immunity_score":     immunity_score,
            "active_disruptions": active_disruptions[:5],   # top 5 by severity
            "affected_shipments": len(active_shipments),
            "available_actions":  [
                "REROUTE", "SWITCH_CARRIER", "EXPEDITE",
                "HOLD", "REDISTRIBUTE_INVENTORY",
            ],
        }

        # Call Gemini chat
        assistant_response = await gemini_service.chat(
            client_id=client_id,
            user_message=message,
            supply_chain_context=supply_chain_context,
        )

        timestamp = datetime.now(timezone.utc).isoformat()

        # Broadcast to WebSocket if the client is connected
        try:
            from main import connection_manager  # type: ignore[import]

            await connection_manager.send_personal_message(
                client_id,
                {
                    "type":      "assistant_response",
                    "message":   assistant_response,
                    "timestamp": timestamp,
                },
            )
        except Exception:  # noqa: BLE001
            pass  # WebSocket broadcast is best-effort

    except Exception as exc:  # noqa: BLE001
        logger.error("POST /assistant/chat: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "response":  assistant_response,
        "client_id": client_id,
        "timestamp": timestamp,
    }


# --------------------------------------------------------------------------- #
# GET /assistant/suggested-questions                                           #
# --------------------------------------------------------------------------- #

@router.get(
    "/suggested-questions",
    summary="Get context-aware suggested questions",
)
async def get_suggested_questions(response: Response) -> Dict[str, Any]:
    """
    Return 8 suggested questions tailored to the current supply-chain state.

    If active disruptions or critical anomalies are present, the list is
    augmented with disruption-specific questions.
    """
    logger.info("GET /assistant/suggested-questions")
    _rl(response)

    questions = list(_BASE_SUGGESTED_QUESTIONS)

    try:
        from services.firestore_service import db  # type: ignore[import]

        active_disruptions = await db.get_active_disruptions()

        if active_disruptions:
            top = active_disruptions[0]
            disruption_title = top.get("title", "the current disruption")
            questions.insert(
                0,
                f"What is the full cascade impact of '{disruption_title}'?",
            )
            questions.insert(
                1,
                f"What are the top recommendations for responding to '{disruption_title}'?",
            )
            # Keep exactly 8
            questions = questions[:8]

    except Exception:  # noqa: BLE001
        pass  # Return base questions on any error

    return {
        "questions": questions,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# POST /assistant/what-if                                                      #
# --------------------------------------------------------------------------- #

@router.post(
    "/what-if",
    summary="What-if scenario analysis",
)
async def what_if_analysis(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Perform a what-if scenario analysis combining cascade simulation with
    Gemini narrative generation.

    Body schema::

        {
            "scenario":       "What if the Port of Rotterdam closes for 7 days?",
            "affected_nodes": ["port_rotterdam"],
            "severity":       8.0,
            "duration_hours": 168.0
        }

    Returns a natural-language analysis and the predicted cascade dict.
    """
    scenario       = str(body.get("scenario", ""))
    affected_nodes = body.get("affected_nodes", [])
    severity       = float(body.get("severity", 7.0))
    duration_hours = float(body.get("duration_hours", 48.0))

    logger.info(
        "POST /assistant/what-if  nodes=%s  severity=%.1f  duration=%.1fh",
        affected_nodes, severity, duration_hours,
    )
    _rl(response)

    if not scenario.strip():
        raise HTTPException(
            status_code=422, detail="'scenario' must not be empty."
        )

    try:
        from services.cascade_engine import cascade_engine  # type: ignore[import]
        from services.gemini_service import gemini_service  # type: ignore[import]
        from services.firestore_service import db  # type: ignore[import]

        # Run cascade simulation for the scenario nodes
        predicted_cascade: Dict[str, Any] = {}
        if affected_nodes:
            predicted_cascade = await cascade_engine.propagate_disruption(
                disrupted_node_ids=affected_nodes,
                severity=severity,
                disruption_type="WHAT_IF",
                duration_hours=duration_hours,
            )

        # Build a synthetic disruption for Gemini context
        synthetic_disruption = {
            "title":                    scenario,
            "type":                     "UNKNOWN",
            "severity":                 severity,
            "affected_regions":         affected_nodes,
            "estimated_duration_days":  duration_hours / 24.0,
        }

        # Use explain_cascade to generate the narrative
        analysis = await gemini_service.explain_cascade(
            cascade_result=predicted_cascade,
            disruption=synthetic_disruption,
        )

        # Also get recommendations if we have cascade data
        recommendations: List[Dict[str, Any]] = []
        if predicted_cascade and affected_nodes:
            nodes = await db.get_all_nodes()
            recommendations = await gemini_service.generate_response_recommendations(
                disruption=synthetic_disruption,
                cascade_result=predicted_cascade,
                available_nodes=nodes,
            )

    except Exception as exc:  # noqa: BLE001
        logger.error("POST /assistant/what-if: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "scenario":          scenario,
        "analysis":          analysis,
        "predicted_cascade": predicted_cascade,
        "recommendations":   recommendations,
        "timestamp":         datetime.now(timezone.utc).isoformat(),
    }