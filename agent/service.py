"""The agent's service: it starts dispatches, evaluations and the improver's rounds,
and picks claims up after a sign-off.

npm run dev starts it on port 8002, beside the backend and the dashboard. The
backend asks it to start a run, and it answers at once, then creates the run
through the backend and works it in the background, one run at a time.
"""

import os
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import api, dispatcher, improver, main

# Held while a dispatch, an evaluation or a stretch of the improver's work runs, so
# only one runs at a time. A round's evaluations are part of its own work.
running = threading.Lock()
working_on = {"what": "Nothing"}
# Set once the runs a stopped service left are marked, so no new work is marked too.
cleaned_up = threading.Event()


class AgentsAtOnce(BaseModel):
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")


class DispatchStart(AgentsAtOnce):
    claims: int = Field(ge=1, description="How many claims it works, oldest first")


class EvaluationStart(AgentsAtOnce):
    dataset: Literal["evaluation", "held_out"]
    tiny: bool = Field(description="Only the set's five tiny claims")


class RoundStart(BaseModel):
    handler_id: str


class RoundDecision(BaseModel):
    decision: Literal["approve", "reject"]
    message: str = Field(description="A rejection's reason, or empty")
    handler_id: str


def stop_left_running() -> None:
    """Mark any run left running by a stopped service as stopped, once the
    backend is up."""
    for _ in range(60):
        try:
            api.call("POST", "/api/runs/stop")
            break
        except httpx.HTTPError:
            time.sleep(1)
    cleaned_up.set()


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not os.getenv("UNDERCOVER_API_KEY"):
        raise RuntimeError("UNDERCOVER_API_KEY is missing: add it to .env")
    cleaned_up.clear()
    stopping = threading.Thread(target=stop_left_running, daemon=True)
    stopping.start()
    yield
    stopping.join(timeout=5)


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim")
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Resume a paused claim with the handler's answer, beside any run."""
    claim = main.read_claim(claim_id)
    if claim["status"] == "sent_back":
        taken = main.begin_work(claim, None)
        if taken.startswith("Refused"):
            raise HTTPException(409, taken)
    elif not main.is_paused(claim_id):
        raise HTTPException(409, f"{claim_id} isn't waiting for a handler's answer")
    tasks.add_task(work, claim_id)
    return {"status": "resuming"}


def work(claim_id: str) -> None:
    print(main.work_claim(claim_id, None), flush=True)


def in_turn(
    tasks: BackgroundTasks, what: str, run: Callable[..., Any], *args: Any
) -> None:
    """Start work in the background, or refuse, saying what is running."""
    if not running.acquire(blocking=False):
        raise HTTPException(
            409, f"{working_on['what']} is running. Try again after it."
        )
    working_on["what"] = what
    tasks.add_task(release_after, run, *args)


def release_after(run: Callable[..., Any], *args: Any) -> None:
    try:
        cleaned_up.wait()
        run(*args)
    finally:
        running.release()


@app.post("/dispatches", operation_id="start_dispatch")
def start_dispatch(start: DispatchStart, tasks: BackgroundTasks) -> dict[str, str]:
    """Dispatch the first claims waiting or in progress, N at once, as a task."""
    in_turn(tasks, "A dispatch", dispatcher.dispatch, start.n, start.claims)
    return {"status": "starting"}


@app.post("/evaluations", operation_id="start_evaluation")
def start_evaluation(start: EvaluationStart, tasks: BackgroundTasks) -> dict[str, str]:
    """Evaluate copies of a labelled set, N at once, in the background."""
    in_turn(
        tasks, "An evaluation", dispatcher.evaluate, start.n, start.dataset, start.tiny
    )
    return {"status": "starting"}


@app.post("/rounds", operation_id="start_round")
def start_round(start: RoundStart, tasks: BackgroundTasks) -> dict[str, str]:
    """Start an improvement round in the background."""
    in_turn(tasks, "An improvement round", improver.start, start.handler_id)
    return {"status": "starting"}


@app.post("/rounds/{round_id}/decision", operation_id="decide_proposal")
def decide_proposal(
    round_id: int, decision: RoundDecision, tasks: BackgroundTasks
) -> dict[str, str]:
    """Record a handler's decision on a round's proposal, then resume the improver."""
    in_turn(
        tasks,
        f"Round {round_id}",
        improver.decide,
        round_id,
        decision.decision,
        decision.message,
        decision.handler_id,
    )
    return {"status": "resuming"}


@app.post("/rounds/{round_id}/stop", operation_id="stop_round")
def stop_round(round_id: int) -> dict[str, str]:
    """A round the backend has stopped: its work in hand ends, and nothing more starts.

    The backend refuses anything the round records, and its improver makes no more
    model calls, so there is nothing to do here but say so.
    """
    return {"status": f"Round {round_id} stops once its work in hand ends"}
