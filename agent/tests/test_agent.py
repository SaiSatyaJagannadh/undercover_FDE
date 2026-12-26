import json
import time
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from sqlalchemy import text

from agent import __main__ as cli
from agent import api as http
from agent import main, tools
from agent.tests.conftest import BrokenModel, StoppedModel, script, stub, tool_call
from backend import db
from signins import as_handler


def claim(api, claim_id="CLM-1001"):
    return api.get(f"/api/claims/{claim_id}").json()


def test_a_claim_is_decided_and_paid(api):
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    worked = claim(api)
    assert worked["decision"]["paid_amount"] == 420.0
    steps = [step["text"] for step in worked["steps"]]
    assert steps[0] == "Security check: nothing found. Nothing unusual."
    assert steps[1] == "get_claim()"
    assert "Read the claims manual, section 7, from claims_manual.md" in steps
    assert steps[-2:] == ["CLM-1001: approve $420.0.", "Paid $420.00"]
    assert worked["decision"]["paid_at"]
    assert worked["decision"]["decided_by"] == "The UnderCover Agent, version 1"
    assert worked["decision"]["calculation"]["payout"] == 420.0


def test_payment_over_the_limit_waits_for_signoff(api):
    line = main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    assert line == "CLM-1001: approve $1,250.00, waiting_for_signoff"
    assert claim(api)["decision"]["paid_amount"] is None
    held = graph_state("CLM-1001-1")
    assert held.next == ("wait",)
    assert held.values["model_calls"] == len(script())


def test_a_resume_after_a_sign_off_ends_the_claim_without_paying(api, monkeypatch):
    main.work_claim("CLM-1001", None, stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    assert claim(api)["status"] == "decided"
    paths = []
    sent = http.call
    monkeypatch.setattr(
        http,
        "call",
        lambda method, path, body=None: paths.append(path) or sent(method, path, body),
    )
    # The model is not called again: the graph carries on from where it waited.
    line = main.work_claim("CLM-1001", None, stub())
    assert line == "CLM-1001: approve $1,250.00, decided"
    assert not [path for path in paths if path.endswith("/payment")]
    assert graph_state("CLM-1001-1").next == ()
    paid = claim(api)
    assert paid["decision"]["paid_amount"] == 1250.0
    assert "Paid $1,250.00" not in [s["text"] for s in paid["steps"]]
    assert main.work_claim("CLM-1001", None, stub()).endswith("It is decided.")


def test_a_claim_stopped_partway_carries_on(api):
    replies = script()
    with pytest.raises(KeyboardInterrupt):
        main.work_claim("CLM-1001", None, StoppedModel(messages=iter(replies[:2])))
    stopped = claim(api)
    assert stopped["status"] == "in_progress"
    assert stopped["attempts"] == 1
    line = main.work_claim("CLM-1001", None, stub(*replies[2:]))
    assert line == "CLM-1001: approve $420.00, decided"
    worked = claim(api)
    assert worked["attempts"] == 1
    steps = [step["text"] for step in worked["steps"]]
    assert steps.count("get_claim()") == 1
    assert steps.count("search_documents(query=delay)") == 1
    assert graph_state("CLM-1001-1").values["model_calls"] == len(replies)


def test_a_claim_that_fails_starts_afresh(api):
    main.work_claim("CLM-1001", None, BrokenModel(messages=iter([])))
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    assert claim(api)["attempts"] == 2
    assert graph_state("CLM-1001-2").values["model_calls"] == len(script())


def test_too_many_model_calls(api):
    calls = [tool_call("get_claim_rules", {}, str(n)) for n in range(31)]
    line = main.work_claim("CLM-1001", None, stub(*calls))
    assert line.endswith("it made more than 30 model calls")
    assert claim(api)["status"] == "waiting"


def test_an_unknown_claim(api):
    assert main.work_claim("CLM-9999", None, stub()).startswith("CLM-9999: not started")


def graph_state(thread_id):
    graph = main.build(stub(), main.checkpointer(), "")
    return graph.get_state({"configurable": {"thread_id": thread_id}})


def test_a_provider_failure_puts_the_claim_back(api):
    line = main.work_claim("CLM-1001", None, BrokenModel(messages=iter([])))
    assert line.startswith("CLM-1001: failed, back in the queue. TimeoutError")
    worked = claim(api)
    assert worked["status"] == "waiting"
    assert worked["steps"][-1]["text"].startswith("Failed: TimeoutError")


def test_a_claim_that_ends_without_a_decision_is_put_back(api):
    line = main.work_claim("CLM-1001", None, stub(AIMessage(content="I am not sure.")))
    assert line.endswith("back in the queue. it ended without recording a decision")
    assert claim(api)["status"] == "waiting"


def test_a_second_failure_leaves_it_for_a_handler(api):
    main.work_claim("CLM-1001", None, BrokenModel(messages=iter([])))
    line = main.work_claim("CLM-1001", None, BrokenModel(messages=iter([])))
    assert "left for a handler" in line
    assert claim(api)["status"] == "needs_handler"
    assert main.work_claim("CLM-1001", None, stub(*script())).startswith(
        "CLM-1001: not started"
    )


def test_a_refusal_goes_back_to_the_model(api):
    known = RunnableConfig(configurable={"claim_id": "CLM-1001", "decided_by": "x"})
    refused = tools.record_decision.invoke(
        {"decision": "approve", "payout": 1, "reason": "x", "policy_section": "3"},
        known,
    )
    assert refused.startswith("Refused (409)")
    reply = tools.read_section.invoke(
        {"document": "claims_manual", "number": 10}, known
    )
    assert "Meals without receipts" in reply


def test_the_cli_works_one_claim(api, monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "work_claim", lambda claim_id, run_id: f"{claim_id}: worked"
    )
    cli.main(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001: worked\n"


def test_describe():
    message = tool_call("get_policy", {"policy_id": "POL-2001"})
    assert main.describe(message) == [("get_policy(policy_id=POL-2001)", "tool_call")]


def test_the_model_comes_from_the_version(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    version = {"model": "openai/gpt-6-luna", "reasoning_effort": "none"}
    assert main.model(version).model_name == "openai/gpt-6-luna"
    # none is a real level for Luna, so it is passed on.
    assert main.model(version).reasoning_effort == "none"
    assert main.model(version).max_tokens == 8192
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model(version).model_name == "openrouter/free"
    assert main.model(version).reasoning_effort is None
    assert main.model_settings(version) == ("openrouter/free", "default")


def test_the_agent_never_sees_the_evals():
    for path in Path("agent").rglob("*.py"):
        if "tests" not in path.parts:
            assert "evals" not in path.read_text(encoding="utf-8"), path


def test_the_payout_tool_works_out_the_payout(api):
    reply = tools.calculate_payout.invoke(
        {
            "benefit": "baggage",
            "lines": [
                {
                    "description": "Suitcase",
                    "amount": 239.99,
                    "quantity": 1,
                    "kind": "item",
                    "nights": 0,
                    "hours": 0,
                }
            ],
            "paid_by_others": 0,
        },
        RunnableConfig(configurable={"claim_id": "CLM-1007", "policy_id": "POL-2007"}),
    )
    assert '"payout":50.0' in reply
    replies = script(payout=50.0)
    replies.insert(3, tool_call("calculate_payout", json.loads(PAYOUT_ARGS)))
    main.work_claim("CLM-1001", None, stub(*replies))
    worked = claim(api)
    assert worked["decision"]["payout"] == 50.0
    assert any(s["text"].startswith("calculate_payout(") for s in worked["steps"])


PAYOUT_ARGS = (
    '{"benefit": "baggage", "paid_by_others": 0, "lines":'
    ' [{"description": "Suitcase", "amount": 239.99, "quantity": 1, "kind": "item",'
    ' "nights": 0, "hours": 0}]}'
)


def test_tracing_is_on_only_with_langfuse_keys(monkeypatch):
    assert "callbacks" not in main.config("CLM-1001-1", 7)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    traced: dict[str, Any] = dict(main.config("CLM-1001-1", 7))
    assert traced["metadata"] == {
        "langfuse_session_id": "CLM-1001-1",
        "langfuse_tags": ["run-7"],
    }
    assert main.tags(None) == []
    assert isinstance(traced["callbacks"][0], main.CallbackHandler)


def records(table, claim_id="CLM-1001"):
    with db.connect() as conn:
        found = conn.execute(
            text(f"SELECT * FROM {table} WHERE claim_id = :id"),  # noqa: S608
            {"id": claim_id},
        )
        return [dict(row) for row in found.mappings()]


def priced(reply, cost):
    reply.usage_metadata = {
        "input_tokens": 1000,
        "output_tokens": 50,
        "total_tokens": 1050,
    }
    reply.response_metadata = {"token_usage": {"cost": cost}}
    return reply


def test_each_model_call_is_recorded_with_its_run(api):
    replies = [priced(reply, 0.002) for reply in script()]
    settings = {"n": 1, "version": 1, "model": "m", "reasoning_effort": "low"}
    settings["claims"] = 25
    run_id = api.post("/api/runs/dispatches", json=settings).json()["run_id"]
    main.work_claim("CLM-1001", run_id, stub(*replies))
    calls = records("model_calls")
    # The security check's call comes first, then the claim agent's.
    assert len(calls) == 1 + len(replies)
    assert {call["run_id"] for call in calls} == {run_id}
    assert sum(call["cost"] for call in calls) == pytest.approx(0.002 * len(replies))
    assert calls[1]["input_tokens"] == 1000
    assert calls[1]["output_tokens"] == 50


def test_working_time_leaves_out_the_wait_for_a_sign_off(api):
    main.work_claim("CLM-1001", 7, stub(*script(payout=1250.0)))
    time.sleep(1.2)
    api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    main.work_claim("CLM-1001", None, stub())
    spans = records("work_spans")
    assert [span["run_id"] for span in spans] == [7, None]
    assert all(span["seconds"] < 1 for span in spans)


def test_the_cli_without_a_claim_points_to_the_dashboard(capsys):
    cli.main([])
    assert "Start a dispatch from the dashboard" in capsys.readouterr().out
