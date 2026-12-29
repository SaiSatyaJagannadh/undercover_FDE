"""The agent as an AgentCore app: payloads naming operations, work in the background."""

import importlib
import sys
import threading

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import text

from agent import api as api_module
from agent import dispatcher, entrypoint, improver, improver_api, main
from agent.tests.conftest import (
    BEARER,
    ClaimModel,
    invoke,
    new_round,
    review,
    script,
    settle,
    started,
    stub,
    tool_call,
)
from agent.tests.test_dispatcher import only
from backend import db
from backend.main import app
from signins import API_KEY, as_handler

SETTINGS = {
    "n": 3,
    "version": 1,
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
    "claims": 25,
}


def on_runtime(monkeypatch, fetched):
    """Runtime names each credential's provider; Identity answers with its value."""
    values = {"OPENROUTER_API_KEY": "or-key", "UNDERCOVER_API_KEY": API_KEY}
    for name in entrypoint.CREDENTIALS:
        monkeypatch.setenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", f"undercover-{name}")
        monkeypatch.delenv(name, raising=False)

    def fetch(name):
        fetched.append(name)
        return values.get(name, "")

    monkeypatch.setattr(entrypoint, "fetch", fetch)
    monkeypatch.setattr(main, "pool", lambda url: None)


def test_importing_opens_nothing(monkeypatch):
    called = []
    monkeypatch.setattr(main, "pool", called.append)
    monkeypatch.setattr(entrypoint.api, "call", lambda *a: called.append(a))
    sys.modules.pop("runtime.main", None)
    importlib.import_module("runtime.main")
    importlib.reload(entrypoint)
    assert called == []
    assert entrypoint.app.handlers["main"]


def test_health_needs_no_key(api):
    assert invoke({"operation": "health"}, headers={}).json() == {"healthy": True}


def test_off_runtime_the_key_is_needed(api, monkeypatch):
    run_id = started(api, "/api/dispatches", {"n": 1, "claims": 1}).json()["run_id"]
    monkeypatch.setattr(dispatcher, "work_run", lambda run_id: None)
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        refused = invoke({"operation": "work_run", "run_id": run_id}, headers)
        assert refused.status_code == 401
    assert invoke({"operation": "work_run", "run_id": run_id}).json() == {
        "accepted": True
    }


def test_on_runtime_the_first_request_fetches_each_credential_once(api, monkeypatch):
    fetched = []
    on_runtime(monkeypatch, fetched)
    for _ in range(2):
        assert invoke({"operation": "health"}, headers={}).json() == {"healthy": True}
    assert fetched == list(entrypoint.CREDENTIALS)
    # On Runtime, AWS checked the caller may invoke the runtime: no key is needed.
    refused = invoke({"operation": "resume_claim", "claim_id": "CLM-1001"}, {})
    assert "refused" in refused.json()


def test_a_failure_getting_ready_answers_and_the_next_request_tries_again(
    api, monkeypatch
):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with TestClient(entrypoint.app, raise_server_exceptions=False) as agent:
        failed = agent.post("/invocations", json={"operation": "health"})
    assert failed.status_code == 500
    assert "UNDERCOVER_API_KEY" in failed.json()["error"]
    monkeypatch.setenv("UNDERCOVER_API_KEY", API_KEY)
    assert invoke({"operation": "health"}).json() == {"healthy": True}


def test_a_bad_payload_is_a_400(api):
    for payload in (
        {"operation": "fly"},
        {"operation": "work_run"},
        {"operation": "work_run", "run_id": "first"},
        {"operation": "carry_round_on", "round_id": 1},
        {},
    ):
        assert invoke(payload).status_code == 400, payload
    missing = invoke({"operation": "carry_round_on", "round_id": 1}).json()["error"]
    assert "proposal_id" in missing


def test_a_resume_ends_the_signed_off_claims_thread(api, monkeypatch):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    monkeypatch.setattr(main, "model", lambda _: stub())
    reply = invoke({"operation": "resume_claim", "claim_id": "CLM-1001"})
    assert reply.json() == {"accepted": True}
    paid = api.get("/api/claims/CLM-1001").json()
    assert paid["status"] == "decided"
    assert paid["decision"]["paid_amount"] == 1250.0


def test_the_agent_refuses_a_run_that_isn_t_running(api):
    run_id = started(api, "/api/dispatches", {"n": 1, "claims": 1}).json()["run_id"]
    api.post("/api/dispatches/stop", headers=as_handler())
    refused = invoke({"operation": "work_run", "run_id": run_id})
    assert refused.json() == {"refused": f"Run {run_id} is stopped"}


def test_a_dispatch_works_in_the_background_and_says_it_is_at_work(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    monkeypatch.setattr(api_module, "HEARTBEAT_SECONDS", 0.01)
    heard = []
    call = api_module.call

    def listening(method, path, *rest):
        heard.append(path)
        return call(method, path, *rest)

    monkeypatch.setattr(api_module, "call", listening)
    only("CLM-1001", "CLM-1002")
    run = started(api, "/api/dispatches", {"n": 2, "claims": 3}).json()
    accepted = invoke({"operation": "work_run", "run_id": run["run_id"]})
    assert accepted.json() == {"accepted": True}
    latest = api.get("/api/dispatches/latest").json()
    assert latest["status"] == "finished"
    assert latest["summary"]["approved"] == 2
    assert f"/api/runs/{run['run_id']}/heard" in heard


def test_a_failed_run_stops_only_itself(api, monkeypatch):
    def broken(run_id):
        raise RuntimeError("the pool went away")

    monkeypatch.setattr(dispatcher, "work_run", broken)
    run = started(api, "/api/dispatches", {"n": 1, "claims": 1}).json()
    invoke({"operation": "work_run", "run_id": run["run_id"]})
    stopped = api.get(f"/api/runs/{run['run_id']}").json()
    assert (stopped["status"], stopped["stopped_why"]) == (
        "stopped",
        "RuntimeError: the pool went away",
    )


def test_a_resume_runs_beside_a_dispatch(api, monkeypatch):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    started(api, "/api/dispatches", {"n": 1, "claims": 1})
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    monkeypatch.setattr(main, "model", lambda _: stub())
    reply = invoke({"operation": "resume_claim", "claim_id": "CLM-1001"})
    assert reply.json() == {"accepted": True}
    assert api.get("/api/claims/CLM-1001").json()["decision"]["paid_amount"] == 1250
    assert api.get("/api/dispatches/latest").json()["status"] == "running"


def test_an_evaluation_works_in_the_background(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    body = {"n": 5, "dataset": "held_out", "tiny": True}
    run_id = started(api, "/api/evaluations", body).json()["run_id"]
    assert invoke({"operation": "work_run", "run_id": run_id}).json() == {
        "accepted": True
    }
    with db.connect() as conn:
        run = conn.execute(text("SELECT * FROM agent_runs")).mappings().one()
    assert (run["kind"], run["dataset"], run["status"]) == (
        "evaluation",
        "held_out",
        "finished",
    )


def test_a_round_is_worked_then_carried_on_from_its_review(api, monkeypatch):
    monkeypatch.setattr(improver_api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(improver, "first_evaluations", lambda round_id: "")
    change = {
        "instructions": "Shorter",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Cheaper",
    }
    model = stub(tool_call("propose_change", change), AIMessage(content="Done."))
    monkeypatch.setattr(improver, "model", lambda: model)
    round_id = new_round(api)
    assert invoke({"operation": "work_round", "round_id": round_id}).json() == {
        "accepted": True
    }
    assert api.get("/api/rounds").json()["rounds"][0]["stage"] == "waiting_for_change"
    carry_on = {"operation": "carry_round_on", "round_id": round_id, "proposal_id": 1}
    # No review yet: nothing to carry on from.
    assert "refused" in invoke(carry_on).json()
    review(api, round_id, "reject", "Too short")
    assert "refused" in invoke({**carry_on, "proposal_id": 2}).json()
    assert invoke(carry_on).json() == {"accepted": True}
    assert api.get("/api/rounds").json()["rounds"][0]["stage"] == "finished"
    assert invoke({"operation": "work_round", "round_id": round_id}).json() == {
        "refused": f"Round {round_id} is finished"
    }


@pytest.mark.parametrize("fails", [False, True])
def test_the_ping_is_busy_while_work_goes_on(api, monkeypatch, fails):
    going = threading.Event()

    def work(round_id):
        going.wait(5)
        if fails:
            raise RuntimeError("the round failed")

    monkeypatch.setattr(improver, "work", work)
    round_id = new_round(api)
    with TestClient(entrypoint.app) as agent:
        answer = agent.post(
            "/invocations",
            json={"operation": "work_round", "round_id": round_id},
            headers=BEARER,
        )
        assert answer.json() == {"accepted": True}
        assert agent.get("/ping").json()["status"] == "HealthyBusy"
        going.set()
        settle()
        assert agent.get("/ping").json()["status"] == "Healthy"
