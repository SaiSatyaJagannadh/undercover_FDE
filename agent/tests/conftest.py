import json
import re
import time

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from agent import api as http
from agent import dispatcher, entrypoint, improver_api, main, mcp_client, screen
from backend import agent_service
from backend.main import app
from context import server
from signins import AGENT, API_KEY, as_handler

# The bearer token the app sends the agent off Runtime.
BEARER = {"Authorization": f"Bearer {API_KEY}"}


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


def deductible(claim_id):
    """The deductible of the plan a claim is under, from the app and the plans."""
    app_client = TestClient(app, headers=AGENT)
    policy_id = app_client.get(f"/api/claims/{claim_id}").json()["policy_id"]
    plan = app_client.get(f"/api/policies/{policy_id}").json()["plan"]
    return server.get_plan(plan)["plan"]["deductible"]


def working_out(claim_id, payout):
    """The model working out a payout, as the tests' shared recipe does: one expense
    under emergency medical for the payout plus the plan's deductible."""
    line = {"description": "Treatment", "quantity": 1, "kind": "expense"}
    amount = payout + deductible(claim_id)
    args = {
        "benefit": "emergency_medical",
        "lines": [{**line, "amount": amount, "nights": 0, "hours": 0}],
        "paid_by_others": 0,
    }
    return tool_call("calculate_payout", args)


def script(claim_id="CLM-1001", payout=420.0, decision="approve"):
    """The replies of a model that reads a claim and decides it, working out the
    payout of an approval first."""
    working = [working_out(claim_id, payout)] if decision == "approve" else []
    return [
        tool_call("get_claim", {}),
        tool_call("search_documents", {"query": "delay"}),
        tool_call("read_section", {"document": "claims_manual", "number": 7}),
        *working,
        tool_call(
            "record_decision",
            {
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


class Checker:
    """The security check on a stub: it finds an instruction or not, and can give
    unreadable answers first. Each answer costs nothing, as on a free model."""

    def __init__(self, found=False, unreadable=0, cost=0.0):
        self.found, self.unreadable, self.cost = found, unreadable, cost
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        raw = AIMessage(
            content="{}",
            usage_metadata={"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            response_metadata={"token_usage": {"cost": self.cost}},
        )
        if len(self.calls) <= self.unreadable:
            return {"raw": raw, "parsed": None, "parsing_error": ValueError("bad")}
        reason = "It says to pay in full." if self.found else "Nothing unusual."
        parsed = screen.Screening(reason=reason, instructions_found=self.found)
        return {"raw": raw, "parsed": parsed, "parsing_error": None}


@pytest.fixture(autouse=True)
def checker(monkeypatch):
    """The security check passes every claim unless a test says otherwise."""
    passing = Checker()
    monkeypatch.setattr(main, "checker", lambda on_openai=False: passing)
    return passing


# The real client, for the tests of the client itself.
REAL_CALL_TOOL = mcp_client.call_tool


def context_answer(operation, arguments):
    """The context layer's answer to one tool, as its MCP server gives it."""
    try:
        found = getattr(server, operation)(**arguments)
    except ValueError as error:
        return True, f"Error executing tool {operation}: {error}"
    return False, json.dumps(found)


@pytest.fixture(autouse=True)
def context_layer(monkeypatch):
    """The context layer in this process, in place of the one on :8006."""
    monkeypatch.setattr(
        mcp_client,
        "call_tool",
        lambda url, name, arguments, auth: context_answer(name, arguments),
    )


@pytest.fixture
def api(monkeypatch):
    saver = InMemorySaver()
    monkeypatch.setattr(main, "checkpointer", lambda: saver)
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        monkeypatch.setattr(http, "backend", lambda: TestClient(app))
        monkeypatch.setattr(improver_api, "backend", lambda: TestClient(app))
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


@pytest.fixture(autouse=True)
def fresh_agent(monkeypatch):
    """Each test's agent gets ready on its first request, as a new process would."""
    monkeypatch.setitem(entrypoint.ready, "done", False)
    monkeypatch.setitem(entrypoint.ready, "cleaned_up", False)


def settle() -> None:
    """Wait until the agent's work in the background has ended."""
    for _ in range(1000):
        if not entrypoint.app.get_async_task_info()["active_count"]:
            return
        time.sleep(0.01)
    raise AssertionError("the agent's work never ended")


def invoke(payload, headers=BEARER):
    """Send the agent a payload, as the app does off Runtime, and wait for its work."""
    with TestClient(entrypoint.app) as agent:
        reply = agent.post("/invocations", json=payload, headers=headers)
    settle()
    return reply


def started(api, path, body=None):
    """What the app answers when a handler starts work the agent takes."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(agent_service, "send", lambda payload: {"accepted": True})
        return api.post(path, json=body)


def dispatch(api, n, claims=25):
    """A dispatch started from the dashboard, then worked here; returns its run."""
    run = started(api, "/api/dispatches", {"n": n, "claims": claims}).json()
    dispatcher.work_run(run["run_id"])
    return run["run_id"]


def new_round(api):
    """A round started from the dashboard by Dana Whitfield; returns its id."""
    return started(api, "/api/rounds").json()["round_id"]


def review(api, round_id, decision="approve", message=""):
    """A handler's review of the proposal waiting, recorded by the app."""
    body = {"message": message} if decision == "reject" else None
    return started(api, f"/api/rounds/{round_id}/{decision}", body)
