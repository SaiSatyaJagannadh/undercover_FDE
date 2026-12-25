import re

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from agent import main
from backend.main import app
from signins import AGENT, as_handler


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
    saver = InMemorySaver()
    monkeypatch.setattr(main, "checkpointer", lambda: saver)
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        monkeypatch.setattr(main, "backend", lambda: TestClient(app))
        yield client


class ClaimModel(BaseChatModel):
    """Decides whichever claim it is asked about, any number at once.

    Its reply depends only on the conversation so far, so it carries on correctly
    after a retry. fail(claim_id, call) may raise in place of a reply.
    """

    payout: float = 420.0

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "claim-stub"

    def fail(self, claim_id: str, call: int) -> None:
        return None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        asked = next(m for m in messages if isinstance(m, HumanMessage)).text
        claim_id = re.search(r"CLM-[\w-]+", asked).group()  # pyright: ignore[reportOptionalMemberAccess]
        call = sum(isinstance(m, AIMessage) for m in messages)
        self.fail(claim_id, call)
        reply = script(claim_id, self.payout)[call]
        return ChatResult(generations=[ChatGeneration(message=reply)])
