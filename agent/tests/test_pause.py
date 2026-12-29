"""The claim graph pauses for a handler's answer, and resumes with it."""

from fastapi.testclient import TestClient

from agent import gateway, main, service, tools
from agent.tests.conftest import script, stub
from agent.tests.test_memory import StandInMemory, memory_on
from signins import AGENT, as_handler

SETTINGS = {"n": 1, "version": 1, "model": "openai/gpt-6-luna"}


def thread(claim_id="CLM-1001"):
    graph = main.build(stub(), main.checkpointer(), "")
    return graph.get_state({"configurable": {"thread_id": f"{claim_id}-1"}})


def test_an_approval_over_the_limit_pauses_with_its_place_saved(api, monkeypatch):
    saved = memory_on(monkeypatch, StandInMemory())
    line = main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    assert line == "CLM-1001: approve $1,250.00, waiting_for_signoff"
    assert main.is_paused("CLM-1001")
    assert thread().interrupts
    # Nothing is saved to memory until the work ends.
    assert saved.events == []


def test_a_payment_the_gateway_refused_pauses(api, monkeypatch):
    def refused(config, payout):
        raise gateway.RefusedByGateway("Tool Execution Denied")

    monkeypatch.setattr(tools, "pay", refused)
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, waiting_for_signoff"
    assert main.is_paused("CLM-1001")


def test_an_evaluation_s_copy_doesn_t_pause(api):
    run = api.post(
        "/api/runs/evaluations",
        json={
            **SETTINGS,
            "reasoning_effort": "low",
            "dataset": "evaluation",
            "tiny": True,
            "round_id": None,
        },
        headers=AGENT,
    ).json()
    copy_id = run["claims"][0]["claim_id"]
    main.work_claim(copy_id, run["run_id"], stub(*script(copy_id, payout=1250.0)))
    assert api.get(f"/api/claims/{copy_id}").json()["status"] == "waiting_for_signoff"
    assert not main.is_paused(copy_id)
    assert thread(copy_id).next == ()


def test_a_resume_after_a_sign_off_ends_the_work_and_saves_it(api, monkeypatch):
    saved = memory_on(monkeypatch, StandInMemory())
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    line = main.work_claim("CLM-1001", None, stub())
    assert line == "CLM-1001: approve $1,250.00, decided"
    assert not main.is_paused("CLM-1001")
    assert thread().next == ()
    assert len(saved.events) == 2


def test_resume_claim_refuses_a_claim_that_isn_t_paused(api):
    with TestClient(service.app) as agent:
        refused = agent.post("/claims/CLM-1001/resume")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "CLM-1001 isn't waiting for a handler's answer"
