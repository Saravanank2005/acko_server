"""Seeding and reset: the official JSON files are the ONLY source of seed truth.

Reset fidelity contract (business-rules.md §13): after reset, every seed field —
including status, status_updated_at, reminders_sent, last_reminder_at and
approved_amount_inr — is byte-identical to seed_claims.json; outbox, audit,
photos and estimate-line rows are empty of non-seed data.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from db import WIPE_TABLES, transaction

DATA_DIR = Path(__file__).resolve().parent / "data"


def _load(name: str):
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def wipe(conn: sqlite3.Connection) -> None:
    """Truncate every table in FK-safe order. The only place rows are deleted."""
    for table in WIPE_TABLES:
        conn.execute(f"DELETE FROM {table}")  # table names come from the constant, not user input


def seed_policies(conn: sqlite3.Connection, policies: list[dict]) -> None:
    for p in policies["policies"]:
        v = p["vehicle"]
        conn.execute(
            "INSERT INTO policies (policy_no, holder_first_name, city, vehicle_make_model,"
            " vehicle_reg_no, first_registration_date, idv_inr, start_date, end_date,"
            " zero_dep_addon, ncb_percent, base_od_premium_inr)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (p["policy_no"], p["holder_first_name"], p["city"], v["make_model"],
             v["reg_no"], v["first_registration_date"], p["idv_inr"], p["start_date"],
             p["end_date"], int(p["zero_dep_addon"]), p["ncb_percent"], p["base_od_premium_inr"]),
        )


def seed_garages(conn: sqlite3.Connection, garages: dict) -> None:
    for g in garages["garages"]:
        conn.execute(
            "INSERT INTO garages (garage_id, name, city, network) VALUES (?,?,?,?)",
            (g["garage_id"], g["name"], g["city"], int(g["network"])),
        )


def seed_claims(conn: sqlite3.Connection, claims: dict) -> None:
    for c in claims["claims"]:
        conn.execute(
            "INSERT INTO claims (claim_id, policy_no, claim_type, incident_date, reported_at,"
            " garage_id, description, declarations, documents_submitted, status,"
            " status_updated_at, reminders_sent, last_reminder_at, approved_amount_inr,"
            " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (c["claim_id"], c["policy_no"], c["claim_type"], c["incident_date"],
             c["reported_at"], c["garage_id"], c.get("description", ""),
             json.dumps(c["declarations"]), json.dumps(c["documents_submitted"]),
             c["status"], c["status_updated_at"], c.get("reminders_sent", 0),
             c.get("last_reminder_at"), c.get("approved_amount_inr"),
             c["reported_at"]),  # created_at == reported_at for seed claims
        )
        for i, line in enumerate(c.get("estimate", [])):
            # Seed claims predate the automation engine: dep_rate/net_inr stay NULL
            # and the ops UI labels them honestly as "filed before automation".
            conn.execute(
                "INSERT INTO claim_estimate_lines"
                " (claim_id, line_order, item, part_type, amount_inr, dep_rate, net_inr)"
                " VALUES (?,?,?,?,?,NULL,NULL)",
                (c["claim_id"], i, line["item"], line["part_type"], line["amount_inr"]),
            )


def reset_database(conn: sqlite3.Connection) -> dict:
    """⚓ POST /api/admin/reset — restore the database to exactly the seed data."""
    policies, garages, claims = (
        _load("policies.json"), _load("garages.json"), _load("seed_claims.json"),
    )
    with transaction(conn):
        wipe(conn)
        seed_policies(conn, policies)
        seed_garages(conn, garages)
        seed_claims(conn, claims)
    return {"ok": True}


def initialise_if_empty(conn: sqlite3.Connection) -> bool:
    """Seed on first boot only (a fresh file); explicit reset stays an API action."""
    n = conn.execute("SELECT COUNT(*) AS n FROM claims").fetchone()["n"]
    if n == 0:
        reset_database(conn)
        return True
    return False
