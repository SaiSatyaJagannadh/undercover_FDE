"""A decision sent back with a note is decided again by the agent."""

from fastapi.testclient import TestClient

from agent import dispatcher, main, service
from agent.tests.conftest import script, stub
from agent.tests.test_memory import StandInMemory, memory_on
from agent.tests.test_pause import thread
from signins import AGENT, as_handler

NOTE = "The airline paid $350 already. Check it was taken off."
SETTINGS = {
    "n": 1,
    "version": 1,
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
    "claims": 1,
}


def sent_back(api):
    """CLM-1001 approved over the limit, paused, and sent back with the note."""
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    answered = api.post(
        "/api/claims/CLM-1001/send-back", json={"note": NOTE}, headers=as_handler()
    )
    assert answered.json()["status"] == "sent_back"


def test_a_new_decision_within_the_limit_is_paid(api, monkeypatch):
    saved = memory_on(monkeypatch, StandInMemory())
    sent_back(api)
    line = main.work_claim("CLM-1001", None, stub(*script(payout=900.0)[3:]))
    assert line == "CLM-1001: approve $900.00, decided"
    worked = api.get("/api/claims/CLM-1001").json()
    assert worked["decision"]["paid_amount"] == 900.0
    assert worked["sent_back"][0]["decision"]["payout"] == 1250.0
    state = thread()
    note = next(m for m in state.values["messages"] if NOTE in str(m.content))
    assert "Dana Whitfield, a senior claims handler, sent your decision back" in (
        note.content
    )
    assert main.SENT_BACK in note.content
    # The model calls start again from the note: three after it.
    assert state.values["model_calls"] == 3
    # Only the decision that stood is saved to memory.
    assert len(saved.events) == 2
    assert "900" in str(saved.events[1][1].content)


def test_a_new_decision_over_the_limit_waits_for_sign_off_again(api):
    sent_back(api)
    line = main.work_claim("CLM-1001", None, stub(*script(payout=1200.0)[3:]))
    assert line == "CLM-1001: approve $1,200.00, waiting_for_signoff"
    assert main.is_paused("CLM-1001")
    signed = api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    assert signed.json()["decision"]["paid_amount"] == 1200.0


def test_the_resume_takes_the_claim_and_a_dispatch_then_leaves_it(api, monkeypatch):
    sent_back(api)
    monkeypatch.setattr(main, "model", lambda _: stub(*script(payout=900.0)[3:]))
    with TestClient(service.app) as agent:
        assert agent.post("/claims/CLM-1001/resume").json() == {"status": "resuming"}
        refused = agent.post("/claims/CLM-1001/resume")
    assert refused.status_code == 409
    assert api.get("/api/claims/CLM-1001").json()["status"] == "decided"
    # Taken once: a dispatch asking after the resume gets nothing.
    taken = api.post(
        "/api/claims/CLM-1001/take", json={"by": "dispatch"}, headers=AGENT
    )
    assert taken.status_code == 409


def test_a_send_back_the_agent_never_got_is_worked_by_the_next_dispatch(
    api, monkeypatch
):
    # The agent isn't running, so the send back's call to it fails.
    sent_back(api)
    monkeypatch.setattr(main, "model", lambda _: stub(*script(payout=900.0)[3:]))
    run = api.post("/api/runs/dispatches", json=SETTINGS, headers=AGENT).json()
    assert [found["claim_id"] for found in run["claims"]] == ["CLM-1001"]
    dispatcher.work(run["run_id"], 1)
    worked = api.get("/api/claims/CLM-1001").json()
    assert worked["status"] == "decided"
    assert worked["decision"]["paid_amount"] == 900.0
