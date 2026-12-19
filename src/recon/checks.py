"""Deterministic checks. None of them involves a model.

The model proposes a cause for each discrepancy. These functions decide whether
the data actually supports that cause. A verdict on correctness always comes from
here, never from the model's own confidence.
"""

from __future__ import annotations

from .models import Cause, Count, Discrepancy, ErpItem, Explanation, Movement


def to_base_units(count: Count, item: ErpItem) -> int:
    return count.qty * item.pack_size if count.unit == "pack" else count.qty


def find_discrepancies(
    erp: dict[str, ErpItem], counts: dict[str, Count], movements: list[Movement]
) -> list[Discrepancy]:
    out = []
    for sku, item in sorted(erp.items()):
        count = counts[sku]
        counted = to_base_units(count, item)
        diff = counted - item.qty
        if diff == 0:
            continue
        lo, hi = sorted([count.counted_at, item.snapshot_at])
        between = tuple(m for m in movements if m.sku == sku and lo < m.at <= hi)
        out.append(
            Discrepancy(
                sku=sku,
                name=item.name,
                schedule=item.schedule,
                erp_qty=item.qty,
                counted_qty=counted,
                diff=diff,
                raw_count=count,
                movements_between=between,
            )
        )
    return out


def verify(d: Discrepancy, e: Explanation, item: ErpItem) -> tuple[bool, str]:
    """Return (verified, reason). Only causes with a checkable signature can verify."""
    if e.cause == Cause.TIMING:
        # Movements posted between the count and the ERP snapshot must explain the
        # difference exactly. Counted after the snapshot: the count already reflects
        # them, so they should equal +diff; counted before: -diff.
        moved = sum(m.qty for m in d.movements_between)
        if not d.movements_between:
            return False, "timing proposed, but no movements between count and snapshot"
        expected = d.diff if d.raw_count.counted_at > item.snapshot_at else -d.diff
        if moved == expected:
            return True, f"movements between count and snapshot sum to {moved}, matching the gap"
        return False, f"movements sum to {moved}, gap needs {expected}"

    if e.cause == Cause.UNIT_OF_MEASURE:
        # The count is plausible as packs entered as units (or the reverse).
        raw = d.raw_count.qty
        if d.raw_count.unit == "unit" and raw * item.pack_size == d.erp_qty:
            return True, f"{raw} counted as units equals ERP if they were packs of {item.pack_size}"
        if d.raw_count.unit == "pack" and raw == d.erp_qty:
            return True, f"{raw} counted as packs equals ERP if they were single units"
        return False, "unit-of-measure proposed, but no pack-size conversion explains the gap"

    # data_entry, damage_or_loss and unknown have no deterministic signature here.
    return False, f"cause {e.cause.value!r} cannot be verified automatically"
