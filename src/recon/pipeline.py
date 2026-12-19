"""One unattended run: validate inputs, find gaps, ask the model, check its answer,
apply the policy, deliver the report and the escalations.

The model sits in the middle and never certifies its own work:

    inputs ─► validate (deterministic) ─► model proposes cause ─► verify (deterministic)
           ─► policy thresholds ─► matched / auto-resolved / escalated / refused
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import LOGIC_VERSION
from .checks import find_discrepancies, verify
from .llm import Model, ModelOutputError, build_prompt, parse_explanation
from .models import Decision, Outcome
from .policy import Policy
from .sources import load_counts, load_erp, load_movements
from .trace import Trace, sha256_file

INPUT_FILES = ("erp_inventory.csv", "warehouse_counts.csv", "movements.csv")


@dataclass
class RunResult:
    run_id: str
    run_dir: Path
    decisions: list[Decision]
    matched: int

    def by_outcome(self, outcome: Outcome) -> list[Decision]:
        return [d for d in self.decisions if d.outcome == outcome]


def run(data_dir: Path, policy_path: Path, out_dir: Path, model: Model) -> RunResult:
    trace = Trace(out_dir)
    try:
        inputs = {name: data_dir / name for name in INPUT_FILES}
        trace.event(
            "run_started",
            logic_version=LOGIC_VERSION,
            model=model.name,
            inputs={n: sha256_file(p) if p.exists() else None for n, p in inputs.items()},
        )
        policy = Policy.load(policy_path)
        trace.event(
            "policy_loaded", policy=policy.as_dict(), policy_sha256=sha256_file(policy_path)
        )

        # 1. Deterministic input validation. Raises InputError and stops the run.
        erp = load_erp(inputs["erp_inventory.csv"])
        counts = load_counts(inputs["warehouse_counts.csv"], erp)
        movements = load_movements(inputs["movements.csv"], erp)
        trace.event("inputs_valid", skus=len(erp), counts=len(counts), movements=len(movements))

        gaps = find_discrepancies(erp, counts, movements)
        matched = len(erp) - len(gaps)
        trace.event("discrepancies_found", matched=matched, gaps=[g.sku for g in gaps])

        decisions: list[Decision] = []
        for d in gaps:
            item = erp[d.sku]
            prompt = build_prompt(d, item.pack_size)
            raw = model.explain(prompt)
            trace.event("model_call", sku=d.sku, model=model.name, prompt=prompt, output=raw)

            # 2. Validate the model's output shape. A malformed answer escalates.
            try:
                explanation = parse_explanation(raw)
            except ModelOutputError as err:
                dec = policy.decide(d, None, False, "", model_error=str(err))
                trace.event("decision", **dec.to_dict())
                decisions.append(dec)
                continue

            # 3. Deterministic verification of the proposed cause.
            ok, reason = verify(d, explanation, item)
            trace.event(
                "verification", sku=d.sku, cause=explanation.cause.value, verified=ok, reason=reason
            )

            # 4. Explicit thresholds decide the outcome.
            dec = policy.decide(d, explanation, ok, reason)
            trace.event("decision", **dec.to_dict())
            decisions.append(dec)

        result = RunResult(trace.run_id, trace.dir, decisions, matched)
        _deliver(trace, result)
        trace.event("run_finished", status="ok")
        return result
    except Exception as exc:
        trace.event("run_failed", error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        trace.close()


def _deliver(trace: Trace, r: RunResult) -> None:
    """Write the report and the escalation queue. Clean cases produce no noise."""
    escalations = [
        d.to_dict() for d in r.decisions if d.outcome in (Outcome.ESCALATED, Outcome.REFUSED)
    ]
    trace.write_json("escalations.json", {"run_id": r.run_id, "items": escalations})
    trace.write_json(
        "report.json",
        {
            "run_id": r.run_id,
            "logic_version": LOGIC_VERSION,
            "matched": r.matched,
            "auto_resolved": [d.to_dict() for d in r.by_outcome(Outcome.AUTO_RESOLVED)],
            "escalated": len(r.by_outcome(Outcome.ESCALATED)),
            "refused": len(r.by_outcome(Outcome.REFUSED)),
        },
    )
