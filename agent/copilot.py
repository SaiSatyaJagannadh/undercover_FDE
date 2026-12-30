"""The UnderCover Copilot: an agent for our handlers, a LangGraph graph written by
hand that works one turn of a conversation as the handler who asked.

recall looks up what it remembers about the handler; agent calls the model; tools
runs the tools it asked for, each recorded as a card in the sidebar as it goes; a
sign-off goes through ask (the confirmation card), confirm (the pause, nothing but
the interrupt) and sign_off; remember saves the handler's message and the answer.

The conversation is the thread, saved after every step. The sign-in is the graph's
context and is never saved: not in the state, the config, the steps or the memory.
"""

import json
import logging
import os
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, TypedDict

import boto3
import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt
from langgraph_checkpoint_aws import AgentCoreMemoryStore

from agent import main, tools
from agent.copilot_tools import ACTIONS, APP_TOOLS, KINDS, Turn, call, context_tools

MODEL = "openai/gpt-6-luna"
EFFORT = "low"
MAX_MODEL_CALLS = 25
INSTRUCTIONS = (Path(__file__).parent / "copilot.md").read_text(encoding="utf-8")
# What a card shows of what came back.
TRIMMED = 1500
log = logging.getLogger("undercover")


class SignInRefused(Exception):
    """Our app didn't accept the handler's sign-in."""


class CopilotState(TypedDict):
    """What the graph keeps for a conversation: never the sign-in."""

    messages: Annotated[list[AnyMessage], add_messages]
    asked: str
    remembered: list[str]
    model_calls: int
    cost: float
    sign_off: str | None
    confirmed: bool


def model_settings() -> tuple[str, str]:
    """GPT-6 Luna at low, or MODEL_NAME's model at default."""
    name = os.getenv("MODEL_NAME")
    return (name, "default") if name else (MODEL, EFFORT)


def model(on_openai: bool = False) -> BaseChatModel:
    name, effort = model_settings()
    return main.chat(
        name, effort, on_openai, timeout=120, max_retries=3, max_completion_tokens=8192
    )


def backup() -> BaseChatModel | None:
    return model(on_openai=True) if os.getenv("OPENAI_API_KEY") else None


def store() -> BaseStore | None:
    """The Copilot's own memory of each handler, or None when memory is off."""
    memory_id = os.getenv("UNDERCOVER_COPILOT_MEMORY_ID")
    if not memory_id:
        return None
    return AgentCoreMemoryStore(
        memory_id=memory_id, region_name=boto3.Session().region_name
    )


def steps_path(turn: Turn) -> str:
    return f"/api/conversations/{turn.conversation_id}/steps"


def report(turn: Turn, method: str, path: str, body: dict[str, Any]) -> str:
    """Tell our app something, as the handler; a refusal or a timeout is logged,
    and the turn goes on."""
    try:
        answer = call(turn, method, path, body)
    except httpx.HTTPError as error:
        answer = f"Refused: {type(error).__name__}"
    if answer.startswith("Refused"):
        log.warning("%s %s: %s", method, path, answer)
    return answer


def add_card(turn: Turn, kind: str, text: str, detail: dict[str, Any]) -> int | None:
    body = {"kind": kind, "text": text, "detail": detail, "state": "working"}
    answer = report(turn, "POST", steps_path(turn), body)
    return None if answer.startswith("Refused") else json.loads(answer)["step_id"]


def end_card(
    turn: Turn, step_id: int | None, text: str, detail: dict[str, Any], state: str
) -> None:
    if step_id is None:
        return
    body = {
        "text": text,
        "detail": detail,
        "state": state,
        "seconds": detail["seconds"],
    }
    report(turn, "PUT", f"{steps_path(turn)}/{step_id}", body)


def main_input(args: dict[str, Any]) -> str:
    """What a card names beside the tool: its first input, such as a claim's id."""
    shown = [str(v) for v in args.values() if v not in (None, "")]
    return f" {shown[0]}"[:80] if shown else ""


def files_of(reply: str) -> list[dict[str, Any]]:
    try:
        return tools.files_in(json.loads(reply))
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def text_of(result: ToolMessage | Command) -> str:
    if isinstance(result, ToolMessage):
        return result.text
    update = result.update if isinstance(result.update, dict) else {}
    return "\n".join(m.text for m in update.get("messages", []))


def card(request: ToolCallRequest, execute: Any) -> ToolMessage | Command:
    """Run one tool call as a card in the sidebar: working, then done, refused or
    failed, with the time it took, what was asked and what came back."""
    turn: Turn = request.runtime.context  # pyright: ignore[reportAssignmentType]
    name, args = request.tool_call["name"], request.tool_call["args"]
    kind = KINDS.get(name, "context")
    detail: dict[str, Any] = {
        "tool": name,
        "kind": kind,
        "action": name in ACTIONS,
        "input": args,
    }
    step_id = add_card(turn, "tool", f"{name}{main_input(args)}", detail)
    clock = time.monotonic()
    try:
        result = execute(request)
    except Exception as error:  # noqa: BLE001  the model hears it, and the card shows it
        why = f"{type(error).__name__}: {error}"[:300]
        detail |= {"output": why, "seconds": time.monotonic() - clock}
        end_card(turn, step_id, f"{name}{main_input(args)}", detail, "failed")
        return ToolMessage(f"Failed: {why}", tool_call_id=request.tool_call["id"])
    reply = text_of(result)
    detail |= {"output": reply[:TRIMMED], "seconds": time.monotonic() - clock}
    if kind == "context":
        detail["files"] = files_of(reply)
    refused = reply.startswith(("Refused", "Error"))
    end_card(
        turn,
        step_id,
        f"{name}{main_input(args)}",
        detail,
        "refused" if refused else "done",
    )
    return result


def who(handler: dict[str, Any]) -> str:
    may = "can" if handler["can_approve_over_limit"] else "can't"
    return (
        f"You work for {handler['name']} ({handler['handler_id']}), a"
        f" {handler['role']}, who {may} sign off payouts over the approval limit."
        f" Today is {datetime.now(UTC).date().isoformat()}."
    )


def recall(state: CopilotState, runtime: Runtime[Turn]) -> dict[str, Any]:
    """Look up what we remember about the handler that bears on their message, only
    under their own namespace, with their id from the sign-in."""
    memory, turn = runtime.store, runtime.context
    if memory is None:
        return {"remembered": []}
    handler_id = turn.handler["handler_id"]
    step_id = add_card(
        turn, "memory", "Remembered about you", {"query": state["asked"]}
    )
    clock = time.monotonic()
    try:
        found = memory.search(("handlers", handler_id), query=state["asked"], limit=5)
        remembered = [item.value["content"] for item in found]
    except Exception as error:  # noqa: BLE001  the turn goes on without memory
        detail = {"output": str(error)[:300], "seconds": time.monotonic() - clock}
        end_card(turn, step_id, "Remembered about you", detail, "failed")
        return {"remembered": []}
    detail = {"found": remembered, "seconds": time.monotonic() - clock}
    end_card(turn, step_id, "Remembered about you", detail, "done")
    return {"remembered": remembered}


def ask(state: CopilotState, runtime: Runtime[Turn]) -> dict[str, Any]:
    """Show the confirmation card, read by our app from its records."""
    turn, claim_id = runtime.context, state["sign_off"]
    path = f"/api/conversations/{turn.conversation_id}/pause"
    shown = call(turn, "POST", path, {"claim_id": claim_id})
    if shown.startswith("Refused"):
        return {
            "sign_off": None,
            "messages": [HumanMessage(f"The confirmation couldn't be shown: {shown}")],
        }
    return {}


def confirm(state: CopilotState) -> dict[str, Any]:
    """Wait for the handler's answer. LangGraph runs this node again from the top
    when the handler answers, so nothing goes before the interrupt."""
    return {"confirmed": bool(interrupt({"claim_id": state["sign_off"]}))}


def sign_off(state: CopilotState, runtime: Runtime[Turn]) -> dict[str, Any]:
    """Sign off as the handler once they pressed Sign off and pay; else say so."""
    turn, claim_id = runtime.context, state["sign_off"]
    if not state["confirmed"]:
        told = (
            f"The handler pressed Cancel: {claim_id} was not signed off or paid."
            " Tell them you haven't signed it off and ask what they'd like instead."
        )
        return {"sign_off": None, "messages": [HumanMessage(told)]}
    args = {"claim_id": claim_id}
    detail = {
        "tool": "sign_off_claim",
        "kind": "action",
        "action": True,
        "input": args,
    }
    step_id = add_card(turn, "tool", f"sign_off_claim {claim_id}", detail)
    clock = time.monotonic()
    paid = call(turn, "POST", f"/api/claims/{claim_id}/sign-off")
    refused = paid.startswith("Refused")
    if refused:
        told = f"The handler confirmed, but our app refused the sign-off: {paid}"
    else:
        payout = json.loads(paid)["decision"]["paid_amount"]
        told = (
            f"Our app has signed off {claim_id} as the handler and paid"
            f" ${payout:,.2f}. It's done: tell them so, and don't call"
            " sign_off_claim for it again."
        )
    detail |= {"output": told, "seconds": time.monotonic() - clock}
    end_card(
        turn,
        step_id,
        f"sign_off_claim {claim_id}",
        detail,
        "refused" if refused else "done",
    )
    return {"sign_off": None, "messages": [HumanMessage(told)]}


def remember(state: CopilotState, runtime: Runtime[Turn]) -> dict[str, Any]:
    """Save the handler's message and the answer, nothing else, to the handler's
    memory: the handler is the actor and the conversation the session."""
    memory, turn = runtime.store, runtime.context
    if memory is None:
        return {}
    session = (turn.handler["handler_id"], turn.conversation_id)
    answer = state["messages"][-1].text
    try:
        memory.put(
            session, str(uuid.uuid4()), {"message": HumanMessage(state["asked"])}
        )
        memory.put(session, str(uuid.uuid4()), {"message": AIMessage(answer)})
    except Exception as error:  # noqa: BLE001  the answer stands without memory
        log.warning("The turn wasn't saved to memory: %s", error)
    return {}


def after_agent(state: CopilotState) -> str:
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "remember"


def after_tools(state: CopilotState) -> str:
    return "ask" if state["sign_off"] else "agent"


Graph = CompiledStateGraph[CopilotState, Turn, CopilotState, CopilotState]


def build(
    llm: BaseChatModel,
    saver: BaseCheckpointSaver,
    memory: BaseStore | None = None,
    backup_llm: BaseChatModel | None = None,
) -> Graph:
    """The Copilot's graph: recall, then the model and its tools in a loop, with a
    pause for the handler before a sign-off, and remember at the end."""
    tool_list = [*APP_TOOLS, *context_tools()]
    with_tools = llm.bind_tools(tool_list)
    backup_with_tools = backup_llm.bind_tools(tool_list) if backup_llm else None

    def agent(state: CopilotState, runtime: Runtime[Turn]) -> dict[str, Any]:
        """Call the model with the conversation so far."""
        if state["model_calls"] >= MAX_MODEL_CALLS:
            raise RuntimeError(f"it made more than {MAX_MODEL_CALLS} model calls")
        system = INSTRUCTIONS + "\n\n" + who(runtime.context.handler)
        if state["remembered"]:
            notes = "\n".join(f"- {r}" for r in state["remembered"])
            system += f"\n\nWhat you remember about them:\n{notes}"
        reply = main.or_openai(
            with_tools, backup_with_tools, [SystemMessage(system), *state["messages"]]
        )
        cost = reply.response_metadata.get("token_usage", {}).get("cost") or 0.0
        return {
            "messages": [reply],
            "model_calls": state["model_calls"] + 1,
            "cost": state["cost"] + cost,
        }

    builder = StateGraph(CopilotState, context_schema=Turn)
    builder.add_node("recall", recall)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(tool_list, wrap_tool_call=card))
    builder.add_node("ask", ask)
    builder.add_node("confirm", confirm)
    builder.add_node("sign_off", sign_off)
    builder.add_node("remember", remember)
    builder.add_edge(START, "recall")
    builder.add_edge("recall", "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "remember"])
    builder.add_conditional_edges("tools", after_tools, ["ask", "agent"])
    builder.add_conditional_edges(
        "ask",
        lambda state: "confirm" if state["sign_off"] else "agent",
        ["confirm", "agent"],
    )
    builder.add_edge("confirm", "sign_off")
    builder.add_edge("sign_off", "agent")
    builder.add_edge("remember", END)
    return builder.compile(checkpointer=saver, store=memory)


def signed_in(token: str, conversation_id: str) -> Turn:
    """Ask our app who is signed in; the turn ends here if it doesn't accept them."""
    turn = Turn(token=token, handler={}, conversation_id=conversation_id)
    found = call(turn, "GET", "/api/me")
    if found.startswith("Refused"):
        raise SignInRefused(found)
    turn.handler = json.loads(found)
    return turn


def unanswered(config: RunnableConfig, graph: Graph) -> list[ToolMessage]:
    """Answers for tool calls a stopped turn never finished, so the conversation
    carries on with a new message."""
    messages = graph.get_state(config).values.get("messages", [])
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    return [
        ToolMessage("This step stopped before it finished.", tool_call_id=c["id"])
        for m in messages
        if isinstance(m, AIMessage)
        for c in m.tool_calls
        if c["id"] not in answered
    ]


def run_turn(
    conversation_id: str,
    token: str,
    message: str | None = None,
    sign_off: bool | None = None,
    llm: BaseChatModel | None = None,
) -> None:
    """Work one turn, a new message or an answer to the confirmation, and tell our
    app how it ended: its answer, a pause, or why it failed."""
    try:
        turn = signed_in(token, conversation_id)
    except SignInRefused as error:
        log.warning(
            "Conversation %s: the sign-in was refused. %s", conversation_id, error
        )
        return
    clock = time.monotonic()
    path = f"/api/conversations/{conversation_id}"
    try:
        graph = build(
            llm or model(), main.checkpointer(), store(), None if llm else backup()
        )
        config = RunnableConfig(
            configurable={"thread_id": conversation_id},
            recursion_limit=4 * MAX_MODEL_CALLS + 10,
        )
        if message is None:
            begin: Any = Command(resume=bool(sign_off))
        else:
            begin = {
                "messages": [*unanswered(config, graph), HumanMessage(message)],
                "asked": message,
                "remembered": [],
                "model_calls": 0,
                "cost": 0.0,
                "sign_off": None,
                "confirmed": False,
            }
        result = graph.invoke(begin, config, context=turn, durability="sync")
    except Exception as error:  # noqa: BLE001  the turn ends with what went wrong
        why = f"Something went wrong: {type(error).__name__}: {error}"[:500]
        log.warning("Conversation %s failed: %s", conversation_id, why)
        report(turn, "POST", f"{path}/fail", {"why": why})
        return
    if result.get("__interrupt__"):
        return
    body = {
        "answer": result["messages"][-1].text,
        "model_calls": result["model_calls"],
        "cost": result["cost"],
        "seconds": round(time.monotonic() - clock, 1),
    }
    report(turn, "POST", f"{path}/finish", body)
