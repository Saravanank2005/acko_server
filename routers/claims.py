"""Claims endpoints — list, detail, create (⚓ contract), status, notes, photos."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse

import db
from engine import dates
from engine.errors import ApiError
from engine.pipeline import retriage_after_new_documents
from services import audit, photos

router = APIRouter(prefix="/api", tags=["claims"])

ALLOWED_STATUSES = {
    "DOCS_PENDING", "MANUAL_REVIEW", "SENIOR_REVIEW", "FAST_TRACK_APPROVED",
    "CUSTOMER_CONFIRMATION_PENDING", "REJECT_RECOMMENDED", "APPROVED",
    "SETTLED", "REJECTED", "AUTO_CLOSED", "WITHDRAWN",
}

IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024


def _claim_to_dict(row) -> dict:
    d = dict(row)
    for key in ("declarations", "documents_submitted", "flags", "missing_documents", "engine_reasons"):
        d[key] = json.loads(d.get(key) or ("{}" if key == "declarations" else "[]"))
    return d


def _api(fn, *args, **kwargs):
    """Map engine ApiError → HTTPException (keeps engine free of fastapi)."""
    try:
        return fn(*args, **kwargs)
    except ApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/claims")
def list_claims(status: str | None = None, type: str | None = None,
                flag: str | None = None, q: str | None = None,
                sort: str = "newest", policy_no: str | None = None):
    sql = ("SELECT c.*, p.holder_first_name, p.city AS policy_city, p.vehicle_reg_no,"
           " g.name AS garage_name, g.network AS garage_network"
           " FROM claims c JOIN policies p ON p.policy_no = c.policy_no"
           " JOIN garages g ON g.garage_id = c.garage_id WHERE 1=1")
    params: list = []
    if status:
        sql += " AND c.status = ?"; params.append(status)
    if type:
        sql += " AND c.claim_type = ?"; params.append(type)
    if policy_no:
        sql += " AND c.policy_no = ?"; params.append(policy_no)
    if flag:
        sql += " AND EXISTS (SELECT 1 FROM json_each(c.flags) je WHERE je.value = ?)"
        params.append(flag)
    if q:
        sql += " AND (c.claim_id LIKE ? OR c.policy_no LIKE ? OR p.holder_first_name LIKE ?)"
        params += [f"%{q}%"] * 3
    order = {
        "newest": "c.reported_at DESC", "oldest": "c.reported_at ASC",
        "payout": "COALESCE(c.estimated_payable_inr, 0) DESC",
        "status_age": "c.status_updated_at ASC",
    }.get(sort, "c.reported_at DESC")
    sql += f" ORDER BY {order}"
    conn = db.connect()
    try:
        return {"claims": [_claim_to_dict(r) for r in db.query_all(conn, sql, tuple(params))]}
    finally:
        conn.close()


@router.get("/claims/{claim_id}")
def claim_detail(claim_id: str):
    conn = db.connect()
    try:
        row = db.query_one(conn, "SELECT * FROM claims WHERE claim_id = ?", (claim_id,))
        if row is None:
            raise HTTPException(status_code=404, detail="Claim not found")
        policy = db.query_one(conn, "SELECT * FROM policies WHERE policy_no = ?",
                              (row["policy_no"],))
        garage = db.query_one(conn, "SELECT * FROM garages WHERE garage_id = ?",
                              (row["garage_id"],))
        lines = db.query_all(
            conn, "SELECT line_order, item, part_type, amount_inr, dep_rate, net_inr"
                  " FROM claim_estimate_lines WHERE claim_id = ? ORDER BY line_order", (claim_id,))
        events = db.query_all(
            conn, "SELECT event_type, actor, detail, created_at FROM claim_events"
                  " WHERE claim_id = ? ORDER BY id", (claim_id,))
        notifs = db.query_all(
            conn, "SELECT template, recipient_role, payload, created_at FROM notifications"
                  " WHERE claim_id = ? ORDER BY id", (claim_id,))
        pics = db.query_all(
            conn, "SELECT id, original_name, created_at FROM photos WHERE claim_id = ? ORDER BY id",
            (claim_id,))
        return {
            "claim": _claim_to_dict(row),
            "policy": dict(policy) if policy else None,
            "garage": dict(garage) if garage else None,
            "estimate": [dict(l) for l in lines],
            "events": [{**dict(e), "detail": json.loads(e["detail"])} for e in events],
            "notifications": [{**dict(n), "payload": json.loads(n["payload"])} for n in notifs],
            "photos": [dict(p) for p in pics],
        }
    finally:
        conn.close()


@router.post("/claims")
def create_claim(body: dict):
    """⚓ POST /api/claims — full engine pipeline, exact contract response."""
    conn = db.connect()
    try:
        return _api(_process, conn, body)
    finally:
        conn.close()


def _process(conn, body):
    from engine.pipeline import process_new_claim
    return process_new_claim(conn, body)


@router.post("/claims/{claim_id}/status")
def change_status(claim_id: str, body: dict):
    new_status = body.get("status")
    if new_status not in ALLOWED_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status: {new_status!r}")
    conn = db.connect()
    try:
        row = db.query_one(conn, "SELECT status FROM claims WHERE claim_id = ?", (claim_id,))
        if row is None:
            raise HTTPException(status_code=404, detail="Claim not found")
        old = row["status"]
        now = body.get("now") or dates.ist_now()
        with db.transaction(conn):
            conn.execute(
                "UPDATE claims SET status = ?, status_updated_at = ?,"
                " approved_amount_inr = COALESCE(?, approved_amount_inr) WHERE claim_id = ?",
                (new_status, now, body.get("approved_amount_inr"), claim_id))
            audit.write_event(conn, claim_id, "STATUS_CHANGED", "OPS",
                              {"from": old, "to": new_status,
                               "approved_amount_inr": body.get("approved_amount_inr")}, now)
        return {"ok": True, "claim_id": claim_id, "status": new_status}
    finally:
        conn.close()


@router.post("/claims/{claim_id}/notes")
def add_note(claim_id: str, body: dict):
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Note text is required")
    conn = db.connect()
    try:
        if db.query_one(conn, "SELECT 1 FROM claims WHERE claim_id = ?", (claim_id,)) is None:
            raise HTTPException(status_code=404, detail="Claim not found")
        now = body.get("now") or dates.ist_now()
        with db.transaction(conn):
            audit.write_event(conn, claim_id, "NOTE", "OPS", {"text": text}, now)
        return {"ok": True}
    finally:
        conn.close()


@router.post("/claims/{claim_id}/photos")
async def upload_photo(claim_id: str, file: UploadFile):
    content_type = (file.content_type or "").lower()
    if content_type not in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Only jpg/png/webp images are accepted")
    data = await file.read()
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Photo exceeds the 5 MB limit")
    conn = db.connect()
    try:
        if db.query_one(conn, "SELECT 1 FROM claims WHERE claim_id = ?", (claim_id,)) is None:
            raise HTTPException(status_code=404, detail="Claim not found")
        now = dates.ist_now()
        stored_name = photos.store(photos.UPLOAD_DIR, claim_id, data, IMAGE_TYPES[content_type])
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO photos (claim_id, stored_name, original_name, created_at)"
                " VALUES (?,?,?,?)", (claim_id, stored_name, file.filename, now))
            conn.execute(
                "UPDATE claims SET documents_submitted = json_insert(documents_submitted, '$[#]', 'PHOTOS')"
                " WHERE claim_id = ? AND NOT EXISTS"
                " (SELECT 1 FROM json_each(documents_submitted) je WHERE je.value = 'PHOTOS')",
                (claim_id,))
            audit.write_event(conn, claim_id, "PHOTO_ADDED", "CUSTOMER",
                              {"stored_name": stored_name, "original_name": file.filename}, now)
            retriage_after_new_documents(conn, claim_id)
        return {"ok": True, "stored_name": stored_name}
    finally:
        conn.close()


@router.get("/claims/{claim_id}/photos/{photo_id}")
def serve_photo(claim_id: str, photo_id: int):
    conn = db.connect()
    try:
        row = db.query_one(conn, "SELECT stored_name FROM photos WHERE id = ? AND claim_id = ?",
                           (photo_id, claim_id))
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    # Served by database id only — the client never supplies a filesystem path.
    path = photos.path_for(photos.UPLOAD_DIR, claim_id, row["stored_name"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Photo file missing")
    return FileResponse(path)
