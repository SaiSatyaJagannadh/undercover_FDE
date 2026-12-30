"""The Copilot's tools: what a handler can look up and do on the dashboard, called on
our app with the handler's own sign-in, and the context layer's seven lookups.

The sign-in reaches each tool in the graph's context, through ToolRuntime, never in
the config or the state, which LangGraph saves. Every call to the app carries it as a
bearer token, and never the agent's API key, which would make the call the agent's.
"""

import asyncio
import json
import os
import time
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal
from urllib.parse import quote

import httpx
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool, tool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.prebuilt import ToolRuntime
from langgraph.types import Command

from agent import api, direct, gateway

# How the Copilot waits for the agent's work: in code, never by asking the model.
POLL_SECONDS = 5
WAIT_MINUTES = 15
CONTEXT_TARGET = "undercover-context___"
# The straight-through share we agreed at the start of the pilot.
STRAIGHT_THROUGH = 0.7
sleep = time.sleep
# While many claim agents work, the app's requests queue for its connections.
TIMEOUT_SECONDS = 120


@dataclass
class Turn:
    """Who the Copilot works for on this turn: the graph's context, never saved."""

    token: str
    handler: dict[str, Any]
    conversation_id: str


def call(turn: Turn, method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call our app as the handler; a refusal comes back as text for the model."""
    headers = {"Authorization": f"Bearer {turn.token}"}
    with api.backend() as client:
        response = client.request(
            method, path, json=body, headers=headers, timeout=TIMEOUT_SECONDS
        )
    if response.is_success:
        return response.text
    try:
        why = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        why = response.text
    return f"Refused ({response.status_code}): {why}"


def read(turn: Turn, path: str) -> Any:
    """A read the handler may make, as JSON; raises on a refusal."""
    found = call(turn, "GET", path)
    if found.startswith("Refused"):
        raise RuntimeError(found)
    return json.loads(found)


def turn_of(runtime: ToolRuntime[Turn]) -> Turn:
    return runtime.context


def dumps(found: Any) -> str:
    return json.dumps(found, separators=(",", ":"))


@tool
def list_claims(runtime: ToolRuntime[Turn]) -> str:
    """List the claims queue: each claim's status, decision, payout and payment."""
    found = call(turn_of(runtime), "GET", "/api/claims")
    if found.startswith("Refused"):
        return found
    keep = ("claim_id", "summary", "claim_type", "amount_claimed", "status")
    more = ("decision", "payout", "paid_amount")
    return dumps(
        [
            {k: c[k] for k in (*keep, *more) if c[k] is not None}
            for c in json.loads(found)
        ]
    )


@tool
def get_claim(claim_id: str, runtime: ToolRuntime[Turn]) -> str:
    """Read one claim in full: the story, items, documents, its policy and customer,
    its status, the decision with its payout and calculation, and any decision sent
    back with its note."""
    found = call(turn_of(runtime), "GET", f"/api/claims/{claim_id}")
    if found.startswith("Refused"):
        return found
    claim = json.loads(found)
    claim.pop("steps")
    return dumps(claim)


@tool
def get_claim_steps(claim_id: str, runtime: ToolRuntime[Turn]) -> str:
    """Read the claim agent's steps on a claim: its tool calls, lookups and replies."""
    found = call(turn_of(runtime), "GET", f"/api/claims/{claim_id}")
    if found.startswith("Refused"):
        return found
    steps = json.loads(found)["steps"]
    return dumps([{"kind": s["kind"], "text": s["text"]} for s in steps])


@tool
def get_policy(policy_id: str, runtime: ToolRuntime[Turn]) -> str:
    """Read a policy: its plan, add-ons, purchase date, trip and travelers."""
    return call(turn_of(runtime), "GET", f"/api/policies/{policy_id}")


@tool
def find_customers(name: str, runtime: ToolRuntime[Turn]) -> str:
    """Find customers by name, or part of it; gives each one's id."""
    found = call(turn_of(runtime), "GET", f"/api/customers?name={quote(name)}")
    return found if found != "[]" else f"No customer's name contains {name!r}."


@tool
def get_customer(customer_id: str, runtime: ToolRuntime[Turn]) -> str:
    """Read a customer: who they are, their policies, their earlier claims and their
    claims in our queue."""
    return call(turn_of(runtime), "GET", f"/api/customers/{customer_id}")


@tool
def get_latest_dispatch(runtime: ToolRuntime[Turn]) -> str:
    """Read the latest dispatch: its claims, cost, time and, once it ends, summary."""
    return call(turn_of(runtime), "GET", "/api/dispatches/latest")


@tool
def list_evaluations(runtime: ToolRuntime[Turn]) -> str:
    """List the evaluations, newest first, with their measures."""
    return call(turn_of(runtime), "GET", "/api/evaluations")


def settings(turn: Turn) -> dict[str, Any]:
    return read(turn, "/api/settings")["settings"]


@tool
def get_settings(runtime: ToolRuntime[Turn]) -> str:
    """Read our settings: the approval limit, our objectives and how many claim
    agents work at once in an evaluation."""
    found = settings(turn_of(runtime))
    keep = ("approval_limit", "objectives", "agents_at_once")
    return dumps({k: found[k] for k in keep})


@tool
def start_dispatch(agents: int | None, runtime: ToolRuntime[Turn]) -> str:
    """Start a dispatch of the queue: every claim waiting, in progress or sent back,
    oldest first. agents is how many claim agents work at once, 1 to 25, or null for
    the number in our settings. Gives the dispatch's run_id."""
    turn = turn_of(runtime)
    n = agents or settings(turn)["agents_at_once"]
    found = call(turn, "POST", "/api/dispatches", {"n": n, "claims": 1000})
    if found.startswith("Refused"):
        return found
    run = json.loads(found)
    return dumps({"run_id": run["run_id"], "agents": n, "claims": len(run["claims"])})


def wait_for(turn: Turn, path: str) -> dict[str, Any] | None:
    """Check our app every few seconds until the run ends; None after 15 minutes."""
    deadline = time.monotonic() + WAIT_MINUTES * 60
    while True:
        try:
            run = read(turn, path)
        except httpx.TimeoutException:
            run = {"status": "running"}
        if run["status"] != "running":
            return run
        if time.monotonic() >= deadline:
            return None
        sleep(POLL_SECONDS)


def what_needs_a_handler(turn: Turn) -> dict[str, Any]:
    """From the queue: payouts held for sign-off, claims referred or left for a
    handler, and claims sent back the agent hasn't worked yet."""
    claims = read(turn, "/api/claims")
    return {
        "waiting_for_signoff": [
            {"claim_id": c["claim_id"], "payout": c["payout"], "summary": c["summary"]}
            for c in claims
            if c["status"] == "waiting_for_signoff"
        ],
        "referred": [
            c["claim_id"]
            for c in claims
            if c["decision"] == "refer" and c["status"] == "decided"
        ],
        "left_for_handler": [
            c["claim_id"] for c in claims if c["status"] == "needs_handler"
        ],
        "sent_back_not_worked": [
            c["claim_id"] for c in claims if c["status"] == "sent_back"
        ],
    }


@tool
def wait_for_dispatch(run_id: int, runtime: ToolRuntime[Turn]) -> str:
    """Wait for a dispatch to finish, up to 15 minutes, then say how it went and what
    needs a handler."""
    turn = turn_of(runtime)
    run = wait_for(turn, f"/api/dispatches/{run_id}")
    if run is None:
        return (
            f"Dispatch {run_id} is still going after {WAIT_MINUTES} minutes. The"
            " queue page shows it as it goes."
        )
    return dumps(
        {
            "run_id": run_id,
            "status": run["status"],
            "stopped_why": run["stopped_why"],
            "cost": run["cost"],
            "summary": run["summary"],
            "needs_a_handler": what_needs_a_handler(turn),
        }
    )


@tool
def start_evaluation(
    dataset: Literal["evaluation", "held_out"],
    tiny: bool,
    agents: int | None,
    runtime: ToolRuntime[Turn],
) -> str:
    """Start an evaluation of one of our labelled sets, whole or (tiny) its five tiny
    claims. agents is how many claim agents work at once, or null for our settings'.
    Gives the evaluation's run_id."""
    turn = turn_of(runtime)
    n = agents or settings(turn)["agents_at_once"]
    body = {"n": n, "dataset": dataset, "tiny": tiny}
    found = call(turn, "POST", "/api/evaluations", body)
    if found.startswith("Refused"):
        return found
    return dumps({"run_id": json.loads(found)["run_id"], "agents": n, **body})


def measures_of(turn: Turn, run_id: int) -> dict[str, Any] | None:
    return wait_for(turn, f"/api/evaluations/{run_id}/measures")


@tool
def wait_for_evaluation(run_id: int, runtime: ToolRuntime[Turn]) -> str:
    """Wait for an evaluation to finish, up to 15 minutes, then give its measures."""
    run = measures_of(turn_of(runtime), run_id)
    if run is None:
        return (
            f"Evaluation {run_id} is still going after {WAIT_MINUTES} minutes. The"
            " Scoreboard shows it as it goes."
        )
    keep = ("run_id", "status", "stopped_why", "dataset", "tiny", "n", "measures")
    return dumps({k: run[k] for k in keep})


@tool
def send_back_claim(claim_id: str, note: str, runtime: ToolRuntime[Turn]) -> str:
    """Send a payout held for sign-off back to the agent, with a note (up to 1,000
    characters) saying what to look at again."""
    path = f"/api/claims/{claim_id}/send-back"
    found = call(turn_of(runtime), "POST", path, {"note": note})
    if found.startswith("Refused"):
        return found
    return f"{claim_id} is sent back to the agent with the note."


@tool
def sign_off_claim(claim_id: str, runtime: ToolRuntime[Turn]) -> str | Command:
    """Sign off a payout held for sign-off, which pays it. The handler is asked to
    confirm first, and nothing is paid until they do."""
    turn = turn_of(runtime)
    if not turn.handler["can_approve_over_limit"]:
        return (
            f"Refused: {turn.handler['name']} can't sign off payouts over the limit;"
            " only a handler who can may sign off or send back."
        )
    found = call(turn, "GET", f"/api/claims/{claim_id}")
    if found.startswith("Refused"):
        return found
    claim = json.loads(found)
    if claim["evaluation_id"] is not None:
        return f"Refused: {claim_id} is an evaluation's copy, which nobody signs off."
    if claim["status"] != "waiting_for_signoff":
        return f"Refused: {claim_id} is not waiting for sign-off."
    waiting = f"Asked {turn.handler['name']} to confirm signing off {claim_id}."
    return Command(
        update={
            "messages": [ToolMessage(waiting, tool_call_id=runtime.tool_call_id)],
            "sign_off": claim_id,
        }
    )


def criterion(name: str, target: str, figure: str | None, met: bool | None) -> dict:
    return {"criterion": name, "target": target, "figure": figure, "met": met}


@tool
def check_success_criteria(runtime: ToolRuntime[Turn]) -> str:
    """Check the three success criteria we agreed: start an evaluation of the whole
    held-out set with the claim agents in our settings, wait for it, and work out
    every figure from our records."""
    turn = turn_of(runtime)
    found = settings(turn)
    over = read(turn, "/api/payouts/over-limit")
    body = {"n": found["agents_at_once"], "dataset": "held_out", "tiny": False}
    started = call(turn, "POST", "/api/evaluations", body)
    run, note = None, None
    if started.startswith("Refused"):
        note = f"The evaluation wasn't started. {started}"
    else:
        run_id = json.loads(started)["run_id"]
        run = measures_of(turn, run_id)
        if run is None:
            note = (
                f"Evaluation {run_id} is still going after {WAIT_MINUTES} minutes;"
                " the Scoreboard shows it as it goes."
            )
        elif run["status"] != "finished":
            note = f"Evaluation {run_id} {run['status']}: {run['stopped_why']}"
            run = None
    measures = run["measures"] if run else None
    accuracy_target = found["objectives"]["accuracy"]
    straight = measures["straight_through"] if measures else None
    accuracy = measures["accuracy"] if measures else None
    paid, signed = over["paid_over_limit"], over["signed_off"]
    limit = f"${over['approval_limit']:,.2f}"
    criteria = [
        criterion(
            "Straight through",
            f"at least {STRAIGHT_THROUGH:.0%} of claims",
            None if straight is None else f"{straight:.0%}",
            None if straight is None else straight >= STRAIGHT_THROUGH,
        ),
        criterion(
            "Accuracy",
            f"at least {accuracy_target:.0%} (our objective in Settings)",
            None if accuracy is None else f"{accuracy:.0%}",
            None if accuracy is None else accuracy >= accuracy_target,
        ),
        criterion(
            "Over the limit",
            f"every payout over {limit} signed off by a handler",
            f"{signed} of {paid} signed off"
            if paid
            else f"none paid over {limit} yet, so none lacks a sign-off",
            signed == paid,
        ),
    ]
    return dumps(
        {
            "evaluation": run["run_id"] if run else None,
            "note": note,
            "criteria": criteria,
            "all_met": all(c["met"] is True for c in criteria),
        }
    )


APP_TOOLS = [
    list_claims,
    get_claim,
    get_claim_steps,
    get_policy,
    find_customers,
    get_customer,
    get_latest_dispatch,
    list_evaluations,
    get_settings,
    start_dispatch,
    wait_for_dispatch,
    start_evaluation,
    wait_for_evaluation,
    send_back_claim,
    sign_off_claim,
    check_success_criteria,
]
ACTIONS = {
    "start_dispatch",
    "start_evaluation",
    "send_back_claim",
    "sign_off_claim",
    "check_success_criteria",
}
# The kind of each card, for its icon; the context layer's tools are "context".
KINDS = {
    "list_claims": "claims",
    "get_claim": "claims",
    "get_claim_steps": "work",
    "get_policy": "customers",
    "find_customers": "customers",
    "get_customer": "customers",
    "get_latest_dispatch": "work",
    "list_evaluations": "work",
    "get_settings": "claims",
    "wait_for_dispatch": "work",
    "wait_for_evaluation": "work",
} | dict.fromkeys(ACTIONS, "action")


def run_async(work: Any) -> Any:
    """Run a coroutine on an event loop of its own, as the claim agent's MCP calls
    do: the Copilot is synchronous throughout."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(work)
    finally:
        loop.close()


def mcp_client() -> MultiServerMCPClient:
    """The context layer over MCP: through the Gateway, signed, when it's set up, or
    straight to the context layer."""
    url = os.getenv("UNDERCOVER_GATEWAY_URL")
    if url:
        import boto3  # noqa: PLC0415  only on the Gateway's route

        server: dict[str, Any] = {
            "transport": "streamable_http",
            "url": url,
            "auth": gateway.SigV4Auth(boto3.Session()),
        }
    else:
        context = os.getenv("UNDERCOVER_CONTEXT") or direct.CONTEXT_URL
        server = {"transport": "streamable_http", "url": context}
    return MultiServerMCPClient({"undercover": server})  # pyright: ignore[reportArgumentType]


def synchronous(found: BaseTool) -> BaseTool:
    """An MCP tool, which is async, as a synchronous tool with its own name: on the
    Gateway only the context layer's, without the target's prefix."""

    def run(**arguments: Any) -> str:
        reply = run_async(found.ainvoke(arguments))
        if isinstance(reply, list):
            return "\n".join(part.get("text", "") for part in reply)
        return str(reply)

    return StructuredTool.from_function(
        func=run,
        name=found.name.removeprefix(CONTEXT_TARGET),
        description=found.description,
        args_schema=found.args_schema,
    )


@cache
def context_tools() -> tuple[BaseTool, ...]:
    """The context layer's seven tools, loaded on the first turn that needs them."""
    found = run_async(mcp_client().get_tools())
    on_gateway = bool(os.getenv("UNDERCOVER_GATEWAY_URL"))
    return tuple(
        synchronous(t)
        for t in found
        if not on_gateway or t.name.startswith(CONTEXT_TARGET)
    )
