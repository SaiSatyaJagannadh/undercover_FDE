import time

from fastapi.testclient import TestClient
from sqlalchemy import text

from agent import main, service
from agent.tests.conftest import ClaimModel, script, stub
from agent.tests.test_dispatcher import only
from backend import db
from signins import as_handler


def test_a_resume_pays_the_signed_off_claim(api, monkeypatch):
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
            refused = agent.post("/dispatches", json={"n": 3})
        assert refused.status_code == 409
        assert refused.json()["detail"] == "A dispatch or evaluation is already running"
        assert agent.post("/dispatches", json={"n": 26}).status_code == 422


def test_a_dispatch_works_in_the_background_then_frees_the_service(api, monkeypatch):
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    only("CLM-1001", "CLM-1002")
    with TestClient(service.app) as agent:
        assert agent.post("/dispatches", json={"n": 2}).json() == {"status": "starting"}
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
