"""
ChainGuard AI — Cascade Engine
--------------------------------
Models how a supply-chain disruption propagates through the network graph,
predicting which downstream nodes and shipments will be affected, by how
much, and how quickly.

Algorithm overview
------------------
1.  On first use the engine loads the full supply-chain graph (nodes +
    edges + live shipments) from FirestoreService into in-process dicts.
2.  Two adjacency lists are built:
        forward   source_id  → [edges leaving that node]   (downstream flow)
        reverse   target_id  → [edges arriving at that node] (upstream trace)
3.  ``propagate_disruption`` runs a BFS from every initially-disrupted node,
    attenuating severity at each hop using the edge reliability weight,
    edge capacity utilisation, and target-node reliability score.
4.  ``get_fragility_scores`` stress-tests every node by simulating a
    severity-8 failure and ranking the results by total revenue at risk.

Key constants
-------------
_MIN_SEVERITY_THRESHOLD   Propagation stops when attenuated severity falls
                          below this value (avoids infinite low-signal noise).
_MAX_CASCADE_DEPTH        Hard cap on BFS hops (prevents cycles in loopy
                          topologies and keeps computation bounded).
_SEVERITY_ATTENUATION     Formula:
    propagated = current_severity
               × edge.reliability_weight
               × (1 − edge.capacity_utilization × 0.3)
               × target_node.reliability_score
"""

from __future__ import annotations

import logging
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, DefaultDict, Deque, Dict, List, Optional, Set, Tuple
from uuid import uuid4

logger = logging.getLogger("chainguard.cascade")

# --------------------------------------------------------------------------- #
# Constants                                                                    #
# --------------------------------------------------------------------------- #

_MIN_SEVERITY_THRESHOLD: float = 0.05   # propagation cut-off
_MAX_CASCADE_DEPTH: int = 6             # maximum BFS hops
_PROBABILITY_CAP: float = 0.95          # ceiling for probability-of-impact


# --------------------------------------------------------------------------- #
# Internal BFS state dataclass (lightweight, no external dependency)          #
# --------------------------------------------------------------------------- #

class _BFSEntry:
    """
    State carried for a single node as it moves through the BFS queue.

    Attributes
    ----------
    node_id:
        The supply-chain node being visited.
    severity:
        Attenuated severity arriving at this node.
    time_to_impact_hours:
        Cumulative transit time from the origin disruption to this node.
    depth:
        Number of hops from the nearest origin node.
    path_edge_ids:
        Ordered list of edge IDs traversed to reach this node (for audit).
    """

    __slots__ = (
        "node_id",
        "severity",
        "time_to_impact_hours",
        "depth",
        "path_edge_ids",
    )

    def __init__(
        self,
        node_id: str,
        severity: float,
        time_to_impact_hours: float,
        depth: int,
        path_edge_ids: Optional[List[str]] = None,
    ) -> None:
        self.node_id = node_id
        self.severity = severity
        self.time_to_impact_hours = time_to_impact_hours
        self.depth = depth
        self.path_edge_ids: List[str] = path_edge_ids or []


# --------------------------------------------------------------------------- #
# CascadeEngine                                                                #
# --------------------------------------------------------------------------- #

class CascadeEngine:
    """
    In-memory supply-chain graph engine for disruption cascade simulation.

    The engine is intentionally *stateless between simulations* — each call
    to ``propagate_disruption`` reads from the same in-memory graph but
    writes nothing back to it, making concurrent simulations safe.

    Public API
    ----------
    await cascade_engine.initialize()
    await cascade_engine.ensure_initialized()
    result = await cascade_engine.propagate_disruption(...)
    scores  = await cascade_engine.get_fragility_scores()
    """

    def __init__(self) -> None:
        # Master data stores — populated by initialize()
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.edges: List[Dict[str, Any]] = []
        self.shipments: List[Dict[str, Any]] = []

        # Adjacency lists — built by build_adjacency_lists()
        # forward:  source_node_id → [edge dicts going *downstream*]
        self.adjacency: DefaultDict[str, List[Dict[str, Any]]] = defaultdict(list)
        # reverse:  target_node_id → [edge dicts coming *upstream*]
        self.reverse_adjacency: DefaultDict[str, List[Dict[str, Any]]] = defaultdict(list)

        self._initialized: bool = False

    # ------------------------------------------------------------------ #
    # Initialisation                                                       #
    # ------------------------------------------------------------------ #

    async def initialize(self) -> None:
        """
        Load the supply-chain graph and live shipments from FirestoreService.

        Steps
        -----
        1. Fetch all nodes from ``supply_chain_nodes`` collection.
        2. Fetch all edges from ``supply_chain_edges`` collection.
        3. Fetch all active shipments from ``shipments`` collection.
        4. Index nodes by ID for O(1) lookup.
        5. Build forward + reverse adjacency lists.
        6. Mark ``_initialized = True``.

        Raises
        ------
        RuntimeError
            If the FirestoreService returns an empty node set — this
            usually means seed data has not been loaded yet.
        """
        logger.info("CascadeEngine.initialize: loading graph from FirestoreService …")

        # Late import avoids a circular dependency (firestore_service
        # imports from config which is safe, but we keep the coupling
        # explicit and localised).
        from services.firestore_service import db  # type: ignore[import]

        # ── Nodes ────────────────────────────────────────────────────────
        raw_nodes: List[Dict[str, Any]] = await db.get_all_nodes()
        if not raw_nodes:
            raise RuntimeError(
                "CascadeEngine.initialize: no nodes found in Firestore. "
                "Run load_seed_data first."
            )
        self.nodes = {n["id"]: n for n in raw_nodes}
        logger.info("CascadeEngine.initialize: loaded %d nodes.", len(self.nodes))

        # ── Edges ────────────────────────────────────────────────────────
        raw_edges: List[Dict[str, Any]] = await db.get_all_edges()
        self.edges = raw_edges
        logger.info("CascadeEngine.initialize: loaded %d edges.", len(self.edges))

        # ── Shipments ────────────────────────────────────────────────────
        self.shipments = await db.get_active_shipments()
        logger.info(
            "CascadeEngine.initialize: loaded %d active shipments.",
            len(self.shipments),
        )

        # ── Adjacency lists ──────────────────────────────────────────────
        self.build_adjacency_lists()

        self._initialized = True
        logger.info(
            "CascadeEngine.initialize: complete — "
            "nodes=%d  edges=%d  shipments=%d  "
            "forward_adj_keys=%d  reverse_adj_keys=%d",
            len(self.nodes),
            len(self.edges),
            len(self.shipments),
            len(self.adjacency),
            len(self.reverse_adjacency),
        )

    async def ensure_initialized(self) -> None:
        """
        Initialise the engine on first use.

        Safe to call from any async context — subsequent calls are
        effectively free (single bool check).
        """
        if not self._initialized:
            await self.initialize()

    # ------------------------------------------------------------------ #
    # Graph construction                                                   #
    # ------------------------------------------------------------------ #

    def build_adjacency_lists(self) -> None:
        """
        Populate ``self.adjacency`` (forward) and ``self.reverse_adjacency``
        (reverse) from ``self.edges``.

        Only *active* edges (``is_active == True``) are included.

        Forward adjacency
            ``source_node_id → [edge, …]``
            Used during cascade propagation to find nodes *downstream* of
            a disruption (goods flow from source to target).

        Reverse adjacency
            ``target_node_id → [edge, …]``
            Used for root-cause analysis — "which upstream nodes can affect
            this node?" — and for building fragility scores.
        """
        # Reset to avoid stale data on re-initialisation
        self.adjacency = defaultdict(list)
        self.reverse_adjacency = defaultdict(list)

        active_count = 0
        inactive_count = 0

        for edge in self.edges:
            if not edge.get("is_active", True):
                inactive_count += 1
                continue

            src = edge.get("source_node_id", "")
            tgt = edge.get("target_node_id", "")

            if not src or not tgt:
                logger.warning(
                    "build_adjacency_lists: edge %s is missing "
                    "source or target node ID — skipped.",
                    edge.get("id", "<unknown>"),
                )
                continue

            self.adjacency[src].append(edge)
            self.reverse_adjacency[tgt].append(edge)
            active_count += 1

        logger.debug(
            "build_adjacency_lists: active_edges=%d  inactive_edges=%d  "
            "source_nodes=%d  target_nodes=%d",
            active_count,
            inactive_count,
            len(self.adjacency),
            len(self.reverse_adjacency),
        )

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _get_shipments_at_node(self, node_id: str) -> List[Dict[str, Any]]:
        """
        Return every shipment that is *currently at* or *destined for*
        the given node.

        A shipment is considered affected when:
        * ``current_node_id == node_id``, **or**
        * ``destination_node_id == node_id``

        Parameters
        ----------
        node_id:
            The supply-chain node to query.

        Returns
        -------
        list of dict
            Filtered subset of ``self.shipments``.
        """
        return [
            s for s in self.shipments
            if s.get("current_node_id") == node_id
            or s.get("destination_node_id") == node_id
        ]

    @staticmethod
    def _propagated_severity(
        current_severity: float,
        edge: Dict[str, Any],
        target_node: Dict[str, Any],
    ) -> float:
        """
        Apply the attenuation formula to compute severity at the next hop.

        Formula
        -------
        ``propagated = current_severity
                       × edge.reliability_weight
                       × (1 − edge.capacity_utilization × 0.3)
                       × target_node.reliability_score``

        All multipliers are clamped to [0, 1] individually before the
        multiplication to prevent any single malformed data point from
        producing an out-of-range result.

        Parameters
        ----------
        current_severity:
            Attenuated severity arriving at the *source* of the edge.
        edge:
            Edge dict from the graph.
        target_node:
            Node dict for the edge's target.

        Returns
        -------
        float
            Propagated severity, guaranteed ≥ 0.
        """
        reliability_weight: float = max(
            0.0, min(1.0, float(edge.get("reliability_weight", 0.8)))
        )
        capacity_util: float = max(
            0.0, min(1.0, float(edge.get("capacity_utilization", 0.5)))
        )
        node_reliability: float = max(
            0.0, min(1.0, float(target_node.get("reliability_score", 0.85)))
        )

        # Higher capacity utilisation → less buffer → more impact
        capacity_factor: float = 1.0 - capacity_util * 0.3

        return current_severity * reliability_weight * capacity_factor * node_reliability

    @staticmethod
    def _delay_hours(severity: float, duration_hours: float) -> float:
        """
        Estimate the delay (in hours) imposed on a node given the
        attenuated severity reaching it.

        Formula: ``delay = severity × duration_hours × 0.4``

        The 0.4 coefficient reflects that disruptions rarely halt
        operations entirely — they typically cause partial slowdowns.

        Parameters
        ----------
        severity:
            Attenuated severity at the node (0–10).
        duration_hours:
            Estimated total duration of the root disruption in hours.

        Returns
        -------
        float
            Non-negative estimated delay in hours.
        """
        return max(0.0, severity * duration_hours * 0.4)

    @staticmethod
    def _probability_of_impact(severity: float) -> float:
        """
        Convert a severity value to an impact probability.

        Formula: ``min(0.95, severity × 1.1)``

        Parameters
        ----------
        severity:
            Attenuated severity (0–10).

        Returns
        -------
        float
            Impact probability in [0.0, 0.95].
        """
        return min(_PROBABILITY_CAP, severity * 1.1)

    # ------------------------------------------------------------------ #
    # Core BFS propagation                                                 #
    # ------------------------------------------------------------------ #

    async def propagate_disruption(
        self,
        disrupted_node_ids: List[str],
        severity: float,
        disruption_type: str,
        duration_hours: float = 48.0,
    ) -> Dict[str, Any]:
        """
        Simulate the cascading impact of a disruption across the network.

        The algorithm is a modified BFS that attenuates severity at each
        hop.  Nodes are only re-visited if a *higher*-severity path
        reaches them later (this handles diamond-shaped topologies where
        two paths converge on the same downstream node).

        Parameters
        ----------
        disrupted_node_ids:
            IDs of the nodes directly hit by the disruption (BFS seeds).
        severity:
            Initial severity score on the [0, 10] scale.
        disruption_type:
            Category string, e.g. ``'WEATHER'``.  Stored in the result
            for downstream consumers.
        duration_hours:
            Estimated total duration of the disruption, used when
            computing per-node delay hours.

        Returns
        -------
        dict
            Conforms to the ``CascadeResult`` Pydantic schema::

                {
                  "disruption_id": str,
                  "origin_nodes":  List[str],
                  "disruption_type": str,
                  "affected_nodes": {
                      node_id: {
                          "node_name":              str,
                          "node_type":              str,
                          "severity":               float,
                          "delay_hours":            float,
                          "time_to_impact_hours":   float,
                          "probability_of_impact":  float,
                          "affected_shipment_ids":  List[str],
                          "depth_from_origin":      int,
                      }
                  },
                  "total_affected_shipments": int,
                  "total_revenue_at_risk":    float,
                  "max_delay_hours":          float,
                  "cascade_depth":            int,
                  "generated_at":             str,   # ISO-8601 UTC
                }
        """
        await self.ensure_initialized()

        run_id = str(uuid4())
        logger.info(
            "propagate_disruption [%s]: starting — "
            "seeds=%s  severity=%.2f  type=%s  duration=%.1fh",
            run_id, disrupted_node_ids, severity, disruption_type, duration_hours,
        )

        # ── Validate seed nodes ──────────────────────────────────────────
        valid_seeds: List[str] = []
        for nid in disrupted_node_ids:
            if nid in self.nodes:
                valid_seeds.append(nid)
            else:
                logger.warning(
                    "propagate_disruption [%s]: seed node_id=%s not found "
                    "in graph — skipped.",
                    run_id, nid,
                )

        if not valid_seeds:
            logger.error(
                "propagate_disruption [%s]: no valid seed nodes — "
                "returning empty result.",
                run_id,
            )
            return self._empty_cascade_result(
                disrupted_node_ids, disruption_type
            )

        # ── BFS initialisation ───────────────────────────────────────────
        # affected_nodes accumulates the result keyed by node_id.
        affected_nodes: Dict[str, Dict[str, Any]] = {}

        # best_severity tracks the highest severity seen at each node so
        # we can revisit nodes reached by multiple paths.
        best_severity: Dict[str, float] = {}

        # BFS queue: entries are _BFSEntry instances
        queue: Deque[_BFSEntry] = deque()

        for seed_id in valid_seeds:
            entry = _BFSEntry(
                node_id=seed_id,
                severity=severity,
                time_to_impact_hours=0.0,
                depth=0,
            )
            queue.append(entry)
            best_severity[seed_id] = severity
            logger.debug(
                "propagate_disruption [%s]: seeding node=%s severity=%.3f",
                run_id, seed_id, severity,
            )

        max_depth_seen: int = 0

        # ── BFS loop ─────────────────────────────────────────────────────
        while queue:
            current: _BFSEntry = queue.popleft()

            node_data = self.nodes.get(current.node_id)
            if node_data is None:
                # Node referenced in an edge but absent from the node
                # collection — log and skip.
                logger.warning(
                    "propagate_disruption [%s]: node_id=%s referenced in "
                    "adjacency but not found in nodes dict — skipped.",
                    run_id, current.node_id,
                )
                continue

            # ── Stale-entry check ────────────────────────────────────────
            # If a higher-severity path has already superseded this entry,
            # skip processing (avoids duplicate work without preventing
            # legitimate re-visits).
            if best_severity.get(current.node_id, 0.0) > current.severity + 1e-9:
                logger.debug(
                    "propagate_disruption [%s]: skipping stale entry "
                    "node=%s severity=%.3f (best=%.3f)",
                    run_id, current.node_id, current.severity,
                    best_severity[current.node_id],
                )
                continue

            # ── Record this node as affected ─────────────────────────────
            node_delay = self._delay_hours(current.severity, duration_hours)
            max_depth_seen = max(max_depth_seen, current.depth)

            affected_shipments = self._get_shipments_at_node(current.node_id)
            affected_shipment_ids = [
                s.get("id", "") for s in affected_shipments if s.get("id")
            ]

            affected_nodes[current.node_id] = {
                "node_name":             node_data.get("name", current.node_id),
                "node_type":             node_data.get("type", "UNKNOWN"),
                "severity":              round(current.severity, 4),
                "delay_hours":           round(node_delay, 2),
                "time_to_impact_hours":  round(current.time_to_impact_hours, 2),
                "probability_of_impact": round(
                    self._probability_of_impact(current.severity), 4
                ),
                "affected_shipment_ids": affected_shipment_ids,
                "depth_from_origin":     current.depth,
            }

            logger.debug(
                "propagate_disruption [%s]: node=%s  depth=%d  "
                "severity=%.3f  delay=%.1fh  shipments=%d",
                run_id,
                current.node_id,
                current.depth,
                current.severity,
                node_delay,
                len(affected_shipment_ids),
            )

            # ── Depth cap check ──────────────────────────────────────────
            if current.depth >= _MAX_CASCADE_DEPTH:
                logger.debug(
                    "propagate_disruption [%s]: node=%s reached max depth "
                    "(%d) — not expanding further.",
                    run_id, current.node_id, _MAX_CASCADE_DEPTH,
                )
                continue

            # ── Expand downstream edges ──────────────────────────────────
            downstream_edges: List[Dict[str, Any]] = self.adjacency.get(
                current.node_id, []
            )

            for edge in downstream_edges:
                target_id: str = edge.get("target_node_id", "")
                if not target_id:
                    continue

                target_node = self.nodes.get(target_id)
                if target_node is None:
                    logger.warning(
                        "propagate_disruption [%s]: edge %s points to "
                        "unknown target_node_id=%s — skipped.",
                        run_id, edge.get("id", "?"), target_id,
                    )
                    continue

                # ── Severity attenuation ─────────────────────────────────
                prop_severity = self._propagated_severity(
                    current.severity, edge, target_node
                )

                if prop_severity < _MIN_SEVERITY_THRESHOLD:
                    logger.debug(
                        "propagate_disruption [%s]: edge %s → %s  "
                        "severity %.4f below threshold — pruned.",
                        run_id, current.node_id, target_id, prop_severity,
                    )
                    continue

                # ── Skip if we've already found a better path ────────────
                if best_severity.get(target_id, 0.0) >= prop_severity:
                    continue

                # ── Cumulative transit time ──────────────────────────────
                edge_transit: float = float(
                    edge.get("avg_transit_hours", 0.0)
                )
                new_time_to_impact = current.time_to_impact_hours + edge_transit

                # ── Enqueue ──────────────────────────────────────────────
                best_severity[target_id] = prop_severity
                new_entry = _BFSEntry(
                    node_id=target_id,
                    severity=prop_severity,
                    time_to_impact_hours=new_time_to_impact,
                    depth=current.depth + 1,
                    path_edge_ids=current.path_edge_ids + [edge.get("id", "")],
                )
                queue.append(new_entry)

                logger.debug(
                    "propagate_disruption [%s]: enqueuing %s → %s  "
                    "prop_severity=%.4f  depth=%d",
                    run_id, current.node_id, target_id,
                    prop_severity, current.depth + 1,
                )

        # ── Aggregate metrics ────────────────────────────────────────────
        logger.info(
            "propagate_disruption [%s]: BFS complete — "
            "affected_nodes=%d  max_depth=%d",
            run_id, len(affected_nodes), max_depth_seen,
        )

        all_affected_shipment_ids: Set[str] = set()
        total_revenue_at_risk: float = 0.0
        max_delay_hours: float = 0.0

        # Build a revenue lookup from shipment ID for O(1) access
        revenue_by_shipment: Dict[str, float] = {
            s.get("id", ""): float(s.get("revenue_value", 0.0))
            for s in self.shipments
            if s.get("id")
        }

        for node_impact in affected_nodes.values():
            for sid in node_impact["affected_shipment_ids"]:
                if sid not in all_affected_shipment_ids:
                    all_affected_shipment_ids.add(sid)
                    total_revenue_at_risk += revenue_by_shipment.get(sid, 0.0)
            max_delay_hours = max(
                max_delay_hours, node_impact["delay_hours"]
            )

        result: Dict[str, Any] = {
            "disruption_id":             run_id,
            "origin_nodes":              valid_seeds,
            "disruption_type":           disruption_type,
            "affected_nodes":            affected_nodes,
            "total_affected_shipments":  len(all_affected_shipment_ids),
            "total_revenue_at_risk":     round(total_revenue_at_risk, 2),
            "max_delay_hours":           round(max_delay_hours, 2),
            "cascade_depth":             max_depth_seen,
            "generated_at":              datetime.now(timezone.utc).isoformat(),
        }

        logger.info(
            "propagate_disruption [%s]: result — "
            "affected_nodes=%d  shipments=%d  revenue_at_risk=$%.0f  "
            "max_delay=%.1fh  depth=%d",
            run_id,
            len(affected_nodes),
            len(all_affected_shipment_ids),
            total_revenue_at_risk,
            max_delay_hours,
            max_depth_seen,
        )

        return result

    # ------------------------------------------------------------------ #
    # Fragility scoring                                                    #
    # ------------------------------------------------------------------ #

    async def get_fragility_scores(self) -> List[Dict[str, Any]]:
        """
        Stress-test every node by simulating a severity-8 failure and rank
        the results by cascading impact.

        For each node:
        1. Run ``propagate_disruption`` with severity=8.0 and
           duration_hours=48.0.
        2. Record the cascade metrics.
        3. Compute a composite fragility score::

               fragility_score = (
                   affected_shipments × 10
                   + revenue_at_risk   / 100_000
                   + max_delay_hours   × 0.5
                   + cascade_depth     × 5
               )

        Returns
        -------
        list of dict
            Top 10 most fragile nodes, sorted by ``fragility_score``
            descending.  Each entry::

                {
                    "node_id":            str,
                    "node_name":          str,
                    "node_type":          str,
                    "fragility_score":    float,
                    "affected_shipments": int,
                    "revenue_at_risk":    float,
                    "max_delay_hours":    float,
                    "cascade_depth":      int,
                }
        """
        await self.ensure_initialized()

        _FRAGILITY_SEVERITY    = 8.0
        _FRAGILITY_DURATION_H  = 48.0
        _TOP_N                 = 10

        logger.info(
            "get_fragility_scores: stress-testing %d nodes at severity=%.1f …",
            len(self.nodes), _FRAGILITY_SEVERITY,
        )

        scores: List[Dict[str, Any]] = []

        for node_id, node_data in self.nodes.items():
            # Skip nodes that have no downstream edges — they cannot
            # cascade, so their fragility score is always 0.
            if not self.adjacency.get(node_id):
                continue

            try:
                result = await self.propagate_disruption(
                    disrupted_node_ids=[node_id],
                    severity=_FRAGILITY_SEVERITY,
                    disruption_type="FRAGILITY_TEST",
                    duration_hours=_FRAGILITY_DURATION_H,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "get_fragility_scores: simulation failed for node=%s (%s) "
                    "— skipped.",
                    node_id, exc,
                )
                continue

            affected_shipments: int  = result["total_affected_shipments"]
            revenue_at_risk:    float = result["total_revenue_at_risk"]
            max_delay:          float = result["max_delay_hours"]
            depth:              int  = result["cascade_depth"]

            fragility_score: float = (
                affected_shipments * 10.0
                + revenue_at_risk  / 100_000.0
                + max_delay        * 0.5
                + depth            * 5.0
            )

            scores.append(
                {
                    "node_id":            node_id,
                    "node_name":          node_data.get("name", node_id),
                    "node_type":          node_data.get("type", "UNKNOWN"),
                    "fragility_score":    round(fragility_score, 2),
                    "affected_shipments": affected_shipments,
                    "revenue_at_risk":    round(revenue_at_risk, 2),
                    "max_delay_hours":    round(max_delay, 2),
                    "cascade_depth":      depth,
                }
            )

            logger.debug(
                "get_fragility_scores: node=%-30s  score=%7.1f  "
                "shipments=%d  revenue=$%.0f  depth=%d",
                node_data.get("name", node_id),
                fragility_score,
                affected_shipments,
                revenue_at_risk,
                depth,
            )

        # Sort descending by fragility score, return top-N
        scores.sort(key=lambda x: x["fragility_score"], reverse=True)
        top_scores = scores[:_TOP_N]

        logger.info(
            "get_fragility_scores: complete — "
            "nodes_tested=%d  top_%d_scores: %s",
            len(scores),
            _TOP_N,
            [
                f"{s['node_name']}={s['fragility_score']:.1f}"
                for s in top_scores
            ],
        )

        return top_scores

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _empty_cascade_result(
        origin_nodes: List[str],
        disruption_type: str,
    ) -> Dict[str, Any]:
        """
        Return a valid but empty ``CascadeResult``-shaped dict.

        Used when no valid seed nodes are provided so callers always
        receive a consistently-shaped response.
        """
        return {
            "disruption_id":            str(uuid4()),
            "origin_nodes":             origin_nodes,
            "disruption_type":          disruption_type,
            "affected_nodes":           {},
            "total_affected_shipments": 0,
            "total_revenue_at_risk":    0.0,
            "max_delay_hours":          0.0,
            "cascade_depth":            0,
            "generated_at":             datetime.now(timezone.utc).isoformat(),
        }

    async def reload(self) -> None:
        """
        Force a full graph reload from Firestore on the next operation.

        Call this after the seed data has been refreshed or after a
        significant batch of shipment-status updates to ensure the engine
        is working with current data.
        """
        logger.info("CascadeEngine.reload: clearing state and re-initialising …")
        self._initialized = False
        self.nodes.clear()
        self.edges.clear()
        self.shipments.clear()
        self.adjacency.clear()
        self.reverse_adjacency.clear()
        await self.initialize()


# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

cascade_engine: CascadeEngine = CascadeEngine()
"""
Process-lifetime cascade engine instance.

Import and use everywhere::

    from services.cascade_engine import cascade_engine

    result = await cascade_engine.propagate_disruption(
        disrupted_node_ids=["port_rotterdam"],
        severity=7.2,
        disruption_type="INFRASTRUCTURE",
        duration_hours=72.0,
    )
"""