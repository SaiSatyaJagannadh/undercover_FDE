import json
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import main
from agent.tests.conftest import BrokenModel, script, stub, tool_call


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
    assert steps[-1] == "CLM-1001: approve $420.0."


def test_payment_over_the_limit_waits_for_signoff(api):
    line = main.work_claim("CLM-1001", stub(*script(payout=1250.0)))
    assert line == "CLM-1001: approve $1,250.00, waiting_for_signoff"
    assert claim(api)["decision"]["paid_amount"] is None


def test_an_approval_the_agent_did_not_pay_is_paid(api):
    replies = script()
    del replies[4]
    main.work_claim("CLM-1001", stub(*replies))
    assert claim(api)["decision"]["paid_amount"] == 420.0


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
    assert main.pay_claim.invoke({"claim_id": "CLM-1001", "amount": 1}).startswith(
        "Refused (409)"
    )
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
