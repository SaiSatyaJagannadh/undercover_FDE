import pytest
from fastapi.testclient import TestClient
from langchain.agents.middleware import ModelRetryMiddleware
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent import main
from backend.main import app


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model."""

    def bind_tools(self, tools, **kwargs):
        return self


class StoppedModel(StubModel):
    """A model whose process is stopped, as by Ctrl-C, once its replies run out."""

    def _generate(self, *args, **kwargs):
        try:
            return super()._generate(*args, **kwargs)
        except StopIteration:
            raise KeyboardInterrupt from None


class BrokenModel(StubModel):
    """A chat model whose provider always fails."""

    def _generate(self, *args, **kwargs):
        raise TimeoutError("the provider timed out")


def tool_call(name, args, call_id="1"):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": call_id}]
    )


def script(claim_id="CLM-1001", payout=420.0, decision="approve"):
    """The replies of a model that reads a claim and decides it."""
    return [
        tool_call("get_claim", {"claim_id": claim_id}),
        tool_call("list_documents", {}),
        tool_call("read_section", {"document": "claims_manual", "number": 7}),
        tool_call(
            "record_decision",
            {
                "claim_id": claim_id,
                "decision": decision,
                "payout": payout,
                "reason": "Covered under trip delay.",
                "policy_section": "3. Trip Delay",
            },
        ),
        AIMessage(content=f"{claim_id}: {decision} ${payout}."),
    ]


def stub(*replies):
    return StubModel(messages=iter(replies))


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(
        main,
        "retries",
        lambda: ModelRetryMiddleware(
            max_retries=1, initial_delay=0, on_failure="error"
        ),
    )
    saver = InMemorySaver()
    monkeypatch.setattr(main, "checkpointer", lambda: saver)
    with TestClient(app) as client:
        monkeypatch.setattr(main, "backend", lambda: TestClient(app))
        yield client
