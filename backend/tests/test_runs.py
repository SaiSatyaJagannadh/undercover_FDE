from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import agent_service, db
from backend.main import app
from signins import AGENT, as_handler, record_decision, start_dispatch


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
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
    record_decision(
        client,
        "CLM-1001",
        {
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


SETTINGS = {
    "n": 3,
    "version": 1,
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
    "claims": 25,
}


def test_a_dispatch_lists_claims_in_progress_and_waiting_oldest_first(client):
    client.post("/api/claims/CLM-1002/start")
    client.post("/api/claims/CLM-1003/start")
    record_decision(
        client,
        "CLM-1003",
        {
            "decision": "decline",
            "payout": 0,
            "reason": "No.",
            "policy_section": "9",
        },
    )
    run = start_dispatch(client)
    ids = [claim["claim_id"] for claim in run["claims"]]
    assert "CLM-1002" in ids
    assert "CLM-1003" not in ids
    assert len(ids) == 25  # 26 in the queue with CLM-1901, one decided
    submitted = [
        client.get(f"/api/claims/{claim_id}").json()["submitted_on"] for claim_id in ids
    ]
    assert submitted == sorted(submitted)
    assert run["status"] == "running"
    client.post(f"/api/runs/{run['run_id']}/finish")
    six = start_dispatch(client, claims=6)
    assert [claim["claim_id"] for claim in six["claims"]] == ids[:6]
    assert run["kind"] == "dispatch"
    assert (run["n"], run["model"], run["reasoning_effort"]) == (
        3,
        "openai/gpt-6-luna",
        "low",
    )


def test_a_run_finishes_and_a_running_one_can_be_stopped(client):
    first = start_dispatch(client)["run_id"]
    client.post(f"/api/runs/{first}/finish")
    second = start_dispatch(client)["run_id"]
    failed = client.post(f"/api/runs/{second}/stop", json={"why": "KeyError: 'x'"})
    assert failed.json() == {"status": "stopped"}
    assert client.get(f"/api/runs/{first}").json()["status"] == "finished"
    stopped = client.get(f"/api/runs/{second}").json()
    assert (stopped["status"], stopped["stopped_why"]) == ("stopped", "KeyError: 'x'")
    assert stopped["finished_at"]
    # Finishing a run that was stopped leaves it stopped.
    client.post(f"/api/runs/{second}/finish")
    assert client.get(f"/api/runs/{second}").json()["status"] == "stopped"


def test_an_unknown_run(client):
    assert client.get("/api/runs/99").status_code == 404
    assert client.post("/api/runs/99/finish").status_code == 404
    assert client.post("/api/runs/99/heard").status_code == 404
    too_many = {"n": 26, "claims": 3}
    assert client.post("/api/dispatches", json=too_many).status_code == 422


def usage(client, claim_id, run_id, cost, seconds):
    client.post(
        f"/api/claims/{claim_id}/model-calls",
        json={"run_id": run_id, "input_tokens": 10, "output_tokens": 2, "cost": cost},
    )
    client.post(
        f"/api/claims/{claim_id}/work",
        json={
            "run_id": run_id,
            "started_at": "2026-12-16T10:00:00+00:00",
            "seconds": seconds,
        },
    )


def test_each_run_has_its_own_cost_and_time(client):
    first = start_dispatch(client)["run_id"]
    usage(client, "CLM-1001", first, 0.01, 30)
    # A failed attempt's calls count too.
    usage(client, "CLM-1001", first, 0.02, 10)
    usage(client, "CLM-1002", None, 0.5, 99)
    client.post(f"/api/runs/{first}/finish")
    second = start_dispatch(client)["run_id"]
    usage(client, "CLM-1001", second, 0.04, 5)
    run = client.get(f"/api/runs/{first}").json()
    assert run["cost"] == pytest.approx(0.03)
    assert run["seconds"] == 40
    worked = next(c for c in run["claims"] if c["claim_id"] == "CLM-1001")
    assert (worked["cost"], worked["seconds"]) == (pytest.approx(0.03), 40)
    assert worked["started_at"] == "2026-12-16T10:00:00+00:00"
    assert client.get(f"/api/runs/{second}").json()["cost"] == pytest.approx(0.04)


def test_the_queue_shows_timing_and_reason(client):
    client.post("/api/claims/CLM-1001/start")
    client.post(
        "/api/claims/CLM-1001/steps",
        json={"text": "get_claim()", "kind": "tool_call", "detail": {}},
    )
    first = client.get("/api/claims").json()[0]
    assert first["started_at"]
    assert first["decided_at"] is None
    record_decision(
        client,
        "CLM-1001",
        {
            "decision": "decline",
            "payout": 0,
            "reason": "Not covered.",
            "policy_section": "9",
        },
    )
    first = client.get("/api/claims").json()[0]
    assert first["reason"] == "Not covered."
    assert first["decided_at"] >= first["started_at"]


def test_a_dispatch_the_agent_didn_t_take_is_stopped(client):
    refused = client.post("/api/dispatches", json={"n": 3, "claims": 3})
    assert refused.status_code == 503
    assert refused.json()["detail"] == "The agent isn't running"
    run = client.get("/api/dispatches/latest").json()
    assert (run["status"], run["stopped_why"]) == ("stopped", "The agent isn't running")
    # Nothing is left going, so the next start goes ahead.
    assert start_dispatch(client)["status"] == "running"


def test_the_app_keeps_one_run_at_a_time(client, agent_takes):
    run = client.post("/api/dispatches", json={"n": 5, "claims": 6}).json()
    assert agent_takes == [{"operation": "work_run", "run_id": run["run_id"]}]
    assert (run["n"], len(run["claims"]), run["version"]) == (5, 6, 1)
    for path, body in [
        ("/api/dispatches", {"n": 5, "claims": 6}),
        ("/api/evaluations", {"n": 5, "dataset": "held_out", "tiny": True}),
    ]:
        refused = client.post(path, json=body)
        assert (refused.status_code, refused.json()["detail"]) == (
            409,
            "A dispatch is running. Try again after it.",
        )
    assert len(agent_takes) == 1


def test_two_starts_at_the_same_moment(client, agent_takes):
    with ThreadPoolExecutor(2) as pool:
        answers = list(
            pool.map(
                lambda _: client.post("/api/dispatches", json={"n": 3, "claims": 3}),
                range(2),
            )
        )
    assert sorted(found.status_code for found in answers) == [200, 409]
    assert len(agent_takes) == 1


def test_a_start_after_five_quiet_minutes_goes_ahead(client, agent_takes):
    first = start_dispatch(client)["run_id"]
    quiet = "2026-01-01T00:00:00+00:00"
    with db.connect() as conn:
        conn.execute(text("UPDATE agent_runs SET heard_at = :at"), {"at": quiet})
    second = client.post(
        "/api/evaluations", json={"n": 5, "dataset": "held_out", "tiny": True}
    )
    assert second.status_code == 200
    stopped = client.get(f"/api/runs/{first}").json()
    assert (stopped["status"], stopped["stopped_why"]) == (
        "stopped",
        "The agent stopped answering",
    )


def test_the_agent_s_word_keeps_a_run_going(client, agent_takes):
    first = start_dispatch(client)["run_id"]
    quiet = "2026-01-01T00:00:00+00:00"
    with db.connect() as conn:
        conn.execute(text("UPDATE agent_runs SET heard_at = :at"), {"at": quiet})
    assert client.post(f"/api/runs/{first}/heard").json() == {"status": "heard"}
    assert client.post("/api/dispatches", json={"n": 3, "claims": 3}).status_code == 409


def test_a_timeout_leaves_the_work_going(client, monkeypatch):
    def send(payload):
        raise agent_service.MaybeTaken("read timed out")

    monkeypatch.setattr(agent_service, "send", send)
    unsure = client.post("/api/dispatches", json={"n": 3, "claims": 3})
    assert unsure.status_code == 504
    assert "Reload the page" in unsure.json()["detail"]
    assert client.get("/api/dispatches/latest").json()["status"] == "running"


def test_a_refusal_from_the_agent_stops_the_run(client, monkeypatch):
    def send(payload):
        raise agent_service.NotTaken("Run 1 is stopped", refused=True)

    monkeypatch.setattr(agent_service, "send", send)
    refused = client.post("/api/dispatches", json={"n": 3, "claims": 3})
    assert (refused.status_code, refused.json()["detail"]) == (409, "Run 1 is stopped")
    assert client.get("/api/dispatches/latest").json()["stopped_why"] == (
        "Run 1 is stopped"
    )


def decide(client, claim_id, decision, payout):
    client.post(f"/api/claims/{claim_id}/start")
    record_decision(
        client,
        claim_id,
        {
            "decision": decision,
            "payout": payout,
            "reason": "x",
            "policy_section": "3",
        },
    )


def test_a_finished_dispatch_is_summed_up_from_the_records(client):
    assert client.get("/api/dispatches/latest").json() is None
    run_id = start_dispatch(client)["run_id"]
    assert client.get("/api/dispatches/latest").json()["summary"] is None
    decide(client, "CLM-1001", "approve", 420)
    decide(client, "CLM-1002", "approve", 1500)
    decide(client, "CLM-1003", "decline", 0)
    decide(client, "CLM-1004", "refer", 0)
    client.post("/api/claims/CLM-1005/start")
    fail(client, "CLM-1005")
    client.post("/api/claims/CLM-1005/start")
    fail(client, "CLM-1005")
    client.post("/api/claims/CLM-1006/start")
    client.post(f"/api/runs/{run_id}/finish")
    summary = client.get("/api/dispatches/latest").json()["summary"]
    assert summary == {
        "approved": 2,
        "declined": 1,
        "referred": 1,
        "waiting_for_signoff": [{"claim_id": "CLM-1002", "payout": 1500.0}],
        "left_for_handler": ["CLM-1005"],
        "in_progress": ["CLM-1006"],
    }
