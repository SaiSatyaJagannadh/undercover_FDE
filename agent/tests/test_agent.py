import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import main
from agent.tests.conftest import BrokenModel, StoppedModel, script, stub, tool_call


def claim(api, claim_id="CLM-1001"):
    return api.get(f"/api/claims/{claim_id}").json()


def test_a_claim_is_decided_and_paid(api):
    line = main.work_claim("CLM-1001", stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    worked = claim(api)
    assert worked["decision"]["paid_amount"] == 420.0
    steps = [step["text"] for step in worked["steps"]]
    assert steps[0] == "get_claim(claim_id=CLM-1001)"
    assert "Read the claims manual, section 7" in steps
    assert steps[-2:] == ["CLM-1001: approve $420.0.", "Paid $420.00"]
    assert worked["decision"]["paid_at"]


def test_payment_over_the_limit_waits_for_signoff(api):
    line = main.work_claim("CLM-1001", stub(*script(payout=1250.0)))
    assert line == "CLM-1001: approve $1,250.00, waiting_for_signoff"
    assert claim(api)["decision"]["paid_amount"] is None
    held = graph_state("CLM-1001-1")
    assert held.next == ("wait",)
    assert held.values["model_calls"] == len(script())


def test_a_sign_off_picks_the_claim_up_and_pays_it_once(api):
    main.work_claim("CLM-1001", stub(*script(payout=1250.0)))
    api.post("/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"})
    assert claim(api)["status"] == "in_progress"
    # The model is not called again: the graph carries on from where it waited.
    line = main.work_claim("CLM-1001", stub())
    assert line == "CLM-1001: approve $1,250.00, decided"
    paid = claim(api)
    assert paid["decision"]["paid_amount"] == 1250.0
    assert paid["decision"]["signed_off_by"] == "HND-01"
    assert [s["text"] for s in paid["steps"]].count("Paid $1,250.00") == 1
    assert main.work_claim("CLM-1001", stub()).endswith("It is decided.")


def test_a_claim_stopped_partway_carries_on(api):
    replies = script()
    with pytest.raises(KeyboardInterrupt):
        main.work_claim("CLM-1001", StoppedModel(messages=iter(replies[:2])))
    stopped = claim(api)
    assert stopped["status"] == "in_progress"
    assert stopped["attempts"] == 1
    line = main.work_claim("CLM-1001", stub(*replies[2:]))
    assert line == "CLM-1001: approve $420.00, decided"
    worked = claim(api)
    assert worked["attempts"] == 1
    steps = [step["text"] for step in worked["steps"]]
    assert steps.count("get_claim(claim_id=CLM-1001)") == 1
    assert steps.count("list_documents()") == 1
    assert graph_state("CLM-1001-1").values["model_calls"] == len(replies)


def test_a_claim_that_fails_starts_afresh(api):
    main.work_claim("CLM-1001", BrokenModel(messages=iter([])))
    line = main.work_claim("CLM-1001", stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    assert claim(api)["attempts"] == 2
    assert graph_state("CLM-1001-2").values["model_calls"] == len(script())


def test_too_many_model_calls(api):
    calls = [tool_call("list_documents", {}, str(n)) for n in range(31)]
    line = main.work_claim("CLM-1001", stub(*calls))
    assert line.endswith("it made more than 30 model calls")
    assert claim(api)["status"] == "waiting"


def test_an_unknown_claim(api):
    assert main.work_claim("CLM-9999", stub()).startswith("CLM-9999: not started")


def graph_state(thread_id):
    graph = main.build(stub(), main.checkpointer())
    return graph.get_state({"configurable": {"thread_id": thread_id}})


def test_a_provider_failure_puts_the_claim_back(api):
    line = main.work_claim("CLM-1001", BrokenModel(messages=iter([])))
    assert line.startswith("CLM-1001: failed, back in the queue. TimeoutError")
    worked = claim(api)
    assert worked["status"] == "waiting"
    assert worked["steps"][-1]["text"].startswith("Failed: TimeoutError")


def test_a_claim_that_ends_without_a_decision_is_put_back(api):
    line = main.work_claim("CLM-1001", stub(AIMessage(content="I am not sure.")))
    assert line.endswith("back in the queue. it ended without recording a decision")
    assert claim(api)["status"] == "waiting"


def test_a_second_failure_leaves_it_for_a_handler(api):
    main.work_claim("CLM-1001", BrokenModel(messages=iter([])))
    line = main.work_claim("CLM-1001", BrokenModel(messages=iter([])))
    assert "left for a handler" in line
    assert claim(api)["status"] == "needs_handler"
    assert main.work_claim("CLM-1001", stub(*script())).startswith(
        "CLM-1001: not started"
    )


def test_a_refusal_goes_back_to_the_model(api):
    refused = main.record_decision.invoke(
        {
            "claim_id": "CLM-1001",
            "decision": "approve",
            "payout": 1,
            "reason": "x",
            "policy_section": "3",
        }
    )
    assert refused.startswith("Refused (409)")
    reply = main.read_section.invoke({"document": "claims_manual", "number": 10})
    assert "Meals without receipts" in reply


def test_the_cli_works_one_claim(api, monkeypatch, capsys):
    monkeypatch.setattr(cli, "work_claim", lambda claim_id: f"{claim_id}: worked")
    cli.main(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001: worked\n"


def test_describe():
    message = tool_call("get_policy", {"policy_id": "POL-2001"})
    assert main.describe(message) == ["get_policy(policy_id=POL-2001)"]


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model().model_name == "deepseek/deepseek-v4.1-flash"
    assert main.model().reasoning_effort == "low"
    assert main.model().max_tokens == 8192
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"


def test_the_agent_never_sees_the_evals():
    for path in Path("agent").rglob("*.py"):
        if "tests" not in path.parts:
            assert "evals" not in path.read_text(encoding="utf-8"), path


def test_the_payout_tool_works_out_the_payout(api):
    reply = main.calculate_payout.invoke(
        {
            "policy_id": "POL-2007",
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
        }
    )
    assert '"payout":50.0' in reply
    replies = script(payout=50.0)
    replies.insert(3, tool_call("calculate_payout", json.loads(PAYOUT_ARGS)))
    main.work_claim("CLM-1001", stub(*replies))
    worked = claim(api)
    assert worked["decision"]["payout"] == 50.0
    assert any(s["text"].startswith("calculate_payout(") for s in worked["steps"])


PAYOUT_ARGS = (
    '{"policy_id": "POL-2007", "benefit": "baggage", "paid_by_others": 0, "lines":'
    ' [{"description": "Suitcase", "amount": 239.99, "quantity": 1, "kind": "item",'
    ' "nights": 0, "hours": 0}]}'
)


def test_tracing_is_on_only_with_langfuse_keys(monkeypatch):
    assert "callbacks" not in main.config("CLM-1001-1")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    traced: dict[str, Any] = dict(main.config("CLM-1001-1"))
    assert traced["metadata"] == {"langfuse_session_id": "CLM-1001-1"}
    assert isinstance(traced["callbacks"][0], main.CallbackHandler)
