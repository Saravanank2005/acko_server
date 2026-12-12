"""Background SLA scheduler — a daemon thread inside the single backend process.

Runs the same pure `run_sla(conn, now)` as the ⚓ endpoint, using server IST
time. uvicorn is started with workers=1 so exactly one scheduler exists.
"""
from __future__ import annotations

import threading
import time

import db
from engine import dates, sla

INTERVAL_SECONDS = 15 * 60  # every 15 minutes


def _loop() -> None:
    while True:
        try:
            conn = db.connect()
            try:
                actions = sla.run_sla(conn, dates.ist_now())
                if actions:
                    print(f"[scheduler] SLA actions at {dates.ist_now()}: {actions}")
            finally:
                conn.close()
        except Exception as exc:  # never kill the thread
            print(f"[scheduler] error: {exc}")
        time.sleep(INTERVAL_SECONDS)


def start() -> threading.Thread:
    thread = threading.Thread(target=_loop, name="sla-scheduler", daemon=True)
    thread.start()
    return thread
