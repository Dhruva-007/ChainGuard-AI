"""
ChainGuard AI — Firestore Service
----------------------------------
All Firestore (and in-memory fallback) database operations for the supply
chain intelligence system live here.

Architecture
------------
FirestoreService
    Tries to initialise a Google Cloud Firestore AsyncClient on first use.
    If credentials are absent (local dev, CI, unit tests) it transparently
    falls back to InMemoryStore, which pre-loads the three seed JSON files
    so the rest of the application works without any GCP configuration.

Public surface
--------------
    db = FirestoreService()          # module-level singleton

All public methods are async and return plain Python dicts / lists so
callers never need to import Firestore types.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

logger = logging.getLogger("chainguard.firestore")

# --------------------------------------------------------------------------- #
# Path helpers                                                                 #
# --------------------------------------------------------------------------- #

# Resolve data directory relative to this file so the service works
# regardless of the current working directory.
_HERE = Path(__file__).resolve().parent          # backend/services/
_DATA_DIR = _HERE.parent / "data"               # backend/data/

_GRAPH_FILE = _DATA_DIR / "seed_graph.json"
_SHIPMENTS_FILE = _DATA_DIR / "seed_shipments.json"
_DISRUPTIONS_FILE = _DATA_DIR / "seed_disruptions.json"

# --------------------------------------------------------------------------- #
# Tiny in-memory cache helper                                                  #
# --------------------------------------------------------------------------- #

class _TTLCache:
    """
    Thread-safe-enough, single-value TTL cache.

    Stores one payload + the monotonic timestamp at which it was written.
    ``get()`` returns ``None`` once ``ttl_seconds`` have elapsed so the
    caller knows to refresh.
    """

    def __init__(self, ttl_seconds: float = 60.0) -> None:
        self._ttl = ttl_seconds
        self._value: Any = None
        self._stored_at: float = 0.0

    def get(self) -> Any:
        """Return the cached value, or ``None`` if stale / empty."""
        if self._value is None:
            return None
        if time.monotonic() - self._stored_at > self._ttl:
            self._value = None
            return None
        return self._value

    def set(self, value: Any) -> None:
        """Store *value* and reset the TTL clock."""
        self._value = value
        self._stored_at = time.monotonic()

    def invalidate(self) -> None:
        """Force the next ``get()`` to return ``None``."""
        self._value = None


# --------------------------------------------------------------------------- #
# In-memory fallback store                                                     #
# --------------------------------------------------------------------------- #

class InMemoryStore:
    """
    Minimal in-memory database that mirrors the FirestoreService interface.

    All data lives in a plain ``dict[collection_name, dict[doc_id, doc]]``
    structure.  The store pre-loads all three seed JSON files on ``__init__``
    so the application is immediately usable in local development without
    any GCP configuration.

    This class is intentionally *not* thread-safe for writes — for the
    single-threaded async context of FastAPI it is sufficient.
    """

    def __init__(self) -> None:
        # Master store: collection_name → {doc_id: doc_dict}
        self._store: Dict[str, Dict[str, Dict[str, Any]]] = {
            "supply_chain_nodes":   {},
            "supply_chain_edges":   {},
            "shipments":            {},
            "disruptions":          {},
            "cascade_results":      {},
            "immune_memory":        {},
        }
        self._seed_loaded = False
        self._load_seed_files()

    # ------------------------------------------------------------------ #
    # Seed loading                                                         #
    # ------------------------------------------------------------------ #

    def _load_seed_files(self) -> None:
        """
        Attempt to load all three seed JSON files into memory.

        Failures are logged as warnings (not errors) so the server still
        starts if the seed files are absent.
        """
        try:
            self._ingest_graph(_GRAPH_FILE)
        except Exception as exc:
            logger.warning("InMemoryStore: could not load graph seed — %s", exc)

        try:
            self._ingest_shipments(_SHIPMENTS_FILE)
        except Exception as exc:
            logger.warning("InMemoryStore: could not load shipments seed — %s", exc)

        try:
            self._ingest_disruptions(_DISRUPTIONS_FILE)
        except Exception as exc:
            logger.warning("InMemoryStore: could not load disruptions seed — %s", exc)

        node_count = len(self._store["supply_chain_nodes"])
        edge_count = len(self._store["supply_chain_edges"])
        ship_count = len(self._store["shipments"])
        dis_count  = len(self._store["disruptions"])

        logger.info(
            "InMemoryStore ready — nodes=%d  edges=%d  shipments=%d  disruptions=%d",
            node_count, edge_count, ship_count, dis_count,
        )
        self._seed_loaded = True

    def _ingest_graph(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for node in raw.get("nodes", []):
            doc_id = node.get("id", str(uuid4()))
            self._store["supply_chain_nodes"][doc_id] = dict(node)
        for edge in raw.get("edges", []):
            doc_id = edge.get("id", str(uuid4()))
            self._store["supply_chain_edges"][doc_id] = dict(edge)

    def _ingest_shipments(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        shipments = raw if isinstance(raw, list) else raw.get("shipments", [])
        for shipment in shipments:
            doc_id = shipment.get("id", str(uuid4()))
            self._store["shipments"][doc_id] = dict(shipment)

    def _ingest_disruptions(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        disruptions = raw if isinstance(raw, list) else raw.get("disruptions", [])
        for disruption in disruptions:
            doc_id = disruption.get("id", str(uuid4()))
            self._store["disruptions"][doc_id] = dict(disruption)

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _col(self, name: str) -> Dict[str, Dict[str, Any]]:
        """Return (creating if absent) the named collection dict."""
        if name not in self._store:
            self._store[name] = {}
        return self._store[name]

    def _all_docs(self, collection: str) -> List[Dict[str, Any]]:
        """Return every document in *collection* with its ID merged in."""
        return [
            {"id": doc_id, **doc}
            for doc_id, doc in self._col(collection).items()
        ]

    def _add(self, collection: str, doc: Dict[str, Any], doc_id: Optional[str] = None) -> str:
        """
        Insert *doc* into *collection*.

        If *doc_id* is ``None`` a UUID is generated.  Returns the doc ID.
        """
        if doc_id is None:
            doc_id = str(uuid4())
        self._col(collection)[doc_id] = dict(doc)
        return doc_id

    def _update(self, collection: str, doc_id: str, updates: Dict[str, Any]) -> None:
        """Merge *updates* into an existing document (creates it if absent)."""
        col = self._col(collection)
        existing = col.get(doc_id, {})
        existing.update(updates)
        col[doc_id] = existing

    # ------------------------------------------------------------------ #
    # Public interface (mirrors FirestoreService)                          #
    # ------------------------------------------------------------------ #

    async def load_seed_data(
        self,
        graph_file: Path,
        shipments_file: Path,
        disruptions_file: Path,
    ) -> Dict[str, Any]:
        """
        Re-load seed data from the given files.

        Because the in-memory store already pre-loads on ``__init__`` this
        method simply reports the current document counts.
        """
        return {
            "loaded": True,
            "source": "in-memory",
            "nodes":      len(self._store["supply_chain_nodes"]),
            "edges":      len(self._store["supply_chain_edges"]),
            "shipments":  len(self._store["shipments"]),
            "disruptions":len(self._store["disruptions"]),
        }

    async def get_all_nodes(self) -> List[Dict[str, Any]]:
        return self._all_docs("supply_chain_nodes")

    async def get_all_edges(self) -> List[Dict[str, Any]]:
        return self._all_docs("supply_chain_edges")

    async def get_active_shipments(self) -> List[Dict[str, Any]]:
        docs = [
            {"id": doc_id, **doc}
            for doc_id, doc in self._col("shipments").items()
            if doc.get("status", "").upper() != "DELIVERED"
        ]
        # Sort by priority descending (highest priority first)
        docs.sort(key=lambda d: d.get("priority", 0), reverse=True)
        return docs

    async def get_active_disruptions(self) -> List[Dict[str, Any]]:
        docs = [
            {"id": doc_id, **doc}
            for doc_id, doc in self._col("disruptions").items()
            if doc.get("is_active", True) is not False
        ]
        docs.sort(key=lambda d: d.get("severity", 0.0), reverse=True)
        return docs

    async def save_disruption(self, disruption: Dict[str, Any]) -> str:
        doc_id = disruption.get("id") or str(uuid4())
        return self._add("disruptions", disruption, doc_id=doc_id)

    async def update_shipment_status(
        self, shipment_id: str, updates: Dict[str, Any]
    ) -> None:
        self._update("shipments", shipment_id, updates)

    async def save_cascade_result(self, cascade: Dict[str, Any]) -> str:
        cascade.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
        return self._add("cascade_results", cascade)

    async def get_immunity_score(self) -> Dict[str, Any]:
        # Active threats
        active_threats = sum(
            1 for doc in self._col("disruptions").values()
            if doc.get("is_active", True) is not False
        )

        # Open cascades in last 24 hours
        now = datetime.now(timezone.utc)
        today_str = now.strftime("%Y-%m-%d")
        cutoff_ts = now.timestamp() - 86400
        open_cascades = 0
        for doc in self._col("cascade_results").values():
            ts_raw = doc.get("timestamp", "")
            try:
                ts = datetime.fromisoformat(str(ts_raw)).timestamp()
                if ts >= cutoff_ts:
                    open_cascades += 1
            except (ValueError, TypeError):
                pass

        raw_score = 100 - (active_threats * 8) - (open_cascades * 3)
        score = float(max(0, min(100, raw_score)))

        metrics_col = self._col("system_metrics")
        metrics = metrics_col.get("immunity_stats", {})

        cascades_prevented = metrics.get("cascades_prevented", 0)
        revenue_protected = metrics.get("revenue_protected", 0.0)
        auto_resolved_today = metrics.get("auto_resolved_today", 0)
        last_reset_date = metrics.get("last_reset_date", "")

        if last_reset_date != today_str:
            auto_resolved_today = 0
            metrics["auto_resolved_today"] = 0
            metrics["last_reset_date"] = today_str
            metrics_col["immunity_stats"] = metrics

        return {
            "score":              score,
            "active_threats":     active_threats,
            "auto_resolved_today":auto_resolved_today,
            "cascades_prevented": cascades_prevented,
            "revenue_protected":  revenue_protected,
            "last_updated":       now.isoformat(),
        }

    async def save_immune_memory(
        self,
        disruption_type: str,
        severity: float,
        response_taken: str,
        outcome_score: float,
    ) -> str:
        doc = {
            "disruption_type": disruption_type,
            "severity":        severity,
            "response_taken":  response_taken,
            "outcome_score":   outcome_score,
            "timestamp":       datetime.now(timezone.utc).isoformat(),
        }
        return self._add("immune_memory", doc)


# --------------------------------------------------------------------------- #
# Firestore-backed service                                                     #
# --------------------------------------------------------------------------- #

class FirestoreService:
    """
    Primary database service for ChainGuard AI.

    On first use ``_get_client()`` attempts to construct a Firestore
    ``AsyncClient``.  If that fails (missing credentials, no network, etc.)
    the service transparently delegates every call to an ``InMemoryStore``
    instance so the rest of the application continues to work in local
    development without any GCP configuration.

    Caching
    -------
    ``get_all_nodes`` and ``get_all_edges`` results are cached in memory
    for 60 seconds to avoid redundant Firestore reads on hot code paths.
    """

    # Collections
    _COL_NODES       = "supply_chain_nodes"
    _COL_EDGES       = "supply_chain_edges"
    _COL_SHIPMENTS   = "shipments"
    _COL_DISRUPTIONS = "disruptions"
    _COL_CASCADE     = "cascade_results"
    _COL_MEMORY      = "immune_memory"

    def __init__(self) -> None:
        # Lazily resolved on first call to _get_client()
        self._client: Any = None
        self._fallback: Optional[InMemoryStore] = None
        self._using_fallback: bool = False
        self._initialised: bool = False

        # Per-collection TTL caches (60-second lifetime)
        self._cache_nodes = _TTLCache(ttl_seconds=60.0)
        self._cache_edges = _TTLCache(ttl_seconds=60.0)

    # ------------------------------------------------------------------ #
    # Client initialisation                                                #
    # ------------------------------------------------------------------ #

    def _get_client(self) -> Any:
        """
        Return the Firestore AsyncClient, initialising it on first call.

        Falls back to ``InMemoryStore`` if:
        * ``google-cloud-firestore`` is not installed.
        * Application Default Credentials cannot be resolved.
        * Any other exception is raised during client construction.
        """
        if self._initialised:
            return self._client          # may be None if using fallback

        self._initialised = True

        # Attempt to import and create the Firestore async client.
        try:
            from google.cloud.firestore_v1.async_client import AsyncClient  # type: ignore
            from config import settings

            project = settings.GOOGLE_CLOUD_PROJECT or None
            credentials_path = settings.GOOGLE_APPLICATION_CREDENTIALS

            # If a credentials file path is set, tell the Google auth
            # library about it via the environment variable it expects.
            import os
            if credentials_path:
                os.environ.setdefault(
                    "GOOGLE_APPLICATION_CREDENTIALS", credentials_path
                )

            self._client = AsyncClient(project=project)
            logger.info(
                "FirestoreService: Firestore AsyncClient initialised "
                "(project=%s).",
                project or "<default>",
            )

        except ImportError:
            logger.warning(
                "FirestoreService: google-cloud-firestore is not installed. "
                "Falling back to InMemoryStore."
            )
            self._activate_fallback()

        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "FirestoreService: could not initialise Firestore client "
                "(%s: %s). Falling back to InMemoryStore.",
                type(exc).__name__,
                exc,
            )
            self._activate_fallback()

        return self._client

    def _activate_fallback(self) -> None:
        """Switch to the in-memory fallback store."""
        self._using_fallback = True
        self._client = None
        if self._fallback is None:
            self._fallback = InMemoryStore()
        logger.info(
            "FirestoreService: running with InMemoryStore fallback — "
            "all data is ephemeral and pre-seeded from JSON files."
        )

    @property
    def _available(self) -> bool:
        """Return True if using live Firestore, False if using fallback."""
        return not self._using_fallback

    @property
    def _fb(self) -> InMemoryStore:
        """
        Convenience accessor for the fallback store.

        Raises ``RuntimeError`` if called when not in fallback mode —
        this should never happen in practice but guards against logic bugs.
        """
        if self._fallback is None:
            raise RuntimeError(
                "FirestoreService._fb accessed but fallback store has not "
                "been initialised.  This is a bug."
            )
        return self._fallback

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _ensure_client(self) -> bool:
        """
        Ensure the client (or fallback) is initialised.

        Returns ``True`` if Firestore is available, ``False`` if the
        in-memory fallback is active.
        """
        self._get_client()
        return not self._using_fallback

    @staticmethod
    def _doc_to_dict(snapshot: Any) -> Dict[str, Any]:
        """
        Convert a Firestore ``DocumentSnapshot`` to a plain dict.

        The document's string ID is merged in under the key ``'id'``
        so callers never need to reference Firestore types.
        """
        data: Dict[str, Any] = snapshot.to_dict() or {}
        data["id"] = snapshot.id
        return data

    # ------------------------------------------------------------------ #
    # Seed loading                                                         #
    # ------------------------------------------------------------------ #

    async def load_seed_data(
        self,
        graph_file: Path = _GRAPH_FILE,
        shipments_file: Path = _SHIPMENTS_FILE,
        disruptions_file: Path = _DISRUPTIONS_FILE,
    ) -> Dict[str, Any]:
        """
        Populate Firestore collections from seed JSON files.

        The method is idempotent — if ``supply_chain_nodes`` already
        contains documents the load is skipped and the existing counts
        are returned.

        Parameters
        ----------
        graph_file:
            Path to ``seed_graph.json`` (nodes + edges).
        shipments_file:
            Path to ``seed_shipments.json``.
        disruptions_file:
            Path to ``seed_disruptions.json``.

        Returns
        -------
        dict
            ``{"loaded": bool, "nodes": int, "edges": int,
               "shipments": int, "disruptions": int}``
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.load_seed_data(
                graph_file, shipments_file, disruptions_file
            )

        client = self._client

        # ── Idempotency check ────────────────────────────────────────────
        try:
            existing = await client.collection(self._COL_NODES).limit(1).get()
            if existing:
                logger.info(
                    "FirestoreService.load_seed_data: data already present "
                    "— skipping seed load."
                )
                return {
                    "loaded": False,
                    "reason": "data already exists",
                    "nodes":       0,
                    "edges":       0,
                    "shipments":   0,
                    "disruptions": 0,
                }
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "FirestoreService.load_seed_data: idempotency check failed "
                "(%s). Aborting seed load.", exc
            )
            raise

        # ── Load graph ───────────────────────────────────────────────────
        logger.info("FirestoreService.load_seed_data: reading %s …", graph_file)
        graph_data = json.loads(Path(graph_file).read_text(encoding="utf-8"))
        nodes = graph_data.get("nodes", [])
        edges = graph_data.get("edges", [])

        # ── Load shipments ───────────────────────────────────────────────
        logger.info(
            "FirestoreService.load_seed_data: reading %s …", shipments_file
        )
        raw_shipments = json.loads(
            Path(shipments_file).read_text(encoding="utf-8")
        )
        shipments = (
            raw_shipments
            if isinstance(raw_shipments, list)
            else raw_shipments.get("shipments", [])
        )

        # ── Load disruptions ─────────────────────────────────────────────
        logger.info(
            "FirestoreService.load_seed_data: reading %s …", disruptions_file
        )
        raw_disruptions = json.loads(
            Path(disruptions_file).read_text(encoding="utf-8")
        )
        disruptions = (
            raw_disruptions
            if isinstance(raw_disruptions, list)
            else raw_disruptions.get("disruptions", [])
        )

        # ── Batch write — nodes ──────────────────────────────────────────
        logger.info(
            "FirestoreService.load_seed_data: writing %d nodes …", len(nodes)
        )
        await self._batch_write(client, self._COL_NODES, nodes, id_field="id")

        # ── Batch write — edges ──────────────────────────────────────────
        logger.info(
            "FirestoreService.load_seed_data: writing %d edges …", len(edges)
        )
        await self._batch_write(client, self._COL_EDGES, edges, id_field="id")

        # ── Batch write — shipments ──────────────────────────────────────
        logger.info(
            "FirestoreService.load_seed_data: writing %d shipments …",
            len(shipments),
        )
        await self._batch_write(
            client, self._COL_SHIPMENTS, shipments, id_field="id"
        )

        # ── Batch write — disruptions ────────────────────────────────────
        logger.info(
            "FirestoreService.load_seed_data: writing %d disruptions …",
            len(disruptions),
        )
        await self._batch_write(
            client, self._COL_DISRUPTIONS, disruptions, id_field="id"
        )

        # Invalidate node / edge caches after a fresh seed load
        self._cache_nodes.invalidate()
        self._cache_edges.invalidate()

        logger.info(
            "FirestoreService.load_seed_data: complete — "
            "nodes=%d  edges=%d  shipments=%d  disruptions=%d",
            len(nodes), len(edges), len(shipments), len(disruptions),
        )
        return {
            "loaded":      True,
            "nodes":       len(nodes),
            "edges":       len(edges),
            "shipments":   len(shipments),
            "disruptions": len(disruptions),
        }

    @staticmethod
    async def _batch_write(
        client: Any,
        collection: str,
        documents: List[Dict[str, Any]],
        id_field: str = "id",
    ) -> None:
        """
        Write *documents* to *collection* using Firestore batch commits.

        Firestore limits a single batch to 500 operations so large lists
        are automatically chunked.

        Parameters
        ----------
        client:
            Firestore ``AsyncClient``.
        collection:
            Target collection name.
        documents:
            List of dicts to write.  Each dict's ``id_field`` value is
            used as the Firestore document ID if present; otherwise a
            UUID is generated.
        id_field:
            Key inside each document that carries the document ID.
        """
        _BATCH_LIMIT = 499   # stay safely below the 500-op Firestore limit

        col_ref = client.collection(collection)
        batch   = client.batch()
        count   = 0

        for doc in documents:
            doc_id  = str(doc.get(id_field, uuid4()))
            doc_ref = col_ref.document(doc_id)
            batch.set(doc_ref, doc)
            count  += 1

            if count % _BATCH_LIMIT == 0:
                await batch.commit()
                batch = client.batch()

        if count % _BATCH_LIMIT != 0:
            await batch.commit()

    # ------------------------------------------------------------------ #
    # Node / edge queries                                                  #
    # ------------------------------------------------------------------ #

    async def get_all_nodes(self) -> List[Dict[str, Any]]:
        """
        Return all supply-chain nodes as plain dicts.

        Results are cached in memory for 60 seconds.  Cache is
        invalidated automatically on expiry or explicitly when
        ``load_seed_data`` completes.

        Returns
        -------
        list of dict
            Each dict includes the Firestore document ID under ``'id'``.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.get_all_nodes()

        cached = self._cache_nodes.get()
        if cached is not None:
            logger.debug("get_all_nodes: cache hit (%d nodes)", len(cached))
            return cached

        try:
            snapshots = await self._client.collection(self._COL_NODES).get()
            nodes = [self._doc_to_dict(s) for s in snapshots]
            self._cache_nodes.set(nodes)
            logger.debug("get_all_nodes: fetched %d nodes from Firestore", len(nodes))
            return nodes
        except Exception as exc:  # noqa: BLE001
            logger.error("get_all_nodes failed: %s", exc)
            raise

    async def get_all_edges(self) -> List[Dict[str, Any]]:
        """
        Return all supply-chain edges / routes as plain dicts.

        Results are cached in memory for 60 seconds.

        Returns
        -------
        list of dict
            Each dict includes the Firestore document ID under ``'id'``.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.get_all_edges()

        cached = self._cache_edges.get()
        if cached is not None:
            logger.debug("get_all_edges: cache hit (%d edges)", len(cached))
            return cached

        try:
            snapshots = await self._client.collection(self._COL_EDGES).get()
            edges = [self._doc_to_dict(s) for s in snapshots]
            self._cache_edges.set(edges)
            logger.debug("get_all_edges: fetched %d edges from Firestore", len(edges))
            return edges
        except Exception as exc:  # noqa: BLE001
            logger.error("get_all_edges failed: %s", exc)
            raise

    # ------------------------------------------------------------------ #
    # Shipment queries                                                     #
    # ------------------------------------------------------------------ #

    async def get_active_shipments(self) -> List[Dict[str, Any]]:
        """
        Return all shipments whose status is not ``'DELIVERED'``, ordered
        by priority (highest first).

        Returns
        -------
        list of dict
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.get_active_shipments()

        try:
            # Firestore inequality filter + order_by on the same field is
            # fine; ordering by a *different* field after an inequality
            # filter requires a composite index.  We filter server-side on
            # status and sort client-side on priority to avoid index
            # requirements on fresh projects.
            snapshots = (
                await self._client
                .collection(self._COL_SHIPMENTS)
                .where("status", "!=", "DELIVERED")
                .get()
            )
            shipments = [self._doc_to_dict(s) for s in snapshots]
            shipments.sort(key=lambda d: d.get("priority", 0), reverse=True)
            logger.debug(
                "get_active_shipments: fetched %d shipments", len(shipments)
            )
            return shipments
        except Exception as exc:  # noqa: BLE001
            logger.error("get_active_shipments failed: %s", exc)
            raise

    async def update_shipment_status(
        self, shipment_id: str, updates: Dict[str, Any]
    ) -> None:
        """
        Merge *updates* into the shipment document identified by
        *shipment_id*.

        Parameters
        ----------
        shipment_id:
            Firestore document ID of the shipment to update.
        updates:
            Dict of fields to merge into the document.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.update_shipment_status(shipment_id, updates)

        try:
            doc_ref = self._client.collection(self._COL_SHIPMENTS).document(shipment_id)
            await doc_ref.update(updates)
            logger.debug(
                "update_shipment_status: updated %s with %s",
                shipment_id, list(updates.keys()),
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "update_shipment_status failed for %s: %s", shipment_id, exc
            )
            raise

    # ------------------------------------------------------------------ #
    # Disruption queries                                                   #
    # ------------------------------------------------------------------ #

    async def get_active_disruptions(self) -> List[Dict[str, Any]]:
        """
        Return all disruptions whose ``is_active`` flag is ``True``,
        ordered by severity (highest first).

        Returns
        -------
        list of dict
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.get_active_disruptions()

        try:
            snaps = await self._client.collection(self._COL_DISRUPTIONS).get()
            disruptions = []
            for snap in snaps:
                d = self._doc_to_dict(snap)
                if d.get("is_active", True) is not False:
                    disruptions.append(d)
            
            disruptions.sort(key=lambda d: float(d.get("severity", 0.0)), reverse=True)
            logger.debug(
                "get_active_disruptions: fetched %d disruptions", len(disruptions)
            )
            return disruptions
        except Exception as exc:  # noqa: BLE001
            logger.error("get_active_disruptions failed: %s", exc)
            raise

    async def save_disruption(self, disruption: Dict[str, Any]) -> str:
        """
        Persist a disruption document to the ``disruptions`` collection.
        Ensures the 'id' field is used as the Firestore document ID.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.save_disruption(disruption)

        try:
            import uuid
            client = self._client
            disruption_id = disruption.get('id') or str(uuid.uuid4())
            disruption['id'] = disruption_id
            
            # Use the disruption id AS the Firestore document ID
            await client.collection(self._COL_DISRUPTIONS).document(disruption_id).set(disruption)
            
            logger.info("save_disruption: saved disruption id=%s", disruption_id)
            return disruption_id
        except Exception as exc:  # noqa: BLE001
            logger.error("save_disruption failed: %s", exc)
            raise

    # ------------------------------------------------------------------ #
    # Cascade results                                                      #
    # ------------------------------------------------------------------ #

    async def save_cascade_result(self, cascade: Dict[str, Any]) -> str:
        """
        Persist a cascade-analysis result to ``cascade_results``.

        A ``'timestamp'`` field (ISO-8601 UTC) is added automatically if
        not already present.

        Parameters
        ----------
        cascade:
            Dict conforming to the ``CascadeResult`` schema.

        Returns
        -------
        str
            The Firestore document ID of the saved result.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.save_cascade_result(cascade)

        cascade.setdefault(
            "timestamp", datetime.now(timezone.utc).isoformat()
        )

        try:
            _ts, doc_ref = await (
                self._client
                .collection(self._COL_CASCADE)
                .add(cascade)
            )
            logger.info(
                "save_cascade_result: saved cascade id=%s for disruption=%s",
                doc_ref.id, cascade.get("disruption_id", "?"),
            )
            return doc_ref.id
        except Exception as exc:  # noqa: BLE001
            logger.error("save_cascade_result failed: %s", exc)
            raise

    # ------------------------------------------------------------------ #
    # Immunity score                                                        #
    # ------------------------------------------------------------------ #

    async def get_immunity_score(self) -> Dict[str, Any]:
        """
        Compute and return the current network immunity score.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.get_immunity_score()

        now = datetime.now(timezone.utc)
        
        try:
            client = self._client
            # ── Active threats ───────────────────────────────────────────
            disruption_snaps = await client.collection(self._COL_DISRUPTIONS).get()
            active_count = sum(
                1 for snap in disruption_snaps
                if (snap.to_dict() or {}).get("is_active", True) is not False
            )

            # ── Cascade results in last 24 h ─────────────────────────────
            cutoff_iso = datetime.fromtimestamp(
                now.timestamp() - 86400, tz=timezone.utc
            ).isoformat()

            cascade_snaps = (
                await client
                .collection(self._COL_CASCADE)
                .where("timestamp", ">=", cutoff_iso)
                .get()
            )
            open_cascades = len(cascade_snaps)

            # ── Score calculation ────────────────────────────────────────
            raw_score = 100 - (active_count * 8) - (open_cascades * 3)
            score = float(max(0, min(100, raw_score)))

            # ── Fetch System Metrics (Bug 5) ─────────────────────────────
            cascades_prevented = 0
            auto_resolved_today = 0
            revenue_protected = 0.0
            
            try:
                stats_ref = client.collection('system_metrics').document('immunity_stats')
                stats_doc = await stats_ref.get()
                if stats_doc.exists:
                    stats = stats_doc.to_dict()
                    cascades_prevented = stats.get('cascades_prevented', 0)
                    auto_resolved_today = stats.get('auto_resolved_today', 0)
                    revenue_protected = stats.get('revenue_protected', 0.0)
                    
                    # Reset daily counter if new day
                    today_str = now.strftime("%Y-%m-%d")
                    if stats.get('last_reset_date') != today_str:
                        auto_resolved_today = 0
                        await stats_ref.set({
                            "auto_resolved_today": 0, 
                            "last_reset_date": today_str
                        }, merge=True)
            except Exception as e:
                logger.error(f"get_immunity_score: metrics fetch failed — {e}")
            
            return {
                "score":               score,
                "active_threats":      active_count,
                "auto_resolved_today": auto_resolved_today,
                "cascades_prevented":  cascades_prevented,
                "revenue_protected":   revenue_protected,
                "last_updated":        now.isoformat(),
            }

        except Exception as exc:  # noqa: BLE001
            logger.error("get_immunity_score failed: %s", exc)
            raise

    # ------------------------------------------------------------------ #
    # Immune memory                                                        #
    # ------------------------------------------------------------------ #

    async def save_immune_memory(
        self,
        disruption_type: str,
        severity: float,
        response_taken: str,
        outcome_score: float,
    ) -> str:
        """
        Record the outcome of a mitigation response in ``immune_memory``.

        This collection is used by the AI assistant to learn which
        response strategies work best for each disruption type and severity
        band.

        Parameters
        ----------
        disruption_type:
            Value from the ``DisruptionType`` enum, e.g. ``'WEATHER'``.
        severity:
            Numeric severity score (0–10) of the disruption.
        response_taken:
            Short description of the mitigation action applied.
        outcome_score:
            Observed effectiveness of the response (0.0 – 1.0).

        Returns
        -------
        str
            Firestore document ID of the saved memory record.
        """
        if self._using_fallback or not self._ensure_client():
            return await self._fb.save_immune_memory(
                disruption_type, severity, response_taken, outcome_score
            )

        doc = {
            "disruption_type": disruption_type,
            "severity":        severity,
            "response_taken":  response_taken,
            "outcome_score":   outcome_score,
            "timestamp":       datetime.now(timezone.utc).isoformat(),
        }

        try:
            _ts, doc_ref = await (
                self._client.collection(self._COL_MEMORY).add(doc)
            )
            logger.info(
                "save_immune_memory: recorded response for type=%s "
                "severity=%.1f outcome=%.2f id=%s",
                disruption_type, severity, outcome_score, doc_ref.id,
            )
            return doc_ref.id
        except Exception as exc:  # noqa: BLE001
            logger.error("save_immune_memory failed: %s", exc)
            raise


    async def increment_immunity_stats(
        self, cascades_prevented_inc: int = 0, revenue_inc: float = 0.0, auto_resolve_inc: int = 0
    ) -> None:
        """Increment system metrics for dashboard."""
        now = datetime.now(timezone.utc)
        today_str = now.strftime("%Y-%m-%d")

        if self._using_fallback or not self._ensure_client():
            metrics_col = self._fb._col("system_metrics")
            metrics = metrics_col.get("immunity_stats", {})
            if metrics.get("last_reset_date", "") != today_str:
                metrics["auto_resolved_today"] = 0
                metrics["last_reset_date"] = today_str
            
            metrics["cascades_prevented"] = metrics.get("cascades_prevented", 0) + cascades_prevented_inc
            metrics["revenue_protected"] = metrics.get("revenue_protected", 0.0) + revenue_inc
            metrics["auto_resolved_today"] = metrics.get("auto_resolved_today", 0) + auto_resolve_inc
            metrics_col["immunity_stats"] = metrics
            return

        from google.cloud.firestore import Increment
        metrics_ref = self._client.collection("system_metrics").document("immunity_stats")
        
        # We should check if we need to reset today before incrementing
        metrics_snap = await metrics_ref.get()
        metrics = metrics_snap.to_dict() or {} if metrics_snap.exists else {}
        
        updates = {}
        if metrics.get("last_reset_date", "") != today_str:
            updates["last_reset_date"] = today_str
            updates["auto_resolved_today"] = auto_resolve_inc
        else:
            if auto_resolve_inc: updates["auto_resolved_today"] = Increment(auto_resolve_inc)

        if cascades_prevented_inc: updates["cascades_prevented"] = Increment(cascades_prevented_inc)
        if revenue_inc: updates["revenue_protected"] = Increment(revenue_inc)
        
        if updates:
            await metrics_ref.set(updates, merge=True)

# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

db: FirestoreService = FirestoreService()
"""
Process-lifetime database service instance.

Import and use everywhere::

    from services.firestore_service import db

    nodes = await db.get_all_nodes()
"""