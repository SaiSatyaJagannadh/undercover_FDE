"""The dispatcher: a LangGraph graph with no model that works a run's claims.

It lists the run's claims and fans out with one Send per claim, with at most N
claim agents at once. Each claim keeps its own thread and saves its own progress,
so the dispatcher saves none: the next dispatch finishes what a stopped one left.
"""

import json
import operator
from typing import Annotated, Any, TypedDict, cast

from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy, Send

from agent import main

# Rate limits and timeouts wait and carry on; ChatOpenAI has already retried.
RETRY = RetryPolicy(
    retry_on=(ModelRateLimitError, ModelTimeoutError),
    max_attempts=4,
    initial_interval=10,
)


class Dispatch(TypedDict):
    """What the dispatcher keeps for one run."""

    run_id: int
    claims: list[str]
    results: Annotated[list[str], operator.add]


class Task(TypedDict):
    """One claim for a claim agent."""

    run_id: int
    claim_id: str


def list_claims(state: Dispatch) -> dict[str, Any]:
    """The run's claims, leaving out any this process is already working."""
    run = json.loads(main.call("GET", f"/api/runs/{state['run_id']}"))
    ids = [claim["claim_id"] for claim in run["claims"]]
    return {"claims": [claim_id for claim_id in ids if not main.is_working(claim_id)]}


def fan_out(state: Dispatch) -> list[Send]:
    """Send each claim to a claim agent."""
    return [
        Send("work_claim", Task(run_id=state["run_id"], claim_id=claim_id))
        for claim_id in state["claims"]
    ]


def work_claim(state: Task) -> dict[str, Any]:
    """Work one claim; one that failed and went back to the queue is tried again.

    Once a handler stops the run, no new claim starts.
    """
    run = json.loads(main.call("GET", f"/api/runs/{state['run_id']}"))
    if run["status"] != "running":
        return {"results": [f"{state['claim_id']}: not started, the run stopped."]}
    line = main.work_claim(state["claim_id"], state["run_id"])
    if main.read_claim(state["claim_id"])["status"] == "waiting":
        line = main.work_claim(state["claim_id"], state["run_id"])
    print(line, flush=True)
    return {"results": [line]}


def left_in_progress(state: Task, error: NodeError) -> dict[str, Any]:
    """After its retries, a claim stays in progress for the next dispatch."""
    line = f"{state['claim_id']}: still in progress. {type(error.error).__name__}"
    print(line, flush=True)
    return {"results": [line]}


def build() -> CompiledStateGraph:
    builder = StateGraph(Dispatch)
    builder.add_node("list_claims", list_claims)
    builder.add_node(
        "work_claim",
        work_claim,
        retry_policy=RETRY,
        # LangGraph's types don't list a handler's NodeError parameter yet.
        error_handler=cast("Any", left_in_progress),
    )
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim"])
    builder.add_edge("work_claim", END)
    return builder.compile()


def work(run_id: int, n: int) -> list[str]:
    """Work a run's claims with at most n claim agents at once."""
    result = build().invoke(
        {"run_id": run_id, "claims": [], "results": []}, {"max_concurrency": n}
    )
    return result["results"]


def settings(n: int, version: dict[str, Any]) -> dict[str, Any]:
    model, effort = main.model_settings(version)
    return {
        "n": n,
        "version": version["version"],
        "model": model,
        "reasoning_effort": effort,
    }


def current() -> dict[str, Any]:
    return json.loads(main.call("GET", "/api/versions/current"))


def dispatch(n: int, claims: int = 25) -> int:
    """Dispatch the first claims in progress or waiting, oldest first, n at once;
    returns the run."""
    body = {**settings(n, current()), "claims": claims}
    run = json.loads(main.call("POST", "/api/runs/dispatches", body))
    work(run["run_id"], n)
    main.call("POST", f"/api/runs/{run['run_id']}/finish")
    return run["run_id"]


def evaluate(
    n: int,
    dataset: str,
    tiny: bool,
    version: dict[str, Any] | None = None,
    round_id: int | None = None,
) -> int | str:
    """Work copies of a labelled set, n at once, on a version (the current one by
    default); returns the evaluation, or the backend's refusal.

    Nobody signs off a copy, so an approval held for sign-off counts as finished
    and its saved progress is cleared.
    """
    body = {
        **settings(n, version or current()),
        "dataset": dataset,
        "tiny": tiny,
        "round_id": round_id,
    }
    created = main.call("POST", "/api/runs/evaluations", body)
    if created.startswith("Refused"):
        return created
    run = json.loads(created)
    work(run["run_id"], n)
    for claim in run["claims"]:
        main.forget(claim["claim_id"])
    main.call("POST", f"/api/runs/{run['run_id']}/finish")
    return run["run_id"]
