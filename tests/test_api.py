"""Smoke tests for the TaskNova BD backend.

Run with:  TASKNOVA_DEV=1 pytest -q
Dev mode accepts "dev:<uid>" bearer tokens so the full flow can be tested
locally without Firebase.
"""
import os
import uuid

os.environ.setdefault("TASKNOVA_DEV", "1")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _auth(uid: str) -> dict:
    return {"Authorization": "Bearer " + "dev:" + uid}


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["app"] == "TaskNova BD"


def test_public_config():
    r = client.get("/config")
    assert r.status_code == 200
    body = r.json()
    assert body["points_per_taka"] == 1000
    assert body["min_withdraw_taka"] == 105


def test_me_requires_auth():
    r = client.get("/me")
    assert r.status_code == 401


def test_register_and_checkin_flow():
    uid = "test-" + uuid.uuid4().hex[:12]

    r = client.post(
        "/auth/register",
        json={"name": "Test User", "email": "test@example.com"},
        headers=_auth(uid),
    )
    assert r.status_code == 200
    assert r.json()["uid"] == uid

    r = client.get("/me", headers=_auth(uid))
    assert r.status_code == 200
    assert r.json()["points"] == 0

    r = client.post("/checkin", headers=_auth(uid))
    assert r.status_code == 200
    assert r.json()["points_added"] > 0
    assert r.json()["balance"] == r.json()["points_added"]

    # Second check-in on the same day is rejected.
    r = client.post("/checkin", headers=_auth(uid))
    assert r.status_code == 409
