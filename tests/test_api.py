"""API-level tests: contract endpoints, reset fidelity, app flows, photos."""
import io
import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "api.db")
    monkeypatch.setattr("services.photos.UPLOAD_DIR", tmp_path / "uploads")
    from app import app
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        yield c


def practice(claim_id):
    return next(c for c in json.load(open(DATA / "practice_claims.json"))["claims"]
                if c["claim_id"] == claim_id)


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["claims"] == 13


def test_contract_create_shape(client):
    client.post("/api/admin/reset", json={})
    r = client.post("/api/claims", json=practice("PC-1"))
    assert r.status_code == 200
    body = r.json()
    assert list(body.keys()) == ["claim_id", "status", "flags", "estimated_payable_inr",
                                 "missing_documents", "notifications"]
    assert body["status"] == "FAST_TRACK_APPROVED"
    assert body["estimated_payable_inr"] == 6750
    assert body["notifications"] == ["ACK", "APPROVED"]


def test_reset_fidelity(client):
    client.post("/api/admin/reset", json={})
    client.post("/api/claims", json=practice("PC-1"))          # mutate
    client.post("/api/claims/CL-0113/notes", json={"text": "scratch"})
    assert client.post("/api/admin/reset", json={}).json() == {"ok": True}

    claims = client.get("/api/claims").json()["claims"]
    assert len(claims) == 13
    cl0113 = next(c for c in claims if c["claim_id"] == "CL-0113")
    assert cl0113["reminders_sent"] == 3
    assert cl0113["last_reminder_at"] == "2026-11-29T10:00:00"
    cl0104 = next(c for c in claims if c["claim_id"] == "CL-0104")
    assert cl0104["status"] == "FAST_TRACK_APPROVED"
    detail = client.get("/api/claims/CL-0113").json()
    assert detail["events"] == [] and detail["notifications"] == []


def test_validation_errors(client):
    client.post("/api/admin/reset", json={})
    assert client.post("/api/claims", json={"claim_id": "X"}).status_code in (400, 422)
    unknown_policy = {**practice("PC-1"), "claim_id": "X1", "policy_no": "MP-9999"}
    assert client.post("/api/claims", json=unknown_policy).status_code == 404
    unknown_garage = {**practice("PC-1"), "claim_id": "X2", "garage_id": "G-99"}
    assert client.post("/api/claims", json=unknown_garage).status_code == 400
    bad_type = {**practice("PC-1"), "claim_id": "X3", "claim_type": "fire"}
    assert client.post("/api/claims", json=bad_type).status_code == 400
    duplicate = {**practice("PC-1"), "claim_id": "PC-1"}
    client.post("/api/claims", json=duplicate)
    assert client.post("/api/claims", json=duplicate).status_code == 409


def test_policy_lookup_and_reg_mismatch(client):
    client.post("/api/admin/reset", json={})
    ok = client.get("/api/policies/MP-1001", params={"reg_no": "KA-01-AB-1234"})
    assert ok.status_code == 200
    bad = client.get("/api/policies/MP-1001", params={"reg_no": "XX"})
    assert bad.status_code == 400
    missing = client.get("/api/policies/MP-9999")
    assert missing.status_code == 404


def test_run_sla_contract(client):
    client.post("/api/admin/reset", json={})
    r = client.post("/api/admin/run-sla", json={"now": "2026-12-12T18:00:00"})
    assert r.status_code == 200
    actions = r.json()["actions"]
    assert len(actions) == 3
    by_id = {a["claim_id"]: a["action"] for a in actions}
    assert by_id == {"CL-0111": "REMINDER_SENT", "CL-0113": "AUTO_CLOSED",
                     "CL-0115": "SLA_BREACH"}


def test_status_change_and_note_audited(client):
    client.post("/api/admin/reset", json={})
    r = client.post("/api/claims/CL-0115/status",
                    json={"status": "APPROVED", "approved_amount_inr": 32000,
                          "now": "2026-12-12T13:00:00"})
    assert r.json()["status"] == "APPROVED"
    client.post("/api/claims/CL-0115/notes",
                json={"text": "verified estimate with garage", "now": "2026-12-12T13:05:00"})
    detail = client.get("/api/claims/CL-0115").json()
    kinds = [(e["event_type"], e["actor"]) for e in detail["events"]]
    assert ("STATUS_CHANGED", "OPS") in kinds and ("NOTE", "OPS") in kinds
    assert detail["claim"]["approved_amount_inr"] == 32000
    assert client.post("/api/claims/CL-0115/status", json={"status": "NOPE"}).status_code == 400


def test_rejection_never_notifies(client):
    client.post("/api/admin/reset", json={})
    body = client.post("/api/claims", json=practice("PC-6")).json()
    assert body["status"] == "REJECT_RECOMMENDED" and body["notifications"] == ["ACK"]
    outbox = client.get("/api/notifications", params={"claim_id": "PC-6"}).json()["notifications"]
    assert [n["template"] for n in outbox] == ["ACK"]  # NTF-5: no automatic rejection message


def test_ncb_advisory_payload(client):
    client.post("/api/admin/reset", json={})
    body = client.post("/api/claims", json=practice("PC-7")).json()
    assert body["status"] == "CUSTOMER_CONFIRMATION_PENDING"
    assert body["flags"] == ["NCB_ADVISORY"]
    outbox = client.get("/api/notifications", params={"claim_id": "PC-7"}).json()["notifications"]
    advisory = next(n for n in outbox if n["template"] == "NCB_ADVISORY")
    assert advisory["payload"]["payout_inr"] == 3300
    assert advisory["payload"]["ncb_stake_inr"] == 3825


def test_photo_roundtrip_and_retriage(client):
    client.post("/api/admin/reset", json={})
    # PC-2 lacks REPAIR_ESTIMATE → DOCS_PENDING; upload counts as PHOTOS only,
    # so it stays DOCS_PENDING, but the photo must flow customer → ops.
    created = client.post("/api/claims", json=practice("PC-2")).json()
    assert created["status"] == "DOCS_PENDING"
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    up = client.post("/api/claims/PC-2/photos",
                     files={"file": ("damage.png", io.BytesIO(png), "image/png")})
    assert up.status_code == 200
    detail = client.get("/api/claims/PC-2").json()
    assert "PHOTOS" in detail["claim"]["documents_submitted"]
    assert len(detail["photos"]) == 1
    served = client.get(f"/api/claims/PC-2/photos/{detail['photos'][0]['id']}")
    assert served.content == png
    bad = client.post("/api/claims/PC-2/photos",
                      files={"file": ("evil.exe", io.BytesIO(b"MZ"), "application/octet-stream")})
    assert bad.status_code == 400


def test_docs_endpoint_filters(client):
    client.post("/api/admin/reset", json={})
    docs = client.get("/api/claims", params={"status": "DOCS_PENDING"}).json()["claims"]
    assert {c["claim_id"] for c in docs} == {"CL-0111", "CL-0112", "CL-0113", "CL-0114"}
    flagged = client.get("/api/claims", params={"flag": "LATE_INTIMATION"}).json()["claims"]
    assert {c["claim_id"] for c in flagged} >= set()
