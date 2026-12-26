import time

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import text

from agent import api as http
from agent import improver, improver_api, main, service
from agent.tests.conftest import ClaimModel, script, stub, tool_call
from agent.tests.test_dispatcher import only
from backend import db
from backend.main import app
from signins import as_handler


def test_a_resume_ends_the_signed_off_claims_thread(api, monkeypatch):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    monkeypatch.setattr(main, "model", lambda _: stub())
    with TestClient(service.app) as agent:
        assert agent.get("/health").json() == {"status": "ok"}
        reply = agent.post("/claims/CLM-1001/resume")
    assert reply.json() == {"status": "resuming"}
    paid = api.get("/api/claims/CLM-1001").json()
    assert paid["status"] == "decided"
    assert paid["decision"]["paid_amount"] == 1250.0


def test_a_second_start_is_refused_while_a_run_works(api):
    with TestClient(service.app) as agent:
        with service.running:
            service.working_on["what"] = "A dispatch"
            refused = agent.post("/dispatches", json={"n": 3, "claims": 3})
        assert refused.status_code == 409
        assert refused.json()["detail"] == "A dispatch is running. Try again after it."
        assert agent.post("/dispatches", json={"n": 26, "claims": 3}).status_code == 422


def test_a_dispatch_works_in_the_background_then_frees_the_service(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    only("CLM-1001", "CLM-1002")
    with TestClient(service.app) as agent:
        assert agent.post("/dispatches", json={"n": 2, "claims": 3}).json() == {
            "status": "starting"
        }
    latest = api.get("/api/dispatches/latest").json()
    assert latest["status"] == "finished"
    assert latest["n"] == 2
    assert latest["summary"]["approved"] == 2
    assert not service.running.locked()


def test_the_service_stops_a_run_left_running_when_it_starts(api):
    settings = {
        "n": 3,
        "version": 1,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "claims": 25,
    }
    run_id = api.post("/api/runs/dispatches", json=settings).json()["run_id"]
    with TestClient(service.app):
        for _ in range(50):
            if api.get(f"/api/runs/{run_id}").json()["status"] == "stopped":
                break
            time.sleep(0.05)
    assert api.get(f"/api/runs/{run_id}").json()["status"] == "stopped"


def test_an_evaluation_starts_in_the_background(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    with TestClient(service.app) as agent:
        body = {"n": 5, "dataset": "held_out", "tiny": True}
        assert agent.post("/evaluations", json=body).json() == {"status": "starting"}
    with db.connect() as conn:
        run = conn.execute(text("SELECT * FROM agent_runs")).mappings().one()
    assert (run["kind"], run["dataset"], run["status"]) == (
        "evaluation",
        "held_out",
        "finished",
    )
    assert not service.running.locked()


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
    with TestClient(service.app) as agent:
        started = agent.post("/rounds", json={"handler_id": "HND-01"})
        assert started.json() == {"status": "starting"}
    page = api.get("/api/rounds").json()
    assert page["rounds"][0]["stage"] == "waiting_for_change"
    assert not service.running.locked()


def test_a_round_started_during_a_slow_startup_isnt_stopped(api, monkeypatch):
    call = http.call

    def slow_to_stop(method, path, *args, **kwargs):
        if path == "/api/runs/stop":
            time.sleep(1)
        return call(method, path, *args, **kwargs)

    def start(handler_id):
        body = {"thread_id": "round-early", "started_by": handler_id}
        api.post("/api/runs/rounds", json=body)

    monkeypatch.setattr(http, "call", slow_to_stop)
    monkeypatch.setattr(improver, "start", start)
    with TestClient(service.app) as agent:
        agent.post("/rounds", json={"handler_id": "HND-01"})
    page = api.get("/api/rounds").json()
    assert page["rounds"][0]["stage"] != "stopped"


def test_an_approval_is_refused_while_a_dispatch_runs_and_nothing_is_recorded(api):
    created = api.post(
        "/api/runs/rounds", json={"thread_id": "round-busy", "started_by": "HND-01"}
    ).json()
    round_id = created["round_id"]
    proposal = {"kind": "recipe", "args": {"recipe": "Better", "reason": "R"}}
    api.post(f"/api/runs/rounds/{round_id}/proposal", json=proposal)
    with TestClient(service.app) as agent:
        with service.running:
            service.working_on["what"] = "A dispatch"
            body = {"decision": "approve", "message": "", "handler_id": "HND-01"}
            refused = agent.post(f"/rounds/{round_id}/decision", json=body)
        assert refused.status_code == 409
        assert refused.json()["detail"] == "A dispatch is running. Try again after it."
    state = api.get(f"/api/runs/rounds/{round_id}").json()
    assert state["stage"] == "waiting_for_recipe"
    assert state["proposal"]["args"]["recipe"] == "Better"


def test_the_service_wont_start_without_the_key(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with (
        pytest.raises(RuntimeError, match="UNDERCOVER_API_KEY"),
        TestClient(service.app),
    ):
        pass
