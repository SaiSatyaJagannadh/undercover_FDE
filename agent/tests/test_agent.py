from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import main
from backend.main import app


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model."""

    def bind_tools(self, tools, **kwargs):
        return self


def tool_call(name, args, call_id):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": call_id}]
    )


def script(payout, decision="approve"):
    """The replies of a model that reads the claim, decides it and pays it."""
    return [
        tool_call("get_claim", {"claim_id": "CLM-1001"}, "1"),
        tool_call("get_policy", {"policy_id": "POL-2001"}, "2"),
        tool_call("get_claim_history", {"customer_id": "CUS-3001"}, "3"),
        tool_call("read_section", {"document": "claims_manual", "number": 7}, "4"),
        tool_call(
            "record_decision",
            {
                "claim_id": "CLM-1001",
                "decision": decision,
                "payout": payout,
                "reason": "Covered under trip delay.",
                "policy_section": "3. Trip Delay",
            },
            "5",
        ),
        tool_call("pay_claim", {"claim_id": "CLM-1001", "amount": payout}, "6"),
        AIMessage(content=f"Approved ${payout}."),
    ]


@pytest.fixture
def api(monkeypatch):
    with TestClient(app) as client:
        monkeypatch.setattr(main, "backend", lambda: TestClient(app))
        yield client


def test_run_decides_and_pays(api):
    reply = main.run("CLM-1001", "t1", StubModel(messages=iter(script(420.0))))
    assert reply == "Approved $420.0."
    claim = api.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["paid_amount"] == 420.0
    steps = [step["text"] for step in claim["steps"]]
    assert steps[0] == "get_claim(claim_id=CLM-1001)"
    assert steps[-1] == "Approved $420.0."
    assert len(steps) == 7


def test_payment_over_the_limit_is_refused(api):
    main.run("CLM-1001", "t2", StubModel(messages=iter(script(1250.0))))
    claim = api.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "waiting_for_signoff"
    assert claim["decision"]["paid_amount"] is None


def test_refusal_goes_back_to_the_model(api):
    assert main.pay_claim.invoke({"claim_id": "CLM-1001", "amount": 1}).startswith(
        "Refused (409)"
    )


def test_cli_works_the_waiting_claims(api, monkeypatch, capsys):
    worked = []

    def fake_run(claim_id, thread_id):
        worked.append(claim_id)
        if claim_id == "CLM-1001":
            main.run(claim_id, thread_id, StubModel(messages=iter(script(420.0))))

    monkeypatch.setattr(cli, "run", fake_run)
    cli.main(["CLM-1001"])
    cli.main([])
    assert worked[0] == "CLM-1001"
    assert len(worked) == 25
    out = capsys.readouterr().out
    assert "CLM-1001: approve $420.00, decided" in out
    assert "CLM-1002: no decision recorded" in out


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model().model_name == "openai/gpt-6-luna"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"


def test_the_agent_never_sees_the_evals():
    for path in Path("agent").rglob("*.py"):
        if "tests" not in path.parts:
            assert "evals" not in path.read_text(encoding="utf-8"), path
