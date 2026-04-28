"""
ChainGuard AI — Pydantic Domain Schemas
----------------------------------------
All shared request/response models live here so that routers, services,
and background tasks can import from a single authoritative source.

Design notes
------------
* Enums use ``str`` as a mixin so that JSON serialisation produces the
  string member *value* (not the member name), which is friendlier for
  front-end consumers.
* Every model inherits from ``BaseModel`` with ``model_config`` set to
  ``populate_by_name=True`` and ``use_enum_values=True`` so FastAPI's
  OpenAPI generation and Firestore round-trips work without extra glue.
* ``Optional[X]`` is spelled as ``X | None`` (PEP 604 style) with a
  ``from __future__ import annotations`` guard for Python 3.9 compat.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic import ConfigDict


# =========================================================================== #
# Enumerations                                                                  #
# =========================================================================== #


class DisruptionType(str, Enum):
    """
    High-level classification of what *caused* a supply-chain disruption.

    Using ``str`` as a mixin means FastAPI serialises the value directly,
    e.g. ``"WEATHER"`` instead of ``{"name": "WEATHER", "value": "WEATHER"}``.
    """

    WEATHER = "WEATHER"
    LABOR = "LABOR"
    GEOPOLITICAL = "GEOPOLITICAL"
    INFRASTRUCTURE = "INFRASTRUCTURE"
    REGULATORY = "REGULATORY"
    DEMAND_SPIKE = "DEMAND_SPIKE"
    UNKNOWN = "UNKNOWN"


class SeverityLevel(str, Enum):
    """
    Qualitative severity band that maps to a numeric 1-10 scale.

    Band boundaries
    ---------------
    LOW      → 1–3   (minor inconvenience, self-resolving)
    MEDIUM   → 4–6   (notable impact, requires monitoring)
    HIGH     → 7–8   (significant disruption, action required)
    CRITICAL → 9–10  (severe disruption, executive escalation)
    """

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    # ── Helper ──────────────────────────────────────────────────────────
    @classmethod
    def from_score(cls, score: float) -> "SeverityLevel":
        """
        Derive the qualitative band from a numeric severity score.

        Parameters
        ----------
        score:
            Float in the range [0, 10].

        Returns
        -------
        SeverityLevel
            The band that contains *score*.

        Raises
        ------
        ValueError
            If *score* is outside [0, 10].
        """
        if not (0 <= score <= 10):
            raise ValueError(f"Severity score must be in [0, 10]; got {score}.")
        if score <= 3:
            return cls.LOW
        if score <= 6:
            return cls.MEDIUM
        if score <= 8:
            return cls.HIGH
        return cls.CRITICAL


class NodeType(str, Enum):
    """
    Category of a supply-chain *node* (vertex in the network graph).

    Nodes are the physical or logical entities that shipments pass through
    on their journey from origin to destination.
    """

    PORT = "PORT"
    WAREHOUSE = "WAREHOUSE"
    ROUTE = "ROUTE"
    CARRIER = "CARRIER"
    DISTRIBUTION_CENTER = "DISTRIBUTION_CENTER"


# =========================================================================== #
# Core domain models                                                            #
# =========================================================================== #


class DisruptionEvent(BaseModel):
    """
    Represents a single detected or predicted supply-chain disruption.

    A ``DisruptionEvent`` is the fundamental unit of intelligence in
    ChainGuard AI.  It is produced by the ingestion pipeline (news feeds,
    weather APIs, government alerts) and consumed by the cascade-analysis
    and recommendation engines.

    Attributes
    ----------
    id : str
        Globally unique identifier for this event (UUID or Firestore doc ID).
    type : DisruptionType
        High-level cause category.
    severity : float
        Numeric severity score in the range [0.0, 10.0].
    affected_regions : List[str]
        ISO 3166-1 alpha-2 country codes or free-text region names,
        e.g. ``["US-TX", "MX-NLE"]``.
    affected_node_ids : List[str]
        IDs of supply-chain nodes directly impacted by this disruption.
    estimated_duration_days : float
        Model-estimated duration of the disruption in calendar days.
        Must be non-negative.
    confidence : float
        Model confidence in the event classification, in [0.0, 1.0].
    summary : str
        Human-readable one-paragraph description suitable for dashboard
        display and email alerts.
    source : str
        Origin of the raw signal, e.g. ``"NewsAPI"``, ``"NWS"``,
        ``"manual"`` (analyst entry).
    timestamp : datetime
        UTC datetime when the disruption was first detected or reported.
    raw_text : Optional[str]
        The unprocessed source text from which this event was extracted.
        Retained for audit/re-processing purposes.
    """

    model_config = ConfigDict(
        populate_by_name=True,
        use_enum_values=True,
    )

    id: str = Field(..., description="Unique disruption event identifier.")
    type: DisruptionType = Field(..., description="Cause category of the disruption.")
    severity: float = Field(
        ...,
        ge=0.0,
        le=10.0,
        description="Numeric severity score in [0.0, 10.0].",
    )
    affected_regions: List[str] = Field(
        default_factory=list,
        description="List of affected region codes or names.",
    )
    affected_node_ids: List[str] = Field(
        default_factory=list,
        description="Supply-chain node IDs directly impacted.",
    )
    estimated_duration_days: float = Field(
        ...,
        ge=0.0,
        description="Estimated disruption duration in calendar days.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Model confidence score in [0.0, 1.0].",
    )
    summary: str = Field(
        ...,
        min_length=1,
        description="Human-readable summary of the disruption event.",
    )
    source: str = Field(
        ...,
        description="Origin system or feed that produced this event.",
    )
    timestamp: datetime = Field(
        ...,
        description="UTC datetime when the disruption was first detected.",
    )
    raw_text: Optional[str] = Field(
        default=None,
        description="Unprocessed source text retained for audit purposes.",
    )

    # ── Derived property ────────────────────────────────────────────────
    @property
    def severity_level(self) -> SeverityLevel:
        """Return the qualitative ``SeverityLevel`` band for this event."""
        return SeverityLevel.from_score(self.severity)


class ShipmentStatus(BaseModel):
    """
    Point-in-time status snapshot for a single shipment.

    Shipments move through a directed graph of supply-chain nodes.  This
    model captures where a shipment currently is, where it is going, and
    any delay information accumulated so far.

    Attributes
    ----------
    id : str
        Unique shipment identifier (e.g. tracking number).
    origin_node_id : str
        ID of the node where the shipment began its journey.
    destination_node_id : str
        ID of the node where the shipment is ultimately headed.
    current_node_id : str
        ID of the node the shipment is currently at or most recently
        passed through.
    cargo_description : str
        Plain-text description of the cargo contents.
    priority : int
        Business priority from 1 (lowest) to 5 (highest / critical).
    estimated_arrival : datetime
        Latest estimated arrival datetime at ``destination_node_id``.
    status : str
        Free-text status string, e.g. ``"IN_TRANSIT"``, ``"DELAYED"``,
        ``"DELIVERED"``, ``"ON_HOLD"``.
    delay_hours : float
        Accumulated delay relative to the original schedule in hours.
        Defaults to 0.0 (on time).
    revenue_value : float
        USD value of the cargo, used for financial risk calculations.
    customer_id : str
        Identifier of the customer who owns this shipment.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., description="Unique shipment / tracking identifier.")
    origin_node_id: str = Field(..., description="Node ID of the shipment origin.")
    destination_node_id: str = Field(
        ..., description="Node ID of the final destination."
    )
    current_node_id: str = Field(
        ..., description="Node ID of the current or last-known location."
    )
    cargo_description: str = Field(
        ..., description="Plain-text description of the cargo."
    )
    priority: int = Field(
        ...,
        ge=1,
        le=5,
        description="Business priority (1 = lowest, 5 = highest).",
    )
    estimated_arrival: datetime = Field(
        ..., description="Estimated arrival datetime at destination."
    )
    status: str = Field(
        ...,
        description="Current shipment status string (e.g. IN_TRANSIT, DELAYED).",
    )
    delay_hours: float = Field(
        default=0.0,
        ge=0.0,
        description="Accumulated delay in hours relative to original schedule.",
    )
    revenue_value: float = Field(
        ...,
        ge=0.0,
        description="USD value of the cargo for financial risk calculations.",
    )
    customer_id: str = Field(
        ..., description="Identifier of the customer who owns this shipment."
    )

    # ── Derived helpers ─────────────────────────────────────────────────
    @property
    def is_delayed(self) -> bool:
        """Return True when the shipment has accumulated any delay."""
        return self.delay_hours > 0.0

    @property
    def is_high_priority(self) -> bool:
        """Return True for shipments with priority 4 or 5."""
        return self.priority >= 4


class CascadeResult(BaseModel):
    """
    Output of the cascade-analysis engine for a single disruption event.

    The cascade engine propagates the initial disruption through the
    supply-chain graph and identifies all transitively affected nodes and
    shipments.

    Attributes
    ----------
    disruption_id : str
        ID of the ``DisruptionEvent`` that triggered this analysis.
    affected_nodes : Dict[str, dict]
        Mapping of *node_id* → arbitrary impact metadata dict produced by
        the engine (e.g. estimated delay, congestion level, rerouting cost).
        Using ``dict`` as the value type preserves flexibility while the
        engine schema evolves.
    total_affected_shipments : int
        Count of shipments whose routes intersect at least one affected node.
    total_revenue_at_risk : float
        Sum of ``ShipmentStatus.revenue_value`` across all affected shipments,
        in USD.
    max_delay_hours : float
        The single worst-case delay (in hours) observed across all affected
        shipments.
    cascade_depth : int
        How many hops through the graph the disruption propagated before
        its impact fell below the significance threshold.
    generated_at : datetime
        UTC datetime when this analysis was produced.
    """

    model_config = ConfigDict(populate_by_name=True)

    disruption_id: str = Field(
        ..., description="ID of the triggering disruption event."
    )
    affected_nodes: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict,
        description="node_id → impact metadata mapping.",
    )
    total_affected_shipments: int = Field(
        ...,
        ge=0,
        description="Count of shipments impacted by the cascade.",
    )
    total_revenue_at_risk: float = Field(
        ...,
        ge=0.0,
        description="Total USD value of cargo at risk.",
    )
    max_delay_hours: float = Field(
        ...,
        ge=0.0,
        description="Worst-case delay in hours across all affected shipments.",
    )
    cascade_depth: int = Field(
        ...,
        ge=0,
        description="Number of graph hops the disruption propagated.",
    )
    generated_at: datetime = Field(
        ..., description="UTC datetime when this analysis was generated."
    )

    # ── Derived property ────────────────────────────────────────────────
    @property
    def affected_node_count(self) -> int:
        """Number of distinct nodes reached by the cascade."""
        return len(self.affected_nodes)


class ResponseRecommendation(BaseModel):
    """
    A single ranked mitigation action recommended by the AI assistant.

    The recommendation engine produces an ordered list of these objects
    for each ``CascadeResult``, allowing operations teams to quickly
    identify the best response to a disruption.

    Attributes
    ----------
    rank : int
        Position in the recommendation list (1 = best / highest value).
    action_type : str
        Category of the recommended action, e.g. ``"REROUTE"``,
        ``"EXPEDITE"``, ``"HOLD"``, ``"SUPPLIER_SWITCH"``,
        ``"INVENTORY_BUFFER"``.
    description : str
        Full natural-language description of the recommended action,
        including *what* to do and *why*.
    estimated_cost_usd : float
        Best-estimate incremental cost of implementing this action in USD.
    estimated_time_savings_hours : float
        Projected time savings (in hours) compared to taking no action.
    confidence : float
        AI confidence in this recommendation, in [0.0, 1.0].
    tradeoffs : str
        Plain-text description of the trade-offs and risks associated with
        this action (e.g. cost vs. speed, reliability vs. flexibility).
    """

    model_config = ConfigDict(populate_by_name=True)

    rank: int = Field(
        ...,
        ge=1,
        description="Recommendation rank (1 = highest priority).",
    )
    action_type: str = Field(
        ...,
        description="Category of the recommended mitigation action.",
    )
    description: str = Field(
        ...,
        min_length=1,
        description="Full natural-language description of the action.",
    )
    estimated_cost_usd: float = Field(
        ...,
        ge=0.0,
        description="Estimated incremental cost in USD.",
    )
    estimated_time_savings_hours: float = Field(
        ...,
        ge=0.0,
        description="Projected time savings in hours versus no action.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="AI confidence score for this recommendation.",
    )
    tradeoffs: str = Field(
        ...,
        description="Plain-text description of trade-offs and associated risks.",
    )


class ImmunityScore(BaseModel):
    """
    Aggregate resilience scorecard for the entire supply-chain network.

    The ``ImmunityScore`` is the headline KPI displayed on the ChainGuard AI
    dashboard.  It is computed periodically by the scoring engine and pushed
    to connected clients via the WebSocket hub.

    Attributes
    ----------
    score : float
        Composite immunity score in [0.0, 100.0] where 100 represents a
        fully resilient, disruption-immune network.
    active_threats : int
        Number of ``DisruptionEvent`` records currently in an active state.
    auto_resolved_today : int
        Count of disruptions automatically mitigated by the system today.
    cascades_prevented : int
        Cumulative count of cascade events that were detected and stopped
        before propagating.
    revenue_protected : float
        Total USD value of cargo successfully protected from disruption
        impact today.
    last_updated : datetime
        UTC datetime when this score was last recomputed.
    """

    model_config = ConfigDict(populate_by_name=True)

    score: float = Field(
        ...,
        ge=0.0,
        le=100.0,
        description="Composite network immunity score in [0.0, 100.0].",
    )
    active_threats: int = Field(
        ...,
        ge=0,
        description="Number of currently active disruption threats.",
    )
    auto_resolved_today: int = Field(
        ...,
        ge=0,
        description="Disruptions automatically resolved today.",
    )
    cascades_prevented: int = Field(
        ...,
        ge=0,
        description="Cascade events stopped before propagating.",
    )
    revenue_protected: float = Field(
        ...,
        ge=0.0,
        description="USD value of cargo protected from disruption today.",
    )
    last_updated: datetime = Field(
        ..., description="UTC datetime when the score was last recomputed."
    )

    # ── Derived properties ──────────────────────────────────────────────
    @property
    def grade(self) -> str:
        """
        Letter grade derived from the numeric ``score``.

        ======  ======
        Score   Grade
        ======  ======
        90–100  A
        75–89   B
        60–74   C
        40–59   D
        0–39    F
        ======  ======
        """
        if self.score >= 90:
            return "A"
        if self.score >= 75:
            return "B"
        if self.score >= 60:
            return "C"
        if self.score >= 40:
            return "D"
        return "F"

    @property
    def is_critical(self) -> bool:
        """Return True when the immunity score has dropped to a critical level."""
        return self.score < 40.0


# =========================================================================== #
# __all__ — explicit public surface                                             #
# =========================================================================== #

__all__ = [
    # Enums
    "DisruptionType",
    "SeverityLevel",
    "NodeType",
    # Models
    "DisruptionEvent",
    "ShipmentStatus",
    "CascadeResult",
    "ResponseRecommendation",
    "ImmunityScore",
]