"""Depreciation rates, metal age bands, and zero-dep eligibility (M-4, M-5).

Money math uses Decimal with ROUND_HALF_UP applied ONCE at the end of payout
assembly (business-rules.md C-5) — never per line, never banker's rounding.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal, ROUND_HALF_UP

# AGE-1 metal bands: (upper bound inclusive, rate); beyond the last bound → 0.40.
METAL_BANDS = [(6, "0.00"), (12, "0.05"), (24, "0.10"), (36, "0.15"), (48, "0.25"), (60, "0.35")]
METAL_TOP_RATE = Decimal("0.40")

PART_RATES: dict[str, Decimal] = {
    "plastic": Decimal("0.50"),
    "rubber": Decimal("0.50"),
    "fibreglass": Decimal("0.30"),
    "glass": Decimal("0.00"),
    "paint": Decimal("0.25"),
    "labour": Decimal("0.00"),
}

UNKNOWN_PART_RATE = Decimal("0.50")  # AMBIG-10 interim: conservative + reason note

APPROVED_STATUSES = ("FAST_TRACK_APPROVED", "APPROVED", "SETTLED")  # M-5 definition


def metal_rate(age_months: int) -> Decimal:
    for upper, rate in METAL_BANDS:
        if age_months <= upper:
            return Decimal(rate)
    return METAL_TOP_RATE


def line_rate(part_type: str, age_months: int) -> Decimal:
    """Rate for one estimate line. `total` lines carry no line depreciation
    (they appear on theft claims where PAY-1 ignores lines anyway — AMBIG-10)."""
    if part_type == "metal":
        return metal_rate(age_months)
    if part_type == "total":
        return Decimal("0.00")
    return PART_RATES.get(part_type, UNKNOWN_PART_RATE)


def depreciate(amount_inr: int, rate: Decimal) -> Decimal:
    return Decimal(amount_inr) * (Decimal("1") - rate)


def approved_claim_count(conn: sqlite3.Connection, policy_no: str,
                         start_date: str, end_date: str,
                         exclude_claim_id: str | None = None) -> int:
    """M-5: approved claims in this policy year (DEP-4), excluding the claim
    being triaged. Only approved statuses consume the 2-claim allowance."""
    placeholders = ",".join("?" for _ in APPROVED_STATUSES)
    sql = (f"SELECT COUNT(*) AS n FROM claims WHERE policy_no = ?"
           f" AND status IN ({placeholders})"
           f" AND incident_date >= ? AND incident_date <= ?")
    params: list = [policy_no, *APPROVED_STATUSES, start_date, end_date]
    if exclude_claim_id:
        sql += " AND claim_id != ?"
        params.append(exclude_claim_id)
    return conn.execute(sql, params).fetchone()["n"]


def zero_dep_applies(zero_dep_addon: bool, approved_count: int) -> bool:
    """M-5: add-on waives depreciation only for the first 2 approved claims."""
    return bool(zero_dep_addon) and approved_count < 2


def zero_dep_exhausted(zero_dep_addon: bool, approved_count: int) -> bool:
    """FLG-6: the add-on exists but the allowance is used up."""
    return bool(zero_dep_addon) and approved_count >= 2


def round_rupee(value: Decimal) -> int:
    """Half-up to the nearest rupee — the ONLY rounding point in the payout path."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def ncb_stake_inr(ncb_percent: int, base_od_premium_inr: int) -> int:
    """M-9: NCB at stake = ncb_percent × base_od_premium, rounded to nearest rupee."""
    return round_rupee(Decimal(ncb_percent) * Decimal(base_od_premium_inr) / Decimal(100))
