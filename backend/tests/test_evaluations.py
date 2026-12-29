import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import db
from backend.main import app
from signins import AGENT, as_handler, record_decision, start_dispatch

SETTINGS = {
    "n": 5,
    "version": 1,
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
}


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def evaluation(client, dataset="evaluation", tiny=False):
    body = {**SETTINGS, "dataset": dataset, "tiny": tiny, "round_id": None}
    return client.post("/api/runs/evaluations", json=body).json()


def test_an_evaluation_works_copies_out_of_the_queue(client):
    queue = client.get("/api/claims").json()
    run = evaluation(client)
    assert run["kind"] == "evaluation"
    assert (run["dataset"], run["tiny"], run["n"]) == ("evaluation", False, 5)
    ids = [claim["claim_id"] for claim in run["claims"]]
    assert len(ids) == 25
    assert ids[0] == f"CLM-1001-E{run['run_id']}"
    assert client.get("/api/claims").json() == queue
    copy = client.get(f"/api/claims/{ids[0]}").json()
    assert copy["claim_id"] == ids[0]
    assert copy["status"] == "waiting"
    assert copy["evaluation_id"] == run["run_id"]
    assert copy["story"] == client.get("/api/claims/CLM-1001").json()["story"]


def test_the_held_out_sets_tiny_claims(client):
    run = evaluation(client, "held_out", tiny=True)
    ids = [claim["claim_id"] for claim in run["claims"]]
    tiny = [
        d["claim_id"] for d in db.load("evals/held_out_decisions.json") if d["tiny"]
    ]
    assert ids == [f"{claim_id}-E{run['run_id']}" for claim_id in tiny]


def test_a_copy_holds_nothing_from_the_handlers_decisions(client):
    run = evaluation(client, "held_out", tiny=True)
    for claim in run["claims"]:
        copy = client.get(f"/api/claims/{claim['claim_id']}").json()
        original = claim["claim_id"].rsplit("-E", 1)[0]
        label = next(
            d
            for d in db.load("evals/held_out_decisions.json")
            if d["claim_id"] == original
        )
        text = str(copy)
        for key in ("handler_id", "reference", "calculation", "difficulty", "tiny"):
            assert key not in copy
        assert label["reason"] not in text
        assert copy["decision"] is None


def test_nobody_can_sign_off_a_copy(client):
    run = evaluation(client, tiny=True)
    copy_id = run["claims"][0]["claim_id"]
    client.post(f"/api/claims/{copy_id}/start")
    decided = record_decision(
        client,
        copy_id,
        {
            "decision": "approve",
            "payout": 1500,
            "reason": "x",
            "policy_section": "3",
        },
    )
    assert decided.json()["status"] == "waiting_for_signoff"
    refused = client.post(f"/api/claims/{copy_id}/sign-off")
    assert refused.status_code == 409
    assert refused.json()["detail"] == f"{copy_id} is an evaluation's copy"


def test_a_dispatch_never_carries_on_a_copy(client):
    run = evaluation(client, tiny=True)
    client.post(f"/api/claims/{run['claims'][0]['claim_id']}/start")
    client.post(f"/api/runs/{run['run_id']}/finish")
    dispatch = start_dispatch(client)
    assert all("-E" not in claim["claim_id"] for claim in dispatch["claims"])
    assert len(dispatch["claims"]) == 25


def test_an_evaluation_the_agent_went_quiet_on_is_stopped(client):
    run_id = evaluation(client, tiny=True)["run_id"]
    assert start_dispatch(client)["detail"] == (
        "An evaluation is running. Try again after it."
    )
    with db.connect() as conn:
        conn.execute(text("UPDATE agent_runs SET heard_at = '2026-01-01T00:00:00'"))
    assert start_dispatch(client)["status"] == "running"
    stopped = client.get(f"/api/runs/{run_id}").json()
    assert stopped["stopped_why"] == "The agent stopped answering"


def test_starting_an_evaluation_creates_it_for_the_agent(client, agent_takes):
    body = {"n": 25, "dataset": "held_out", "tiny": True}
    run = client.post("/api/evaluations", json=body).json()
    assert (run["dataset"], run["tiny"], run["n"], len(run["claims"])) == (
        "held_out",
        True,
        25,
        5,
    )
    assert agent_takes == [{"operation": "work_run", "run_id": run["run_id"]}]
    wrong = {**body, "dataset": "queue"}
    assert client.post("/api/evaluations", json=wrong).status_code == 422


def answer(client, copy_id, decision, payout, seconds):
    client.post(f"/api/claims/{copy_id}/start")
    client.post(
        f"/api/claims/{copy_id}/work",
        json={
            "run_id": int(copy_id.split("-E")[1]),
            "started_at": "2026-12-16T10:00:00+00:00",
            "seconds": seconds,
        },
    )
    client.post(
        f"/api/claims/{copy_id}/model-calls",
        json={
            "run_id": int(copy_id.split("-E")[1]),
            "input_tokens": 1,
            "output_tokens": 1,
            "cost": 0.01,
        },
    )
    if decision:
        record_decision(
            client,
            copy_id,
            {
                "decision": decision,
                "payout": payout,
                "reason": "x",
                "policy_section": "3",
            },
        )


def test_the_measures_match_ones_worked_out_by_hand(client):
    run = evaluation(client, tiny=True)
    run_id = run["run_id"]
    answers = {
        "CLM-1007": ("approve", 50, 10),  # right
        "CLM-1020": ("approve", 300, 20),  # right decision, $60 too much
        "CLM-1021": ("decline", 0, 30),  # wrongful decline: $1,500
        "CLM-1015": (None, 0, 40),  # not decided, so a needless referral: $50
        "CLM-1017": ("approve", 200, 0),  # wrongful approval: its payout
    }
    for original, (decision, payout, seconds) in answers.items():
        answer(client, f"{original}-E{run_id}", decision, payout, seconds)
    client.post(f"/api/runs/{run_id}/finish")
    scored = client.get(f"/api/evaluations/{run_id}").json()
    measures = scored["measures"]
    assert measures["decision_accuracy"] == pytest.approx(0.4)
    assert measures["accuracy"] == pytest.approx(0.2)
    assert measures["cost_of_mistakes"] == pytest.approx(1810)
    assert measures["straight_through"] == pytest.approx(0.8)
    assert measures["cost_per_claim"] == pytest.approx(0.01)
    assert measures["seconds_per_claim"] == pytest.approx(20)
    assert measures["run_seconds"] >= 0
    by_id = {claim["original_id"]: claim for claim in scored["claims"]}
    assert by_id["CLM-1015"]["decision"] == "refer"
    assert by_id["CLM-1015"]["handler_decision"] == "decline"
    assert by_id["CLM-1020"]["mistake_cost"] == pytest.approx(60)
    assert [c["right"] for c in scored["claims"]].count(True) == 1
    listed = client.get("/api/evaluations").json()
    assert [e["run_id"] for e in listed] == [run_id]
    assert listed[0]["measures"] == measures
    assert "claims" not in listed[0]


def test_the_scoreboard_lists_the_newest_first(client):
    first = evaluation(client, tiny=True)["run_id"]
    second = evaluation(client, "held_out", tiny=True)["run_id"]
    listed = client.get("/api/evaluations").json()
    assert [e["run_id"] for e in listed] == [second, first]
    assert listed[0]["measures"]["run_seconds"] is None
    for run_id in (first, second):
        client.post(f"/api/runs/{run_id}/finish")
    dispatch = start_dispatch(client)["run_id"]
    assert client.get(f"/api/evaluations/{dispatch}").status_code == 404
