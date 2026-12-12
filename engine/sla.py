"""B5 SLA job — S1 reminders, S2 auto-close, S3 breach alerts.

`run_sla(conn, now)` is pure with respect to the database and takes `now` as a
parameter: the ⚓ endpoint, the pytest suite and the background scheduler all
call this one function. Max one action per claim per run; deterministic
claim_id-ascending order. Thresholds per business-rules.md §12:
  S1  DOCS_PENDING, reminders_sent < 3, >= 72h since last reminder (or status_updated_at)
  S2  DOCS_PENDING, reminders_sent >= 3, >= 15 days since status_updated_at
  S3  MANUAL_REVIEW/SENIOR_REVIEW, > 48h since status_updated_at (strict)
"""
from __future__ import annotations

import json
import sqlite3

from engine import dates, notifications

REMINDER_AFTER_HOURS = 72.0        # "at least 72 hours" → inclusive
AUTO_CLOSE_DAYS = 15               # "at least 15 days" → inclusive (elapsed-time, AMBIG-14)
BREACH_AFTER_HOURS = 48.0          # "more than 48 hours" → strict
REVIEW_STATUSES = ("MANUAL_REVIEW", "SENIOR_REVIEW")


def run_sla(conn: sqlite3.Connection, now: str) -> list[dict]:
    rows = conn.execute(
        "SELECT claim_id, status, status_updated_at, reminders_sent, last_reminder_at"
        " FROM claims ORDER BY claim_id").fetchall()
    actions: list[dict] = []
    for row in rows:
        action = _apply(conn, dict(row), now)
        if action:
            actions.append(action)
    conn.commit()
    return actions


def _apply(conn: sqlite3.Connection, claim: dict, now: str) -> dict | None:
    status = claim["status"]

    if status == "DOCS_PENDING":
        if claim["reminders_sent"] < 3:
            reference = claim["last_reminder_at"] or claim["status_updated_at"]
            if dates.hours_between(reference, now) >= REMINDER_AFTER_HOURS:
                conn.execute(
                    "UPDATE claims SET reminders_sent = reminders_sent + 1,"
                    " last_reminder_at = ? WHERE claim_id = ?", (now, claim["claim_id"]))
                notifications.notify(conn, claim["claim_id"], "REMINDER", "CUSTOMER",
                                     {"reminders_sent": claim["reminders_sent"] + 1}, now)
                _event(conn, claim["claim_id"], "S1 reminder sent", now)
                return {"claim_id": claim["claim_id"], "action": "REMINDER_SENT"}
            return None

        # reminders_sent >= 3 — the auto-close branch (S2). Claims in the dead
        # zone (3 reminders, < 15 days) correctly produce no action (CL-0114).
        if dates.hours_between(claim["status_updated_at"], now) >= AUTO_CLOSE_DAYS * 24.0:
            conn.execute(
                "UPDATE claims SET status = 'AUTO_CLOSED', status_updated_at = ?"
                " WHERE claim_id = ?", (now, claim["claim_id"]))
            notifications.notify(conn, claim["claim_id"], "AUTO_CLOSED", "CUSTOMER",
                                 {"reason": "documents not received"}, now)
            _event(conn, claim["claim_id"], "S2 auto-closed", now)
            return {"claim_id": claim["claim_id"], "action": "AUTO_CLOSED"}
        return None

    if status in REVIEW_STATUSES:
        if dates.hours_between(claim["status_updated_at"], now) > BREACH_AFTER_HOURS:
            notifications.notify(conn, claim["claim_id"], "SLA_BREACH", "OPS_LEAD",
                                 {"reason": f"{status} older than 48 hours"}, now)
            _event(conn, claim["claim_id"], "S3 SLA breach alert", now)
            return {"claim_id": claim["claim_id"], "action": "SLA_BREACH"}
        return None

    return None


def _event(conn: sqlite3.Connection, claim_id: str, text: str, when: str) -> None:
    conn.execute(
        "INSERT INTO claim_events (claim_id, event_type, actor, detail, created_at)"
        " VALUES (?, 'SLA_ACTION', 'SLA', ?, ?)",
        (claim_id, json.dumps({"text": text, "now": when}), when),
    )
