import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import agent_service, db, improve
from backend.main import app
from signins import AGENT, MARCUS, as_handler

SETTINGS = json.loads((db.DATA / "settings.json").read_text())
OLD = {
    "accuracy": 0.7,
    "grade": 1.8,
    "cost_per_claim": 0.002,
    "seconds_per_claim": 10.0,
}


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def new_round(client) -> int:
    """A round started from the dashboard, which the agent takes."""
    original = agent_service.send
    agent_service.send = lambda payload: {"accepted": True}
    try:
        return client.post("/api/rounds").json()["round_id"]
    finally:
        agent_service.send = original


def test_a_version_is_kept_only_when_it_improves_and_meets_the_objectives():
    better = {**OLD, "accuracy": 0.85}
    assert improve.keep_or_roll_back(better, OLD, SETTINGS) == (
        True,
        "accuracy improved by more than the noise",
    )
    assert not improve.keep_or_roll_back({**OLD, "accuracy": 0.75}, OLD, SETTINGS)[0]
    cheaper_but_worse = {**OLD, "cost_per_claim": 0.001, "grade": 1.5}
    assert improve.keep_or_roll_back(cheaper_but_worse, OLD, SETTINGS) == (
        False,
        "grade got worse by more than the tolerance",
    )
    below = {**OLD, "accuracy": 0.55, "cost_per_claim": 0.0005}
    assert (
        "missed the objectives on accuracy"
        in improve.keep_or_roll_back(below, {**OLD, "accuracy": 0.6}, SETTINGS)[1]
    )
    ungraded = {**OLD, "accuracy": 0.95, "grade": None}
    assert improve.keep_or_roll_back(ungraded, OLD, SETTINGS)[0] is False


def test_a_versions_scores_average_its_runs():
    runs = [{**OLD, "accuracy": 0.6, "decision_accuracy": 1, "cost_of_mistakes": 0}]
    runs += [{**OLD, "accuracy": 0.8, "decision_accuracy": 1, "cost_of_mistakes": 0}]
    runs[1]["grade"] = None
    scores = improve.average(runs)
    assert scores is not None
    assert scores["runs"] == 2
    assert scores["accuracy"] == pytest.approx(0.7)
    assert scores["grade"] == 1.8
    assert improve.average([]) is None


def test_the_estimate_scales_an_untried_model_by_the_larger_price_ratio():
    models = json.loads((db.DATA / "models.json").read_text())
    seen = {"openai/gpt-6-luna": 0.002}
    assert (
        improve.estimate(25, "openai/gpt-6-luna", seen, "openai/gpt-6-luna", models)
        == 0.05
    )
    gemini = "google/gemini-3.5-flash-lite"
    # Gemini's output price is 5 times Luna's, its input price 3 times.
    likely = improve.estimate(25, gemini, seen, "openai/gpt-6-luna", models)
    assert likely == pytest.approx(0.25)


def test_only_a_senior_handler_starts_stops_or_decides_a_round(client, agent_takes):
    started = agent_takes
    marcus = as_handler(MARCUS)
    assert client.post("/api/rounds", headers=marcus).status_code == 403
    round_id = new_round(client)
    for action in ("stop", "approve"):
        refused = client.post(f"/api/rounds/{round_id}/{action}", headers=marcus)
        assert refused.status_code == 403
    rejection = {"message": "No"}
    refused = client.post(
        f"/api/rounds/{round_id}/reject", json=rejection, headers=marcus
    )
    assert refused.status_code == 403
    assert started == []
    assert client.post("/api/rounds").status_code == 409


def test_a_rejection_needs_a_reason_and_a_proposal(client, agent_takes):
    round_id = new_round(client)
    assert client.post(f"/api/rounds/{round_id}/approve").status_code == 409
    proposal = {"kind": "change", "args": {"instructions": "New", "model": "m"}}
    client.post(f"/api/runs/rounds/{round_id}/proposal", json=proposal)
    page = client.get("/api/rounds").json()
    assert (page["open"], page["current"]) == (round_id, 1)
    waiting = page["rounds"][0]
    assert waiting["stage"] == "waiting_for_change"
    assert waiting["proposal"]["model_before"] == "openai/gpt-6-luna"
    assert {"kind": "added", "text": "New"} in waiting["proposal"]["changes"]
    blank = client.post(f"/api/rounds/{round_id}/reject", json={"message": " "})
    assert blank.status_code == 422
    sent = client.post(f"/api/rounds/{round_id}/reject", json={"message": "Too vague"})
    assert sent.json()["stage"] == "improving"
    assert sent.json()["review"]["message"] == "Too vague"
    assert agent_takes == [
        {"operation": "carry_round_on", "round_id": round_id, "proposal_id": 1}
    ]
    events = client.get("/api/rounds").json()["rounds"][0]["events"]
    assert events[-1]["text"] == "Rejected the change: Too vague"


def test_a_stopped_round_records_nothing_more_and_rolls_back_its_version(
    client, monkeypatch
):
    round_id = new_round(client)
    change = {
        "instructions": "Better",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Clearer",
        "approved_by": "HND-01",
    }
    version = client.post(f"/api/runs/rounds/{round_id}/versions", json=change)
    assert version.json()["version"] == 2
    stopped = client.post(f"/api/rounds/{round_id}/stop").json()
    assert stopped["stage"] == "stopped"
    assert client.get("/api/versions/current").json()["version"] == 1
    configuration = client.get("/api/configuration").json()
    assert configuration["versions"][0]["verdict"] == "rolled_back"
    for path, body in [
        ("stage", {"stage": "improving", "evaluations_done": 0}),
        ("cost", {"cost": 0.01}),
        ("versions", change),
        ("verdict", None),
    ]:
        refused = client.post(f"/api/runs/rounds/{round_id}/{path}", json=body)
        assert refused.status_code == 409
    events = client.get("/api/rounds").json()["rounds"][0]["events"]
    assert events[-1]["text"] == "Stopped by Dana Whitfield"


def test_the_improver_sees_no_held_out_claim(client):
    round_id = new_round(client)
    view = json.dumps(client.get(f"/api/runs/rounds/{round_id}/view").json())
    held_out = json.loads((db.DATA / "evals" / "held_out_claims.json").read_text())
    for claim in held_out:
        assert claim["claim_id"] not in view
    assert "objectives_on_the_held_out_set" in view


def test_an_evaluation_the_round_cant_afford_is_refused(client):
    round_id = new_round(client)
    with db.connect() as conn:
        conn.execute(text("UPDATE rounds SET improver_cost = 0.5"))
    body = {
        "n": 5,
        "version": 1,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "dataset": "evaluation",
        "tiny": False,
        "round_id": round_id,
    }
    refused = client.post("/api/runs/evaluations", json=body)
    assert refused.status_code == 409
    assert refused.json()["detail"].startswith("Refused")


def quiet(table):
    with db.connect() as conn:
        conn.execute(text(f"UPDATE {table} SET heard_at = '2026-01-01T00:00:00'"))  # noqa: S608


def test_a_quiet_round_at_work_is_stopped_with_its_evaluation(client, agent_takes):
    round_id = new_round(client)
    body = {
        "n": 5,
        "version": 1,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "dataset": "evaluation",
        "tiny": True,
        "round_id": round_id,
    }
    run_id = client.post("/api/runs/evaluations", json=body).json()["run_id"]
    refused = client.post("/api/dispatches", json={"n": 3, "claims": 3})
    assert (
        refused.json()["detail"]
        == "An improvement round is running. Try again after it."
    )
    # The round's word covers its evaluation: only the round's own is heard.
    quiet("agent_runs")
    assert client.post("/api/dispatches", json={"n": 3, "claims": 3}).status_code == 409
    quiet("rounds")
    assert client.post("/api/dispatches", json={"n": 3, "claims": 3}).status_code == 200
    state = client.get(f"/api/runs/rounds/{round_id}").json()
    assert state["stage"] == "stopped"
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "stopped"
    assert (
        run["stopped_why"] == f"Round {round_id} stopped: The agent stopped answering"
    )


def test_a_round_waiting_for_a_handler_isn_t_work_going(client, agent_takes):
    waiting = new_round(client)
    proposal = {"kind": "recipe", "args": {"recipe": "Do better"}}
    client.post(f"/api/runs/rounds/{waiting}/proposal", json=proposal)
    quiet("rounds")
    run = client.post("/api/dispatches", json={"n": 3, "claims": 3}).json()
    assert run["status"] == "running"
    state = client.get(f"/api/runs/rounds/{waiting}").json()
    assert state["stage"] == "waiting_for_recipe"
    # A review is a start of work, refused while the dispatch runs.
    refused = client.post(f"/api/rounds/{waiting}/approve")
    assert refused.json()["detail"] == "A dispatch is running. Try again after it."
    assert client.get(f"/api/runs/rounds/{waiting}").json()["proposal"]


def test_a_review_the_agent_didn_t_take_is_cleared(client):
    round_id = new_round(client)
    proposal = {"kind": "recipe", "args": {"recipe": "Do better"}}
    client.post(f"/api/runs/rounds/{round_id}/proposal", json=proposal)
    refused = client.post(f"/api/rounds/{round_id}/approve")
    assert refused.status_code == 503
    state = client.get(f"/api/runs/rounds/{round_id}").json()
    assert state["stage"] == "waiting_for_recipe"
    assert state["proposal"]["args"] == {"recipe": "Do better"}
    events = client.get("/api/rounds").json()["rounds"][0]["events"]
    assert [event["kind"] for event in events] == ["started", "proposed"]


def test_a_round_the_agent_didn_t_take_is_stopped(client):
    refused = client.post("/api/rounds")
    assert refused.status_code == 503
    page = client.get("/api/rounds").json()
    assert page["open"] is None
    assert page["rounds"][0]["stage"] == "stopped"


def test_a_rounds_evaluations_show_their_measures_once_finished(client):
    round_id = new_round(client)
    body = {
        "n": 5,
        "version": 1,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "dataset": "held_out",
        "tiny": False,
        "round_id": round_id,
    }
    run_id = client.post("/api/runs/evaluations", json=body).json()["run_id"]
    page = client.get("/api/rounds").json()
    assert page["chart"] == []
    assert page["rounds"][0]["evaluations"] == [
        {
            "run_id": run_id,
            "dataset": "held_out",
            "version": 1,
            "status": "running",
            "claims": 25,
            "measures": None,
        }
    ]
    client.post(f"/api/runs/{run_id}/finish")
    page = client.get("/api/rounds").json()
    measures = client.get(f"/api/evaluations/{run_id}").json()["measures"]
    assert page["rounds"][0]["evaluations"][0]["measures"] == measures
    assert page["current"] == 1
    assert page["chart"] == [
        {
            "version": 1,
            "model": "openai/gpt-6-luna",
            "accuracy": measures["accuracy"],
            "grade": measures["grade"],
            "verdict": "kept",
        }
    ]
