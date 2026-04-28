"""
ChainGuard AI — Translation Router
-------------------------------------
Endpoints for translating disruption summaries, UI labels, and arbitrary
text into the ten supported languages.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, Body, HTTPException, Response

logger = logging.getLogger("chainguard.routes.translation")

router = APIRouter(prefix="/translate", tags=["Translation"])


def _rl(response: Response) -> None:
    response.headers["X-RateLimit-Remaining"] = "100"


# --------------------------------------------------------------------------- #
# GET /translate/languages                                                     #
# --------------------------------------------------------------------------- #

@router.get(
    "/languages",
    summary="List supported languages",
)
async def get_languages(response: Response) -> Dict[str, Any]:
    """Return the list of language codes and names supported by the translation service."""
    logger.info("GET /translate/languages")
    _rl(response)

    try:
        from services.translation_service import translation_service  # type: ignore[import]

        languages = translation_service.get_supported_languages()
    except Exception as exc:  # noqa: BLE001
        logger.error("GET /translate/languages: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "languages": languages,
        "total":     len(languages),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# POST /translate/disruption                                                   #
# --------------------------------------------------------------------------- #

@router.post(
    "/disruption",
    summary="Translate a disruption event",
)
async def translate_disruption(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Translate the ``title`` and ``summary`` fields of a disruption dict.

    Body schema::

        {
            "disruption":      { ... disruption dict ... },
            "target_language": "de"
        }
    """
    disruption       = body.get("disruption", {})
    target_language  = str(body.get("target_language", "en")).lower().strip()

    logger.info(
        "POST /translate/disruption  target=%s  disruption_id=%s",
        target_language, disruption.get("id", "?"),
    )
    _rl(response)

    if not disruption:
        raise HTTPException(
            status_code=422, detail="'disruption' body field is required."
        )

    try:
        from services.translation_service import translation_service  # type: ignore[import]

        translated = await translation_service.translate_disruption(
            disruption=disruption,
            target_lang=target_language,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("POST /translate/disruption: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "disruption":      translated,
        "target_language": target_language,
        "timestamp":       datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# POST /translate/text                                                         #
# --------------------------------------------------------------------------- #

@router.post(
    "/text",
    summary="Translate arbitrary text",
)
async def translate_text(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Translate an arbitrary text string into the target language.

    Body schema::

        {
            "text":            "Port congestion detected at Rotterdam.",
            "target_language": "zh"
        }
    """
    text            = str(body.get("text", ""))
    target_language = str(body.get("target_language", "en")).lower().strip()

    logger.info(
        "POST /translate/text  target=%s  length=%d",
        target_language, len(text),
    )
    _rl(response)

    if not text.strip():
        raise HTTPException(
            status_code=422, detail="'text' must not be empty."
        )

    try:
        from services.translation_service import translation_service  # type: ignore[import]

        translated = await translation_service.translate_text(
            text=text,
            target_language=target_language,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("POST /translate/text: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "original":        text,
        "translated":      translated,
        "target_language": target_language,
        "timestamp":       datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# POST /translate/labels                                                       #
# --------------------------------------------------------------------------- #

@router.post(
    "/labels",
    summary="Batch translate dashboard labels",
)
async def translate_labels(
    response: Response,
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Batch-translate a list of UI label strings using a single API call.

    Body schema::

        {
            "labels":          ["Immunity Score", "Active Threats", "Revenue at Risk"],
            "target_language": "fr"
        }

    Returns a ``{original: translated}`` mapping.
    """
    labels: List[str] = body.get("labels", [])
    target_language   = str(body.get("target_language", "en")).lower().strip()

    logger.info(
        "POST /translate/labels  target=%s  count=%d",
        target_language, len(labels),
    )
    _rl(response)

    if not labels:
        raise HTTPException(
            status_code=422, detail="'labels' must be a non-empty list."
        )

    try:
        from services.translation_service import translation_service  # type: ignore[import]

        mapping = await translation_service.translate_dashboard_labels(
            labels=labels,
            target_lang=target_language,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("POST /translate/labels: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "labels":          mapping,
        "target_language": target_language,
        "count":           len(mapping),
        "timestamp":       datetime.now(timezone.utc).isoformat(),
    }


@router.post("/batch")
async def translate_batch(
    request: dict
):
    """
    Issue 2: Batch translate UI strings.
    """
    texts = request.get("texts", [])
    target_language = request.get("target_language", "en")
    
    if target_language == "en" or not texts:
        return {"translations": {t: t for t in texts}}
    
    from services.translation_service import translation_service
    results = {}
    for text in texts:
        try:
            translated = await translation_service.translate_text(
                text, target_language
            )
            results[text] = translated
        except Exception:
            results[text] = text
    
    return {"translations": results}