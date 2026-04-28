"""
ChainGuard AI — Anomaly Detection Engine
------------------------------------------
Detects anomalies in shipment ETA deviation patterns using statistical
analysis.  This is the MVP implementation; production deployments integrate
Google Cloud Vertex AI Anomaly Detection endpoints for online learning and
streaming anomaly scores.

Algorithm overview
------------------
1.  ``initialize()`` ingests all seed shipments and computes per-route
    baseline statistics (mean and standard deviation of delay_hours).
2.  ``compute_anomaly_score()`` applies a Z-score normalisation against the
    baseline to produce a [0, 1] anomaly score and a four-band
    classification (NORMAL / ELEVATED / ANOMALOUS / CRITICAL).
3.  ``batch_anomaly_scan()`` runs the score for every active shipment and
    aggregates the results into a system-level health signal
    (GREEN / YELLOW / ORANGE / RED).
4.  ``detect_route_degradation()`` applies simple linear regression over a
    time-ordered list of recent delay observations to detect whether a
    route is improving, stable, or degrading.
5.  ``get_network_health_metrics()`` derives four KPIs from the live
    shipment and graph data.

Dependency policy
-----------------
*  No external ML libraries (scikit-learn, numpy, etc.) — everything is
   implemented in pure Python so the service is dependency-free and starts
   instantly.
*  The ``firestore_service`` singleton is the only external dependency,
   accessed at ``initialize()`` time.

Production note
---------------
In production, ``compute_anomaly_score`` would forward outlier candidates
to a Vertex AI Anomaly Detection endpoint that has been trained on the full
historical delay distribution.  The statistical Z-score path would serve
as the fast-path / offline fallback.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("chainguard.anomaly")

# --------------------------------------------------------------------------- #
# Band thresholds — single source of truth                                     #
# --------------------------------------------------------------------------- #

_THRESHOLD_ELEVATED  = 0.3
_THRESHOLD_ANOMALOUS = 0.6
_THRESHOLD_CRITICAL  = 0.8

# Minimum number of observations required before we trust the std-dev
# baseline.  Routes with fewer observations fall back to the global baseline.
_MIN_BASELINE_SAMPLES = 3

# A very small positive number used as a floor for std-dev to prevent
# division by zero on routes where every shipment has identical delay.
_STD_FLOOR = 0.01

# Slope threshold (hours-per-observation) for route degradation classification.
_SLOPE_DEGRADING  =  0.5   # positive slope above this → DEGRADING
_SLOPE_IMPROVING  = -0.5   # negative slope below this → IMPROVING

# ETA deviation threshold used for on-time rate calculation (hours).
_ON_TIME_THRESHOLD_HOURS = 4.0


# --------------------------------------------------------------------------- #
# Pure-Python linear regression                                                #
# --------------------------------------------------------------------------- #

def simple_linear_regression(
    x_values: List[float],
    y_values: List[float],
) -> float:
    """
    Compute the slope of the ordinary least-squares regression line through
    the points ``(x_values[i], y_values[i])``.

    A **positive slope** means y is increasing over x — in the context of
    delay observations ordered chronologically this indicates the route is
    *degrading* (delays are growing over time).

    A **negative slope** indicates *improving* performance (delays shrinking).

    Parameters
    ----------
    x_values : list of float
        Independent variable, typically sequential indices ``[0, 1, 2, …]``
        representing observation order (oldest → newest).
    y_values : list of float
        Dependent variable, typically ``delay_hours`` at each observation.

    Returns
    -------
    float
        Slope (Δy / Δx).  Returns ``0.0`` when the computation is
        degenerate (fewer than two points, or zero variance in x).

    Notes
    -----
    OLS slope formula:
        β = Σ[(xᵢ - x̄)(yᵢ - ȳ)] / Σ[(xᵢ - x̄)²]
    """
    n = len(x_values)
    if n < 2 or n != len(y_values):
        return 0.0

    x_mean = sum(x_values) / n
    y_mean = sum(y_values) / n

    numerator   = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, y_values))
    denominator = sum((x - x_mean) ** 2 for x in x_values)

    if denominator == 0.0:
        return 0.0

    return numerator / denominator


# --------------------------------------------------------------------------- #
# Internal statistics helpers                                                  #
# --------------------------------------------------------------------------- #

def _mean(values: List[float]) -> float:
    """Return the arithmetic mean of *values*, or 0.0 for an empty list."""
    return sum(values) / len(values) if values else 0.0


def _std(values: List[float], mean: Optional[float] = None) -> float:
    """
    Return the population standard deviation of *values*.

    Parameters
    ----------
    values : list of float
    mean : float, optional
        Pre-computed mean.  Computed from *values* when not supplied.

    Returns
    -------
    float
        Standard deviation, floored at ``_STD_FLOOR`` to prevent
        division-by-zero in Z-score calculations.
    """
    if len(values) < 2:
        return _STD_FLOOR
    mu = mean if mean is not None else _mean(values)
    variance = sum((v - mu) ** 2 for v in values) / len(values)
    return max(math.sqrt(variance), _STD_FLOOR)


def _classify_anomaly_score(score: float) -> str:
    """
    Map a normalised anomaly score ``[0, 1]`` to a classification label.

    Parameters
    ----------
    score : float
        Anomaly score in ``[0.0, 1.0]``.

    Returns
    -------
    str
        ``"NORMAL" | "ELEVATED" | "ANOMALOUS" | "CRITICAL"``
    """
    if score >= _THRESHOLD_CRITICAL:
        return "CRITICAL"
    if score >= _THRESHOLD_ANOMALOUS:
        return "ANOMALOUS"
    if score >= _THRESHOLD_ELEVATED:
        return "ELEVATED"
    return "NORMAL"


def _recommendation_for_score(
    classification: str,
    shipment_id: str,
    z_score: float,
    current_delay: float,
) -> str:
    """
    Generate a brief, actionable recommendation string for the given
    anomaly classification.

    Parameters
    ----------
    classification : str
        One of NORMAL / ELEVATED / ANOMALOUS / CRITICAL.
    shipment_id : str
        Used to make the message specific.
    z_score : float
        The raw Z-score (for quantitative context in the message).
    current_delay : float
        Current delay in hours.

    Returns
    -------
    str
        One-sentence recommendation suitable for a dashboard tooltip.
    """
    if classification == "CRITICAL":
        return (
            f"Shipment {shipment_id} is critically delayed by "
            f"{current_delay:.1f} h (Z={z_score:.1f}σ above baseline). "
            "Escalate immediately and evaluate rerouting or expediting options."
        )
    if classification == "ANOMALOUS":
        return (
            f"Shipment {shipment_id} shows an anomalous delay of "
            f"{current_delay:.1f} h (Z={z_score:.1f}σ). "
            "Notify the carrier and monitor for further deterioration."
        )
    if classification == "ELEVATED":
        return (
            f"Shipment {shipment_id} has a slightly elevated delay of "
            f"{current_delay:.1f} h (Z={z_score:.1f}σ). "
            "Monitor closely and prepare contingency options."
        )
    return (
        f"Shipment {shipment_id} is performing within normal parameters "
        f"(delay={current_delay:.1f} h, Z={z_score:.1f}σ). No action required."
    )


def _system_anomaly_level(critical: int, anomalous: int) -> str:
    """
    Derive the system-level anomaly signal from anomaly counts.

    Parameters
    ----------
    critical : int
        Number of CRITICAL shipments.
    anomalous : int
        Number of ANOMALOUS shipments.

    Returns
    -------
    str
        ``"GREEN" | "YELLOW" | "ORANGE" | "RED"``
    """
    if critical >= 3 or anomalous >= 20:
        return "RED"
    if critical > 0 or anomalous >= 10:
        return "ORANGE"
    if anomalous >= 3:
        return "YELLOW"
    return "GREEN"


# --------------------------------------------------------------------------- #
# AnomalyService                                                               #
# --------------------------------------------------------------------------- #

class AnomalyService:
    """
    Statistical anomaly detection engine for ChainGuard AI.

    All public methods are coroutines so they integrate naturally with
    FastAPI route handlers and background schedulers without blocking the
    event loop.  The underlying computation is pure Python (no I/O), so
    no ``run_in_executor`` wrapping is required.

    Attributes
    ----------
    _baseline_stats : dict
        ``{route_id: {"mean": float, "std": float, "n": int}}``
        Populated by ``initialize()``.
    _global_baseline : dict
        ``{"mean": float, "std": float}`` — fallback for routes with
        insufficient sample size.
    _anomaly_history : list of dict
        Rolling buffer of the 100 most recent anomaly scan results,
        used for trend tracking.
    _initialized : bool
        Set to ``True`` after the first successful ``initialize()`` call.
    """

    def __init__(self) -> None:
        # Per-route baseline statistics
        self._baseline_stats: Dict[str, Dict[str, float]] = {}

        # Global fallback baseline (across all routes)
        self._global_baseline: Dict[str, float] = {"mean": 0.0, "std": 1.0}

        # Recent anomaly scan records (last 100)
        self._anomaly_history: List[Dict[str, Any]] = []

        # Raw shipments kept in memory after initialize() for metrics
        self._shipments: List[Dict[str, Any]] = []

        # Raw graph edges for route congestion metrics
        self._edges: List[Dict[str, Any]] = []

        self._initialized: bool = False

    # ------------------------------------------------------------------ #
    # Initialisation                                                       #
    # ------------------------------------------------------------------ #

    async def initialize(self) -> None:
        """
        Load seed shipment and graph data and compute per-route baseline
        delay statistics (mean + standard deviation).

        The method is idempotent — subsequent calls after the first
        successful run return immediately.

        Algorithm
        ---------
        1. Fetch all active shipments from ``firestore_service``.
        2. Group ``delay_hours`` values by each route in the shipment's
           ``route_ids`` list.
        3. For each route group with ≥ ``_MIN_BASELINE_SAMPLES`` observations,
           compute mean and std and store in ``_baseline_stats``.
        4. Compute a global (all-route) baseline as the fallback for
           sparsely-observed routes.
        5. Fetch graph edges for later use in route-congestion metrics.
        """
        if self._initialized:
            logger.debug("AnomalyService.initialize: already initialised — skipping.")
            return

        logger.info("AnomalyService.initialize: loading data …")

        try:
            from services.firestore_service import db  # type: ignore[import]

            self._shipments = await db.get_active_shipments()
            self._edges      = await db.get_all_edges()

        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "AnomalyService.initialize: could not load data from "
                "FirestoreService (%s: %s). Baselines will be empty and "
                "every anomaly score will fall back to the global baseline.",
                type(exc).__name__,
                exc,
            )
            self._shipments = []
            self._edges      = []

        # Group delay_hours by route_id
        route_delays: Dict[str, List[float]] = {}
        all_delays: List[float] = []

        for shipment in self._shipments:
            delay = float(shipment.get("delay_hours", 0.0))
            all_delays.append(delay)

            for route_id in shipment.get("route_ids", []):
                route_delays.setdefault(route_id, []).append(delay)

        # Per-route baselines
        computed = 0
        skipped  = 0
        for route_id, delays in route_delays.items():
            if len(delays) >= _MIN_BASELINE_SAMPLES:
                mu  = _mean(delays)
                sig = _std(delays, mu)
                self._baseline_stats[route_id] = {
                    "mean": mu,
                    "std":  sig,
                    "n":    len(delays),
                }
                computed += 1
            else:
                skipped += 1

        # Global fallback baseline
        if all_delays:
            g_mean = _mean(all_delays)
            g_std  = _std(all_delays, g_mean)
            self._global_baseline = {"mean": g_mean, "std": g_std}
        else:
            self._global_baseline = {"mean": 0.0, "std": _STD_FLOOR}

        self._initialized = True
        logger.info(
            "AnomalyService.initialize: complete — "
            "routes_with_baseline=%d  routes_skipped=%d  "
            "global_mean=%.2fh  global_std=%.2fh  "
            "shipments=%d",
            computed, skipped,
            self._global_baseline["mean"],
            self._global_baseline["std"],
            len(self._shipments),
        )

    async def _ensure_initialized(self) -> None:
        """Call ``initialize()`` if not already done."""
        if not self._initialized:
            await self.initialize()

    # ------------------------------------------------------------------ #
    # Per-shipment anomaly score                                          #
    # ------------------------------------------------------------------ #

    async def compute_anomaly_score(self, shipment: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compute a Z-score–based anomaly score for a single shipment.

        Algorithm
        ---------
        1. Extract ``delay_hours`` from the shipment.
        2. Look up baseline statistics for the shipment's first route_id.
           Fall back to the global baseline when no per-route stats exist.
        3. Z-score: ``z = (delay - mean) / std``
        4. Normalise: ``score = min(1.0, |z| / 3.0)``
           (a Z-score of ±3σ maps to a maximum anomaly score of 1.0)
        5. Classify and generate a recommendation.

        Parameters
        ----------
        shipment : dict
            A shipment document from Firestore / the in-memory store.

        Returns
        -------
        dict
            Keys: ``shipment_id``, ``anomaly_score``, ``classification``,
            ``z_score``, ``current_delay_hours``, ``baseline_mean_hours``,
            ``recommendation``.
        """
        await self._ensure_initialized()

        shipment_id: str  = str(shipment.get("id", "UNKNOWN"))
        delay:       float = float(shipment.get("delay_hours", 0.0))

        # ── Baseline lookup ──────────────────────────────────────────────
        # Use the first route_id as the canonical route for this shipment.
        route_ids: List[str] = shipment.get("route_ids", [])
        baseline = self._global_baseline   # default

        for route_id in route_ids:
            if route_id in self._baseline_stats:
                baseline = self._baseline_stats[route_id]
                break

        baseline_mean: float = baseline["mean"]
        baseline_std:  float = max(baseline.get("std", _STD_FLOOR), _STD_FLOOR)

        # ── Z-score → normalised anomaly score ───────────────────────────
        z_score:       float = (delay - baseline_mean) / baseline_std
        anomaly_score: float = min(1.0, abs(z_score) / 3.0)

        classification = _classify_anomaly_score(anomaly_score)
        recommendation = _recommendation_for_score(
            classification, shipment_id, z_score, delay
        )

        logger.debug(
            "compute_anomaly_score: id=%s  delay=%.1fh  "
            "mean=%.1fh  std=%.1fh  z=%.2f  score=%.3f  class=%s",
            shipment_id, delay,
            baseline_mean, baseline_std,
            z_score, anomaly_score, classification,
        )

        return {
            "shipment_id":          shipment_id,
            "anomaly_score":        round(anomaly_score, 4),
            "classification":       classification,
            "z_score":              round(z_score, 4),
            "current_delay_hours":  delay,
            "baseline_mean_hours":  round(baseline_mean, 4),
            "recommendation":       recommendation,
        }

    # ------------------------------------------------------------------ #
    # Batch scan                                                          #
    # ------------------------------------------------------------------ #

    async def batch_anomaly_scan(
        self, shipments: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Scan a list of shipments for anomalies and derive a system-level
        health signal.

        Parameters
        ----------
        shipments : list of dict
            Shipments to evaluate.  Typically the output of
            ``firestore_service.get_active_shipments()``.

        Returns
        -------
        dict
            ``total_scanned``, ``anomalies_detected``, ``critical_count``,
            ``anomalous_count``, ``elevated_count``,
            ``top_anomalies`` (top 10 by score),
            ``system_anomaly_level``, ``scan_timestamp``.
        """
        await self._ensure_initialized()

        scan_timestamp = datetime.now(timezone.utc).isoformat()

        if not shipments:
            logger.info("batch_anomaly_scan: no shipments supplied — returning empty result.")
            return {
                "total_scanned":       0,
                "anomalies_detected":  0,
                "critical_count":      0,
                "anomalous_count":     0,
                "elevated_count":      0,
                "top_anomalies":       [],
                "system_anomaly_level": "GREEN",
                "scan_timestamp":      scan_timestamp,
            }

        logger.info(
            "batch_anomaly_scan: scanning %d shipments …", len(shipments)
        )

        # Compute scores concurrently would be ideal; since this is pure-CPU
        # we process sequentially but keep the interface async-friendly.
        scored: List[Dict[str, Any]] = []
        for shipment in shipments:
            try:
                result = await self.compute_anomaly_score(shipment)
                scored.append(result)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "batch_anomaly_scan: score failed for shipment=%s (%s) — skipped.",
                    shipment.get("id", "?"),
                    exc,
                )

        # Aggregate counters
        critical_count  = sum(1 for r in scored if r["classification"] == "CRITICAL")
        anomalous_count = sum(1 for r in scored if r["classification"] == "ANOMALOUS")
        elevated_count  = sum(1 for r in scored if r["classification"] == "ELEVATED")
        anomalies_detected = critical_count + anomalous_count + elevated_count

        # Top 10 by anomaly score descending
        top_anomalies = sorted(scored, key=lambda r: r["anomaly_score"], reverse=True)[:10]

        # System-level signal
        system_level = _system_anomaly_level(critical_count, anomalous_count)

        # Append to rolling history (cap at 100 entries)
        history_entry = {
            "timestamp":      scan_timestamp,
            "system_level":   system_level,
            "critical_count": critical_count,
            "total_scanned":  len(scored),
        }
        self._anomaly_history.append(history_entry)
        if len(self._anomaly_history) > 100:
            self._anomaly_history = self._anomaly_history[-100:]

        result = {
            "total_scanned":        len(scored),
            "anomalies_detected":   anomalies_detected,
            "critical_count":       critical_count,
            "anomalous_count":      anomalous_count,
            "elevated_count":       elevated_count,
            "top_anomalies":        top_anomalies,
            "system_anomaly_level": system_level,
            "scan_timestamp":       scan_timestamp,
        }

        logger.info(
            "batch_anomaly_scan: complete — "
            "scanned=%d  anomalies=%d  critical=%d  anomalous=%d  "
            "elevated=%d  system_level=%s",
            len(scored), anomalies_detected,
            critical_count, anomalous_count, elevated_count,
            system_level,
        )
        return result

    # ------------------------------------------------------------------ #
    # Route degradation detection                                         #
    # ------------------------------------------------------------------ #

    async def detect_route_degradation(
        self,
        route_id: str,
        recent_delays: List[float],
    ) -> Dict[str, Any]:
        """
        Detect whether a route's delay performance is trending up or down.

        Uses ordinary least-squares linear regression over the
        *time-ordered* list of delay observations (oldest → newest).
        A positive slope means delays are growing (route degrading);
        a negative slope means delays are shrinking (route improving).

        Parameters
        ----------
        route_id : str
            The route identifier (matches keys in ``_baseline_stats``).
        recent_delays : list of float
            Time-ordered list of ``delay_hours`` observations for this
            route.  At least 2 observations are required for a meaningful
            trend; fewer returns a STABLE result with slope 0.0.

        Returns
        -------
        dict
            ``route_id``, ``trend``, ``slope``, ``risk_flag``,
            ``recommendation``.
        """
        await self._ensure_initialized()

        if len(recent_delays) < 2:
            logger.debug(
                "detect_route_degradation: route=%s  insufficient data (%d obs) "
                "— returning STABLE.",
                route_id, len(recent_delays),
            )
            return {
                "route_id":       route_id,
                "trend":          "STABLE",
                "slope":          0.0,
                "risk_flag":      False,
                "recommendation": (
                    f"Route {route_id}: insufficient data for trend analysis "
                    f"({len(recent_delays)} observation(s)). Continue monitoring."
                ),
            }

        # x = observation index (0 = oldest, n-1 = newest)
        x_values = [float(i) for i in range(len(recent_delays))]
        slope    = simple_linear_regression(x_values, recent_delays)

        if slope > _SLOPE_DEGRADING:
            trend     = "DEGRADING"
            risk_flag = True
            recommendation = (
                f"Route {route_id} is degrading (slope={slope:+.2f} h/obs). "
                "Consider switching carriers or activating an alternate route."
            )
        elif slope < _SLOPE_IMPROVING:
            trend     = "IMPROVING"
            risk_flag = False
            recommendation = (
                f"Route {route_id} is improving (slope={slope:+.2f} h/obs). "
                "Current operations are effective — no action required."
            )
        else:
            trend     = "STABLE"
            risk_flag = False
            recommendation = (
                f"Route {route_id} is stable (slope={slope:+.2f} h/obs). "
                "Performance is within expected variance."
            )

        logger.debug(
            "detect_route_degradation: route=%s  obs=%d  slope=%.3f  trend=%s",
            route_id, len(recent_delays), slope, trend,
        )

        return {
            "route_id":       route_id,
            "trend":          trend,
            "slope":          round(slope, 4),
            "risk_flag":      risk_flag,
            "recommendation": recommendation,
        }

    # ------------------------------------------------------------------ #
    # Network health metrics                                              #
    # ------------------------------------------------------------------ #

    async def get_network_health_metrics(self) -> Dict[str, Any]:
        """
        Compute four high-level network health KPIs from live shipment
        and graph data.

        KPIs
        ----
        ``average_on_time_rate``
            Fraction of active shipments with ``delay_hours < 4``.
            Expressed as a percentage (0–100).

        ``carrier_reliability``
            Per-carrier average reliability derived from the
            ``reliability_score`` of each node associated with the carrier
            (or from the carrier node itself if present in the graph).
            When no graph data is available, falls back to per-carrier mean
            delay inversion ``(1 - normalised_mean_delay)``.

        ``route_congestion``
            Per-route ``capacity_utilization`` from the graph edge data,
            keyed by route (edge) ID.

        ``anomaly_hotspots``
            Top 5 supply-chain nodes ranked by the number of shipments
            at or destined for that node that are classified ANOMALOUS or
            CRITICAL.

        Returns
        -------
        dict
            Four keys as described above.
        """
        await self._ensure_initialized()

        shipments = self._shipments
        edges     = self._edges

        # ── 1. On-time rate ──────────────────────────────────────────────
        if shipments:
            on_time_count = sum(
                1 for s in shipments
                if float(s.get("delay_hours", 0.0)) < _ON_TIME_THRESHOLD_HOURS
            )
            average_on_time_rate = round(
                (on_time_count / len(shipments)) * 100.0, 2
            )
        else:
            average_on_time_rate = 100.0

        logger.debug(
            "get_network_health_metrics: on_time_rate=%.1f%%  "
            "shipments=%d",
            average_on_time_rate, len(shipments),
        )

        # ── 2. Carrier reliability ───────────────────────────────────────
        # Group delays by carrier_id, then compute mean delay as a
        # proxy for reliability (lower mean delay → higher reliability).
        carrier_delays: Dict[str, List[float]] = {}
        for shipment in shipments:
            carrier_id = str(shipment.get("carrier_id", "UNKNOWN"))
            delay      = float(shipment.get("delay_hours", 0.0))
            carrier_delays.setdefault(carrier_id, []).append(delay)

        carrier_reliability: Dict[str, float] = {}

        # Find the max mean delay across all carriers for normalisation.
        carrier_means  = {c: _mean(d) for c, d in carrier_delays.items()}
        max_mean_delay = max(carrier_means.values(), default=1.0) or 1.0

        for carrier_id, mean_delay in carrier_means.items():
            # Reliability ∈ [0, 1]: higher mean delay → lower reliability.
            reliability = round(1.0 - (mean_delay / max_mean_delay), 4)
            carrier_reliability[carrier_id] = max(0.0, reliability)

        logger.debug(
            "get_network_health_metrics: carrier_reliability=%s",
            carrier_reliability,
        )

        # ── 3. Route congestion ──────────────────────────────────────────
        # Read capacity_utilization directly from graph edge data.
        route_congestion: Dict[str, float] = {}
        for edge in edges:
            edge_id  = str(edge.get("id", ""))
            util     = float(edge.get("capacity_utilization", 0.0))
            if edge_id:
                route_congestion[edge_id] = round(util, 4)

        logger.debug(
            "get_network_health_metrics: route_congestion entries=%d",
            len(route_congestion),
        )

        # ── 4. Anomaly hotspots ──────────────────────────────────────────
        # Count shipments that are ANOMALOUS or CRITICAL per node.
        node_anomaly_count: Dict[str, int] = {}

        for shipment in shipments:
            delay = float(shipment.get("delay_hours", 0.0))
            # Quickly classify without the full Z-score pipeline to keep
            # this method lightweight.  Use the global baseline.
            g_mean = self._global_baseline["mean"]
            g_std  = max(self._global_baseline["std"], _STD_FLOOR)
            z      = abs(delay - g_mean) / g_std
            score  = min(1.0, z / 3.0)
            label  = _classify_anomaly_score(score)

            if label in ("ANOMALOUS", "CRITICAL"):
                for node_key in ("current_node_id", "destination_node_id"):
                    node_id = str(shipment.get(node_key, ""))
                    if node_id:
                        node_anomaly_count[node_id] = (
                            node_anomaly_count.get(node_id, 0) + 1
                        )

        # Sort nodes by anomaly count descending, take top 5.
        anomaly_hotspots = [
            {"node_id": node_id, "anomalous_shipments": count}
            for node_id, count in sorted(
                node_anomaly_count.items(),
                key=lambda kv: kv[1],
                reverse=True,
            )[:5]
        ]

        logger.debug(
            "get_network_health_metrics: hotspots=%s", anomaly_hotspots
        )

        return {
            "average_on_time_rate": average_on_time_rate,
            "carrier_reliability":  carrier_reliability,
            "route_congestion":     route_congestion,
            "anomaly_hotspots":     anomaly_hotspots,
        }

    # ------------------------------------------------------------------ #
    # Convenience helpers                                                  #
    # ------------------------------------------------------------------ #

    async def reload(self) -> None:
        """
        Force a full data reload on the next operation.

        Call after a significant batch of shipment-status updates or a
        graph topology change to ensure baselines reflect current state.
        """
        logger.info("AnomalyService.reload: resetting initialisation state …")
        self._initialized    = False
        self._baseline_stats = {}
        self._global_baseline = {"mean": 0.0, "std": 1.0}
        self._shipments       = []
        self._edges           = []
        await self.initialize()

    def get_baseline_summary(self) -> Dict[str, Any]:
        """
        Return a lightweight summary of computed baselines.

        Useful for the ``/health`` endpoint and admin dashboards to
        confirm the anomaly engine has been initialised correctly.

        Returns
        -------
        dict
            ``initialized``, ``route_count``, ``global_mean``,
            ``global_std``, ``history_length``.
        """
        return {
            "initialized":    self._initialized,
            "route_count":    len(self._baseline_stats),
            "global_mean":    round(self._global_baseline.get("mean", 0.0), 4),
            "global_std":     round(self._global_baseline.get("std", 0.0), 4),
            "history_length": len(self._anomaly_history),
        }

    async def score_and_flag_all(self) -> Tuple[List[Dict[str, Any]], str]:
        """
        Convenience wrapper that loads active shipments from the database,
        runs ``batch_anomaly_scan``, and returns the full result plus the
        system anomaly level string.

        Returns
        -------
        tuple of (list, str)
            ``(scan_result_dict, system_anomaly_level)``
        """
        await self._ensure_initialized()

        try:
            from services.firestore_service import db  # type: ignore[import]
            shipments = await db.get_active_shipments()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "score_and_flag_all: could not fetch shipments (%s) — "
                "using cached shipments.", exc,
            )
            shipments = self._shipments

        result = await self.batch_anomaly_scan(shipments)
        return result, result.get("system_anomaly_level", "GREEN")


# --------------------------------------------------------------------------- #
# Module-level singleton                                                        #
# --------------------------------------------------------------------------- #

anomaly_service: AnomalyService = AnomalyService()
"""
Process-lifetime anomaly detection engine instance.

Import and use everywhere::

    from services.anomaly_service import anomaly_service

    # Initialise baselines (call once at startup)
    await anomaly_service.initialize()

    # Score a single shipment
    result = await anomaly_service.compute_anomaly_score(shipment_dict)

    # Full network scan
    scan = await anomaly_service.batch_anomaly_scan(all_shipments)
"""