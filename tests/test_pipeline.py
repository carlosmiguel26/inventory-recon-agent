"""Tests focus on failure handling: what must stop a run, and what the model must
never be able to decide on its own."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from recon.llm import HeuristicModel
from recon.models import Outcome
from recon.pipeline import run
from recon.sources import InputError

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "sample"
POLICY = ROOT / "config" / "policy.toml"


class ScriptedModel:
    """Returns a fixed answer per SKU, to simulate a model that is wrong or malformed."""

    name = "scripted"

    def __init__(self, answers: dict[str, str], fallback=None) -> None:
        self.answers = answers
        self.fallback = fallback or HeuristicModel()

    def explain(self, prompt: str) -> str:
        sku = json.loads(prompt)["sku"]
        return self.answers.get(sku) or self.fallback.explain(prompt)


@pytest.fixture
def data(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    shutil.copytree(SAMPLE, d)
    return d


def decisions(result):
    return {d.sku: d for d in result.decisions}


def test_sample_run_outcomes(data, tmp_path):
    r = run(data, POLICY, tmp_path / "runs", HeuristicModel())
    by = decisions(r)
    assert r.matched == 2
    assert by["A002"].outcome == Outcome.AUTO_RESOLVED  # packs keyed as units, verified
    assert by["A003"].outcome == Outcome.AUTO_RESOLVED  # shipment after the count, verified
    assert by["A004"].outcome == Outcome.ESCALATED  # small gap, cause not verifiable
    assert by["C201"].outcome == Outcome.REFUSED  # CII: never closed by the agent
    assert by["C201"].route_to == "compliance"


# --- Missing is a failure, not a pass -------------------------------------------------


def test_missing_count_stops_the_run(data, tmp_path):
    counts = data / "warehouse_counts.csv"
    lines = counts.read_text().splitlines()
    counts.write_text("\n".join(l for l in lines if not l.startswith("A005")) + "\n")
    with pytest.raises(InputError, match="no count for SKUs \\['A005'\\]"):
        run(data, POLICY, tmp_path / "runs", HeuristicModel())


def test_empty_counts_file_stops_the_run(data, tmp_path):
    (data / "warehouse_counts.csv").write_text("")
    with pytest.raises(InputError, match="empty"):
        run(data, POLICY, tmp_path / "runs", HeuristicModel())


def test_blank_field_stops_the_run(data, tmp_path):
    counts = data / "warehouse_counts.csv"
    counts.write_text(counts.read_text().replace("A004,139,", "A004,,"))
    with pytest.raises(InputError, match="empty fields"):
        run(data, POLICY, tmp_path / "runs", HeuristicModel())


def test_failed_run_is_still_traced(data, tmp_path):
    (data / "movements.csv").unlink()
    with pytest.raises(InputError):
        run(data, POLICY, tmp_path / "runs", HeuristicModel())
    trace = next((tmp_path / "runs").glob("*/trace.jsonl")).read_text().splitlines()
    assert json.loads(trace[-1])["event"] == "run_failed"


# --- The model never certifies its own work -------------------------------------------


def test_confident_wrong_cause_is_not_closed(data, tmp_path):
    # The model claims "timing" with high confidence, but no movements explain the gap.
    wrong = json.dumps({"cause": "timing", "confidence": 0.99, "rationale": "Trust me."})
    r = run(data, POLICY, tmp_path / "runs", ScriptedModel({"A004": wrong}))
    a004 = decisions(r)["A004"]
    assert a004.outcome == Outcome.ESCALATED
    assert a004.verified is False


def test_malformed_model_output_escalates(data, tmp_path):
    r = run(data, POLICY, tmp_path / "runs", ScriptedModel({"A003": "Looks fine to me!"}))
    a003 = decisions(r)["A003"]
    assert a003.outcome == Outcome.ESCALATED
    assert "model output rejected" in a003.reasons[0]


def test_extra_keys_in_model_output_are_rejected(data, tmp_path):
    sneaky = json.dumps({"cause": "timing", "confidence": 0.9, "rationale": "x", "close": True})
    r = run(data, POLICY, tmp_path / "runs", ScriptedModel({"A003": sneaky}))
    assert decisions(r)["A003"].outcome == Outcome.ESCALATED


def test_verified_cause_on_cii_is_still_refused(data, tmp_path):
    # Even a correct, verified explanation cannot close a CII discrepancy.
    (data / "movements.csv").write_text("sku,qty,at,ref\nC201,2,2026-12-01T05:50:00,RCPT-1\n")
    r = run(data, POLICY, tmp_path / "runs", HeuristicModel())
    c201 = decisions(r)["C201"]
    assert c201.outcome == Outcome.REFUSED


# --- Thresholds are explicit ----------------------------------------------------------


def test_gap_over_threshold_escalates_even_if_verified(data, tmp_path):
    # 300 units keyed as packs-as-units: verified, but above max_units.
    erp = data / "erp_inventory.csv"
    erp.write_text(
        erp.read_text().replace(
            "A002,Cetirizine 10mg tabs,,unit,2,30,", "A002,Cetirizine 10mg tabs,,unit,20,300,"
        )
    )
    r = run(data, POLICY, tmp_path / "runs", HeuristicModel())
    a002 = decisions(r)["A002"]
    assert a002.verified is True
    assert a002.outcome == Outcome.ESCALATED
    assert any("> 20 units" in reason for reason in a002.reasons)


# --- Every output traces back to its inputs -------------------------------------------


def test_trace_links_outputs_to_inputs(data, tmp_path):
    r = run(data, POLICY, tmp_path / "runs", HeuristicModel())
    events = [json.loads(l) for l in (r.run_dir / "trace.jsonl").read_text().splitlines()]
    started = events[0]
    assert started["event"] == "run_started"
    assert set(started["inputs"]) == {"erp_inventory.csv", "warehouse_counts.csv", "movements.csv"}
    assert all(len(h) == 64 for h in started["inputs"].values())
    assert started["logic_version"]
    kinds = {e["event"] for e in events}
    assert {
        "policy_loaded",
        "inputs_valid",
        "model_call",
        "verification",
        "decision",
        "run_finished",
    } <= kinds
    # every decision in the report has a model call and a decision event behind it
    decided = {e["sku"] for e in events if e["event"] == "decision"}
    asked = {e["sku"] for e in events if e["event"] == "model_call"}
    assert decided == asked == {d.sku for d in r.decisions}
