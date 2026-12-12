"""B4 notifications — outbox writes. Nothing is ever sent; the outbox IS the deliverable.

Hard rule (NTF-5): REJECT_RECOMMENDED never produces a customer-directed message.
Order rule: ACK is always written first for a new claim (the contract's
notifications array is order-sensitive).
"""
from __future__ import annotations

import json
import sqlite3

from engine import dates


def notify(conn: sqlite3.Connection, claim_id: str | None, template: str,
           recipient_role: str, payload: dict, when: str | None = None) -> None:
    conn.execute(
        "INSERT INTO notifications (claim_id, template, recipient_role, payload, created_at)"
        " VALUES (?,?,?,?,?)",
        (claim_id, template, recipient_role, json.dumps(payload), when or dates.ist_now()),
    )


def write_on_triage(conn: sqlite3.Connection, claim_id: str, status: str,
                    missing: list[str], payable_inr: int, ncb_stake: int,
                    when: str) -> list[str]:
    """ACK first, then the single decision template that applies (or none).
    Returns the template names in order — exactly the contract array."""
    templates = ["ACK"]
    notify(conn, claim_id, "ACK", "CUSTOMER", {"claim_id": claim_id}, when)

    if status == "DOCS_PENDING":
        templates.append("DOCS_MISSING")
        notify(conn, claim_id, "DOCS_MISSING", "CUSTOMER",
               {"missing_documents": missing}, when)
    elif status == "FAST_TRACK_APPROVED":
        templates.append("APPROVED")
        notify(conn, claim_id, "APPROVED", "CUSTOMER",
               {"amount_inr": payable_inr}, when)
    elif status == "CUSTOMER_CONFIRMATION_PENDING":
        templates.append("NCB_ADVISORY")
        notify(conn, claim_id, "NCB_ADVISORY", "CUSTOMER",
               {"payout_inr": payable_inr, "ncb_stake_inr": ncb_stake}, when)
    # MANUAL_REVIEW / SENIOR_REVIEW / REJECT_RECOMMENDED → ACK only
    # (and rejections are NEVER messaged automatically — NTF-5).
    return templates
