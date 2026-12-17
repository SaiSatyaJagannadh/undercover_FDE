"""The agent's service: it starts dispatches and evaluations, and picks claims
up after a sign-off.

npm run dev starts it on port 8002, beside the backend and the dashboard. The
backend asks it to start a run, and it answers at once, then creates the run
through the backend and works it in the background, one run at a time.
"""

import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import dispatcher, main

# Held while a dispatch or evaluation works, so only one runs at a time.
running = threading.Lock()


class DispatchStart(BaseModel):
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")


class EvaluationStart(DispatchStart):
    dataset: Literal["evaluation", "held_out"]
    tiny: bool = Field(description="Only the set's five tiny claims")


def stop_left_running() -> None:
    """Mark any run left running by a stopped service as stopped, once the
    backend is up."""
    for _ in range(60):
        try:
            main.call("POST", "/api/runs/stop")
            return
        except httpx.HTTPError:
            time.sleep(1)


@asynccontextmanager
async def lifespan(_: FastAPI):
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
    """Pick a signed-off claim back up, in the background, and pay it."""
    tasks.add_task(work, claim_id)
    return {"status": "resuming"}


def work(claim_id: str) -> None:
    print(main.work_claim(claim_id, None), flush=True)


def in_turn(tasks: BackgroundTasks, run: Callable[..., Any], *args: Any) -> None:
    """Start a run in the background, or refuse while another is working."""
    if not running.acquire(blocking=False):
        raise HTTPException(409, "A dispatch or evaluation is already running")
    tasks.add_task(release_after, run, *args)


def release_after(run: Callable[..., Any], *args: Any) -> None:
    try:
        run(*args)
    finally:
        running.release()


@app.post("/dispatches", operation_id="start_dispatch")
def start_dispatch(start: DispatchStart, tasks: BackgroundTasks) -> dict[str, str]:
    """Dispatch every claim in progress or waiting, N at once, in the background."""
    in_turn(tasks, dispatcher.dispatch, start.n)
    return {"status": "starting"}


@app.post("/evaluations", operation_id="start_evaluation")
def start_evaluation(start: EvaluationStart, tasks: BackgroundTasks) -> dict[str, str]:
    """Evaluate copies of a labelled set, N at once, in the background."""
    in_turn(tasks, dispatcher.evaluate, start.n, start.dataset, start.tiny)
    return {"status": "starting"}
