"""Read-only reference endpoints: policies, garages, notifications outbox."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query

import db

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/policies/{policy_no}")
def get_policy(policy_no: str, reg_no: str | None = Query(default=None)):
    conn = db.connect()
    try:
        row = db.query_one(conn, "SELECT * FROM policies WHERE policy_no = ?", (policy_no,))
        if row is None:
            raise HTTPException(status_code=404, detail="Policy not found")
        policy = dict(row)
        if reg_no is not None and reg_no.strip().upper() != policy["vehicle_reg_no"].upper():
            raise HTTPException(status_code=400, detail="Vehicle registration does not match this policy")
        return policy
    finally:
        conn.close()


@router.get("/garages")
def list_garages():
    conn = db.connect()
    try:
        rows = db.query_all(conn, "SELECT * FROM garages ORDER BY garage_id")
        return {"garages": [{**dict(r), "network": bool(r["network"])} for r in rows]}
    finally:
        conn.close()


@router.get("/notifications")
def list_notifications(claim_id: str | None = None, template: str | None = None):
    sql = ("SELECT n.id, n.claim_id, n.template, n.recipient_role, n.payload, n.created_at"
           " FROM notifications n WHERE 1=1")
    params: list = []
    if claim_id:
        sql += " AND n.claim_id = ?"; params.append(claim_id)
    if template:
        sql += " AND n.template = ?"; params.append(template)
    sql += " ORDER BY n.id DESC"
    conn = db.connect()
    try:
        rows = db.query_all(conn, sql, tuple(params))
        return {"notifications": [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]}
    finally:
        conn.close()
