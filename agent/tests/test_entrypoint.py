"""The agent as an AgentCore app: payloads naming operations, work in the background."""

import importlib
import sys
import threading

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import text

from agent import entrypoint, improver, improver_api, main
from agent.tests.conftest import (
    BEARER,
    ClaimModel,
    invoke,
    script,
    settle,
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


def test_off_runtime_the_key_is_needed(api):
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        refused = invoke({"operation": "start_round", "handler_id": "HND-01"}, headers)
        assert refused.status_code == 401
    assert api.get("/api/rounds").json()["rounds"] == []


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
        {"operation": "start_dispatch", "n": 3},
        {"operation": "start_dispatch", "n": 26, "claims": 3},
        {},
    ):
        assert invoke(payload).status_code == 400, payload
    missing = invoke({"operation": "start_dispatch", "n": 3}).json()["error"]
    assert "claims" in missing


def test_the_first_run_stops_a_run_left_running(api, monkeypatch):
    run_id = api.post("/api/runs/dispatches", json=SETTINGS).json()["run_id"]
    invoke({"operation": "health"})
    assert api.get(f"/api/runs/{run_id}").json()["status"] == "running"
    monkeypatch.setattr(improver, "start", lambda handler_id: None)
    invoke({"operation": "start_round", "handler_id": "HND-01"})
    assert api.get(f"/api/runs/{run_id}").json()["status"] == "stopped"


def test_a_resume_ends_the_signed_off_claims_thread(api, monkeypatch):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    monkeypatch.setattr(main, "model", lambda _: stub())
    reply = invoke({"operation": "resume_claim", "claim_id": "CLM-1001"})
    assert reply.json() == {"accepted": True}
    paid = api.get("/api/claims/CLM-1001").json()
    assert paid["status"] == "decided"
    assert paid["decision"]["paid_amount"] == 1250.0


def test_a_second_start_is_refused_while_a_run_works(api):
    with entrypoint.running:
        entrypoint.working_on["what"] = "A dispatch"
        refused = invoke({"operation": "start_dispatch", "n": 3, "claims": 3})
    assert refused.json() == {"refused": "A dispatch is running. Try again after it."}


def test_a_dispatch_works_in_the_background_then_frees_the_agent(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    only("CLM-1001", "CLM-1002")
    started = invoke({"operation": "start_dispatch", "n": 2, "claims": 3})
    assert started.json() == {"accepted": True}
    latest = api.get("/api/dispatches/latest").json()
    assert latest["status"] == "finished"
    assert latest["summary"]["approved"] == 2
    assert not entrypoint.running.locked()


def test_an_evaluation_starts_in_the_background(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    body = {"operation": "start_evaluation", "n": 5, "dataset": "held_out"}
    assert invoke({**body, "tiny": True}).json() == {"accepted": True}
    with db.connect() as conn:
        run = conn.execute(text("SELECT * FROM agent_runs")).mappings().one()
    assert (run["kind"], run["dataset"], run["status"]) == (
        "evaluation",
        "held_out",
        "finished",
    )


def test_a_round_starts_in_the_background_and_waits_for_a_handler(api, monkeypatch):
    monkeypatch.setattr(improver_api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(improver, "first_evaluations", lambda round_id: "")
    change = {
        "instructions": "Shorter",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Cheaper",
    }
    replies = [tool_call("propose_change", change), AIMessage(content="Done.")]
    monkeypatch.setattr(improver, "model", lambda: stub(*replies))
    started = invoke({"operation": "start_round", "handler_id": "HND-01"})
    assert started.json() == {"accepted": True}
    page = api.get("/api/rounds").json()
    assert page["rounds"][0]["stage"] == "waiting_for_change"


def test_an_approval_is_refused_while_a_dispatch_runs_and_nothing_is_recorded(api):
    created = api.post(
        "/api/runs/rounds", json={"thread_id": "round-busy", "started_by": "HND-01"}
    ).json()
    round_id = created["round_id"]
    proposal = {"kind": "recipe", "args": {"recipe": "Better", "reason": "R"}}
    api.post(f"/api/runs/rounds/{round_id}/proposal", json=proposal)
    decision = {
        "operation": "decide_proposal",
        "round_id": round_id,
        "decision": "approve",
        "message": "",
        "handler_id": "HND-01",
    }
    with entrypoint.running:
        entrypoint.working_on["what"] = "A dispatch"
        refused = invoke(decision)
    assert refused.json() == {"refused": "A dispatch is running. Try again after it."}
    state = api.get(f"/api/runs/rounds/{round_id}").json()
    assert state["stage"] == "waiting_for_recipe"


@pytest.mark.parametrize("fails", [False, True])
def test_the_ping_is_busy_while_work_goes_on(api, monkeypatch, fails):
    going = threading.Event()

    def work(handler_id):
        going.wait(5)
        if fails:
            raise RuntimeError("the round failed")

    monkeypatch.setattr(improver, "start", work)
    with TestClient(entrypoint.app) as agent:
        started = agent.post(
            "/invocations",
            json={"operation": "start_round", "handler_id": "HND-01"},
            headers=BEARER,
        )
        assert started.json() == {"accepted": True}
        assert agent.get("/ping").json()["status"] == "HealthyBusy"
        going.set()
        settle()
        assert agent.get("/ping").json()["status"] == "Healthy"
    assert not entrypoint.running.locked()
