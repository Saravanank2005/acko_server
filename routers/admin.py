"""Admin endpoints — the two mandatory contract routes (2-rules.docx, Part C).

Field names and response shapes here are IMMUTABLE: the judges' scripts and
check_practice.py depend on them exactly.
"""
from __future__ import annotations

from fastapi import APIRouter

import db
import seed as seeding

from engine.errors import ApiError

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.post("/reset")
def reset():
    """⚓ POST /api/admin/reset — restore the database to exactly the seed data."""
    conn = db.connect()
    try:
        return seeding.reset_database(conn)
    finally:
        conn.close()


@router.post("/run-sla")
def run_sla(body: dict):
    """⚓ POST /api/admin/run-sla — S1–S3 as of the provided `now`.

    Wire to the engine (engine/sla.py) in the Level 2 phase; the response shape
    below is the contract and is already final:
        {"actions": [{"claim_id": "...", "action": "REMINDER_SENT|AUTO_CLOSED|SLA_BREACH"}]}
    """
    now = body.get("now")
    if not now:
        raise ApiError(400, "run-sla requires {'now': 'YYYY-MM-DDTHH:MM:SS'}")
    from engine import sla  # the pure runner shared with the scheduler
    conn = db.connect()
    try:
        return {"actions": sla.run_sla(conn, now)}
    finally:
        conn.close()
