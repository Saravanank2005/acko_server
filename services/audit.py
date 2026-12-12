"""Append-only audit trail. No update/delete paths exist anywhere for events."""
from __future__ import annotations

import json
import sqlite3


def write_event(conn: sqlite3.Connection, claim_id: str, event_type: str,
                actor: str, detail: dict, created_at: str) -> None:
    conn.execute(
        "INSERT INTO claim_events (claim_id, event_type, actor, detail, created_at)"
        " VALUES (?,?,?,?,?)",
        (claim_id, event_type, actor, json.dumps(detail), created_at),
    )
