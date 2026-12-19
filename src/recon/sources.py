"""Load the day's inputs and validate them before any model sees them.

Every rule here fails loudly. An empty file, a missing column, a blank field or a
SKU with no count is an error, never a quiet pass: the most expensive bugs in this
kind of system are the runs where nothing appeared to go wrong.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .models import Count, ErpItem, Movement


class InputError(Exception):
    """The inputs cannot be trusted. The run stops and pages a person."""


ERP_COLUMNS = ["sku", "name", "schedule", "unit", "pack_size", "qty", "snapshot_at"]
COUNT_COLUMNS = ["sku", "qty", "unit", "counted_at"]
MOVEMENT_COLUMNS = ["sku", "qty", "at", "ref"]
KNOWN_UNITS = {"unit", "pack"}


def _read(path: Path, columns: list[str]) -> list[dict[str, str]]:
    if not path.exists():
        raise InputError(f"{path.name}: file is missing")
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise InputError(f"{path.name}: file is empty")
        missing = [c for c in columns if c not in reader.fieldnames]
        if missing:
            raise InputError(f"{path.name}: missing columns {missing}")
        rows = list(reader)
    for i, row in enumerate(rows, start=2):
        blank = [c for c in columns if (row.get(c) or "").strip() == "" and c != "schedule"]
        if blank:
            raise InputError(f"{path.name} line {i}: empty fields {blank}")
    return rows


def _int(value: str, where: str, *, allow_negative: bool = False) -> int:
    try:
        n = int(value)
    except ValueError as e:
        raise InputError(f"{where}: {value!r} is not an integer") from e
    if n < 0 and not allow_negative:
        raise InputError(f"{where}: negative quantity {n}")
    return n


def _ts(value: str, where: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as e:
        raise InputError(f"{where}: {value!r} is not an ISO timestamp") from e


def load_erp(path: Path) -> dict[str, ErpItem]:
    rows = _read(path, ERP_COLUMNS)
    if not rows:
        raise InputError(f"{path.name}: no inventory rows")
    items: dict[str, ErpItem] = {}
    for i, r in enumerate(rows, start=2):
        where = f"{path.name} line {i}"
        sku = r["sku"].strip()
        if sku in items:
            raise InputError(f"{where}: duplicate SKU {sku}")
        if r["unit"] != "unit":
            raise InputError(f"{where}: ERP quantities must be in base units")
        pack = _int(r["pack_size"], where)
        if pack == 0:
            raise InputError(f"{where}: pack_size must be positive")
        items[sku] = ErpItem(
            sku=sku,
            name=r["name"].strip(),
            schedule=(r.get("schedule") or "").strip(),
            unit=r["unit"],
            pack_size=pack,
            qty=_int(r["qty"], where),
            snapshot_at=_ts(r["snapshot_at"], where),
        )
    return items


def load_counts(path: Path, erp: dict[str, ErpItem]) -> dict[str, Count]:
    rows = _read(path, COUNT_COLUMNS)
    counts: dict[str, Count] = {}
    for i, r in enumerate(rows, start=2):
        where = f"{path.name} line {i}"
        sku = r["sku"].strip()
        if sku not in erp:
            raise InputError(f"{where}: SKU {sku} is not in the ERP snapshot")
        if sku in counts:
            raise InputError(f"{where}: SKU {sku} counted twice")
        if r["unit"] not in KNOWN_UNITS:
            raise InputError(f"{where}: unknown unit {r['unit']!r}")
        counts[sku] = Count(
            sku=sku,
            qty=_int(r["qty"], where),
            unit=r["unit"],
            counted_at=_ts(r["counted_at"], where),
        )
    not_counted = sorted(set(erp) - set(counts))
    if not_counted:
        # Missing is a failure, not a pass.
        raise InputError(f"{path.name}: no count for SKUs {not_counted}")
    return counts


def load_movements(path: Path, erp: dict[str, ErpItem]) -> list[Movement]:
    rows = _read(path, MOVEMENT_COLUMNS)
    out = []
    for i, r in enumerate(rows, start=2):
        where = f"{path.name} line {i}"
        sku = r["sku"].strip()
        if sku not in erp:
            raise InputError(f"{where}: SKU {sku} is not in the ERP snapshot")
        out.append(
            Movement(
                sku=sku,
                qty=_int(r["qty"], where, allow_negative=True),
                at=_ts(r["at"], where),
                ref=r["ref"].strip(),
            )
        )
    return out
