"""Engine boundary tests — where hidden claims are won or lost.

Mirrors business-rules.md: every operator boundary, the metal band table,
golden practice payouts, SLA thresholds on seed data, and the 7/7 practice
parity (an in-process replica of check_practice.py's exact comparison).
"""
import json
from pathlib import Path

import pytest

import db
import seed as seeding
from engine import dates, depreciation as dep, documents, flags, payout, triage

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    db.init_schema(c)
    seeding.reset_database(c)
    yield c
    c.close()


# ---------- AGE-1: full-month vehicle age ----------

@pytest.mark.parametrize("reg,incident,expected", [
    ("2026-05-20", "2026-11-20", 6),    # MP-1003: exactly 6 → 0% band
    ("2026-05-20", "2026-12-19", 6),    # day not reached
    ("2026-05-20", "2026-12-20", 7),    # day reached → 5% band
    ("2023-01-05", "2026-11-20", 46),   # PC-4: 46 months → 25%
    ("2026-01-31", "2026-02-28", 0),    # AMBIG-09: month-end registration
    ("2024-02-29", "2025-02-28", 11),   # leap-day registration
    ("2021-03-15", "2026-06-03", 62),   # MP-1002 CL-0103: > 60 → 40%
])
def test_age_full_months(reg, incident, expected):
    assert dates.age_full_months(reg, incident) == expected


# ---------- metal depreciation bands (M-4 table edges) ----------

@pytest.mark.parametrize("months,rate", [
    (0, "0.00"), (6, "0.00"), (7, "0.05"), (12, "0.05"), (13, "0.10"),
    (24, "0.10"), (25, "0.15"), (36, "0.15"), (37, "0.25"), (48, "0.25"),
    (49, "0.35"), (60, "0.35"), (61, "0.40"), (120, "0.40"),
])
def test_metal_bands(months, rate):
    assert dep.metal_rate(months) == dep.Decimal(rate)


def test_part_rates():
    assert dep.line_rate("plastic", 0) == dep.Decimal("0.50")
    assert dep.line_rate("rubber", 0) == dep.Decimal("0.50")      # unobserved in data
    assert dep.line_rate("fibreglass", 0) == dep.Decimal("0.30")  # unobserved in data
    assert dep.line_rate("glass", 0) == dep.Decimal("0.00")
    assert dep.line_rate("paint", 0) == dep.Decimal("0.25")
    assert dep.line_rate("labour", 0) == dep.Decimal("0.00")
    assert dep.line_rate("total", 0) == dep.Decimal("0.00")       # AMBIG-10
    assert dep.line_rate("wood", 0) == dep.Decimal("0.50")        # unknown → conservative


# ---------- PAY-1 golden values (practice arithmetic) ----------

def _pay(conn, claim_id):
    claim = next(c for c in json.load(open(DATA / "practice_claims.json"))["claims"]
                 if c["claim_id"] == claim_id)
    policy = dict(conn.execute("SELECT * FROM policies WHERE policy_no = ?",
                               (claim["policy_no"],)).fetchone())
    age = dates.age_full_months(policy["first_registration_date"], claim["incident_date"])
    approved = dep.approved_claim_count(conn, policy["policy_no"], policy["start_date"],
                                        policy["end_date"])
    zero_dep = dep.zero_dep_applies(bool(policy["zero_dep_addon"]), approved)
    return payout.compute_payout(claim, policy, claim.get("estimate") or [], age, zero_dep)


def test_payout_pc1(conn):
    assert _pay(conn, "PC-1")["payable_inr"] == 6750


def test_payout_pc4(conn):
    assert _pay(conn, "PC-4")["payable_inr"] == 34500


def test_payout_pc5_theft_ignores_lines(conn):
    assert _pay(conn, "PC-5")["payable_inr"] == 399000


def test_payout_pc7(conn):
    assert _pay(conn, "PC-7")["payable_inr"] == 3300


def test_payout_pc3_zero_dep(conn):
    # MP-1003 has zero-dep and 0 approved claims → no depreciation at all
    assert _pay(conn, "PC-3")["payable_inr"] == 9000


def test_payout_empty_estimate_clamps_to_zero(conn):
    claim = {"claim_type": "accident", "incident_date": "2026-12-01",
             "reported_at": "2026-12-01T10:00:00", "policy_no": "MP-1006",
             "garage_id": "G-01", "declarations": {}}
    policy = dict(conn.execute("SELECT * FROM policies WHERE policy_no='MP-1006'").fetchone())
    out = payout.compute_payout(claim, policy, [], 12, False)
    assert out["payable_inr"] == 0


def test_payout_clamps_to_idv(conn):
    claim = {"claim_type": "accident", "incident_date": "2026-12-01",
             "reported_at": "2026-12-01T10:00:00", "policy_no": "MP-1009",
             "garage_id": "G-09", "declarations": {}}
    policy = dict(conn.execute("SELECT * FROM policies WHERE policy_no='MP-1009'").fetchone())
    lines = [{"item": "everything", "part_type": "metal", "amount_inr": 500000}]
    out = payout.compute_payout(claim, policy, lines, 10, False)
    assert out["payable_inr"] == policy["idv_inr"]  # 180000


# ---------- flag boundaries (strict vs inclusive operators) ----------

def test_early_claim_day14_flags_day15_does_not(conn):
    # MP-1007 starts 2026-11-30 → day 14 flags, day 15 does not
    assert flags.early_claim("2026-11-30", "2026-12-14") is True
    assert flags.early_claim("2026-11-30", "2026-12-15") is False


def test_late_intimation_7_vs_8_days():
    assert flags.late_intimation("2026-12-01", "2026-12-08T23:00:00") is False  # exactly 7
    assert flags.late_intimation("2026-12-01", "2026-12-09T00:00:00") is True   # 8


def test_duplicate_window_3_vs_5_days(conn):
    # Seed CL-0114 (MP-1004, incident 2026-11-25, DOCS_PENDING counts)
    assert flags.duplicate_suspected(conn, "MP-1004", "2026-11-28") is True   # Δ3
    assert flags.duplicate_suspected(conn, "MP-1004", "2026-11-20") is False  # Δ5 (PC-4 trap)
    assert flags.duplicate_suspected(conn, "MP-1004", "2026-11-22") is True   # Δ3 other side


def test_duplicate_ignores_rejected_and_autoclosed(conn):
    # CL-0105 on MP-1012 is REJECTED → a nearby incident must not flag
    assert flags.duplicate_suspected(conn, "MP-1012", "2026-10-21") is False


def test_total_loss_strictly_more_than_75pct(conn):
    assert flags.total_loss_candidate("accident", 135001, 180000) is True   # just above 75%
    assert flags.total_loss_candidate("accident", 135000, 180000) is False  # exactly 75% → NO flag
    assert flags.total_loss_candidate("accident", 134999, 180000) is False
    assert flags.total_loss_candidate("theft", 500000, 180000) is False     # never for theft


def test_high_value_strictly_more_than_1lakh():
    assert flags.high_value(100000) is False
    assert flags.high_value(100001) is True


def test_zero_dep_exhaustion_mp1008(conn):
    approved = dep.approved_claim_count(conn, "MP-1008", "2025-12-20", "2026-12-19")
    assert approved == 2  # CL-0101 + CL-0102, both SETTLED
    assert dep.zero_dep_exhausted(True, approved) is True
    assert dep.zero_dep_applies(True, approved) is False


def test_ncb_stake_rounding():
    assert dep.ncb_stake_inr(45, 8500) == 3825     # PC-7
    assert dep.ncb_stake_inr(35, 9000) == 3150
    assert dep.ncb_stake_inr(0, 22000) == 0        # advisory can never fire


# ---------- B1 documents ----------

def test_missing_documents_exact():
    assert documents.missing_documents("accident", ["RC", "PHOTOS"]) == \
        ["DRIVING_LICENCE", "REPAIR_ESTIMATE"]
    assert documents.missing_documents("theft", ["RC", "DRIVING_LICENCE", "FIR", "BOTH_KEYS"]) == []
    assert documents.missing_documents("glass", ["RC", "PHOTOS", "REPAIR_ESTIMATE", "FIR"]) == []  # extras ignored
    assert documents.missing_documents("accident", []) == \
        ["RC", "DRIVING_LICENCE", "REPAIR_ESTIMATE", "PHOTOS"]


# ---------- R1–R8 precedence ----------

POLICY = {"policy_no": "MP-X", "start_date": "2026-01-01", "end_date": "2026-12-31",
          "idv_inr": 500000}
CLAIM = {"claim_id": "C1", "policy_no": "MP-X", "claim_type": "accident",
         "incident_date": "2026-06-01", "reported_at": "2026-06-01T10:00:00",
         "declarations": {"driver_had_valid_licence": True, "alcohol_involved": False,
                          "commercial_use": False, "cause": "collision"}}


def _t(claim, missing=None, flaglist=None, payable=6750, stake=0, network=True, policy=POLICY):
    return triage.triage(claim, policy, network, missing or [], flaglist or [],
                         payable, stake)["status"]


def test_r1_policy_inactive():
    assert _t(CLAIM, policy={**POLICY, "end_date": "2026-05-31"}) == "REJECT_RECOMMENDED"


def test_r2_exclusion_beats_r3_missing_docs():
    bad = {**CLAIM, "declarations": {**CLAIM["declarations"], "cause": "mechanical_breakdown"}}
    assert _t(bad, missing=["RC"]) == "REJECT_RECOMMENDED"


def test_r3_beats_r7():
    assert _t(CLAIM, missing=["REPAIR_ESTIMATE"]) == "DOCS_PENDING"


def test_r4_theft_beats_r5_late():
    theft = {**CLAIM, "claim_type": "theft", "reported_at": "2026-06-20T10:00:00"}
    assert _t(theft) == "SENIOR_REVIEW"


def test_r5_beats_r7():
    late = {**CLAIM, "reported_at": "2026-06-20T10:00:00"}
    assert _t(late, flaglist=["LATE_INTIMATION"]) == "MANUAL_REVIEW"


def test_r6_beats_r7():
    assert _t(CLAIM, payable=3300, stake=3825) == "CUSTOMER_CONFIRMATION_PENDING"


def test_r6_exact_stake_does_not_fire():
    assert _t(CLAIM, payable=3825, stake=3825) == "FAST_TRACK_APPROVED"


def test_r7_at_25000_inclusive():
    assert _t(CLAIM, payable=25000) == "FAST_TRACK_APPROVED"
    assert _t(CLAIM, payable=25001) == "MANUAL_REVIEW"


def test_r7_requires_network():
    assert _t(CLAIM, payable=5000, network=False) == "MANUAL_REVIEW"  # G-02 case


def test_zero_payout_fast_track_when_no_advisory():
    # Literal R7: ₹0 ≤ ₹25,000 at a network garage (AMBIG-06 interim: literal)
    assert _t(CLAIM, payable=0, stake=0) == "FAST_TRACK_APPROVED"


# ---------- SLA on seed data (B5) ----------

def test_sla_seed_run(conn):
    from engine import sla
    actions = sla.run_sla(conn, "2026-12-12T18:00:00")
    assert actions == [
        {"claim_id": "CL-0111", "action": "REMINDER_SENT"},
        {"claim_id": "CL-0113", "action": "AUTO_CLOSED"},
        {"claim_id": "CL-0115", "action": "SLA_BREACH"},
    ]


def test_sla_dead_zone_and_no_refire(conn):
    from engine import sla
    sla.run_sla(conn, "2026-12-12T18:00:00")
    # second identical run: CL-0111's clock re-anchored at now → no reminder;
    # CL-0113 already closed; CL-0115 still stale → S3 fires again (AMBIG-08 literal)
    actions = sla.run_sla(conn, "2026-12-12T18:00:00")
    assert [a["action"] for a in actions] == ["SLA_BREACH"]
    # dead zone: CL-0114 (3 reminders, 11 days) never acts
    row = conn.execute("SELECT status, reminders_sent FROM claims WHERE claim_id='CL-0114'").fetchone()
    assert row["status"] == "DOCS_PENDING" and row["reminders_sent"] == 3


# ---------- practice parity: in-process replica of check_practice.py ----------

FIELDS = ["status", "flags", "estimated_payable_inr", "missing_documents", "notifications"]
SORTED_FIELDS = {"flags", "missing_documents"}


def _same(field, got, want):
    if field == "estimated_payable_inr":
        return abs(int(got) - int(want)) <= 1
    if field in SORTED_FIELDS:
        return sorted(got or []) == sorted(want or [])
    return got == want


def test_practice_parity_7_of_7(conn):
    from engine.pipeline import process_new_claim
    practice = {c["claim_id"]: c for c in json.load(open(DATA / "practice_claims.json"))["claims"]}
    expected = json.load(open(DATA / "practice_expected.json"))["expected"]
    for exp in expected:
        seeding.reset_database(conn)
        got = process_new_claim(conn, practice[exp["claim_id"]])
        diffs = [f"{f}: got {got.get(f)!r}, want {exp.get(f)!r}"
                 for f in FIELDS if not _same(f, got.get(f), exp.get(f))]
        assert not diffs, f"{exp['claim_id']}: {diffs}"
    seeding.reset_database(conn)
