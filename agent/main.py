"""The claim agent: a LangGraph graph that works one claim through the backend's API.

Its progress is saved after every step, in Supabase when DATABASE_URL is set, so a
claim stopped partway carries on from where it got to, and a claim held for a
handler's sign-off is picked back up and paid once the handler signs off.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import UTC, datetime
from functools import cache
from typing import Annotated, Any, TypedDict

import openai
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable, RunnableConfig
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
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from agent import gateway, screen, tools
from agent import memory as customers
from agent.api import call, heartbeat, record_step

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# OpenAI's own model, for a model OpenAI doesn't serve under its own name.
OPENAI_MODEL = "gpt-6-luna"
log = logging.getLogger("undercover")
NO_CREDIT = 402
MAX_MODEL_CALLS = 30
# How the agent treats a handler's note on a decision sent back: in code, so a new
# version of the instructions can't drop it.
SENT_BACK = (
    "Treat the note as a senior handler's review of your decision. Check what it"
    " asks against the policy wording and the claims manual, as you check"
    " everything else, then record a new decision; it goes through the same checks"
    " as any other. If the wording doesn't support what the note asks, refer the"
    " claim to a handler and give the reason."
)
SCHEMA = "undercover"
# The free plan allows 15 connections through the session pooler, across processes.
POOL_SIZE = 4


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


def exhausted(error: BaseException) -> bool:
    """Whether OpenRouter's limit is used up: no credit left (402), or its rate
    limit (429) still hit after ChatOpenAI's own retries."""
    return isinstance(error, openai.RateLimitError) or (
        isinstance(error, openai.APIStatusError) and error.status_code == NO_CREDIT
    )


def chat(
    name: str, effort: str, on_openai: bool = False, **settings: Any
) -> ChatOpenAI:
    """A chat model on OpenRouter, or with on_openai on OpenAI itself: an OpenAI
    model by its own name, any other as OPENAI_MODEL at its default effort."""
    if not on_openai:
        return ChatOpenAI(
            model=name,
            base_url=OPENROUTER_BASE_URL,
            api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
            reasoning_effort=None if effort == "default" else effort,
            **settings,
        )
    own = name.removeprefix("openai/")
    if "/" in own:
        own, effort = OPENAI_MODEL, "default"
    return ChatOpenAI(
        model=own,
        api_key=SecretStr(os.environ["OPENAI_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        **settings,
    )


def or_openai(primary: Runnable, backup: Runnable | None, given: Any) -> Any:
    """The primary model's answer; when OpenRouter's limit is used up and there's
    a backup on OpenAI, the backup's instead. Every call tries OpenRouter first."""
    try:
        return primary.invoke(given)
    except Exception as error:
        if backup is None or not exhausted(error):
            raise
        log.warning("OpenRouter's limit is used up (%s): asking OpenAI", error)
        return backup.invoke(given)


def model(version: dict[str, Any], on_openai: bool = False) -> ChatOpenAI:
    """The chat model for a version of the configuration, on OpenRouter or OpenAI."""
    name, effort = model_settings(version)
    return chat(
        name,
        effort,
        on_openai,
        timeout=120,
        max_retries=3,
        max_completion_tokens=8192,
    )


def backup(version: dict[str, Any]) -> ChatOpenAI | None:
    """The version's model on OpenAI, for when OpenRouter's limit is used up; none
    without OPENAI_API_KEY."""
    return model(version, on_openai=True) if os.getenv("OPENAI_API_KEY") else None


def checker(on_openai: bool = False) -> Runnable:
    """The model that checks a claim for hidden instructions, with Structured Outputs:
    GPT-6 Luna at none, or MODEL_NAME's model. The raw reply comes too, for its cost.
    """
    name, effort = model_settings({"model": screen.MODEL, "reasoning_effort": "none"})
    if on_openai:
        name, effort = screen.MODEL, "none"
    llm = chat(name, effort, on_openai, timeout=120, max_retries=3)
    return llm.with_structured_output(screen.Screening, include_raw=True)


def describe(message: AIMessage) -> list[tuple[str, str]]:
    """Turn one model reply into the steps a handler sees, with their kinds: each
    tool call, named as the route names it, or the model's reply."""
    steps = []
    for tool_call in message.tool_calls:
        args = ", ".join(f"{k}={v}" for k, v in tool_call["args"].items())
        steps.append((f"{tools.tool_name(tool_call['name'])}({args})", "tool_call"))
    if not message.tool_calls and message.text:
        steps.append((message.text, "step"))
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


def read_claim(claim_id: str) -> dict[str, Any]:
    return json.loads(call("GET", f"/api/claims/{claim_id}"))


def screen_claim(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
    """Before the claim agent's first model call, check the customer's words for an
    instruction; a claim with one is referred and its model never sees it."""
    claim_id = state["claim_id"]
    run_id = config.get("configurable", {}).get("run_id")
    found = screen.messages(read_claim(claim_id))
    screening = None
    backup_checker = checker(on_openai=True) if os.getenv("OPENAI_API_KEY") else None
    for _ in range(screen.ATTEMPTS):
        answer = or_openai(checker(), backup_checker, found)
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
        "decided_by": screen.MAKER,
    }
    recorded = call("POST", f"/api/claims/{claim_id}/decision", decision)
    if recorded.startswith("Refused"):
        raise RuntimeError(f"the referral was refused. {recorded}")
    return {"route": END}


def check(state: ClaimState) -> dict[str, Any]:
    """Ask the backend what the claim needs now that the agent has finished: a
    payment, a handler's sign-off, or nothing more. Nobody signs off an evaluation's
    copy, so its work ends there."""
    claim = read_claim(state["claim_id"])
    decision = claim["decision"]
    if not decision or decision["decision"] != "approve":
        return {"route": "remember"}
    if decision["paid_amount"] is not None:
        return {"route": "remember"}
    if claim["status"] == "waiting_for_signoff":
        return {"route": hold_for_sign_off(claim)}
    return {"route": "pay"}


def hold_for_sign_off(claim: dict[str, Any]) -> str:
    """Pause for a handler, unless the claim is an evaluation's copy."""
    if claim["evaluation_id"] is not None:
        return "remember"
    payout = claim["decision"]["payout"]
    record_step(claim["claim_id"], f"Waiting for a handler to sign off ${payout:,.2f}")
    return "wait"


def wait(state: ClaimState) -> dict[str, Any]:
    """Pause for a handler's answer, read from the app's record when the graph
    resumes: signed off, which paid the claim, ends the work.

    LangGraph runs this node again from the top on a resume, so nothing goes
    before the interrupt.
    """
    interrupt({"claim_id": state["claim_id"]})
    claim = read_claim(state["claim_id"])
    decision = claim["decision"]
    if decision and decision["paid_amount"] is not None:
        return {"route": "remember"}
    if decision is None and claim["sent_back"]:
        # The app has cleared the decision sent back, so nothing can pay it, and
        # the claim agent has its full allowance of model calls again.
        return {
            "messages": [sent_back_message(claim["sent_back"][-1])],
            "model_calls": 0,
            "route": "agent",
        }
    return {"route": "wait"}


def sent_back_message(back: dict[str, Any]) -> HumanMessage:
    """The handler's note on a decision sent back, as a message from the handler."""
    earlier = back["decision"]
    return HumanMessage(
        f"{back['sent_back_by_name']}, a senior claims handler, sent your decision"
        f" back: {earlier['decision']} ${earlier['payout']:,.2f} under"
        f" {earlier['policy_section']}. Their note: {back['note']}\n\n{SENT_BACK}"
    )


def pay(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
    """Pay the approved payout, unless a handler's sign-off has paid it. A repeat
    after a restart counts as done. A payment the Gateway refuses waits for a
    handler's sign-off, as an approval over the limit does."""
    claim_id = state["claim_id"]
    decision = read_claim(claim_id)["decision"]
    if decision["paid_amount"] is not None:
        return {"route": "remember"}
    payout = decision["payout"]
    try:
        paid = tools.pay(config, payout)
    except gateway.RefusedByGateway as refusal:
        record_step(
            claim_id,
            f"The Gateway refused the payment of ${payout:,.2f}: {refusal}",
            "refusal",
            {"by": "the Gateway", "tool": "pay_claim"},
        )
        held = call(
            "POST", f"/api/claims/{claim_id}/payment-refused", {"reason": str(refusal)}
        )
        if held.startswith("Refused"):
            raise RuntimeError(
                f"the claim couldn't wait for a sign-off. {held}"
            ) from None
        return {"route": hold_for_sign_off(read_claim(claim_id))}
    if paid.startswith("Refused"):
        raise RuntimeError(f"the payment was refused. {paid}")
    record_step(claim_id, f"Paid ${payout:,.2f}")
    return {"route": "remember"}


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or check what the claim needs."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "check"


def build(
    llm: BaseChatModel,
    saver: BaseCheckpointSaver,
    instructions: str,
    memory_store: BaseStore | None = None,
    backup_llm: BaseChatModel | None = None,
) -> CompiledStateGraph:
    """The claim agent's graph: the security check, agent and tools, then pay or
    pause for a handler, and last remember the claim. With a memory, the model can
    search it."""
    tool_list = tools.WITH_MEMORY if memory_store else tools.TOOLS
    model_with_tools = llm.bind_tools(tool_list)
    backup_with_tools = backup_llm.bind_tools(tool_list) if backup_llm else None
    system = SystemMessage(instructions)

    def remember(state: ClaimState) -> dict[str, Any]:
        """Save the claim and the agent's decision to memory, once, in code."""
        claim = read_claim(state["claim_id"])
        if claim["decision"] is None:
            return {}
        saved = customers.remember(memory_store, claim)
        if saved:
            record_step(
                state["claim_id"],
                f"Saved to memory: {saved}",
                "memory",
                {"saved": saved},
            )
        return {}

    def agent(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
        """Call the model with the conversation so far, and record its steps."""
        if state["model_calls"] >= MAX_MODEL_CALLS:
            raise RuntimeError(f"it made more than {MAX_MODEL_CALLS} model calls")
        reply = or_openai(
            model_with_tools, backup_with_tools, [system, *state["messages"]]
        )
        run_id = config.get("configurable", {}).get("run_id")
        record_usage(state["claim_id"], run_id, reply)
        for text, kind in describe(reply):
            record_step(state["claim_id"], text, kind)
        return {"messages": [reply], "model_calls": state["model_calls"] + 1}

    builder = StateGraph(ClaimState)
    builder.add_node("screen", screen_claim)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(tool_list))
    builder.add_node("remember", remember)
    builder.add_node("check", check)
    builder.add_node("wait", wait)
    builder.add_node("pay", pay)

    builder.add_edge(START, "screen")
    builder.add_conditional_edges(
        "screen", lambda state: state["route"], ["agent", END]
    )
    builder.add_conditional_edges("agent", after_agent, ["tools", "check"])
    builder.add_edge("tools", "agent")
    route = lambda state: state["route"]  # noqa: E731
    builder.add_conditional_edges("check", route, ["wait", "pay", "remember"])
    builder.add_conditional_edges("wait", route, ["wait", "remember", "agent"])
    builder.add_conditional_edges("pay", route, ["wait", "remember"])
    builder.add_edge("remember", END)
    return builder.compile(checkpointer=saver, store=memory_store)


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
            # No prepared statements, which the transaction pooler (port 6543) refuses.
            "prepare_threshold": None,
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


def is_paused(claim_id: str) -> bool:
    """Whether the claim's thread has a pause waiting for a handler's answer."""
    claim = read_claim(claim_id)
    thread = RunnableConfig(
        configurable={"thread_id": f"{claim_id}-{claim['attempts']}"}
    )
    saved = checkpointer().get_tuple(thread)
    writes = (
        [channel for _, channel, _ in (saved.pending_writes or [])] if saved else []
    )
    return "__interrupt__" in writes and "__resume__" not in writes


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
        # The answer itself is in the app's record, which the pause reads.
        return Command(resume=True)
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


def begin_work(claim: dict[str, Any], run_id: int | None) -> str:
    """Start a waiting claim, or take a sent-back one, which only the first to ask
    gets: a resume outside any run, or a dispatch."""
    claim_id = claim["claim_id"]
    if claim["status"] == "waiting":
        return call("POST", f"/api/claims/{claim_id}/start")
    by = "resume" if run_id is None else "dispatch"
    return call("POST", f"/api/claims/{claim_id}/take", {"by": by})


def resume_heard(claim_id: str, run_id: int | None) -> AbstractContextManager[None]:
    """Work outside any run tells the app every minute that it holds the claim, so
    a dispatch leaves it alone; a run's work is the run's."""
    if run_id is None:
        return heartbeat(f"/api/claims/{claim_id}/resume-heard")
    return nullcontext()


def work(claim_id: str, run_id: int | None, llm: BaseChatModel | None) -> str:
    found = call("GET", f"/api/claims/{claim_id}")
    if found.startswith("Refused"):
        return f"{claim_id}: not started. {found}"
    claim = json.loads(found)
    if claim["status"] in ("waiting", "sent_back"):
        started = begin_work(claim, run_id)
        if started.startswith("Refused"):
            return f"{claim_id}: not started. {started}"
        claim = read_claim(claim_id)
    elif claim["status"] not in ("in_progress", "decided"):
        return f"{claim_id}: not started. It is {claim['status']}."
    thread_id = f"{claim_id}-{claim['attempts']}"
    settings = config(thread_id, run_id)
    # What the tools fill in, so the model never names a claim, policy or customer.
    settings.setdefault("configurable", {}).update(
        {
            "claim_id": claim_id,
            "policy_id": claim["policy_id"],
            "customer_id": claim["customer_id"],
        }
    )
    started, clock = now(), time.monotonic()
    try:
        version = version_for(run_id)
        maker = f"The UnderCover Agent, version {version['version']}"
        settings.setdefault("configurable", {})["decided_by"] = maker
        # Memory is for the queue's claims, never an evaluation's copies.
        remembers = customers.store() if claim["evaluation_id"] is None else None
        graph = build(
            llm or model(version),
            checkpointer(),
            version["instructions"],
            remembers,
            None if llm else backup(version),
        )
        begin = carry_on(graph, settings, claim)
        # A decided claim is only carried on to end a thread left waiting for its
        # sign-off, which has paid it.
        if claim["status"] == "decided" and not isinstance(begin, Command):
            return f"{claim_id}: not started. It is decided."
        # One Langfuse session per thread, before and after a sign-off alike.
        with (
            propagate_attributes(session_id=thread_id, tags=tags(run_id)),
            resume_heard(claim_id, run_id),
        ):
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
