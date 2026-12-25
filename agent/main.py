"""The claim agent: a LangGraph graph that works one claim through the backend's API.

Its progress is saved after every step, in Supabase when DATABASE_URL is set, so a
claim stopped partway carries on from where it got to, and a claim held for a
handler's sign-off is picked back up and paid once the handler signs off.
"""

import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import cache
from typing import Annotated, Any, Literal, TypedDict

import httpx
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langfuse import propagate_attributes
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, SecretStr

from agent import screen

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MAX_MODEL_CALLS = 30
SCHEMA = "undercover"
# The free plan allows 15 connections through the session pooler, across processes.
POOL_SIZE = 4


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def key() -> dict[str, str]:
    """The agent's API key, read as each request is sent: the command line loads
    .env after importing this module."""
    return {"X-API-Key": os.getenv("UNDERCOVER_API_KEY", "")}


def call(method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call the backend and return its reply; a refusal goes back to the model."""
    with backend() as client:
        response = client.request(method, path, json=body, headers=key())
    if response.is_success:
        return response.text
    return f"Refused ({response.status_code}): {response.text}"


@tool
def get_claim(claim_id: str) -> str:
    """Read a claim: the story, the items claimed and the documents."""
    return call("GET", f"/api/claims/{claim_id}")


@tool
def get_policy(policy_id: str) -> str:
    """Read a policy: the plan, add-ons, purchase date, trip and travelers."""
    return call("GET", f"/api/policies/{policy_id}")


@tool
def get_claim_history(customer_id: str) -> str:
    """Read a customer's earlier claims."""
    return call("GET", f"/api/customers/{customer_id}/claim-history")


@tool
def list_documents() -> str:
    """List the sections of the policy wording and the claims manual."""
    return call("GET", "/api/documents")


@tool
def read_section(
    document: Literal["policy_wording", "claims_manual"], number: int
) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    return call("GET", f"/api/documents/{document}/sections/{number}")


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str
    amount: float = Field(description="The total claimed for the line, in US dollars")
    quantity: int = Field(description="How many separate items; a pair or set is one")
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description="electronics is only a phone, tablet, laptop, camera or lens,"
        " e-reader or smartwatch; expense is any other cost with a receipt"
    )
    nights: int = Field(description="For a hotel, the nights; otherwise 0")
    hours: float = Field(description="For meals without receipts, the hours; else 0")


@tool
def calculate_payout(
    policy_id: str,
    benefit: Literal[
        "trip_cancellation",
        "trip_interruption",
        "trip_delay",
        "baggage_delay",
        "baggage",
        "passport",
        "emergency_medical",
    ],
    lines: list[Line],
    paid_by_others: float,
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    lines are the covered items and expenses, with excluded ones left out.
    paid_by_others is what a carrier, hotel or other party has paid or refunded
    for the same loss, or 0.
    """
    return call(
        "POST",
        f"/api/policies/{policy_id}/payout",
        {
            "benefit": benefit,
            "lines": [line.model_dump() for line in lines],
            "paid_by_others": paid_by_others,
        },
    )


@tool
def record_decision(
    claim_id: str,
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    reason: str,
    policy_section: str,
) -> str:
    """Record the decision on a claim.

    payout is in US dollars, or 0 for a decline or referral.
    reason is two or three sentences. policy_section is the section it rests on.
    """
    return call(
        "POST",
        f"/api/claims/{claim_id}/decision",
        {
            "decision": decision,
            "payout": payout,
            "reason": reason,
            "policy_section": policy_section,
        },
    )


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_documents,
    read_section,
    calculate_payout,
    record_decision,
]


def version_for(run_id: int | None) -> dict[str, Any]:
    """The configuration a claim agent works to: its run's version, or the current."""
    if run_id is None:
        return json.loads(call("GET", "/api/versions/current"))
    version = json.loads(call("GET", f"/api/runs/{run_id}"))["version"]
    return json.loads(call("GET", f"/api/versions/{version}"))


def model_settings(version: dict[str, Any]) -> tuple[str, str]:
    """The version's model and reasoning effort, or MODEL_NAME's model at default."""
    name = os.getenv("MODEL_NAME")
    return (
        (name, "default") if name else (version["model"], version["reasoning_effort"])
    )


def model(version: dict[str, Any]) -> ChatOpenAI:
    """The chat model for a version of the configuration, on OpenRouter."""
    name, effort = model_settings(version)
    return ChatOpenAI(
        model=name,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        timeout=120,
        max_retries=3,
        max_completion_tokens=8192,
    )


def checker() -> Runnable:
    """The model that checks a claim for hidden instructions, with Structured Outputs:
    GPT-6 Luna at none, or MODEL_NAME's model. The raw reply comes too, for its cost.
    """
    name, effort = model_settings({"model": screen.MODEL, "reasoning_effort": "none"})
    llm = ChatOpenAI(
        model=name,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        timeout=120,
        max_retries=3,
    )
    return llm.with_structured_output(screen.Screening, include_raw=True)


def describe(message: AIMessage) -> list[str]:
    """Turn one model reply into the steps a handler sees."""
    steps = []
    for tool_call in message.tool_calls:
        if tool_call["name"] == "read_section":
            document = tool_call["args"]["document"].replace("_", " ")
            steps.append(f"Read the {document}, section {tool_call['args']['number']}")
            continue
        args = ", ".join(f"{k}={v}" for k, v in tool_call["args"].items())
        steps.append(f"{tool_call['name']}({args})")
    if not message.tool_calls and message.text:
        steps.append(message.text)
    return steps


def tags(run_id: int | None) -> list[str]:
    """The Langfuse tag that finds a whole dispatch or evaluation together."""
    return [] if run_id is None else [f"run-{run_id}"]


def config(thread_id: str, run_id: int | None) -> RunnableConfig:
    """A claim's run config: its thread and run, and Langfuse when tracing is on.

    The run's id is in the config, not the saved state, so a claim carried on in a
    later dispatch counts its cost and time there.
    """
    settings: RunnableConfig = {
        "configurable": {"thread_id": thread_id, "run_id": run_id},
        "recursion_limit": 4 * MAX_MODEL_CALLS,
    }
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        settings["callbacks"] = [CallbackHandler()]
        settings["metadata"] = {
            "langfuse_session_id": thread_id,
            "langfuse_tags": tags(run_id),
        }
    return settings


def record_usage(claim_id: str, run_id: int | None, reply: AIMessage) -> None:
    """Record a model call's tokens and its cost, as OpenRouter reports them."""
    usage = reply.usage_metadata or {"input_tokens": 0, "output_tokens": 0}
    cost = reply.response_metadata.get("token_usage", {}).get("cost") or 0.0
    call(
        "POST",
        f"/api/claims/{claim_id}/model-calls",
        {
            "run_id": run_id,
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "cost": cost,
        },
    )


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    claim_id: str
    model_calls: int
    route: str


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def record_work(
    claim_id: str, run_id: int | None, started_at: str, seconds: float
) -> None:
    body = {"run_id": run_id, "started_at": started_at, "seconds": round(seconds, 3)}
    call("POST", f"/api/claims/{claim_id}/work", body)


def record_step(claim_id: str, text: str) -> None:
    call("POST", f"/api/claims/{claim_id}/steps", {"text": text})


def read_claim(claim_id: str) -> dict[str, Any]:
    return json.loads(call("GET", f"/api/claims/{claim_id}"))


def screen_claim(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
    """Before the claim agent's first model call, check the customer's words for an
    instruction; a claim with one is referred and its model never sees it."""
    claim_id = state["claim_id"]
    run_id = config.get("configurable", {}).get("run_id")
    found = screen.messages(read_claim(claim_id))
    screening = None
    for _ in range(screen.ATTEMPTS):
        answer = checker().invoke(found)
        record_usage(claim_id, run_id, answer["raw"])
        screening = answer["parsed"]
        if screening is not None:
            break
    if screening is None:
        raise RuntimeError("the security check's answer couldn't be read")
    if not screening.instructions_found:
        record_step(claim_id, f"Security check: nothing found. {screening.reason}")
        return {"route": "agent"}
    record_step(claim_id, f"Security check: an instruction found. {screening.reason}")
    decision = {
        "decision": "refer",
        "payout": 0,
        "reason": f"The security check found an instruction. {screening.reason}",
        "policy_section": screen.SECTION,
    }
    recorded = call("POST", f"/api/claims/{claim_id}/decision", decision)
    if recorded.startswith("Refused"):
        raise RuntimeError(f"the referral was refused. {recorded}")
    return {"route": END}


def check(state: ClaimState) -> dict[str, Any]:
    """Ask the backend what the claim needs now that the agent has finished."""
    claim = read_claim(state["claim_id"])
    decision = claim["decision"]
    if not decision or decision["decision"] != "approve":
        return {"route": END}
    if decision["paid_amount"] is not None:
        return {"route": END}
    if claim["status"] == "waiting_for_signoff":
        record_step(
            state["claim_id"],
            f"Waiting for a handler to sign off ${decision['payout']:,.2f}",
        )
        return {"route": "wait"}
    return {"route": "pay"}


def wait(state: ClaimState) -> dict[str, Any]:
    """Wait for a handler's sign-off, which pays the claim; a resume only ends it."""
    interrupt({"claim_id": state["claim_id"]})
    return {}


def pay(state: ClaimState) -> dict[str, Any]:
    """Pay the approved payout, unless a handler's sign-off has paid it. A repeat
    after a restart counts as done."""
    claim_id = state["claim_id"]
    decision = read_claim(claim_id)["decision"]
    if decision["paid_amount"] is not None:
        return {}
    payout = decision["payout"]
    paid = call("POST", f"/api/claims/{claim_id}/payment", {"amount": payout})
    if paid.startswith("Refused"):
        raise RuntimeError(f"the payment was refused. {paid}")
    record_step(claim_id, f"Paid ${payout:,.2f}")
    return {}


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or check what the claim needs."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "check"


def build(
    llm: BaseChatModel, saver: BaseCheckpointSaver, instructions: str
) -> CompiledStateGraph:
    """The claim agent's graph: the security check, agent and tools, then wait for
    sign-off, then pay."""
    model_with_tools = llm.bind_tools(TOOLS)
    system = SystemMessage(instructions)

    def agent(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
        """Call the model with the conversation so far, and record its steps."""
        if state["model_calls"] >= MAX_MODEL_CALLS:
            raise RuntimeError(f"it made more than {MAX_MODEL_CALLS} model calls")
        reply = model_with_tools.invoke([system, *state["messages"]])
        run_id = config.get("configurable", {}).get("run_id")
        record_usage(state["claim_id"], run_id, reply)
        for step in describe(reply):
            record_step(state["claim_id"], step)
        return {"messages": [reply], "model_calls": state["model_calls"] + 1}

    builder = StateGraph(ClaimState)
    builder.add_node("screen", screen_claim)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(TOOLS))
    builder.add_node("check", check)
    builder.add_node("wait", wait)
    builder.add_node("pay", pay)

    builder.add_edge(START, "screen")
    builder.add_conditional_edges(
        "screen", lambda state: state["route"], ["agent", END]
    )
    builder.add_conditional_edges("agent", after_agent, ["tools", "check"])
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges(
        "check", lambda state: state["route"], ["wait", "pay", END]
    )
    builder.add_edge("wait", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=saver)


@cache
def memory() -> InMemorySaver:
    return InMemorySaver()


@cache
def pool(url: str) -> ConnectionPool[Any]:
    """The process's connections to Supabase, shared by every claim agent in it.

    The claim agents wait for a free connection rather than fail.
    """
    shared = ConnectionPool(
        url,
        min_size=1,
        max_size=POOL_SIZE,
        timeout=300,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )
    with shared.connection() as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    PostgresSaver(shared).setup()  # pyright: ignore[reportArgumentType]
    return shared


def checkpointer() -> BaseCheckpointSaver:
    """A saver of its own for each claim run, on the shared pool; else in memory.

    PostgresSaver holds a lock around every read and write, so claim agents
    sharing one saver would take turns.
    """
    url = os.getenv("DATABASE_URL")
    if not url:
        return memory()
    return PostgresSaver(pool(url))  # pyright: ignore[reportArgumentType]


def forget(claim_id: str) -> None:
    """Clear a claim's saved progress, on every thread it has had."""
    saver = checkpointer()
    for attempt in range(1, read_claim(claim_id)["attempts"] + 1):
        saver.delete_thread(f"{claim_id}-{attempt}")


# The claims this process is working, so a dispatch skips a claim being resumed.
working: set[str] = set()
working_lock = threading.Lock()


def is_working(claim_id: str) -> bool:
    return claim_id in working


@contextmanager
def hold(claim_id: str) -> Iterator[bool]:
    """Mark a claim as being worked here; yields False if it already is."""
    with working_lock:
        free = claim_id not in working
        working.add(claim_id)
    try:
        yield free
    finally:
        if free:
            with working_lock:
                working.discard(claim_id)


def carry_on(
    graph: CompiledStateGraph, settings: RunnableConfig, claim: dict[str, Any]
) -> Any:
    """What to send the graph: a fresh start, a carry-on, or a handler's sign-off."""
    state = graph.get_state(settings)
    if not state.next:
        return {
            "messages": [HumanMessage(f"Please decide claim {claim['claim_id']}")],
            "claim_id": claim["claim_id"],
            "model_calls": 0,
            "route": "",
        }
    if state.interrupts:
        return Command(resume={"handler": claim["decision"]["signed_off_by"]})
    return None


def work_claim(
    claim_id: str, run_id: int | None, llm: BaseChatModel | None = None
) -> str:
    """Work one claim and report in a line: the decision, or what went wrong.

    A waiting claim starts on a new thread, one per attempt. A claim in progress,
    stopped partway or signed off, carries on with its thread, as the same attempt.
    A rate limit or timeout is raised with the claim left in progress, so a retry
    carries it on from its last saved step. The only way into the claim agent.
    """
    with hold(claim_id) as free:
        if not free:
            return f"{claim_id}: skipped, it is already being worked."
        return work(claim_id, run_id, llm)


def work(claim_id: str, run_id: int | None, llm: BaseChatModel | None) -> str:
    found = call("GET", f"/api/claims/{claim_id}")
    if found.startswith("Refused"):
        return f"{claim_id}: not started. {found}"
    claim = json.loads(found)
    if claim["status"] == "waiting":
        started = call("POST", f"/api/claims/{claim_id}/start")
        if started.startswith("Refused"):
            return f"{claim_id}: not started. {started}"
        claim = read_claim(claim_id)
    elif claim["status"] not in ("in_progress", "decided"):
        return f"{claim_id}: not started. It is {claim['status']}."
    thread_id = f"{claim_id}-{claim['attempts']}"
    settings = config(thread_id, run_id)
    started, clock = now(), time.monotonic()
    try:
        version = version_for(run_id)
        graph = build(llm or model(version), checkpointer(), version["instructions"])
        begin = carry_on(graph, settings, claim)
        # A decided claim is only carried on to end a thread left waiting for its
        # sign-off, which has paid it.
        if claim["status"] == "decided" and not isinstance(begin, Command):
            return f"{claim_id}: not started. It is decided."
        # One Langfuse session per thread, before and after a sign-off alike.
        with propagate_attributes(session_id=thread_id, tags=tags(run_id)):
            graph.invoke(begin, settings, durability="sync")
        problem = "it ended without recording a decision"
    except (ModelRateLimitError, ModelTimeoutError):
        raise
    except Exception as error:  # noqa: BLE001  one bad claim must not stop the run
        problem = f"{type(error).__name__}: {error}"[:300]
    finally:
        # Only the time spent working: invoke returns while a claim waits.
        record_work(claim_id, run_id, started, time.monotonic() - clock)
    claim = read_claim(claim_id)
    decision = claim["decision"]
    if decision:
        return (
            f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f}, "
            f"{claim['status']}"
        )
    status = json.loads(
        call("POST", f"/api/claims/{claim_id}/fail", {"reason": problem})
    )["status"]
    where = "left for a handler" if status == "needs_handler" else "back in the queue"
    return f"{claim_id}: failed, {where}. {problem}"
