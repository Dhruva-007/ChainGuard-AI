from fastapi import APIRouter, Response
from services.cascade_engine import cascade_engine
from datetime import datetime, timezone
from typing import Dict, Any

router = APIRouter(prefix="/fragility", tags=["Fragility Analysis"])

@router.get("/summary", summary="Summary of node fragility scores")
async def get_fragility_summary(response: Response) -> Dict[str, Any]:
    """
    Stress-test every node and return the top 10 most fragile nodes.
    """
    try:
        scores = await cascade_engine.get_fragility_scores()
    except Exception as exc:
        return {"error": str(exc), "status": "failed"}

    return {
        "fragility_scores": scores,
        "total": len(scores),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
