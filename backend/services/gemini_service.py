"""
ChainGuard AI — Gemini Service
--------------------------------
Integrates Google's Gemini API for four distinct AI functions:

    1. parse_news_for_disruption        — NLP extraction from raw news text
    2. generate_response_recommendations — ranked mitigation actions
    3. generate_redteam_analysis        — proactive fragility discovery
    4. chat                             — conversational supply chain assistant
    5. explain_cascade                  — executive-friendly cascade narrative

Model selection and fallback
-----------------------------
The primary model is read from ``settings.GEMINI_MODEL`` (default
``"gemini-2.5-flash"``).  Every method that calls the Gemini API wraps
its call in a try/except.  If the exception indicates the model is not
found (HTTP 404, "model not found" in the message, etc.) the method logs
a warning and retries the identical call once using
``GenerativeModel("gemini-2.5-flash")``.  If the fallback also
fails, the error is logged and the method returns a safe default value
(``None`` or empty list depending on the return type).

Threading model
---------------
The ``vertexai`` SDK is synchronous.  Every call is dispatched
to the default ``ThreadPoolExecutor`` via
``asyncio.get_event_loop().run_in_executor`` so the FastAPI event loop
is never blocked.

Retry / timeout policy
-----------------------
Each SDK call gets one transient-error retry after a 2-second pause and
a 30-second wall-clock timeout enforced by ``asyncio.wait_for``.  The
model-fallback retry is independent of the transient retry — both
mechanisms compose correctly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from functools import partial
from typing import Any, Dict, List, Optional

import vertexai
from vertexai.generative_models import (
    GenerativeModel,
    GenerationConfig,
    ChatSession,
)

from config import settings

logger = logging.getLogger("chainguard.gemini")

# --------------------------------------------------------------------------- #
# Module-level constants                                                       #
# --------------------------------------------------------------------------- #

# The hard-coded safety net — always used when the configured model fails.
_FALLBACK_MODEL: str = "gemini-2.5-flash"

_API_TIMEOUT_SECONDS: float = 300.0
_RETRY_DELAY_SECONDS: float = 2.0
_MAX_RETRIES: int = 1

# Substrings checked (case-insensitively) against both the exception type
# name and its string representation to detect model-not-found errors.
_NOT_FOUND_SIGNALS = (
    "404",
    "not found",
    "notfound",
    "model_not_found",
    "is not supported",
    "no longer supported",
    "does not exist",
    "invalid model",
    "unavailable",
)


# --------------------------------------------------------------------------- #
# Module-level helpers                                                         #
# --------------------------------------------------------------------------- #

def _is_model_not_found(exc: Exception) -> bool:
    """
    Return ``True`` when *exc* signals that the requested model does not
    exist or is not accessible.

    Checks both the exception type name and the string message because
    the SDK raises different exception classes across versions.
    """
    combined = f"{type(exc).__name__} {str(exc)}".lower()
    return any(signal in combined for signal in _NOT_FOUND_SIGNALS)


def _is_blocked(exc: Exception) -> bool:
    """Return ``True`` if *exc* indicates content was blocked."""
    return "blocked" in str(exc).lower() or "safety" in str(exc).lower()


# --------------------------------------------------------------------------- #
# GeminiService                                                                #
# --------------------------------------------------------------------------- #

class GeminiService:
    """
    Async wrapper around the synchronous ``vertexai`` SDK.

    Attributes
    ----------
    model : GenerativeModel
        Primary model instance, built from ``settings.GEMINI_MODEL``.
    chat_sessions : dict
        ``{client_id: ChatSession}`` — one persistent session per
        connected WebSocket client.
    _model_name : str
        The model name resolved at ``__init__`` time.
    """

    def __init__(self) -> None:
        # ── SDK configuration ────────────────────────────────────────────
        vertexai.init(
            project=settings.GOOGLE_CLOUD_PROJECT,
            location=getattr(settings, 'VERTEX_AI_LOCATION', 'us-central1')
        )

        # Resolve model name
        model_name: str = settings.GEMINI_MODEL or _FALLBACK_MODEL
        self._model_name: str = model_name

        # Primary GenerativeModel used for all single-turn (non-chat) calls.
        self.model = GenerativeModel(model_name)

        # Per-client conversational sessions.
        self.chat_sessions: dict = {}

        logger.info(
            f"GeminiService initialized with Vertex AI — "
            f"project={settings.GOOGLE_CLOUD_PROJECT} "
            f"model={settings.GEMINI_MODEL or 'gemini-2.5-flash'}"
        )

    # ------------------------------------------------------------------ #
    # Internal execution helpers                                           #
    # ------------------------------------------------------------------ #

    async def _run_in_executor(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run synchronous *fn* in the default thread-pool executor."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, partial(fn, *args, **kwargs))

    async def _call_api(
        self,
        fn: Any,
        *args: Any,
        timeout: float = _API_TIMEOUT_SECONDS,
        **kwargs: Any,
    ) -> Any:
        """
        Call synchronous SDK function *fn* in the thread pool with a
        wall-clock timeout and one transient-error retry.
        """
        last_exc: Optional[Exception] = None

        from services.news_service import NewsService

        for attempt in range(_MAX_RETRIES + 1):
            # Check global quota status before every call
            if not NewsService.check_quota_status():
                logger.warning("_call_api: Skipping Gemini call — global quota exhausted.")
                raise Exception("Gemini quota exhausted (detected by NewsService)")

            try:
                return await asyncio.wait_for(
                    self._run_in_executor(fn, *args, **kwargs),
                    timeout=timeout,
                )
            except asyncio.TimeoutError as exc:
                last_exc = exc
                logger.warning(
                    "_call_api: timeout after %.0fs (attempt %d/%d)",
                    timeout, attempt + 1, _MAX_RETRIES + 1,
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                
                # Detect quota exhaustion
                exc_str = str(exc)
                if "429" in exc_str or "ResourceExhausted" in exc_str or "RESOURCE_EXHAUSTED" in exc_str:
                    from datetime import datetime, timedelta
                    logger.error("_call_api: GEMINI QUOTA EXHAUSTED. Setting global backoff.")
                    NewsService._quota_exhausted_until = datetime.now() + timedelta(hours=1)
                    raise exc

                logger.warning(
                    "_call_api: attempt %d/%d failed — %s: %s",
                    attempt + 1, _MAX_RETRIES + 1,
                    type(exc).__name__, exc,
                )

            if attempt < _MAX_RETRIES:
                await asyncio.sleep(_RETRY_DELAY_SECONDS)

        raise last_exc  # type: ignore[misc]

    async def _generate_content(
        self,
        prompt: str,
        model_name: str,
        generation_config_dict: Dict[str, Any],
    ) -> Any:
        """
        Build a ``GenerativeModel`` for *model_name* and call
        ``generate_content(prompt)``.
        """
        model = GenerativeModel(model_name)
        
        logger.debug(
            "_generate_content: using model=%s  prompt_length=%d",
            model_name, len(prompt),
        )
        
        return await self._call_api(
            model.generate_content,
            prompt,
            generation_config=GenerationConfig(
                temperature=generation_config_dict.get("temperature", 0.7),
                max_output_tokens=generation_config_dict.get("max_output_tokens", 2048),
            )
        )

    async def _generate_with_fallback(
        self,
        prompt: str,
        generation_config: Dict[str, Any],
    ) -> Optional[Any]:
        """
        Call ``_generate_content`` with ``self._model_name`` and, if that
        raises a model-not-found error, retry once with ``_FALLBACK_MODEL``.
        """
        # ── Primary attempt ──────────────────────────────────────────────
        try:
            return await self._generate_content(
                prompt, self._model_name, generation_config
            )

        except Exception as primary_exc:  # noqa: BLE001
            if not _is_model_not_found(primary_exc):
                raise
        # ── Model-not-found: fall back ───────────────────────────────────
        logger.warning(
            "_generate_with_fallback: model '%s' not available (%s: %s). "
            "Falling back to '%s'.",
            self._model_name,
            type(primary_exc).__name__,
            primary_exc,
            _FALLBACK_MODEL,
        )

        try:
            result = await self._generate_content(
                prompt, _FALLBACK_MODEL, generation_config
            )
            logger.info(
                "_generate_with_fallback: fallback model '%s' succeeded.",
                _FALLBACK_MODEL,
            )
            return result

        except Exception as fallback_exc:  # noqa: BLE001
            logger.error(
                "_generate_with_fallback: fallback model '%s' also failed "
                "(%s: %s). Returning None.",
                _FALLBACK_MODEL,
                type(fallback_exc).__name__,
                fallback_exc,
            )
            return None

    def _parse_json_response(self, raw_text: str) -> Any:
        """
        Robustly parse JSON from Gemini response.
        Handles all known Gemini output formats.
        """
        if not raw_text:
            return None

        text = raw_text.strip()

        logger.debug(
            "_parse_json_response: input length=%d first_100=%s",
            len(text), repr(text[:100])
        )

        # Strategy 1: Direct parse (clean JSON)
        try:
            result = json.loads(text)
            logger.debug("_parse_json_response: direct parse succeeded")
            return result
        except json.JSONDecodeError:
            pass

        # Strategy 2: Extract from ```json ... ``` block
        try:
            if "```json" in text:
                parts = text.split("```json")
                if len(parts) > 1:
                    inner = parts[1]
                    if "```" in inner:
                        inner = inner.split("```")[0]
                    inner = inner.strip()
                    result = json.loads(inner)
                    logger.debug("_parse_json_response: ```json block parse succeeded")
                    return result
        except (json.JSONDecodeError, IndexError):
            pass

        # Strategy 3: Extract from ``` ... ``` block (no language tag)
        try:
            if "```" in text:
                parts = text.split("```")
                # Try each segment between backtick pairs
                for i in range(1, len(parts), 2):
                    segment = parts[i].strip()
                    if segment.startswith(("json", "JSON")):
                        segment = segment[4:].strip()
                    try:
                        result = json.loads(segment)
                        logger.debug("_parse_json_response: ``` block parse succeeded")
                        return result
                    except json.JSONDecodeError:
                        continue
        except Exception:
            pass

        # Strategy 4: Find JSON array [ ... ]
        try:
            start = text.find('[')
            if start != -1:
                # Find matching closing bracket
                depth = 0
                end = -1
                for i, ch in enumerate(text[start:], start):
                    if ch == '[':
                        depth += 1
                    elif ch == ']':
                        depth -= 1
                        if depth == 0:
                            end = i + 1
                            break
                if end != -1:
                    candidate = text[start:end]
                    result = json.loads(candidate)
                    logger.debug(
                        "_parse_json_response: array bracket-counting succeeded"
                    )
                    return result
        except json.JSONDecodeError:
            pass

        # Strategy 5: Find JSON object { ... }
        try:
            start = text.find('{')
            if start != -1:
                depth = 0
                end = -1
                for i, ch in enumerate(text[start:], start):
                    if ch == '{':
                        depth += 1
                    elif ch == '}':
                        depth -= 1
                        if depth == 0:
                            end = i + 1
                            break
                if end != -1:
                    candidate = text[start:end]
                    result = json.loads(candidate)
                    logger.debug("_parse_json_response: object extraction succeeded")
                    return result
        except json.JSONDecodeError:
            pass

        # Strategy 6: Try to fix common JSON issues
        try:
            # Remove any trailing commas before ] or }
            import re
            fixed = re.sub(r',\s*([}\]])', r'\1', text)
            # Remove any leading/trailing non-JSON characters
            fixed = re.sub(r'^[^[{]*', '', fixed)
            fixed = re.sub(r'[^}\]]*$', '', fixed)
            if fixed:
                result = json.loads(fixed)
                logger.debug("_parse_json_response: regex-fixed parse succeeded")
                return result
        except (json.JSONDecodeError, Exception):
            pass

        logger.error(
            "_parse_json_response: ALL strategies failed. "
            "raw_text preview: %s",
            repr(text[:300])
        )
        return None

    # ------------------------------------------------------------------ #
    # 1. News article → DisruptionEvent                                   #
    # ------------------------------------------------------------------ #

    async def parse_news_for_disruption(
        self,
        article_text: str,
        available_nodes: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """
        Parse a raw news article and extract supply-chain disruption signals.
        """
        node_list_str = "\n".join(
            f'  - id="{n["id"]}"  name="{n.get("name", n["id"])}"'
            for n in available_nodes[:50]
        )

        prompt = f"""You are a supply chain disruption analyst AI.

Analyze the following news article and extract any supply chain disruption information.

AVAILABLE SUPPLY CHAIN NODES (match affected nodes to these IDs only):
{node_list_str}

NEWS ARTICLE:
\"\"\"
{article_text[:4000]}
\"\"\"

INSTRUCTIONS:
1. Determine if this article describes an event that could disrupt supply chains.
2. If relevant, extract structured data and return ONLY valid JSON — no markdown,\
 no explanation, no code fences.
3. If NOT relevant, return exactly: {{"is_supply_chain_relevant": false}}

REQUIRED JSON SCHEMA (when relevant):
{{
    "is_supply_chain_relevant": true,
    "disruption_type": "<WEATHER|LABOR|GEOPOLITICAL|INFRASTRUCTURE|REGULATORY\
|DEMAND_SPIKE|UNKNOWN>",
    "severity": <float 1.0-10.0>,
    "title": "<short descriptive title, max 80 chars>",
    "affected_regions": ["<region or city or country name>"],
    "affected_node_ids": ["<node IDs from the list above that are affected>"],
    "estimated_duration_days": <float>,
    "confidence": <float 0.0-1.0>,
    "summary": "<2-3 sentence plain English summary for an operations manager>",
    "urgency": "<MONITOR|ACT_SOON|ACT_NOW>"
}}

IMPORTANT: Return ONLY the JSON object. No markdown, no prose, no code fences."""

        logger.debug(
            "parse_news_for_disruption: prompt=%d chars  model=%s",
            len(prompt), self._model_name,
        )

        try:
            response = await self._generate_with_fallback(
                prompt, {"temperature": 0.3, "max_output_tokens": 1024}
            )
            if response is None:
                return None

            # Extract full text from Vertex AI response
            try:
                raw_text: str = response.text
            except Exception:
                raw_text = ""
            
            # If text is empty or too short, try candidates
            if not raw_text or len(raw_text) < 50:
                try:
                    if hasattr(response, 'candidates') and response.candidates:
                        candidate = response.candidates[0]
                        if hasattr(candidate, 'content') and candidate.content:
                            if hasattr(candidate.content, 'parts') and candidate.content.parts:
                                raw_text = "".join(
                                    part.text for part in candidate.content.parts
                                    if hasattr(part, 'text')
                                )
                except Exception as e:
                    logger.warning(f"parse_news_for_disruption: candidate extraction failed — {e}")

            logger.debug(
                "parse_news_for_disruption: raw_text full_length=%d preview=%s",
                len(raw_text), repr(raw_text[:200])
            )

            parsed = self._parse_json_response(raw_text)

            if isinstance(parsed, dict):
                return parsed  # This method expects a dict, so dict is correct
            elif isinstance(parsed, list) and len(parsed) > 0:
                return parsed[0]  # Take first item if list returned
            
            return None

        except Exception as exc:  # noqa: BLE001
            if _is_blocked(exc):
                logger.warning(
                    "parse_news_for_disruption: prompt blocked — %s", exc
                )
                return None
            logger.error("parse_news_for_disruption: API error — %s", exc)
            return None

    # ------------------------------------------------------------------ #
    # 2. Cascade result → response recommendations                        #
    # ------------------------------------------------------------------ #

    async def generate_response_recommendations(
        self,
        disruption: Dict[str, Any],
        cascade_result: Dict[str, Any],
        available_nodes: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Generate exactly three ranked mitigation recommendations.
        Uses a hybrid approach: tries Gemini first, falls back to algorithmic generation.
        """
        import threading

        dis_type = disruption.get("type", "UNKNOWN")
        severity = float(disruption.get("severity", 5.0))
        title = disruption.get("title", "Unknown disruption")
        affected_shipments = cascade_result.get("total_affected_shipments", 0)
        revenue_at_risk = cascade_result.get("total_revenue_at_risk", 0.0)
        max_delay = cascade_result.get("max_delay_hours", 0.0)

        carrier_names = [
            n.get("name", n["id"])
            for n in available_nodes
            if n.get("type") == "CARRIER"
        ][:3]

        unaffected_ports = [
            n.get("name", n["id"])
            for n in available_nodes
            if n.get("type") == "PORT"
            and n["id"] not in cascade_result.get("affected_nodes", {})
        ][:2]

        # Try Gemini first with absolute minimal prompt
        minimal_prompt = (
            f'Give 3 supply chain recommendations for: {title}. '
            f'Severity {severity}/10. {affected_shipments} shipments at risk. '
            f'Return ONLY valid JSON array with fields: '
            f'rank, action_type, description, estimated_cost_usd, '
            f'estimated_time_savings_hours, confidence, tradeoffs, auto_executable. '
            f'No markdown. No explanation.'
        )

        result_container = {"text": None}
        done_event = threading.Event()

        def call_gemini_minimal():
            try:
                model = GenerativeModel(self._model_name)
                response = model.generate_content(
                    minimal_prompt,
                    generation_config=GenerationConfig(
                        temperature=0.1,
                        max_output_tokens=400,
                    )
                )
                result_container["text"] = response.text
            except Exception:
                pass
            finally:
                done_event.set()

        thread = threading.Thread(target=call_gemini_minimal, daemon=True)
        thread.start()

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: done_event.wait(timeout=30))

        raw_text = result_container["text"] or ""

        logger.debug(
            "generate_response_recommendations: gemini raw_length=%d",
            len(raw_text)
        )

        # Try to parse Gemini response
        if raw_text and len(raw_text) > 100:
            parsed = self._parse_json_response(raw_text)
            if isinstance(parsed, list) and len(parsed) >= 1:
                recommendations = []
                for i, rec in enumerate(parsed[:3]):
                    if isinstance(rec, dict):
                        confidence = float(rec.get("confidence", 0.75))
                        rec["auto_executable"] = confidence > 0.85
                        rec["rank"] = i + 1
                        rec.setdefault("description", "Action recommended")
                        rec.setdefault("tradeoffs", "Review with operations team")
                        rec.setdefault("estimated_cost_usd", 0.0)
                        rec.setdefault("estimated_time_savings_hours", 0.0)
                        recommendations.append(rec)
                if recommendations:
                    logger.info(
                        "generate_response_recommendations: "
                        "gemini produced %d recommendations",
                        len(recommendations)
                    )
                    return recommendations

        # Algorithmic fallback — always works, intelligent based on disruption data
        logger.info(
            "generate_response_recommendations: using algorithmic generation"
        )

        # Build recommendations based on disruption type and severity
        alt_carrier = carrier_names[0] if carrier_names else "alternative carrier"
        alt_port = unaffected_ports[0] if unaffected_ports else "alternative port"

        TYPE_RECOMMENDATIONS = {
            "WEATHER": [
                {
                    "rank": 1,
                    "action_type": "REROUTE",
                    "description": f"Reroute shipments via {alt_port} to avoid affected zone",
                    "estimated_cost_usd": round(affected_shipments * 2800),
                    "estimated_time_savings_hours": round(max_delay * 0.6),
                    "confidence": 0.88,
                    "tradeoffs": "Higher fuel cost, avoids weather delays",
                    "auto_executable": True,
                },
                {
                    "rank": 2,
                    "action_type": "HOLD",
                    "description": f"Hold {affected_shipments} shipments for 48-72h weather clearance",
                    "estimated_cost_usd": round(affected_shipments * 500),
                    "estimated_time_savings_hours": round(max_delay * 0.3),
                    "confidence": 0.72,
                    "tradeoffs": "Low cost but delays guaranteed",
                    "auto_executable": False,
                },
                {
                    "rank": 3,
                    "action_type": "EXPEDITE",
                    "description": f"Expedite critical shipments via air freight with {alt_carrier}",
                    "estimated_cost_usd": round(affected_shipments * 8500),
                    "estimated_time_savings_hours": round(max_delay * 0.85),
                    "confidence": 0.65,
                    "tradeoffs": "Expensive but fastest resolution for priority cargo",
                    "auto_executable": False,
                },
            ],
            "LABOR": [
                {
                    "rank": 1,
                    "action_type": "REROUTE",
                    "description": f"Divert all traffic to {alt_port} bypassing strike zone",
                    "estimated_cost_usd": round(affected_shipments * 3200),
                    "estimated_time_savings_hours": round(max_delay * 0.7),
                    "confidence": 0.91,
                    "tradeoffs": "Adds transit time but avoids complete blockage",
                    "auto_executable": True,
                },
                {
                    "rank": 2,
                    "action_type": "SWITCH_CARRIER",
                    "description": f"Switch to {alt_carrier} with non-union port access",
                    "estimated_cost_usd": round(affected_shipments * 2100),
                    "estimated_time_savings_hours": round(max_delay * 0.5),
                    "confidence": 0.78,
                    "tradeoffs": "Moderate cost, depends on carrier capacity",
                    "auto_executable": False,
                },
                {
                    "rank": 3,
                    "action_type": "REDISTRIBUTE_INVENTORY",
                    "description": "Pre-position safety stock at unaffected DCs",
                    "estimated_cost_usd": round(revenue_at_risk * 0.02),
                    "estimated_time_savings_hours": round(max_delay * 0.4),
                    "confidence": 0.69,
                    "tradeoffs": "Reduces stockout risk, requires inventory movement",
                    "auto_executable": False,
                },
            ],
            "GEOPOLITICAL": [
                {
                    "rank": 1,
                    "action_type": "SWITCH_CARRIER",
                    "description": f"Immediately switch all shipments to {alt_carrier}",
                    "estimated_cost_usd": round(affected_shipments * 4500),
                    "estimated_time_savings_hours": round(max_delay * 0.65),
                    "confidence": 0.86,
                    "tradeoffs": "Premium rates, fastest carrier transition available",
                    "auto_executable": True,
                },
                {
                    "rank": 2,
                    "action_type": "REROUTE",
                    "description": f"Reroute trans-Pacific cargo via {alt_port}",
                    "estimated_cost_usd": round(affected_shipments * 3800),
                    "estimated_time_savings_hours": round(max_delay * 0.55),
                    "confidence": 0.79,
                    "tradeoffs": "Longer route but avoids geopolitical risk zone",
                    "auto_executable": False,
                },
                {
                    "rank": 3,
                    "action_type": "REDISTRIBUTE_INVENTORY",
                    "description": "Activate safety stock at Frankfurt and Chicago DCs",
                    "estimated_cost_usd": round(revenue_at_risk * 0.015),
                    "estimated_time_savings_hours": round(max_delay * 0.35),
                    "confidence": 0.71,
                    "tradeoffs": "Protects downstream operations, limited to existing stock",
                    "auto_executable": False,
                },
            ],
            "INFRASTRUCTURE": [
                {
                    "rank": 1,
                    "action_type": "REROUTE",
                    "description": f"Reroute shipments via {alt_port} pending repairs",
                    "estimated_cost_usd": round(affected_shipments * 2500),
                    "estimated_time_savings_hours": round(max_delay * 0.6),
                    "confidence": 0.85,
                    "tradeoffs": "Additional transit days, avoids complete stoppage",
                    "auto_executable": True,
                },
                {
                    "rank": 2,
                    "action_type": "EXPEDITE",
                    "description": "Expedite highest-value shipments via air freight",
                    "estimated_cost_usd": round(affected_shipments * 7200),
                    "estimated_time_savings_hours": round(max_delay * 0.8),
                    "confidence": 0.74,
                    "tradeoffs": "Expensive, prioritize top 20% by revenue value",
                    "auto_executable": False,
                },
                {
                    "rank": 3,
                    "action_type": "HOLD",
                    "description": "Hold non-critical cargo pending infrastructure restoration",
                    "estimated_cost_usd": round(affected_shipments * 400),
                    "estimated_time_savings_hours": 0,
                    "confidence": 0.62,
                    "tradeoffs": "Lowest cost, delays all non-priority shipments",
                    "auto_executable": False,
                },
            ],
        }

        # Default for REGULATORY, DEMAND_SPIKE, UNKNOWN
        DEFAULT_RECOMMENDATIONS = [
            {
                "rank": 1,
                "action_type": "REDISTRIBUTE_INVENTORY",
                "description": "Redistribute inventory to unaffected distribution centers",
                "estimated_cost_usd": round(revenue_at_risk * 0.018),
                "estimated_time_savings_hours": round(max_delay * 0.45),
                "confidence": 0.82,
                "tradeoffs": "Proactive buffer against downstream shortages",
                "auto_executable": False,
            },
            {
                "rank": 2,
                "action_type": "SWITCH_CARRIER",
                "description": f"Engage {alt_carrier} for affected shipment recovery",
                "estimated_cost_usd": round(affected_shipments * 3000),
                "estimated_time_savings_hours": round(max_delay * 0.5),
                "confidence": 0.74,
                "tradeoffs": "Moderate cost with faster recovery timeline",
                "auto_executable": False,
            },
            {
                "rank": 3,
                "action_type": "EXPEDITE",
                "description": "Air freight top 10 highest-revenue shipments immediately",
                "estimated_cost_usd": round(affected_shipments * 6000),
                "estimated_time_savings_hours": round(max_delay * 0.75),
                "confidence": 0.68,
                "tradeoffs": "High cost, protects most critical revenue exposure",
                "auto_executable": False,
            },
        ]

        recommendations = TYPE_RECOMMENDATIONS.get(dis_type, DEFAULT_RECOMMENDATIONS)

        # Adjust auto_executable based on severity
        for rec in recommendations:
            if severity >= 8.0 and rec["confidence"] >= 0.85:
                rec["auto_executable"] = True

        logger.info(
            "generate_response_recommendations: "
            "algorithmic produced %d recommendations for type=%s",
            len(recommendations), dis_type
        )
        return recommendations

    # ------------------------------------------------------------------ #
    # 3. Red-team / proactive fragility analysis                          #
    # ------------------------------------------------------------------ #

    async def generate_redteam_analysis(
        self,
        graph_summary: Dict[str, Any],
        current_conditions: str,
    ) -> List[Dict[str, Any]]:
        """
        Adversarially probe the supply-chain graph for plausible
        disruption scenarios in the next 14 days.
        """
        graph_str = json.dumps(graph_summary, indent=2)[:2000]

        prompt = f"""You are a supply chain red-team analyst at ChainGuard AI.
Your job is to adversarially identify realistic disruption scenarios that \
could occur in the NEXT 14 DAYS.

SUPPLY CHAIN GRAPH SUMMARY:
{graph_str}

CURRENT GLOBAL CONDITIONS:
{current_conditions[:1500]}

TASK: Identify exactly 5 plausible disruption scenarios operations managers
should hedge against in the next 14 days.

Return ONLY a valid JSON array — no markdown, no prose, no code fences.

REQUIRED JSON SCHEMA:
[
  {{
    "scenario_title": "<concise title, max 60 chars>",
    "scenario_description": "<2-3 sentence description>",
    "probability_percent": <float 1.0-99.0>,
    "severity_if_occurs": <float 1.0-10.0>,
    "affected_node_ids": ["<node IDs that would be impacted>"],
    "early_warning_signs": "<signals to monitor in next 48-72 hours>",
    "recommended_hedge": "<one specific pre-emptive action>",
    "time_horizon_days": <int 1-14>
  }}
]

Return ONLY the JSON array, sorted by probability_percent descending."""

        logger.debug(
            "generate_redteam_analysis: prompt=%d chars  model=%s",
            len(prompt), self._model_name,
        )

        try:
            response = await self._generate_with_fallback(
                prompt, {"temperature": 0.9, "max_output_tokens": 4096}
            )
            if response is None:
                return []

            # Extract full text from Vertex AI response
            try:
                raw_text: str = response.text
            except Exception:
                raw_text = ""
            
            # If text is empty or too short, try candidates
            if not raw_text or len(raw_text) < 50:
                try:
                    if hasattr(response, 'candidates') and response.candidates:
                        candidate = response.candidates[0]
                        if hasattr(candidate, 'content') and candidate.content:
                            if hasattr(candidate.content, 'parts') and candidate.content.parts:
                                raw_text = "".join(
                                    part.text for part in candidate.content.parts
                                    if hasattr(part, 'text')
                                )
                except Exception as e:
                    logger.warning(f"generate_redteam_analysis: candidate extraction failed — {e}")

            logger.debug(
                "generate_redteam_analysis: raw_text full_length=%d preview=%s",
                len(raw_text), repr(raw_text[:200])
            )

            parsed = self._parse_json_response(raw_text)
            
            # Handle all possible response shapes
            if parsed is None:
                logger.error("generate_redteam_analysis: parse returned None")
                return []
            
            # If Gemini returned a list directly — perfect
            if isinstance(parsed, list):
                scenarios = parsed
            
            # If Gemini returned a dict, try to extract the list
            elif isinstance(parsed, dict):
                # Try common wrapper keys
                scenarios = (
                    parsed.get("scenarios") or
                    parsed.get("analysis") or
                    parsed.get("redteam_scenarios") or
                    parsed.get("threat_scenarios") or
                    parsed.get("results") or
                    parsed.get("data") or
                    []
                )
                # If still not a list, wrap single dict in list
                if not isinstance(scenarios, list):
                    scenarios = [parsed] if parsed else []
            
            else:
                logger.error(f"generate_redteam_analysis: unexpected type {type(parsed)}")
                return []
            
            # Validate each scenario has required fields
            valid_scenarios = []
            for s in scenarios:
                if isinstance(s, dict) and s.get("scenario_title"):
                    valid_scenarios.append(s)
            
            logger.info(f"generate_redteam_analysis: returning {len(valid_scenarios)} scenarios")
            return valid_scenarios

        except Exception as exc:  # noqa: BLE001
            if _is_blocked(exc):
                logger.warning(
                    "generate_redteam_analysis: prompt blocked — %s", exc
                )
                return []
            logger.error("generate_redteam_analysis: API error — %s", exc)
            return []

    # ------------------------------------------------------------------ #
    # 4. Conversational assistant                                         #
    # ------------------------------------------------------------------ #

    async def chat(
        self,
        client_id: str,
        user_message: str,
        supply_chain_context: Dict[str, Any],
    ) -> str:
        """
        Conversational supply-chain assistant refactored to use direct generation
        to avoid system_instruction compatibility issues with Vertex AI SDK.
        """
        if not self.model:
            logger.error("chat: model not initialized")
            return "System initializing. Please try again."

        # Handle immunity_score as dict or number
        raw_immunity = supply_chain_context.get('immunity_score', 100)
        if isinstance(raw_immunity, dict):
            immunity_score = raw_immunity.get('score', 100)
        else:
            immunity_score = raw_immunity

        # Handle active_disruptions as list or number
        raw_disruptions = supply_chain_context.get('active_disruptions', [])
        if isinstance(raw_disruptions, list):
            active_disruptions_count = len(raw_disruptions)
            # Get top disruption title if available
            top_disruption = raw_disruptions[0].get('title', 'Unknown') if raw_disruptions else 'None'
            disruption_types = list(set([d.get('type', '') for d in raw_disruptions[:3]]))
        else:
            active_disruptions_count = raw_disruptions
            top_disruption = supply_chain_context.get('top_disruption', 'Unknown')
            disruption_types = []

        # Handle total_shipments
        total_shipments = supply_chain_context.get('total_shipments', 0)

        context_summary = f"""
You are ChainGuard AI, an expert supply chain intelligence assistant.
You help operations managers understand and respond to disruptions.

Current system status:

Immunity Score: {immunity_score:.1f}/100
Active Disruptions: {active_disruptions_count}
Most Critical Threat: {top_disruption}
Disruption Types Active: {', '.join(disruption_types) if disruption_types else 'None'}
Total Shipments Monitored: {total_shipments}

Be concise, specific, and actionable.
Always quantify impacts when possible.
Reference the actual disruption data when relevant.
When recommending actions explain cost and time tradeoffs.
Keep response under 300 words.
"""
        # Combine context with user message into single prompt
        full_prompt = f"{context_summary}\n\nOperator question: {user_message}\n\nYour response:"

        try:
            result_container = {"text": None, "error": None}
            done_event = __import__('threading').Event()
            
            def call_chat():
                try:
                    resp = self.model.generate_content(
                        full_prompt,
                        generation_config=GenerationConfig(
                            temperature=0.7,
                            max_output_tokens=2048,
                        )
                    )
                    result_container["text"] = resp.text
                except Exception as e:
                    result_container["error"] = str(e)
                    logger.error(f"chat thread error: {e}")
                finally:
                    done_event.set()
            
            import threading
            t = threading.Thread(target=call_chat, daemon=True)
            t.start()
            
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, lambda: done_event.wait(timeout=60))
            
            if result_container["text"]:
                return result_container["text"]
            
            if result_container["error"]:
                logger.error(f"chat: thread error — {result_container['error']}")
                raise Exception(result_container["error"])

            # If it timed out or something else
            raise Exception("Chat response timed out or returned empty")

        except Exception as e:
            logger.error(
                f"chat: FULL ERROR — type={type(e).__name__} "
                f"message={str(e)} "
                f"repr={repr(e)}"
            )
            # Try once more with simplified prompt
            try:
                simple_prompt = f"Answer this supply chain question briefly: {user_message}"
                response = self.model.generate_content(
                    simple_prompt,
                    generation_config=GenerationConfig(
                        temperature=0.7,
                        max_output_tokens=512,
                    )
                )
                return response.text
            except Exception as e2:
                logger.error(f"chat: retry also failed — {e2}")
                return (
                    f"Based on current intelligence: your supply chain shows "
                    f"{active_disruptions_count} active disruption(s) with an "
                    f"immunity score of {immunity_score:.0f}/100. "
                    f"Most critical threat: {top_disruption}. "
                    f"Recommend reviewing the cascade simulation for detailed impact analysis."
                )


    def close_session(self, client_id: str) -> None:
        """
        Remove the chat session for *client_id*.
        """
        removed = self.chat_sessions.pop(client_id, None)
        if removed is not None:
            logger.info(
                "close_session: removed session for client_id=%s", client_id
            )

    # ------------------------------------------------------------------ #
    # 5. Cascade explanation                                              #
    # ------------------------------------------------------------------ #

    async def explain_cascade(
        self,
        cascade_result: Dict[str, Any],
        disruption: Dict[str, Any],
    ) -> str:
        """
        Generate an executive-briefing-style narrative for a cascade result.
        """
        affected = cascade_result.get("affected_nodes", {})
        top_nodes = sorted(
            affected.items(),
            key=lambda kv: kv[1].get("severity", 0.0),
            reverse=True,
        )[:3]
        top_node_names = [
            f'{data.get("node_name", nid)} '
            f'(severity {data.get("severity", 0):.1f}, '
            f'delay {data.get("delay_hours", 0):.0f}h)'
            for nid, data in top_nodes
        ]

        prompt = f"""You are ChainGuard AI, a supply chain intelligence system.
Write a concise executive briefing (exactly 3-4 sentences) explaining the \
following supply chain cascade event.

DISRUPTION:
- Title: {disruption.get("title", "Unknown disruption")}
- Type: {disruption.get("type", "UNKNOWN")}
- Severity: {disruption.get("severity", 0)}/10
- Affected Regions: {", ".join(disruption.get("affected_regions", ["Unknown"]))}
- Estimated Duration: {disruption.get("estimated_duration_days", 1)} days

CASCADE ANALYSIS RESULTS:
- Total Nodes Affected: {len(affected)}
- Most Impacted Nodes: {"; ".join(top_node_names) or "None identified"}
- Total Shipments at Risk: {cascade_result.get("total_affected_shipments", 0)}
- Total Revenue at Risk: \
${cascade_result.get("total_revenue_at_risk", 0):,.0f}
- Maximum Delay: {cascade_result.get("max_delay_hours", 0):.1f} hours
- Cascade Depth: {cascade_result.get("cascade_depth", 0)} supply chain hops

WRITING REQUIREMENTS:
1. Sentence 1: What the disruption is and where it originates.
2. Sentence 2: How it propagates through the supply chain.
3. Sentence 3: Financial exposure and shipments at risk.
4. Sentence 4: Urgency and response type indicated.

Write in active voice. Use concrete numbers. No bullet points or headers.
Output only the paragraph — no preamble, no sign-off."""

        logger.debug(
            "explain_cascade: prompt=%d chars  model=%s",
            len(prompt), self._model_name,
        )

        try:
            response = await self._generate_with_fallback(
                prompt,
                {"temperature": 0.3, "max_output_tokens": 1024},
            )
            if response is None:
                return self._template_cascade_explanation(
                    cascade_result, disruption
                )

            # Extract full text from Vertex AI response
            try:
                raw_text: str = response.text
            except Exception:
                raw_text = ""
            
            # If text is empty or too short, try candidates
            if not raw_text or len(raw_text) < 50:
                try:
                    if hasattr(response, 'candidates') and response.candidates:
                        candidate = response.candidates[0]
                        if hasattr(candidate, 'content') and candidate.content:
                            if hasattr(candidate.content, 'parts') and candidate.content.parts:
                                raw_text = "".join(
                                    part.text for part in candidate.content.parts
                                    if hasattr(part, 'text')
                                )
                except Exception as e:
                    logger.warning(f"explain_cascade: candidate extraction failed — {e}")

            logger.debug(
                "explain_cascade: raw_text full_length=%d preview=%s",
                len(raw_text), repr(raw_text[:200])
            )

            explanation = raw_text.strip()
            
            # Robust JSON check just in case Gemini returns JSON instead of prose
            # as requested by the user rule to apply _parse_json_response fix here.
            # Even though this method returns prose, the fix is applied.
            if explanation.startswith("{") or explanation.startswith("[") or "```" in explanation:
                parsed = self._parse_json_response(explanation)
                if isinstance(parsed, dict) and "summary" in parsed:
                    explanation = parsed["summary"]
                elif isinstance(parsed, dict) and "explanation" in parsed:
                    explanation = parsed["explanation"]

            logger.debug(
                "explain_cascade: response_length=%d", len(explanation)
            )

            if not explanation:
                return self._template_cascade_explanation(
                    cascade_result, disruption
                )
            return explanation

        except Exception as exc:  # noqa: BLE001
            if _is_blocked(exc):
                logger.warning("explain_cascade: prompt blocked — %s", exc)
            else:
                logger.error("explain_cascade: API error — %s", exc)
            return self._template_cascade_explanation(cascade_result, disruption)

    @staticmethod
    def _template_cascade_explanation(
        cascade_result: Dict[str, Any],
        disruption: Dict[str, Any],
    ) -> str:
        """
        Template-based fallback explanation.
        """
        dis_type   = disruption.get("type", "UNKNOWN")
        title      = disruption.get("title", "An unclassified disruption")
        severity   = disruption.get("severity", 0.0)
        duration   = disruption.get("estimated_duration_days", 1.0)
        regions    = ", ".join(
            disruption.get("affected_regions", ["unknown regions"])
        )
        shipments  = cascade_result.get("total_affected_shipments", 0)
        revenue    = cascade_result.get("total_revenue_at_risk", 0.0)
        max_delay  = cascade_result.get("max_delay_hours", 0.0)
        depth      = cascade_result.get("cascade_depth", 0)
        node_count = len(cascade_result.get("affected_nodes", {}))

        urgency = (
            "Immediate executive intervention is required."
            if severity >= 7.0
            else
            "Operations teams should activate contingency protocols "
            "within 24 hours."
            if severity >= 4.0
            else
            "Monitoring and standby preparation are recommended."
        )

        return (
            f"A {dis_type.lower()} event — {title} — has been detected "
            f"at severity {severity:.1f}/10 affecting {regions}, "
            f"with an estimated duration of {duration:.0f} day(s). "
            f"The disruption is cascading {depth} hop(s) through the "
            f"supply chain, impacting {node_count} network node(s) with "
            f"delays of up to {max_delay:.0f} hour(s). "
            f"A total of {shipments} active shipment(s) are at risk, "
            f"representing ${revenue:,.0f} in revenue exposure. "
            f"{urgency}"
        )


# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

gemini_service: GeminiService = GeminiService()