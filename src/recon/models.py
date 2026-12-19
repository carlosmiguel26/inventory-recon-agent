from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum


class Cause(str, Enum):
    TIMING = "timing"
    UNIT_OF_MEASURE = "unit_of_measure"
    DATA_ENTRY = "data_entry"
    DAMAGE_OR_LOSS = "damage_or_loss"
    UNKNOWN = "unknown"


class Outcome(str, Enum):
    MATCHED = "matched"  # no discrepancy, completes silently
    AUTO_RESOLVED = "auto_resolved"  # discrepancy explained and verified, closed by the agent
    ESCALATED = "escalated"  # needs a person, sent with context
    REFUSED = "refused"  # the policy forbids the agent from deciding


@dataclass(frozen=True)
class ErpItem:
    sku: str
    name: str
    schedule: str  # e.g. "CII", "CIV", "" for non-controlled
    unit: str
    pack_size: int  # base units per pack
    qty: int  # in base units
    snapshot_at: datetime


@dataclass(frozen=True)
class Count:
    sku: str
    qty: int  # as counted, in `unit`
    unit: str  # "unit" or "pack"
    counted_at: datetime


@dataclass(frozen=True)
class Movement:
    sku: str
    qty: int  # signed, base units: receipts positive, shipments negative
    at: datetime
    ref: str


@dataclass(frozen=True)
class Discrepancy:
    sku: str
    name: str
    schedule: str
    erp_qty: int
    counted_qty: int  # normalised to base units
    diff: int  # counted - erp
    raw_count: Count
    movements_between: tuple[Movement, ...]  # between the count and the ERP snapshot


@dataclass
class Explanation:
    """What the model proposes. It is a hypothesis, never a verdict."""

    cause: Cause
    confidence: float
    rationale: str


@dataclass
class Decision:
    sku: str
    outcome: Outcome
    diff: int
    cause: str | None = None
    confidence: float | None = None
    verified: bool | None = None
    reasons: list[str] = field(default_factory=list)
    route_to: str | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["outcome"] = self.outcome.value
        return d
