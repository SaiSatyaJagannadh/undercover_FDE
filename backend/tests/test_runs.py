import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import db
from backend.main import app


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client


def status(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()["status"]


def fail(client, claim_id):
    return client.post(f"/api/claims/{claim_id}/fail", json={"reason": "timed out"})


def test_a_claim_cannot_be_started_twice(client):
    assert client.post("/api/claims/CLM-1001/start").status_code == 200
    assert client.post("/api/claims/CLM-1001/start").status_code == 409


def test_a_failed_claim_goes_back_then_to_a_handler(client):
    client.post("/api/claims/CLM-1001/start")
    assert fail(client, "CLM-1001").json() == {"status": "waiting"}
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["steps"][-1]["text"] == "Failed: timed out"
    client.post("/api/claims/CLM-1001/start")
    assert fail(client, "CLM-1001").json() == {"status": "needs_handler"}
    assert client.post("/api/claims/CLM-1001/start").status_code == 409


def test_a_decided_claim_cannot_fail(client):
    client.post("/api/claims/CLM-1001/start")
    client.post(
        "/api/claims/CLM-1001/decision",
        json={
            "decision": "decline",
            "payout": 0,
            "reason": "Not covered.",
            "policy_section": "9",
        },
    )
    assert fail(client, "CLM-1001").status_code == 409
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["decision"] == "decline"


def test_a_run_carries_on_claims_left_in_progress(client):
    assert client.get("/api/runs/latest").json() is None
    client.post("/api/claims/CLM-1002/start")
    run = client.post("/api/runs", json={"cap": 5}).json()
    assert run["recovered"] == ["CLM-1002"]
    claim = client.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "in_progress"
    assert claim["steps"] == []


def test_the_todo_list_is_replaced_whole(client):
    run_id = client.post("/api/runs", json={"cap": 2}).json()["run_id"]
    todos = [
        {"claim_id": "CLM-1002", "text": "Work CLM-1002", "status": "pending"},
        {"claim_id": "CLM-1001", "text": "Work CLM-1001", "status": "pending"},
    ]
    client.put(f"/api/runs/{run_id}/todos", json={"todos": todos})
    todos[0]["status"] = "completed"
    client.put(f"/api/runs/{run_id}/todos", json={"todos": todos})
    run = client.get("/api/runs/latest").json()
    assert run["cap"] == 2
    assert run["todos"] == todos
    assert run["summary"] is None


def test_a_run_finishes_with_a_summary(client):
    run_id = client.post("/api/runs", json={"cap": 1}).json()["run_id"]
    client.post(f"/api/runs/{run_id}/finish", json={"summary": "One approved."})
    run = client.get("/api/runs/latest").json()
    assert run["summary"] == "One approved."
    assert run["finished_at"]


def test_an_unknown_run(client):
    assert client.post("/api/runs/99/finish", json={"summary": "x"}).status_code == 404
    assert client.post("/api/runs", json={"cap": 0}).status_code == 422


def test_only_one_run_works_at_a_time(client):
    client.post("/api/runs", json={"cap": 1})
    refused = client.post("/api/runs", json={"cap": 1})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Run 1 is still working"


def test_a_run_that_went_quiet_is_stopped(client):
    client.post("/api/runs", json={"cap": 1})
    client.post("/api/claims/CLM-1001/start")
    with db.connect() as conn:
        conn.execute(text("UPDATE runs SET updated_at = '2026-01-01T00:00:00+00:00'"))
    run = client.post("/api/runs", json={"cap": 1}).json()
    assert run == {"run_id": 2, "recovered": ["CLM-1001"]}
    assert status(client, "CLM-1001") == "in_progress"


def test_steps_keep_a_run_active(client):
    client.post("/api/runs", json={"cap": 1})
    with db.connect() as conn:
        conn.execute(text("UPDATE runs SET updated_at = '2026-01-01T00:00:00+00:00'"))
    client.post("/api/claims/CLM-1001/steps", json={"text": "get_claim()"})
    assert client.post("/api/runs", json={"cap": 1}).status_code == 409


def test_the_queue_shows_timing_and_reason(client):
    client.post("/api/claims/CLM-1001/start")
    client.post("/api/claims/CLM-1001/steps", json={"text": "get_claim()"})
    first = client.get("/api/claims").json()[0]
    assert first["started_at"]
    assert first["decided_at"] is None
    client.post(
        "/api/claims/CLM-1001/decision",
        json={
            "decision": "decline",
            "payout": 0,
            "reason": "Not covered.",
            "policy_section": "9",
        },
    )
    first = client.get("/api/claims").json()[0]
    assert first["reason"] == "Not covered."
    assert first["decided_at"] >= first["started_at"]
