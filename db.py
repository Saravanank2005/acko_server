"""Database layer: connection, pragmas, DDL, and thin query helpers.

Design decisions (docs/architecture.md):
- SQLite with WAL; the backend process is the ONLY writer (single-writer discipline).
- No ORM: raw parameterised SQL only.
- All timestamps are IST-naive ISO strings ("2026-12-12T18:00:00") — sortable lexicographically.
- JSON attribute bags (declarations, documents_submitted, flags, missing_documents,
  engine_reasons) are stored as TEXT and serialised at the boundary by callers.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# Persistence location is environment-configurable so the same code runs on a
# laptop (repo dir) or on a host with a mounted persistent disk (Render).
DB_PATH = Path(os.environ.get("CLAIMDESK_DB_PATH",
                              Path(__file__).resolve().parent / "claimdesk.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS policies (
  policy_no               TEXT PRIMARY KEY,
  holder_first_name       TEXT NOT NULL,
  city                    TEXT NOT NULL,
  vehicle_make_model      TEXT NOT NULL,
  vehicle_reg_no          TEXT NOT NULL,
  first_registration_date TEXT NOT NULL,
  idv_inr                 INTEGER NOT NULL,
  start_date              TEXT NOT NULL,
  end_date                TEXT NOT NULL,
  zero_dep_addon          INTEGER NOT NULL,
  ncb_percent             INTEGER NOT NULL,
  base_od_premium_inr     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS garages (
  garage_id TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  city      TEXT NOT NULL,
  network   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
  claim_id              TEXT PRIMARY KEY,
  policy_no             TEXT NOT NULL REFERENCES policies(policy_no),
  claim_type            TEXT NOT NULL CHECK (claim_type IN ('accident','theft','flood','glass')),
  incident_date         TEXT NOT NULL,
  reported_at           TEXT NOT NULL,
  garage_id             TEXT NOT NULL REFERENCES garages(garage_id),
  description           TEXT NOT NULL DEFAULT '',
  declarations          TEXT NOT NULL DEFAULT '{}',
  documents_submitted   TEXT NOT NULL DEFAULT '[]',
  status                TEXT NOT NULL,
  status_updated_at     TEXT NOT NULL,
  reminders_sent        INTEGER NOT NULL DEFAULT 0,
  last_reminder_at      TEXT,
  approved_amount_inr   INTEGER,
  estimated_payable_inr INTEGER,
  flags                 TEXT NOT NULL DEFAULT '[]',
  missing_documents     TEXT NOT NULL DEFAULT '[]',
  engine_reasons        TEXT NOT NULL DEFAULT '[]',
  created_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claim_estimate_lines (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id    TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
  line_order  INTEGER NOT NULL,
  item        TEXT NOT NULL,
  part_type   TEXT NOT NULL,
  amount_inr  INTEGER NOT NULL,
  dep_rate    REAL,
  net_inr     INTEGER
);

CREATE TABLE IF NOT EXISTS claim_events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id   TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,
  actor      TEXT NOT NULL,
  detail     TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id       TEXT REFERENCES claims(claim_id) ON DELETE CASCADE,
  template       TEXT NOT NULL,
  recipient_role TEXT NOT NULL,
  payload        TEXT NOT NULL DEFAULT '{}',
  created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id      TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
  stored_name   TEXT NOT NULL,
  original_name TEXT,
  created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_claims_status   ON claims(status);
CREATE INDEX IF NOT EXISTS idx_claims_policy   ON claims(policy_no);
CREATE INDEX IF NOT EXISTS idx_events_claim    ON claim_events(claim_id);
CREATE INDEX IF NOT EXISTS idx_notifications_c ON notifications(claim_id);
"""

# FK-safe wipe order for reset (children first).
WIPE_TABLES = [
    "photos", "notifications", "claim_events", "claim_estimate_lines", "claims",
    "policies", "garages",
]


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a connection with the pragmas every session needs."""
    conn = sqlite3.connect(str(db_path or DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables and turn WAL on (WAL is persistent per database file)."""
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.executescript(SCHEMA)
    conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection):
    """All-or-nothing unit of work; commits on success, rolls back on any error."""
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def query_all(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


def query_one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> sqlite3.Row | None:
    return conn.execute(sql, params).fetchone()
