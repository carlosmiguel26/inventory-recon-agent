"""Explicit thresholds: what the agent closes alone, what it escalates, what it refuses.

Loaded from config/policy.toml so the rules are versioned and reviewable, and copied
into each run's trace so every decision can be tied to the policy in force.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .models import Decision, Discrepancy, Explanation, Outcome


@dataclass(frozen=True)
class Policy:
    max_units: int
    min_confidence: float
    allowed_causes: frozenset[str]
    always_escalate_schedules: frozenset[str]
    route_default: str
    route_controlled: str

    @classmethod
    def load(cls, path: Path) -> Policy:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls(
            max_units=int(raw["auto_resolve"]["max_units"]),
            min_confidence=float(raw["auto_resolve"]["min_confidence"]),
            allowed_causes=frozenset(raw["auto_resolve"]["allowed_causes"]),
            always_escalate_schedules=frozenset(raw["refuse"]["always_escalate_schedules"]),
            route_default=raw["routing"]["default"],
            route_controlled=raw["routing"]["controlled_substances"],
        )

    def as_dict(self) -> dict:
        return {
            "max_units": self.max_units,
            "min_confidence": self.min_confidence,
            "allowed_causes": sorted(self.allowed_causes),
            "always_escalate_schedules": sorted(self.always_escalate_schedules),
        }

    def route(self, d: Discrepancy) -> str:
        return self.route_controlled if d.schedule else self.route_default

    def decide(
        self,
        d: Discrepancy,
        e: Explanation | None,
        verified: bool,
        verify_reason: str,
        model_error: str | None = None,
    ) -> Decision:
        dec = Decision(sku=d.sku, outcome=Outcome.ESCALATED, diff=d.diff, route_to=self.route(d))
        if e is not None:
            dec.cause, dec.confidence, dec.verified = e.cause.value, e.confidence, verified

        if model_error:
            dec.reasons.append(f"model output rejected: {model_error}")
            return dec

        if d.schedule in self.always_escalate_schedules:
            dec.outcome = Outcome.REFUSED
            dec.reasons.append(f"schedule {d.schedule}: policy forbids automatic closure")
            if verify_reason:
                dec.reasons.append(f"context for reviewer: {verify_reason}")
            return dec

        blockers = []
        if not verified:
            blockers.append(verify_reason)
        if e.cause.value not in self.allowed_causes:
            blockers.append(f"cause {e.cause.value!r} is not auto-closable")
        if e.confidence < self.min_confidence:
            blockers.append(f"confidence {e.confidence:.2f} < {self.min_confidence}")
        if abs(d.diff) > self.max_units:
            blockers.append(f"|gap| {abs(d.diff)} > {self.max_units} units")

        if blockers:
            dec.reasons.extend(blockers)
            return dec

        dec.outcome = Outcome.AUTO_RESOLVED
        dec.route_to = None
        dec.reasons.append(verify_reason)
        return dec
