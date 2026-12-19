"""Per-run trace: every input, prompt, model answer, check and decision, as JSONL.

A run is identified by its run id, the SHA-256 of each input file and the logic
version. Given those, any number in a report can be traced back to the records,
the rules and the model output that produced it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Trace:
    def __init__(self, out_dir: Path) -> None:
        self.run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        self.dir = out_dir / self.run_id
        self.dir.mkdir(parents=True, exist_ok=False)
        self._f = (self.dir / "trace.jsonl").open("a", encoding="utf-8")

    def event(self, kind: str, **data) -> None:
        rec = {"ts": datetime.now(UTC).isoformat(), "run_id": self.run_id, "event": kind, **data}
        self._f.write(json.dumps(rec, default=str) + "\n")
        self._f.flush()

    def write_json(self, name: str, payload: dict) -> Path:
        p = self.dir / name
        p.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return p

    def close(self) -> None:
        self._f.close()
