"""B3 triage — R1..R8, FIRST MATCH WINS, evaluated in strict numeric order.

Each rule returns a decision or None; the first decision wins. Payout overrides
(R1/R2 → 0) and rule-set flags are applied here. Every decision carries a
human-readable reason for the ops explainability panel.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal

from engine import dates

FAST_TRACK_LIMIT = Decimal(25000)  # "₹25,000 or less" → inclusive

EXCLUSION_CAUSES = {"mechanical_breakdown", "electrical_breakdown", "wear_and_tear"}  # AMBIG-13


def policy_active(policy: dict, incident_date: str) -> bool:
    """M-7, both bounds inclusive."""
    return policy["start_date"] <= incident_date <= policy["end_date"]


def exclusion_applies(declarations: dict) -> bool:
    """M-6 keyed off declarations only — never off claim_type (seed CL-0106 is
    a payable flood claim with cause "collision")."""
    if not declarations.get("driver_had_valid_licence", True):
        return True
    if declarations.get("alcohol_involved", False):
        return True
    if declarations.get("commercial_use", False):
        return True
    return declarations.get("cause") in EXCLUSION_CAUSES


def triage(claim: dict, policy: dict, garage_network: bool,
           missing: list[str], flags: list[str], payable_inr: int,
           ncb_stake: int) -> dict:
    """Returns {status, flags, payable_inr, rule, reason}."""
    payouts = Decimal(payable_inr)
    working_flags = list(flags)
    declarations = claim.get("declarations") or {}

    # R1 — policy inactive (M-7)
    if not policy_active(policy, claim["incident_date"]):
        working_flags.append("POLICY_INACTIVE")
        return _decision("REJECT_RECOMMENDED", working_flags, 0, "R1",
                         f"R1: policy {policy['policy_no']} not active on incident date "
                         f"(cover {policy['start_date']} to {policy['end_date']}) → reject recommended")

    # R2 — any exclusion (M-6)
    if exclusion_applies(declarations):
        cause = declarations.get("cause")
        why = "cause: " + str(cause) if cause in EXCLUSION_CAUSES else "declaration(s) breached"
        working_flags.append("EXCLUSION")
        return _decision("REJECT_RECOMMENDED", working_flags, 0, "R2",
                         f"R2: exclusion applies ({why}) → reject recommended")

    # R3 — any required document missing
    if missing:
        return _decision("DOCS_PENDING", working_flags, payable_inr, "R3",
                         f"R3: missing documents ({', '.join(missing)}) → awaiting documents")

    # R4 — theft, total-loss candidate, or high value
    if claim.get("claim_type") == "theft":
        return _decision("SENIOR_REVIEW", working_flags, payable_inr, "R4",
                         f"R4: theft claim → senior review")
    if "TOTAL_LOSS_CANDIDATE" in working_flags:
        return _decision("SENIOR_REVIEW", working_flags, payable_inr, "R4",
                         "R4: gross estimate above 75% of IDV → senior review")
    if "HIGH_VALUE" in working_flags:
        return _decision("SENIOR_REVIEW", working_flags, payable_inr, "R4",
                         f"R4: estimated payout ₹{payable_inr:,} above ₹1,00,000 → senior review")

    # R5 — early claim, late intimation, duplicate suspected
    r5_flags = [f for f in ("EARLY_CLAIM", "LATE_INTIMATION", "DUPLICATE_SUSPECTED") if f in working_flags]
    if r5_flags:
        return _decision("MANUAL_REVIEW", working_flags, payable_inr, "R5",
                         f"R5: {', '.join(r5_flags)} → manual review")

    # R6 — NCB advisory (beats fast-track: PC-7)
    stake = Decimal(ncb_stake)
    if stake > 0 and payouts < stake:
        working_flags.append("NCB_ADVISORY")
        return _decision("CUSTOMER_CONFIRMATION_PENDING", working_flags, payable_inr, "R6",
                         f"R6: payout ₹{payable_inr:,} is less than NCB at stake ₹{ncb_stake:,} "
                         f"→ customer decides")

    # R7 — fast track
    if payouts <= FAST_TRACK_LIMIT and garage_network:
        return _decision("FAST_TRACK_APPROVED", working_flags, payable_inr, "R7",
                         f"R7: payout ₹{payable_inr:,} ≤ ₹25,000, network garage → fast track")

    # R8 — catch-all
    reason = (f"R8: payout ₹{payable_inr:,} above ₹25,000" if payouts > FAST_TRACK_LIMIT
              else "R8: no fast-track condition met") + " → manual review"
    return _decision("MANUAL_REVIEW", working_flags, payable_inr, "R8", reason)


def _decision(status: str, flags: list[str], payable: int, rule: str, reason: str) -> dict:
    return {"status": status, "flags": flags, "payable_inr": int(payable),
            "rule": rule, "reason": reason}
