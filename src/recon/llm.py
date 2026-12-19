"""The model step: propose a cause for each discrepancy.

The model only reads the discrepancy and returns a hypothesis as strict JSON. Its
output is validated before use: anything that is not exactly the expected shape is
treated as a failure for that item and escalated, never as "probably fine".
"""

from __future__ import annotations

import json
import os
from typing import Protocol

from .models import Cause, Discrepancy, Explanation


class ModelOutputError(Exception):
    """The model answered, but not in a shape we can trust."""


SYSTEM_PROMPT = """You reconcile pharmacy inventory. For one SKU you get the ERP quantity,
the physical count (with its unit), the pack size, and any stock movements posted between
the count and the ERP snapshot.

Propose the most likely cause of the gap. Answer with JSON only, no prose:
{"cause": one of ["timing", "unit_of_measure", "data_entry", "damage_or_loss", "unknown"],
 "confidence": number between 0 and 1,
 "rationale": one short sentence}

If the data does not support a cause, answer "unknown". Do not guess."""


def build_prompt(d: Discrepancy, pack_size: int) -> str:
    movements = [{"qty": m.qty, "at": m.at.isoformat(), "ref": m.ref} for m in d.movements_between]
    return json.dumps(
        {
            "sku": d.sku,
            "name": d.name,
            "erp_qty_base_units": d.erp_qty,
            "count": {
                "qty": d.raw_count.qty,
                "unit": d.raw_count.unit,
                "counted_at": d.raw_count.counted_at.isoformat(),
            },
            "pack_size": pack_size,
            "gap_base_units": d.diff,
            "movements_between_count_and_snapshot": movements,
        }
    )


def parse_explanation(text: str) -> Explanation:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ModelOutputError(f"not JSON: {text[:80]!r}") from e
    if not isinstance(data, dict) or set(data) != {"cause", "confidence", "rationale"}:
        raise ModelOutputError(
            f"unexpected keys: {sorted(data) if isinstance(data, dict) else type(data).__name__}"
        )
    try:
        cause = Cause(data["cause"])
    except ValueError as e:
        raise ModelOutputError(f"unknown cause {data['cause']!r}") from e
    conf = data["confidence"]
    if not isinstance(conf, (int, float)) or isinstance(conf, bool) or not 0 <= conf <= 1:
        raise ModelOutputError(f"confidence out of range: {conf!r}")
    if not isinstance(data["rationale"], str) or not data["rationale"].strip():
        raise ModelOutputError("empty rationale")
    return Explanation(cause=cause, confidence=float(conf), rationale=data["rationale"].strip())


class Model(Protocol):
    name: str

    def explain(self, prompt: str) -> str: ...


class HeuristicModel:
    """Offline stand-in used in tests and CI, so the pipeline runs without an API key.

    It deliberately reasons from the prompt alone, like a real model would, and can
    be wrong: the deterministic checks downstream are what keep it honest.
    """

    name = "heuristic-offline"

    def explain(self, prompt: str) -> str:
        p = json.loads(prompt)
        gap = p["gap_base_units"]
        moved = sum(m["qty"] for m in p["movements_between_count_and_snapshot"])
        if moved and abs(moved) == abs(gap):
            return json.dumps(
                {
                    "cause": "timing",
                    "confidence": 0.9,
                    "rationale": "Posted movements match the gap.",
                }
            )
        if (
            p["count"]["unit"] == "unit"
            and p["count"]["qty"] * p["pack_size"] == p["erp_qty_base_units"]
        ):
            return json.dumps(
                {
                    "cause": "unit_of_measure",
                    "confidence": 0.85,
                    "rationale": "Count looks like packs recorded as units.",
                }
            )
        if abs(gap) <= 2:
            return json.dumps(
                {
                    "cause": "data_entry",
                    "confidence": 0.6,
                    "rationale": "Small gap, likely a keying error.",
                }
            )
        return json.dumps(
            {"cause": "unknown", "confidence": 0.3, "rationale": "No pattern explains the gap."}
        )


class AnthropicModel:
    """Claude via the Anthropic API. Requires `pip install .[anthropic]` and ANTHROPIC_API_KEY."""

    def __init__(self, model: str | None = None) -> None:
        import anthropic  # optional dependency

        self.client = anthropic.Anthropic()
        self.name = model or os.environ.get("RECON_MODEL", "claude-sonnet-5-5")

    def explain(self, prompt: str) -> str:
        msg = self.client.messages.create(
            model=self.name,
            max_tokens=300,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(b.text for b in msg.content if b.type == "text").strip()
