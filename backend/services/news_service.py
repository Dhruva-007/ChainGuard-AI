"""
ChainGuard AI — News Ingestion Service
----------------------------------------
Fetches supply-chain news from multiple RSS feeds, pre-filters articles
with keyword matching, enriches them with Cloud NLP entity extraction,
and routes high-confidence articles to Gemini for structured disruption
parsing.

Pipeline overview
-----------------
Every 15 minutes (configurable via ``_POLL_INTERVAL_MINUTES``) the
scheduler fires ``process_articles()``:

    RSS feeds
        ↓  feedparser (thread pool)
    Raw articles
        ↓  is_supply_chain_relevant()   ← 2+ keyword pre-filter
    Relevant articles
        ↓  nlp_service.extract_supply_chain_entities()
    NLP-enriched articles   (relevance_score > 0.3)
        ↓  gemini_service.parse_news_for_disruption()
    Structured disruption dicts   (confidence > 0.5, nodes not empty)
        ↓  firestore_service.save_disruption()
        ↓  registered callbacks (WebSocket broadcast, cascade trigger)
    Latest articles cache  (last 20)

Deduplication
-------------
``self.processed_urls`` is an in-process set of URLs seen this session.
Articles are skipped on the first run only if they were already added
during the current process lifetime.  A production system would persist
this set to Firestore between restarts.

Demo mode
---------
``generate_demo_news_event()`` returns a ready-to-inject DisruptionEvent
dict chosen randomly from five realistic scenarios.  Use it to populate
the dashboard without live RSS connectivity.
"""

from __future__ import annotations

import asyncio
import logging
import random
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("chainguard.news")

# --------------------------------------------------------------------------- #
# Configuration                                                                #
# --------------------------------------------------------------------------- #

SUPPLY_CHAIN_RSS_FEEDS: List[str] = [
    "https://feeds.feedburner.com/SupplyChainBrain",
    "https://www.joc.com/rss.xml",
    "https://splash247.com/feed/",
    "https://www.freightwaves.com/news/feed",
]

LOGISTICS_KEYWORDS: List[str] = [
    "port",
    "shipping",
    "freight",
    "cargo",
    "supply chain",
    "logistics",
    "vessel",
    "container",
    "transit",
    "warehouse",
    "carrier",
    "customs",
    "typhoon",
    "hurricane",
    "strike",
    "labor",
    "congestion",
    "delay",
    "disruption",
    "closure",
    "sanctions",
    "embargo",
]

# Minimum number of distinct logistics keywords that must appear in an
# article before it is passed to the NLP / Gemini pipeline.
_KEYWORD_THRESHOLD: int = 2

# NLP relevance score threshold — articles below this skip Gemini.
_NLP_RELEVANCE_THRESHOLD: float = 0.3

# Gemini confidence threshold — disruptions below this are not persisted.
_GEMINI_CONFIDENCE_THRESHOLD: float = 0.5

# Maximum new articles consumed from each feed per scheduler run.
_MAX_ARTICLES_PER_FEED: int = 5

# Maximum cached articles in ``latest_articles``.
_MAX_ARTICLE_CACHE: int = 20

# Scheduler interval.
_POLL_INTERVAL_MINUTES: int = 15


# --------------------------------------------------------------------------- #
# Demo scenario templates                                                      #
# --------------------------------------------------------------------------- #

_DEMO_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "LABOR",
        "severity":               7.2,
        "title":                  "Rotterdam Dockers Strike — Maasvlakte Terminals",
        "affected_regions":       ["Rotterdam", "North Sea", "Northern Europe"],
        "affected_node_ids":      ["port_rotterdam", "port_hamburg", "dc_frankfurt"],
        "estimated_duration_days": 4.0,
        "confidence":             0.91,
        "summary": (
            "Members of the FNV Havens union have launched an indefinite strike "
            "at Rotterdam's Maasvlakte I and II terminals, halting all container "
            "operations effective 06:00 CET today.  An estimated 35 000 TEU of "
            "cargo are stranded at berth or on vessels at anchor in Europoort roads.  "
            "Contingency routing via Hamburg and Antwerp is being activated by major "
            "carriers."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "WEATHER",
        "severity":               6.8,
        "title":                  "Flash Flooding Disrupts Mumbai JNPT Operations",
        "affected_regions":       ["Mumbai", "Arabian Sea", "Western India"],
        "affected_node_ids":      ["port_mumbai", "dc_mumbai", "hub_dubai"],
        "estimated_duration_days": 2.5,
        "confidence":             0.85,
        "summary": (
            "Exceptionally heavy monsoon rainfall (>320 mm in 6 hours) has caused "
            "severe flooding across the JNPT access roads and inland container depot "
            "at Nhava Sheva.  Gate operations are suspended; all inbound truck "
            "movements are on hold.  The India Meteorological Department forecasts "
            "continued heavy rainfall for 48 hours.  Vessels are diverting to "
            "Mundra and Pipavav as emergency alternates."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "REGULATORY",
        "severity":               8.1,
        "title":                  "Red Sea Shipping Suspended — Carrier Alliance Directive",
        "affected_regions":       ["Red Sea", "Suez Canal", "Arabian Peninsula", "East Africa"],
        "affected_node_ids":      [
            "port_dubai", "hub_dubai", "port_mombasa",
            "port_rotterdam", "port_hamburg",
        ],
        "estimated_duration_days": 14.0,
        "confidence":             0.94,
        "summary": (
            "The three largest container carrier alliances — 2M, THE Alliance, and "
            "Ocean Alliance — have jointly suspended Red Sea / Suez Canal transits "
            "effective immediately, citing unacceptable security risks.  All "
            "Asia-Europe sailings are being rerouted around the Cape of Good Hope, "
            "adding 12–16 days to transit times and an estimated $800–1 200 per TEU "
            "in additional bunker costs.  European importers should expect severe "
            "schedule disruptions for the next 4–6 weeks."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "INFRASTRUCTURE",
        "severity":               5.9,
        "title":                  "Major Earthquake Disrupts Tokyo Rail Freight Network",
        "affected_regions":       ["Tokyo", "Kanto Region", "Japan"],
        "affected_node_ids":      ["port_tokyo", "port_busan", "hub_singapore"],
        "estimated_duration_days": 5.0,
        "confidence":             0.88,
        "summary": (
            "A magnitude 6.8 earthquake centred 40 km north-east of Tokyo has caused "
            "structural damage to the Musashino Freight Line and triggered a "
            "precautionary closure of the Shinagawa freight terminal.  JR Freight "
            "has suspended all services on the Tokaido and Joban lines pending "
            "safety inspections.  Port of Tokyo is operating at 40% capacity due to "
            "power outages and crane inspection requirements.  Recovery expected in "
            "4–6 days."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_SOON",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "GEOPOLITICAL",
        "severity":               9.0,
        "title":                  "Global Carrier Insolvency — Fleet Grounding Imminent",
        "affected_regions":       ["Global", "Trans-Pacific", "Asia-Europe"],
        "affected_node_ids":      [
            "port_shanghai", "port_singapore", "port_rotterdam",
            "port_los_angeles", "port_new_york",
        ],
        "estimated_duration_days": 30.0,
        "confidence":             0.79,
        "summary": (
            "Oceanic Global Lines, the world's seventh-largest container carrier by "
            "TEU capacity, has filed for Chapter 15 bankruptcy protection in the "
            "Southern District of New York.  Approximately 140 vessels carrying an "
            "estimated 280 000 TEU of cargo are at risk of arrest in foreign ports.  "
            "Shippers with cargo aboard OGL vessels should contact their freight "
            "forwarders immediately.  The Freight Forwarders Association has activated "
            "its carrier-failure emergency protocol."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "WEATHER",
        "severity":               8.1,
        "title":                  "Category 4 Hurricane Approaching Gulf of Mexico Ports",
        "affected_regions":       ["Gulf of Mexico", "US South"],
        "affected_node_ids":      ["port_new_york", "port_santos"],
        "estimated_duration_days": 4.0,
        "confidence":             0.88,
        "summary": (
            "Hurricane Milton intensifying in Gulf of Mexico with projected landfall "
            "near Houston. Port closures expected at New Orleans and surrounding "
            "facilities for 72 hours. Significant disruption to petrochemical "
            "supply chains."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "LABOR",
        "severity":               7.2,
        "title":                  "Dockworkers Strike at Port of Rotterdam",
        "affected_regions":       ["Rotterdam", "Europe"],
        "affected_node_ids":      ["port_rotterdam", "dc_frankfurt", "dc_london"],
        "estimated_duration_days": 5.0,
        "confidence":             0.92,
        "summary": (
            "International Dockworkers Council called indefinite strike action at "
            "Port of Rotterdam following failed wage negotiations. Europe largest "
            "container port processing suspended. 180 vessels awaiting berth."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "GEOPOLITICAL",
        "severity":               9.1,
        "title":                  "Red Sea Shipping Lane Suspended — Houthi Escalation",
        "affected_regions":       ["Red Sea", "Middle East"],
        "affected_node_ids":      ["port_dubai", "hub_dubai", "port_mumbai"],
        "estimated_duration_days": 21.0,
        "confidence":             0.95,
        "summary": (
            "Multiple missile strikes on commercial vessels in Red Sea forcing "
            "Maersk, MSC, and CMA CGM to suspend all Red Sea transits. All Asia-Europe "
            "traffic rerouting via Cape of Good Hope adding 12-14 days to transit times."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_NOW",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "INFRASTRUCTURE",
        "severity":               6.8,
        "title":                  "Bridge Collapse Severs Key Rail Corridor in Europe",
        "affected_regions":       ["Germany", "Europe"],
        "affected_node_ids":      ["port_hamburg", "dc_frankfurt", "port_rotterdam"],
        "estimated_duration_days": 14.0,
        "confidence":             0.85,
        "summary": (
            "Critical rail bridge collapse near Frankfurt disrupts primary inland "
            "freight corridor connecting North Sea ports to Central Europe. Road "
            "diversion adding 8 hours to transit. Rail freight suspended indefinitely "
            "pending structural assessment."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_SOON",
    },
    {
        "id":                     f"DEMO-{uuid.uuid4().hex[:8].upper()}",
        "type":                   "REGULATORY",
        "severity":               5.9,
        "title":                  "US Customs Emergency Inspection Protocol — Shanghai Origin",
        "affected_regions":       ["US West Coast", "China"],
        "affected_node_ids":      ["port_shanghai", "port_los_angeles", "dc_chicago"],
        "estimated_duration_days": 7.0,
        "confidence":             0.79,
        "summary": (
            "US Customs and Border Protection activated enhanced inspection protocol "
            "for all shipments originating from Shanghai following trade compliance "
            "investigation. Average dwell time increased from 2 days to 11 days at "
            "Los Angeles and Long Beach."
        ),
        "source":      "Demo — ChainGuard Scenario Engine",
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "is_active":   True,
        "urgency":     "ACT_SOON",
    },
]


# --------------------------------------------------------------------------- #
# NewsService                                                                  #
# --------------------------------------------------------------------------- #

class NewsService:
    """
    Real-time supply-chain news ingestion, filtering, and disruption parsing.

    Attributes
    ----------
    scheduler : AsyncIOScheduler
        APScheduler instance driving the 15-minute polling loop.
    processed_urls : set of str
        In-process deduplication set — URLs already ingested this session.
    latest_articles : list of dict
        Rolling cache of the last ``_MAX_ARTICLE_CACHE`` processed articles.
    _callbacks : list of callable
        Async functions registered to receive new disruption dicts.
    _running : bool
        Set to ``True`` while the scheduler is active.
    """

    def __init__(self) -> None:
        try:
            from apscheduler.schedulers.asyncio import (  # type: ignore[import]
                AsyncIOScheduler,
            )
            self.scheduler: Any = AsyncIOScheduler()
        except ImportError:
            logger.warning(
                "NewsService: apscheduler not installed — "
                "scheduler will not run."
            )
            self.scheduler = None

        self.processed_urls: set[str]            = set()
        self.latest_articles: List[Dict[str, Any]] = []
        self._callbacks: List[Callable[..., Any]] = []
        self._running: bool                       = False
        self._last_demo_scenario_index: int       = -1

    # ------------------------------------------------------------------ #
    # Callback registration                                               #
    # ------------------------------------------------------------------ #

    def register_disruption_callback(
        self, callback: Callable[[Dict[str, Any]], Any]
    ) -> None:
        """
        Register an async callback that fires whenever a new disruption is
        detected and persisted.

        Parameters
        ----------
        callback : async callable
            Must accept a single positional argument: the disruption dict.
            Example::

                async def on_disruption(disruption: dict) -> None:
                    await connection_manager.broadcast(disruption)

                news_service.register_disruption_callback(on_disruption)
        """
        self._callbacks.append(callback)
        logger.debug(
            "register_disruption_callback: registered %s  total=%d",
            getattr(callback, "__name__", repr(callback)),
            len(self._callbacks),
        )

    # ------------------------------------------------------------------ #
    # RSS fetching                                                        #
    # ------------------------------------------------------------------ #

    async def fetch_rss_articles(self) -> List[Dict[str, Any]]:
        """
        Fetch and parse articles from all ``SUPPLY_CHAIN_RSS_FEEDS``.

        Each feed is parsed by ``feedparser`` inside the default thread-pool
        executor (feedparser is synchronous).  Feeds are fetched concurrently
        so the total wall-clock time is bounded by the slowest single feed
        rather than the sum of all feeds.

        Returns
        -------
        list of dict
            Each dict has keys: ``title``, ``summary``, ``link``,
            ``published``, ``feed_source``.
            Already-processed URLs are excluded.
            At most ``_MAX_ARTICLES_PER_FEED`` new articles are returned
            per feed per call.
        """
        try:
            import feedparser  # type: ignore[import]
        except ImportError:
            logger.warning(
                "fetch_rss_articles: feedparser not installed — "
                "returning empty list."
            )
            return []

        loop = asyncio.get_event_loop()

        async def _fetch_one(feed_url: str) -> List[Dict[str, Any]]:
            """Parse one RSS feed in the thread pool and extract articles."""
            try:
                parsed = await loop.run_in_executor(
                    None, feedparser.parse, feed_url
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "fetch_rss_articles: failed to parse %s (%s: %s)",
                    feed_url, type(exc).__name__, exc,
                )
                return []

            articles: List[Dict[str, Any]] = []
            entries = getattr(parsed, "entries", []) or []

            for entry in entries:
                url = (
                    getattr(entry, "link", "")
                    or getattr(entry, "id", "")
                    or ""
                )
                if not url or url in self.processed_urls:
                    continue

                # Build a combined text blob for keyword filtering
                title   = getattr(entry, "title",   "") or ""
                summary = getattr(entry, "summary", "") or ""

                # feedparser wraps some content in a list-of-dicts
                if not summary:
                    content_list = getattr(entry, "content", []) or []
                    if content_list:
                        summary = content_list[0].get("value", "") or ""

                published = ""
                if hasattr(entry, "published"):
                    published = str(entry.published)
                elif hasattr(entry, "updated"):
                    published = str(entry.updated)

                articles.append(
                    {
                        "title":       title.strip(),
                        "summary":     summary.strip(),
                        "link":        url.strip(),
                        "published":   published,
                        "feed_source": feed_url,
                    }
                )

                if len(articles) >= _MAX_ARTICLES_PER_FEED:
                    break

            logger.debug(
                "fetch_rss_articles: feed=%s  new_articles=%d",
                feed_url, len(articles),
            )
            return articles

        # Fetch all feeds concurrently
        results = await asyncio.gather(
            *[_fetch_one(url) for url in SUPPLY_CHAIN_RSS_FEEDS],
            return_exceptions=True,
        )

        all_articles: List[Dict[str, Any]] = []
        for batch in results:
            if isinstance(batch, list):
                all_articles.extend(batch)
            elif isinstance(batch, Exception):
                logger.warning(
                    "fetch_rss_articles: gather exception — %s", batch
                )

        logger.info(
            "fetch_rss_articles: total new articles fetched=%d",
            len(all_articles),
        )
        return all_articles

    # ------------------------------------------------------------------ #
    # Keyword pre-filter                                                  #
    # ------------------------------------------------------------------ #

    def is_supply_chain_relevant(self, text: str) -> bool:
        """
        Quick keyword-based pre-filter applied before any expensive AI call.

        An article passes when at least ``_KEYWORD_THRESHOLD`` distinct
        logistics keywords from ``LOGISTICS_KEYWORDS`` appear in the
        lowercased text.

        Parameters
        ----------
        text : str
            Combined title + summary text of the article.

        Returns
        -------
        bool
            ``True`` when the article likely describes a supply-chain event.
        """
        if not text:
            return False

        lower = text.lower()
        matched = sum(1 for kw in LOGISTICS_KEYWORDS if kw in lower)
        result  = matched >= _KEYWORD_THRESHOLD

        logger.debug(
            "is_supply_chain_relevant: matched_keywords=%d  threshold=%d  result=%s",
            matched, _KEYWORD_THRESHOLD, result,
        )
        return result

    # ------------------------------------------------------------------ #
    # Main ingestion pipeline                                             #
    # ------------------------------------------------------------------ #

    # ── Quota management ───────────────────────────────────────────────────
    _quota_exhausted_until: Optional[datetime] = None
    _last_gemini_call: Optional[datetime] = None

    @classmethod
    def check_quota_status(cls) -> bool:
        """
        Return True if Gemini is available, False if the quota is exhausted.
        """
        if cls._quota_exhausted_until and datetime.now() < cls._quota_exhausted_until:
            return False
        return True

    async def process_articles(self) -> Dict[str, int]:
        """
        Execute the full news ingestion pipeline with strict rate limiting.
        """
        logger.info("process_articles: starting ingestion pipeline …")

        from config import settings
        from datetime import timedelta

        # Late imports to avoid circular dependencies at module load time.
        try:
            from services.nlp_service import nlp_service          # type: ignore[import]
            from services.gemini_service import gemini_service     # type: ignore[import]
            from services.firestore_service import db              # type: ignore[import]
        except ImportError as exc:
            logger.error(
                "process_articles: could not import services (%s) — aborting.", exc
            )
            return {"fetched": 0, "pre_filtered": 0, "nlp_relevant": 0,
                    "disruptions_detected": 0}

        # ── Step 1: fetch ────────────────────────────────────────────────
        articles = await self.fetch_rss_articles()
        fetched  = len(articles)

        # ── Step 2: keyword pre-filter ───────────────────────────────────
        relevant_articles: List[Dict[str, Any]] = []
        for article in articles:
            combined = f"{article.get('title', '')} {article.get('summary', '')}"
            if self.is_supply_chain_relevant(combined):
                relevant_articles.append(article)
            else:
                # Mark as processed so we don't re-evaluate on next run
                self.processed_urls.add(article["link"])

        pre_filtered = len(relevant_articles)
        
        # RATE LIMIT: Process maximum 1 article per scheduler run
        relevant_articles = relevant_articles[:1]
        
        logger.info(
            "process_articles: fetched=%d  passed_keyword_filter=%d (processing max 1)",
            fetched, pre_filtered,
        )

        if not relevant_articles:
            return {"fetched": fetched, "pre_filtered": 0, "nlp_relevant": 0,
                    "disruptions_detected": 0}

        # ── Steps 3–7: NLP → Gemini → persist ───────────────────────────
        # Fetch node list once for Gemini context building
        try:
            available_nodes = await db.get_all_nodes()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "process_articles: could not fetch nodes (%s) — "
                "proceeding without node context.", exc,
            )
            available_nodes = []

        nlp_relevant_count      = 0
        disruptions_detected    = 0

        for article in relevant_articles:
            url      = article["link"]
            combined = f"{article.get('title', '')} {article.get('summary', '')}"

            # Quota and feature flag checks
            if not settings.ENABLE_GEMINI_PARSING:
                logger.info("process_articles: Gemini parsing is DISABLED in config.")
                self.processed_urls.add(url)
                continue

            if not self.check_quota_status():
                logger.warning(
                    "process_articles: skipping Gemini call — quota exhausted until %s",
                    self._quota_exhausted_until
                )
                break

            # 1 minute rate limit
            now = datetime.now()
            if self._last_gemini_call and (now - self._last_gemini_call) < timedelta(minutes=1):
                logger.warning("process_articles: skipping Gemini call — < 1 minute since last call.")
                break

            try:
                # ── Step 3: NLP entity extraction ────────────────────────
                nlp_result = await nlp_service.extract_supply_chain_entities(
                    combined
                )
                relevance_score: float = float(
                    nlp_result.get("supply_chain_relevance_score", 0.0)
                )

                logger.debug(
                    "process_articles: article=%s  nlp_relevance=%.3f",
                    url[:60], relevance_score,
                )

                if relevance_score <= _NLP_RELEVANCE_THRESHOLD:
                    # Mark processed so we skip on future runs
                    self.processed_urls.add(url)
                    continue

                nlp_relevant_count += 1

                # ── Step 4: Gemini disruption parsing ────────────────────
                NewsService._last_gemini_call = datetime.now()
                disruption = await gemini_service.parse_news_for_disruption(
                    article_text=combined,
                    available_nodes=available_nodes,
                )

                # Mark as processed regardless of Gemini outcome
                self.processed_urls.add(url)

                if disruption is None:
                    logger.debug(
                        "process_articles: Gemini returned None for %s", url[:60]
                    )
                    continue

                # Validate confidence and node coverage
                confidence   = float(disruption.get("confidence", 0.0))
                node_ids     = disruption.get("affected_node_ids", [])
                is_relevant  = disruption.get("is_supply_chain_relevant", False)

                if (
                    not is_relevant
                    or confidence <= _GEMINI_CONFIDENCE_THRESHOLD
                    or not node_ids
                ):
                    logger.debug(
                        "process_articles: disruption for %s did not meet "
                        "thresholds (relevant=%s confidence=%.2f nodes=%d)",
                        url[:60], is_relevant, confidence, len(node_ids),
                    )
                    continue

                # ── Step 5: augment and persist ──────────────────────────
                disruption.setdefault(
                    "id", f"NEWS-{uuid.uuid4().hex[:12].upper()}"
                )
                disruption["timestamp"]  = datetime.now(timezone.utc).isoformat()
                disruption["source"]     = article.get("feed_source", "RSS Feed")
                disruption["is_active"]  = True
                disruption["article_url"] = url

                doc_id = await db.save_disruption(disruption)
                disruption["_doc_id"] = doc_id
                disruptions_detected += 1

                logger.info(
                    "process_articles: NEW DISRUPTION persisted — "
                    "id=%s  type=%s  severity=%.1f  confidence=%.2f  "
                    "nodes=%s",
                    disruption["id"],
                    disruption.get("type", "?"),
                    float(disruption.get("severity", 0.0)),
                    confidence,
                    node_ids,
                )

                # ── Step 6: fire callbacks ───────────────────────────────
                for cb in self._callbacks:
                    try:
                        await cb(disruption)
                    except Exception as cb_exc:  # noqa: BLE001
                        logger.warning(
                            "process_articles: callback %s raised %s: %s",
                            getattr(cb, "__name__", repr(cb)),
                            type(cb_exc).__name__,
                            cb_exc,
                        )

                # ── Step 7: update cache ─────────────────────────────────
                cache_entry = {
                    "title":         article.get("title", ""),
                    "url":           url,
                    "published":     article.get("published", ""),
                    "feed_source":   article.get("feed_source", ""),
                    "disruption_id": disruption["id"],
                    "type":          disruption.get("type", "UNKNOWN"),
                    "severity":      disruption.get("severity", 0.0),
                    "confidence":    confidence,
                    "summary":       disruption.get("summary", ""),
                    "processed_at":  datetime.now(timezone.utc).isoformat(),
                }
                self.latest_articles.insert(0, cache_entry)
                # Keep only the last N articles
                self.latest_articles = self.latest_articles[:_MAX_ARTICLE_CACHE]

            except Exception as exc:  # noqa: BLE001
                # Handle quota exhaustion
                if "429" in str(exc) or "quota" in str(exc).lower():
                    logger.error("process_articles: GEMINI QUOTA EXHAUSTED. Backing off for 1 hour.")
                    NewsService._quota_exhausted_until = datetime.now() + timedelta(hours=1)
                    break

                logger.error(
                    "process_articles: unhandled error processing %s "
                    "(%s: %s) — skipping article.",
                    url[:60], type(exc).__name__, exc,
                )
                self.processed_urls.add(url)   # don't retry a broken article

        summary = {
            "fetched":               fetched,
            "pre_filtered":          pre_filtered,
            "nlp_relevant":          nlp_relevant_count,
            "disruptions_detected":  disruptions_detected,
        }
        logger.info("process_articles: pipeline complete — %s", summary)
        return summary

    # ------------------------------------------------------------------ #
    # Latest news feed access                                             #
    # ------------------------------------------------------------------ #

    async def get_latest_news_feed(self) -> List[Dict[str, Any]]:
        """
        Return the rolling cache of the last ``_MAX_ARTICLE_CACHE`` articles
        that passed the full pipeline.

        Returns
        -------
        list of dict
            Most recent article first.
        """
        return list(self.latest_articles)

    # ------------------------------------------------------------------ #
    # Scheduler lifecycle                                                  #
    # ------------------------------------------------------------------ #

    def start_scheduler(self) -> None:
        """
        Start the APScheduler polling loop.

        Schedules ``process_articles`` to run every
        ``_POLL_INTERVAL_MINUTES`` minutes.

        The ``misfire_grace_time=300`` setting means that if a scheduled
        run is missed (e.g. the server was temporarily overloaded) it will
        still fire up to 5 minutes late rather than being silently skipped.
        """
        if self.scheduler is None:
            logger.warning(
                "start_scheduler: apscheduler not available — scheduler not started."
            )
            return

        if self._running:
            logger.debug("start_scheduler: scheduler already running — no-op.")
            return

        self.scheduler.add_job(
            self.process_articles,
            trigger="interval",
            minutes=_POLL_INTERVAL_MINUTES,
            id="news_ingestion",
            misfire_grace_time=300,
            max_instances=1,          # prevent overlapping runs
            replace_existing=True,
        )

        self.scheduler.start()
        self._running = True

        logger.info(
            "start_scheduler: news ingestion scheduler started — "
            "interval=%d minutes.",
            _POLL_INTERVAL_MINUTES,
        )

        # Fire one immediate run so the dashboard populates on startup
        # without waiting for the first interval to elapse.
        asyncio.ensure_future(self._run_immediately())

    async def _run_immediately(self) -> None:
        """
        Run the ingestion pipeline once immediately after scheduler start.

        Wrapped in a short sleep so the FastAPI startup sequence completes
        (including Firestore seed loading) before the first news fetch.
        """
        await asyncio.sleep(5)   # let startup settle
        logger.info("_run_immediately: firing initial news ingestion run …")
        try:
            await self.process_articles()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "_run_immediately: initial run failed (%s: %s)",
                type(exc).__name__, exc,
            )

    def stop_scheduler(self) -> None:
        """
        Stop the APScheduler gracefully.

        Safe to call even when the scheduler was never started or has
        already been stopped.
        """
        if self.scheduler is None:
            return

        if not self._running:
            logger.debug("stop_scheduler: scheduler was not running — no-op.")
            return

        try:
            self.scheduler.shutdown(wait=False)
            self._running = False
            logger.info("stop_scheduler: scheduler stopped.")
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "stop_scheduler: error during shutdown (%s: %s)",
                type(exc).__name__, exc,
            )

    # ------------------------------------------------------------------ #
    # Statistics / diagnostics                                            #
    # ------------------------------------------------------------------ #

    def get_stats(self) -> Dict[str, Any]:
        """
        Return lightweight operational statistics for the health endpoint.

        Returns
        -------
        dict
            ``processed_url_count``, ``cached_article_count``,
            ``callback_count``, ``scheduler_running``.
        """
        return {
            "processed_url_count": len(self.processed_urls),
            "cached_article_count": len(self.latest_articles),
            "callback_count": len(self._callbacks),
            "scheduler_running": self._running,
        }


# --------------------------------------------------------------------------- #
# Demo news event generator                                                    #
# --------------------------------------------------------------------------- #


async def generate_demo_news_event(
    scenario_index: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Generate a realistic synthetic supply-chain disruption event for demo
    and testing purposes.

    Selects one of five pre-written, geographically and categorically
    diverse scenarios and returns it as a ``DisruptionEvent``-compatible
    dict that can be injected directly into the system.

    The returned dict is a *copy* with a freshly generated ``id`` and
    ``timestamp`` so repeated calls produce distinct events.

    Parameters
    ----------
    scenario_index : int or None, optional
        0-based index of the scenario to return.  When ``None`` (default)
        a random scenario is selected.

    Returns
    -------
    dict
        A complete disruption event dict with keys matching the
        ``DisruptionEvent`` Pydantic schema.
    """
    n = len(_DEMO_SCENARIOS)

    if scenario_index is None:
        # FIX: Prevent consecutive identical scenario using class-level variable
        chosen = random.randint(0, n - 1)
        if n > 1 and chosen == news_service._last_demo_scenario_index:
            chosen = (chosen + 1) % n
        scenario_index = chosen

    # Clamp to valid range
    scenario_index = max(0, min(scenario_index, n - 1))
    news_service._last_demo_scenario_index = scenario_index

    # Deep-copy the template and stamp fresh ID + timestamp
    template = _DEMO_SCENARIOS[scenario_index]
    event: Dict[str, Any] = {
        **template,
        "id":        f"DEMO-{template.get('type', 'UNKNOWN')}-{uuid.uuid4().hex[:12].upper()}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    logger.info(
        "generate_demo_news_event: scenario=%d  id=%s  type=%s  severity=%.1f",
        scenario_index,
        event["id"],
        event.get("type", "?"),
        float(event.get("severity", 0.0)),
    )
    return event



# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

news_service: NewsService = NewsService()
"""
Process-lifetime news ingestion service instance.

Import and use everywhere::

    from services.news_service import news_service, generate_demo_news_event

    # Register a WebSocket broadcast callback
    news_service.register_disruption_callback(connection_manager.broadcast)

    # Start the 15-minute scheduler (call from FastAPI lifespan)
    news_service.start_scheduler()

    # Inject a demo event for testing
    demo = await generate_demo_news_event()
"""