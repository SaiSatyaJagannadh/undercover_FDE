import pytest
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import main, queue
from agent.tests.conftest import BrokenModel, script, stub, tool_call


@pytest.fixture
def claim_models(monkeypatch):
    """Set the models the claim agents get, one per claim worked, in order."""
    models = []
    monkeypatch.setattr(main, "model", lambda: models.pop(0))
    return models


def todos(*items):
    return tool_call(
        "write_todos",
        {
            "todos": [
                {"claim_id": claim_id, "text": f"Work {claim_id}", "status": status}
                for claim_id, status in items
            ]
        },
    )


def work(claim_id):
    return tool_call("work_claim", {"claim_id": claim_id})


def status(api, claim_id):
    return api.get(f"/api/claims/{claim_id}").json()["status"]


def test_a_run_plans_works_and_summarizes(api, claim_models):
    claim_models += [stub(*script("CLM-1001")), stub(*script("CLM-1002"))]
    reply = queue.run_queue(
        2,
        "q1",
        stub(
            tool_call("list_waiting_claims", {}),
            todos(("CLM-1001", "pending"), ("CLM-1002", "pending")),
            work("CLM-1001"),
            work("CLM-1002"),
            todos(("CLM-1001", "completed"), ("CLM-1002", "completed")),
            AIMessage(content="Two approved, $840.00 paid."),
        ),
    )
    assert reply == "Two approved, $840.00 paid."
    run = api.get("/api/runs/latest").json()
    assert run["summary"] == reply
    assert [todo["status"] for todo in run["todos"]] == ["completed", "completed"]
    assert status(api, "CLM-1002") == "decided"
    assert status(api, "CLM-1003") == "waiting"


def test_the_cap_leaves_the_rest_waiting(api, claim_models):
    claim_models.append(stub(*script("CLM-1001")))
    queue.run_queue(
        1, "q2", stub(work("CLM-1001"), work("CLM-1002"), AIMessage(content="Done."))
    )
    assert status(api, "CLM-1001") == "decided"
    assert status(api, "CLM-1002") == "waiting"
    assert api.get("/api/claims/CLM-1002").json()["steps"] == []


def test_a_failed_claim_does_not_stop_the_run_and_is_tried_again(api, claim_models):
    claim_models += [
        BrokenModel(messages=iter([])),
        stub(*script("CLM-1002")),
        stub(*script("CLM-1001")),
    ]
    reply = queue.run_queue(
        2,
        "q3",
        stub(
            work("CLM-1001"),
            work("CLM-1002"),
            AIMessage(content="One failed."),
            work("CLM-1001"),
            AIMessage(content="Both decided."),
        ),
    )
    assert reply == "Both decided."
    assert status(api, "CLM-1001") == "decided"
    assert status(api, "CLM-1002") == "decided"


def test_a_claim_that_fails_twice_is_left_for_a_handler(api, claim_models):
    claim_models += [BrokenModel(messages=iter([])), BrokenModel(messages=iter([]))]
    reply = queue.run_queue(
        1,
        "q4",
        stub(
            work("CLM-1001"),
            AIMessage(content="It failed."),
            work("CLM-1001"),
            AIMessage(content="Left for a handler."),
        ),
    )
    assert reply == "Left for a handler."
    assert status(api, "CLM-1001") == "needs_handler"
    assert api.get("/api/runs/latest").json()["summary"] == reply


def test_the_check_finds_a_missed_claim(api, claim_models):
    claim_models += [stub(*script("CLM-1001")), stub(*script("CLM-1002"))]
    queue.run_queue(
        2,
        "q5",
        stub(
            work("CLM-1001"),
            AIMessage(content="Done, I think."),
            work("CLM-1002"),
            AIMessage(content="Two decided."),
        ),
    )
    assert status(api, "CLM-1002") == "decided"


def test_the_cli(api, monkeypatch, capsys):
    runs = []
    monkeypatch.setattr(cli, "run_queue", lambda cap, thread: runs.append(cap) or "ok")
    cli.main(["--cap", "5"])
    cli.main([])
    assert runs == [5, 25]
    assert capsys.readouterr().out == "ok\nok\n"


def test_a_run_whose_queue_agent_fails_still_finishes(api):
    reply = queue.run_queue(3, "q6", BrokenModel(messages=iter([])))
    assert reply.startswith("The run stopped early: TimeoutError")
    run = api.get("/api/runs/latest").json()
    assert run["finished_at"]
    assert run["summary"] == reply
