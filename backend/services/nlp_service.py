"""
ChainGuard AI — NLP Service
-----------------------------
Wraps Google Cloud Natural Language API v2 for entity extraction and
sentiment analysis on supply-chain news text.

Fallback strategy
-----------------
If the Cloud NLP client cannot be initialised (missing credentials, missing
package, quota exceeded, etc.) every public method falls back to a
lightweight pure-Python implementation that uses keyword matching and
basic heuristics. The fallback produces results in the exact same shape
as the live API path so callers never need to branch on availability.

Event loop safety
-----------------
This module intentionally uses the synchronous Google Cloud Language client
(`LanguageServiceClient`) wrapped in `asyncio.get_event_loop().run_in_executor()`.
This avoids the gRPC async-client loop binding issue:

    "got Future attached to a different loop"

That error can occur when `LanguageServiceAsyncClient()` is initialised on
one loop and later awaited from another loop (common in tests using
`asyncio.run()` or some FastAPI startup/test combinations).

By pushing the synchronous API calls into the thread pool, this service is
safe to call from any async FastAPI route or standalone `asyncio.run()`
script.

Entity attribute safety
-----------------------
Google Cloud Natural Language v2 Entity proto objects do not always expose
every attribute as a direct Python attribute — accessing a missing proto
field raises ``AttributeError`` rather than returning a default.  Every
attribute access on Entity and Sentiment objects in this module therefore
uses ``getattr(obj, 'field', default)`` so a schema change or missing field
never crashes the live path.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("chainguard.nlp")

# --------------------------------------------------------------------------- #
# Logistics keyword corpus used by both the live and fallback paths           #
# --------------------------------------------------------------------------- #

_LOGISTICS_KEYWORDS: frozenset[str] = frozenset(
    {
        "shipping",
        "port",
        "cargo",
        "freight",
        "supply chain",
        "vessel",
        "container",
        "transit",
        "logistics",
        "warehouse",
        "terminal",
        "berth",
        "crane",
        "dockworker",
        "stevedore",
        "customs",
        "clearance",
        "consignment",
        "shipment",
        "carrier",
        "liner",
        "bulk carrier",
        "tanker",
        "reefer",
        "intermodal",
        "rail",
        "trucking",
        "last mile",
        "distribution",
        "fulfillment",
        "congestion",
        "delay",
        "backlog",
        "queue",
        "anchorage",
    }
)

_LOGISTICS_ORGS: frozenset[str] = frozenset(
    {
        "maersk",
        "msc",
        "cosco",
        "cma cgm",
        "evergreen",
        "hapag",
        "one ocean",
        "yang ming",
        "hyundai",
        "pil pacific",
        "wan hai",
        "zim",
        "k line",
        "mol",
        "nyk",
        "oocl",
        "apl",
        "hamburg sud",
        "dhl",
        "fedex",
        "ups",
        "db schenker",
        "kuehne",
        "panalpina",
        "expeditors",
        "ceva",
        "geodis",
        "rhenus",
        "hellmann",
        "toll",
        "port authority",
        "customs",
        "coast guard",
        "maritime",
        "terminal operator",
        "longshoremen",
        "ilwu",
        "itwf",
    }
)


# --------------------------------------------------------------------------- #
# Safe proto attribute helpers                                                 #
# --------------------------------------------------------------------------- #

def _safe_entity_name(entity: Any) -> str:
    """
    Safely extract the ``name`` field from a Cloud NLP v2 Entity proto.

    Parameters
    ----------
    entity : Any
        A ``google.cloud.language_v2.Entity`` proto message object.

    Returns
    -------
    str
        The entity name, or an empty string if the field is absent.
    """
    return getattr(entity, "name", "") or ""


def _safe_entity_salience(entity: Any) -> float:
    """
    Safely extract the ``salience`` field from a Cloud NLP v2 Entity proto.

    The v2 API does not always populate ``salience`` as a direct Python
    attribute — calling ``entity.salience`` directly can raise
    ``AttributeError: Unknown field for Entity: salience``.

    Parameters
    ----------
    entity : Any
        A ``google.cloud.language_v2.Entity`` proto message object.

    Returns
    -------
    float
        Salience in ``[0.0, 1.0]``, defaulting to ``0.5`` when absent.
    """
    raw = getattr(entity, "salience", 0.5)
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.5


def _safe_entity_type(entity: Any) -> Any:
    """
    Safely extract the ``type_`` field from a Cloud NLP v2 Entity proto.

    Parameters
    ----------
    entity : Any
        A ``google.cloud.language_v2.Entity`` proto message object.

    Returns
    -------
    Any
        The entity type enum value, or ``0`` (UNKNOWN) if absent.
    """
    return getattr(entity, "type_", 0)


def _safe_entity_sentiment(entity: Any) -> Optional[Any]:
    """
    Safely extract the ``sentiment`` field from a Cloud NLP v2 Entity proto.

    Parameters
    ----------
    entity : Any
        A ``google.cloud.language_v2.Entity`` proto message object.

    Returns
    -------
    Any or None
        The entity-level sentiment object, or ``None`` if absent.
    """
    return getattr(entity, "sentiment", None)


def _safe_document_sentiment_score(response: Any) -> float:
    """
    Safely extract the document-level sentiment score from a Cloud NLP
    ``AnalyzeSentimentResponse`` proto.

    Chains two ``getattr`` calls:
        1. ``response.document_sentiment`` → may be ``None``
        2. ``.score`` on the result → may be absent

    Parameters
    ----------
    response : Any
        A ``google.cloud.language_v2.AnalyzeSentimentResponse`` proto.

    Returns
    -------
    float
        Sentiment score in ``[-1.0, 1.0]``, defaulting to ``0.0``.
    """
    doc_sentiment = getattr(response, "document_sentiment", None)
    raw_score = getattr(doc_sentiment, "score", 0.0)
    try:
        return float(raw_score)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- #
# NLPService                                                                   #
# --------------------------------------------------------------------------- #


class NLPService:
    """
    Supply-chain entity extraction and sentiment analysis.

    Attributes
    ----------
    client : LanguageServiceClient or None
        Synchronous Google Cloud Natural Language client.
    _language_v2 : module or None
        Cached language_v2 module reference so we can access enums/types
        in other methods without re-importing.
    _available : bool
        ``True`` when the live client was successfully initialised.
    """

    def __init__(self) -> None:
        self.client: Optional[Any] = None
        self._language_v2: Optional[Any] = None
        self._available: bool = False
        self._init_client()

    # ------------------------------------------------------------------ #
    # Initialisation                                                       #
    # ------------------------------------------------------------------ #

    def _init_client(self) -> None:
        """
        Attempt to construct the Cloud NLP synchronous client.

        Falls back silently to keyword-based mode on any failure so the
        server always starts even without GCP credentials.
        """
        try:
            from config import settings  # type: ignore[import]

            if not settings.gcp_configured:
                logger.warning(
                    "NLPService: GCP credentials not configured "
                    "(GOOGLE_CLOUD_PROJECT or GOOGLE_APPLICATION_CREDENTIALS "
                    "is empty). Running in keyword-fallback mode."
                )
                return

            from google.cloud import language_v2  # type: ignore[import]

            self.client = language_v2.LanguageServiceClient()
            self._language_v2 = language_v2
            self._available = True
            logger.info(
                "NLPService: Cloud Natural Language synchronous client initialised."
            )

        except ImportError:
            logger.warning(
                "NLPService: google-cloud-language is not installed. "
                "Running in keyword-fallback mode."
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "NLPService: client initialisation failed (%s: %s). "
                "Running in keyword-fallback mode.",
                type(exc).__name__,
                exc,
            )

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    async def extract_supply_chain_entities(self, text: str) -> Dict[str, Any]:
        """
        Run entity extraction on news or feed text.

        Extracts location, organisation, and event entities, computes
        document-level sentiment, and derives a supply-chain relevance
        score from logistics keyword density and entity salience.

        Parameters
        ----------
        text : str
            Raw news article text (title + body). Truncated to 10 000
            characters before sending to the API to respect quota limits.

        Returns
        -------
        dict with keys:
            ``locations``       — list of ``{"name": str, "salience": float}``
            ``organizations``   — list of ``{"name": str, "salience": float}``
            ``events``          — list of ``{"name": str, "salience": float}``
            ``overall_sentiment`` — float in ``[-1.0, 1.0]``
            ``supply_chain_relevance_score`` — float in ``[0.0, 1.0]``
        """
        if not text or not text.strip():
            return self._empty_entity_result()

        truncated = text[:10_000]

        if self._available:
            try:
                return await self._live_extract_entities(truncated)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "extract_supply_chain_entities: live API failed (%s: %s). "
                    "Falling back to keyword mode.",
                    type(exc).__name__,
                    exc,
                )

        return self._fallback_extract_entities(truncated)

    async def analyze_carrier_sentiment(
        self, texts: List[str]
    ) -> Dict[str, Any]:
        """
        Batch-analyse sentiment across a list of carrier status or review texts.

        Computes the average sentiment score, derives a qualitative trend
        label, and sets a risk flag when the average is below -0.3.

        Parameters
        ----------
        texts : list of str
            One or more text snippets to analyse (e.g. carrier delay notices,
            customer reviews, status updates).

        Returns
        -------
        dict with keys:
            ``average_sentiment`` — float in ``[-1.0, 1.0]``
            ``trend``             — ``"improving" | "stable" | "degrading"``
            ``risk_flag``         — ``True`` when average_sentiment < -0.3
        """
        if not texts:
            return {
                "average_sentiment": 0.0,
                "trend": "stable",
                "risk_flag": False,
            }

        if self._available:
            try:
                return await self._live_batch_sentiment(texts)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "analyze_carrier_sentiment: live API failed (%s: %s). "
                    "Falling back to keyword mode.",
                    type(exc).__name__,
                    exc,
                )

        return self._fallback_batch_sentiment(texts)

    # ------------------------------------------------------------------ #
    # Live (Cloud NLP) implementations                                    #
    # ------------------------------------------------------------------ #

    async def _live_extract_entities(self, text: str) -> Dict[str, Any]:
        """
        Call the Cloud NLP ``analyze_entities`` and ``analyze_sentiment``
        endpoints via the synchronous client in a thread pool.

        All Entity proto field accesses use the module-level ``_safe_*``
        helpers so that missing or renamed fields produce a sensible default
        rather than an ``AttributeError``.

        Parameters
        ----------
        text : str
            Pre-truncated article text (max 10 000 chars).

        Returns
        -------
        dict
            Same shape as ``_empty_entity_result``.
        """
        language_v2 = self._language_v2
        assert language_v2 is not None  # guaranteed by _available guard

        document = language_v2.Document(
            content=text,
            type_=language_v2.Document.Type.PLAIN_TEXT,
            language_code="en",
        )

        entity_request   = {"document": document}
        sentiment_request = {"document": document}

        loop = asyncio.get_event_loop()

        # ── Entity extraction ────────────────────────────────────────────
        entity_response = await loop.run_in_executor(
            None,
            lambda: self.client.analyze_entities(request=entity_request),
        )

        locations:     List[Dict[str, Any]] = []
        organizations: List[Dict[str, Any]] = []
        events:        List[Dict[str, Any]] = []

        # Resolve the EntityType enum safely — fall back to integer 0
        # if the attribute does not exist (unlikely but defensive).
        EntityType = getattr(language_v2, "Entity", None)
        EntityType = getattr(EntityType, "Type", None)

        LOCATION     = getattr(EntityType, "LOCATION",     1) if EntityType else 1
        ORGANIZATION = getattr(EntityType, "ORGANIZATION", 4) if EntityType else 4
        EVENT        = getattr(EntityType, "EVENT",        11) if EntityType else 11

        raw_entities = getattr(entity_response, "entities", []) or []

        for entity in raw_entities:
            # Use safe getters for ALL entity fields — this is the core fix.
            name     = _safe_entity_name(entity)
            salience = _safe_entity_salience(entity)
            etype    = _safe_entity_type(entity)

            if not name:
                # Skip anonymous / empty entities
                continue

            entry: Dict[str, Any] = {
                "name":     name,
                "salience": round(salience, 4),
            }

            if etype == LOCATION:
                locations.append(entry)
            elif etype == ORGANIZATION:
                organizations.append(entry)
            elif etype == EVENT:
                events.append(entry)

        # ── Document sentiment ───────────────────────────────────────────
        sentiment_response = await loop.run_in_executor(
            None,
            lambda: self.client.analyze_sentiment(request=sentiment_request),
        )

        # Use the safe chained getter — never access .document_sentiment.score
        # directly because either level of the chain may be absent.
        overall_sentiment = round(_safe_document_sentiment_score(sentiment_response), 4)

        # ── Relevance score ──────────────────────────────────────────────
        relevance = self._compute_relevance_score(text, locations, organizations)

        logger.debug(
            "_live_extract_entities: locations=%d  orgs=%d  events=%d  "
            "sentiment=%.3f  relevance=%.3f",
            len(locations),
            len(organizations),
            len(events),
            overall_sentiment,
            relevance,
        )

        return {
            "locations":                    locations,
            "organizations":                organizations,
            "events":                       events,
            "overall_sentiment":            overall_sentiment,
            "supply_chain_relevance_score": relevance,
        }

    async def _live_batch_sentiment(
        self, texts: List[str]
    ) -> Dict[str, Any]:
        """
        Analyse sentiment for each text using the synchronous client wrapped
        in a thread pool and compute aggregate statistics.

        Parameters
        ----------
        texts : list of str

        Returns
        -------
        dict — see ``analyze_carrier_sentiment``.
        """
        language_v2 = self._language_v2
        assert language_v2 is not None

        loop = asyncio.get_event_loop()

        async def _single_sentiment(text: str) -> float:
            document = language_v2.Document(
                content=text[:5_000],
                type_=language_v2.Document.Type.PLAIN_TEXT,
                language_code="en",
            )
            request = {"document": document}
            try:
                response = await loop.run_in_executor(
                    None,
                    lambda: self.client.analyze_sentiment(request=request),
                )
                # Safe chained access — never assume document_sentiment exists.
                return _safe_document_sentiment_score(response)
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "_live_batch_sentiment: single call failed — %s", exc
                )
                return 0.0

        scores = await asyncio.gather(
            *[_single_sentiment(t) for t in texts[:20]]  # cap at 20 requests
        )
        return self._aggregate_sentiment(list(scores))

    # ------------------------------------------------------------------ #
    # Fallback (keyword-based) implementations                            #
    # ------------------------------------------------------------------ #

    def _fallback_extract_entities(self, text: str) -> Dict[str, Any]:
        """
        Pure-Python entity extraction using regex and keyword heuristics.

        Accuracy is much lower than the live API but the result is always
        structurally valid so callers can process it identically.
        """
        lower = text.lower()

        candidate_pattern = re.compile(
            r"\b([A-Z][a-zA-Z'-]+(?:\s+[A-Z][a-zA-Z'-]+){0,3})\b"
        )
        candidates = candidate_pattern.findall(text)

        freq: Dict[str, int] = {}
        for c in candidates:
            key = c.strip()
            if len(key) > 2:
                freq[key] = freq.get(key, 0) + 1

        total = max(sum(freq.values()), 1)

        geo_suffixes = (
            "port",
            "harbor",
            "bay",
            "sea",
            "ocean",
            "strait",
            "canal",
            "river",
            "coast",
            "island",
            "peninsula",
        )
        org_keywords = (
            "line",
            "shipping",
            "cargo",
            "logistics",
            "freight",
            "transport",
            "authority",
            "union",
            "company",
            "corp",
        )

        locations:     List[Dict[str, Any]] = []
        organizations: List[Dict[str, Any]] = []
        events:        List[Dict[str, Any]] = []

        for name, count in sorted(freq.items(), key=lambda x: -x[1]):
            salience   = round(min(count / total * 3, 1.0), 4)
            name_lower = name.lower()
            entry      = {"name": name, "salience": salience}

            if any(kw in name_lower for kw in geo_suffixes):
                locations.append(entry)
            elif any(kw in name_lower for kw in org_keywords):
                organizations.append(entry)
            elif name_lower in (
                "storm",
                "hurricane",
                "typhoon",
                "earthquake",
                "flood",
                "strike",
                "accident",
                "explosion",
                "fire",
            ):
                events.append(entry)

        positive_words = {
            "improve",
            "recover",
            "reopen",
            "resolve",
            "normal",
            "clear",
            "resume",
            "restore",
            "efficient",
            "on time",
        }
        negative_words = {
            "delay",
            "disrupt",
            "close",
            "strike",
            "storm",
            "flood",
            "congest",
            "block",
            "halt",
            "cancel",
            "suspend",
            "damage",
        }
        pos   = sum(1 for w in positive_words if w in lower)
        neg   = sum(1 for w in negative_words if w in lower)
        denom = max(pos + neg, 1)
        sentiment = round((pos - neg) / denom, 4)

        relevance = self._compute_relevance_score(text, locations, organizations)

        logger.debug(
            "_fallback_extract_entities: locations=%d  orgs=%d  events=%d  "
            "sentiment=%.3f  relevance=%.3f",
            len(locations),
            len(organizations),
            len(events),
            sentiment,
            relevance,
        )

        return {
            "locations":                    locations[:20],
            "organizations":                organizations[:20],
            "events":                       events[:10],
            "overall_sentiment":            sentiment,
            "supply_chain_relevance_score": relevance,
        }

    def _fallback_batch_sentiment(
        self, texts: List[str]
    ) -> Dict[str, Any]:
        """
        Keyword-based sentiment for a batch of texts.

        Each text gets a score in ``[-1, 1]`` derived from the ratio of
        negative to positive logistics-disruption keywords.
        """
        scores: List[float] = []
        for text in texts:
            lower = text.lower()
            pos = sum(
                1
                for w in ("on time", "clear", "resolved", "normal", "operating")
                if w in lower
            )
            neg = sum(
                1
                for w in (
                    "delay",
                    "disrupt",
                    "congestion",
                    "strike",
                    "cancel",
                    "suspend",
                    "closed",
                )
                if w in lower
            )
            denom = max(pos + neg, 1)
            scores.append((pos - neg) / denom)

        return self._aggregate_sentiment(scores)

    # ------------------------------------------------------------------ #
    # Shared helpers                                                       #
    # ------------------------------------------------------------------ #

    def _compute_relevance_score(
        self,
        text: str,
        locations:     List[Dict[str, Any]],
        organizations: List[Dict[str, Any]],
    ) -> float:
        """
        Compute a ``[0.0, 1.0]`` supply-chain relevance score.

        Formula
        -------
        1. **Keyword score** (0–0.5): fraction of logistics keywords present.
        2. **Location score** (0–0.25): count of high-salience locations.
        3. **Organisation score** (0–0.25): count of logistics organisations.
        """
        lower = text.lower()

        matched_keywords = sum(1 for kw in _LOGISTICS_KEYWORDS if kw in lower)
        keyword_score    = min(matched_keywords / 20.0, 0.5)

        high_salience_locs = sum(
            1 for loc in locations if loc.get("salience", 0.0) > 0.1
        )
        location_score = min(high_salience_locs * 0.05, 0.25)

        logistics_org_count = sum(
            1
            for org in organizations
            if any(
                fragment in org.get("name", "").lower()
                for fragment in _LOGISTICS_ORGS
            )
        )
        org_score = min(logistics_org_count * 0.05, 0.25)

        total = round(keyword_score + location_score + org_score, 4)
        logger.debug(
            "_compute_relevance_score: keyword=%.3f  location=%.3f  "
            "org=%.3f  total=%.3f",
            keyword_score,
            location_score,
            org_score,
            total,
        )
        return total

    @staticmethod
    def _aggregate_sentiment(scores: List[float]) -> Dict[str, Any]:
        """
        Derive aggregate statistics from a list of sentiment scores.

        Parameters
        ----------
        scores : list of float
            Per-document sentiment values in ``[-1.0, 1.0]``.

        Returns
        -------
        dict
            ``average_sentiment``, ``trend``, ``risk_flag``.
        """
        if not scores:
            return {
                "average_sentiment": 0.0,
                "trend": "stable",
                "risk_flag": False,
            }

        average = round(sum(scores) / len(scores), 4)

        mid             = max(len(scores) // 2, 1)
        first_half_avg  = sum(scores[:mid]) / mid
        second_half_avg = sum(scores[mid:]) / max(len(scores) - mid, 1)
        delta           = second_half_avg - first_half_avg

        if delta > 0.05:
            trend = "improving"
        elif delta < -0.05:
            trend = "degrading"
        else:
            trend = "stable"

        risk_flag = average < -0.3

        return {
            "average_sentiment": average,
            "trend":             trend,
            "risk_flag":         risk_flag,
        }

    @staticmethod
    def _empty_entity_result() -> Dict[str, Any]:
        """Return a structurally valid empty result dict."""
        return {
            "locations":                    [],
            "organizations":                [],
            "events":                       [],
            "overall_sentiment":            0.0,
            "supply_chain_relevance_score": 0.0,
        }


# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

nlp_service: NLPService = NLPService()
"""
Process-lifetime NLP service instance.

Import and use everywhere::

    from services.nlp_service import nlp_service

    entities = await nlp_service.extract_supply_chain_entities(article_text)
"""