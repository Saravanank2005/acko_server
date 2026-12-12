"""B2 flags — every condition flag is computed independently of triage (AMBIG-01):
"computed on every new claim". Rule-set flags (POLICY_INACTIVE, EXCLUSION,
NCB_ADVISORY) are appended by triage when their rule actually matches.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal

from engine import dates

EXCLUDED_FROM_DUPLICATE = ("REJECTED", "AUTO_CLOSED")
TOTAL_LOSS_RATIO = Decimal("0.75")      # strictly MORE than 75% of IDV
HIGH_VALUE_THRESHOLD = Decimal(100000)  # strictly MORE than ₹1,00,000
EARLY_CLAIM_DAYS = 15                   # strictly LESS than 15 days
LATE_INTIMATION_DAYS = 7                # strictly MORE than 7 days
DUPLICATE_WINDOW_DAYS = 3               # within 3 days (absolute, inclusive — AMBIG-03)


def early_claim(policy_start_date: str, incident_date: str) -> bool:
    return dates.days_between(policy_start_date, incident_date) < EARLY_CLAIM_DAYS


def late_intimation(incident_date: str, reported_at: str) -> bool:
    return dates.days_between(incident_date, reported_at) > LATE_INTIMATION_DAYS


def duplicate_suspected(conn: sqlite3.Connection, policy_no: str,
                        incident_date: str, exclude_claim_id: str | None = None) -> bool:
    sql = (f"SELECT COUNT(*) AS n FROM claims WHERE policy_no = ?"
           f" AND status NOT IN ({','.join('?' for _ in EXCLUDED_FROM_DUPLICATE)})"
           f" AND ABS(CAST(julianday(incident_date) - julianday(?) AS INTEGER)) <= ?")
    params = [policy_no, *EXCLUDED_FROM_DUPLICATE, incident_date, DUPLICATE_WINDOW_DAYS]
    if exclude_claim_id:
        sql += " AND claim_id != ?"
        params.append(exclude_claim_id)
    return conn.execute(sql, params).fetchone()["n"] > 0


def total_loss_candidate(claim_type: str, gross_inr: int, idv_inr: int) -> bool:
    return claim_type != "theft" and Decimal(gross_inr) > TOTAL_LOSS_RATIO * Decimal(idv_inr)


def high_value(payable_inr: int) -> bool:
    return Decimal(payable_inr) > HIGH_VALUE_THRESHOLD


def compute_flags(conn: sqlite3.Connection, claim: dict, policy: dict,
                  gross_inr: int, payable_inr: int,
                  zero_dep_exhausted_flag: bool,
                  exclude_claim_id: str | None = None) -> list[str]:
    """Condition flags in B2 table order (deterministic emission)."""
    flags: list[str] = []
    if early_claim(policy["start_date"], claim["incident_date"]):
        flags.append("EARLY_CLAIM")
    if late_intimation(claim["incident_date"], claim["reported_at"]):
        flags.append("LATE_INTIMATION")
    if duplicate_suspected(conn, claim["policy_no"], claim["incident_date"], exclude_claim_id):
        flags.append("DUPLICATE_SUSPECTED")
    if total_loss_candidate(claim["claim_type"], gross_inr, policy["idv_inr"]):
        flags.append("TOTAL_LOSS_CANDIDATE")
    if high_value(payable_inr):
        flags.append("HIGH_VALUE")
    if zero_dep_exhausted_flag:
        flags.append("ZERO_DEP_EXHAUSTED")
    return flags
