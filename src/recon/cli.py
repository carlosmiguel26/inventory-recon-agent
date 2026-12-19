"""Entry point for scheduled runs.

Exit codes are part of the contract with the scheduler:
  0  run completed, nothing needs a person
  2  run completed, some items were escalated or refused
  1  run failed (bad inputs or an unexpected error): page someone
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .llm import AnthropicModel, HeuristicModel
from .models import Outcome
from .pipeline import run
from .sources import InputError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="recon", description="Daily inventory reconciliation")
    ap.add_argument("data_dir", type=Path, help="folder with the day's CSV exports")
    ap.add_argument("--policy", type=Path, default=Path("config/policy.toml"))
    ap.add_argument("--out", type=Path, default=Path("runs"))
    ap.add_argument("--model", choices=["offline", "anthropic"], default="offline")
    args = ap.parse_args(argv)

    model = AnthropicModel() if args.model == "anthropic" else HeuristicModel()
    try:
        r = run(args.data_dir, args.policy, args.out, model)
    except InputError as e:
        print(f"INPUT ERROR, run stopped: {e}", file=sys.stderr)
        return 1

    esc = r.by_outcome(Outcome.ESCALATED) + r.by_outcome(Outcome.REFUSED)
    print(
        f"run {r.run_id}: {r.matched} matched, "
        f"{len(r.by_outcome(Outcome.AUTO_RESOLVED))} auto-resolved, {len(esc)} need a person"
    )
    for d in esc:
        print(
            f"  [{d.outcome.value}] {d.sku} gap={d.diff:+d} → {d.route_to}: {'; '.join(d.reasons)}"
        )
    print(f"trace: {r.run_dir / 'trace.jsonl'}")
    return 2 if esc else 0


if __name__ == "__main__":
    sys.exit(main())
