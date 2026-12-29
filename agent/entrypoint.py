"""The UnderCover Agent as an AgentCore app, the same on a laptop and on AgentCore
Runtime: npm run dev serves it with uvicorn on port 8080, and runtime/main.py runs it
on Runtime.

Each request is a payload naming an operation, with its inputs. The app has already
started the work, a run or a round, and keeps one going at a time; the agent checks
it's there to work, answers at once, and works it on a thread of its own, registered
with the app as an async task, so its ping says HealthyBusy while work goes on and a
Runtime session lasts as long as its work.

Nothing happens on import: on Runtime every session starts from one snapshot, so the
agent gets ready on its first request instead.
"""

import json
import logging
import os
import random
import secrets
import threading
from collections.abc import Callable
from typing import Annotated, Any, Literal

from bedrock_agentcore.identity.auth import requires_api_key
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException

from agent import api, dispatcher, improver, improver_api, main

# The agent's secrets: on Runtime, credentials in AgentCore Identity, each fetched
# into the setting of its name; on a laptop, .env puts them there.
CREDENTIALS = ("OPENROUTER_API_KEY", "UNDERCOVER_API_KEY", "DATABASE_URL")
OPTIONAL = "OPENAI_API_KEY"
log = logging.getLogger("undercover")
app = BedrockAgentCoreApp()


class Health(BaseModel):
    operation: Literal["health"]


class WorkRun(BaseModel):
    operation: Literal["work_run"]
    run_id: int = Field(description="A dispatch or an evaluation the app created")


class WorkRound(BaseModel):
    operation: Literal["work_round"]
    round_id: int = Field(description="A round the app created")


class CarryRoundOn(BaseModel):
    operation: Literal["carry_round_on"]
    round_id: int
    proposal_id: int = Field(description="The proposal whose review the app recorded")


class ResumeClaim(BaseModel):
    operation: Literal["resume_claim"]
    claim_id: str


Payload = Annotated[
    Health | WorkRun | WorkRound | CarryRoundOn | ResumeClaim,
    Field(discriminator="operation"),
]
PAYLOAD = TypeAdapter(Payload)
ready_lock = threading.Lock()
ready = {"done": False}


def on_runtime() -> bool:
    """Whether the agent runs on Runtime, which names each credential's provider."""
    return any(os.getenv(f"AGENTCORE_CREDENTIAL_{name}_NAME") for name in CREDENTIALS)


def fetch(name: str) -> str:
    """One credential's value from AgentCore Identity, with the request's token."""

    @requires_api_key(provider_name=os.environ[f"AGENTCORE_CREDENTIAL_{name}_NAME"])
    def value(api_key: str) -> str:
        return api_key

    return value()  # pyright: ignore[reportCallIssue]: the decorator fills api_key


def get_ready() -> None:
    """Get ready once in the process, on its first request: on Runtime, reseed the
    random numbers every session shares and fetch the credentials; then check the
    key and open the pool. A failure answers the request, and the next request
    tries again."""
    with ready_lock:
        if ready["done"]:
            return
        if on_runtime():
            random.seed()
            for name in CREDENTIALS:
                os.environ[name] = fetch(name)
            # The OpenAI key is optional: the agent asks OpenAI only when
            # OpenRouter's limit is used up.
            if os.getenv(f"AGENTCORE_CREDENTIAL_{OPTIONAL}_NAME"):
                os.environ[OPTIONAL] = fetch(OPTIONAL)
        if not os.getenv("UNDERCOVER_API_KEY"):
            raise RuntimeError("UNDERCOVER_API_KEY is missing: add it to .env")
        url = os.getenv("DATABASE_URL")
        if url:
            main.pool(url)
        ready["done"] = True


def check_key(context: RequestContext) -> None:
    """Off Runtime, refuse a request without the agent's key; on Runtime, AWS has
    checked the caller may invoke the runtime."""
    if on_runtime():
        return
    given = (context.request_headers or {}).get("Authorization", "")
    expected = f"Bearer {os.environ['UNDERCOVER_API_KEY']}"
    if not secrets.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "This needs the agent's API key")


def in_background(name: str, work: Callable[..., Any], *args: Any) -> None:
    """Do the work on a thread of its own, registered with the app until it ends."""
    task = app.add_async_task(name)

    def run() -> None:
        try:
            work(*args)
        except Exception:
            log.exception("%s failed", name)
        finally:
            app.complete_async_task(task)

    threading.Thread(target=run, daemon=True).start()


def work_run(run_id: int) -> dict[str, Any]:
    """Work a run the app created; a failure stops only that run."""
    run = json.loads(api.call("GET", f"/api/runs/{run_id}"))
    if run["status"] != "running":
        return {"refused": f"Run {run_id} is {run['status']}"}

    def work() -> None:
        try:
            dispatcher.work_run(run_id)
        except Exception as error:
            why = f"{type(error).__name__}: {error}"[:300]
            api.call("POST", f"/api/runs/{run_id}/stop", {"why": why})
            raise

    in_background(f"Run {run_id}", work)
    return {"accepted": True}


def work_round(round_id: int, proposal_id: int | None) -> dict[str, Any]:
    """Work a round the app created, or carry it on from the review it recorded of
    a proposal; a failure stops only that round, with its evaluation."""
    try:
        state = improver_api.round_state(round_id)
    except improver_api.Refused as error:
        return {"refused": str(error)}
    if state["stage"] in ("finished", "stopped"):
        return {"refused": f"Round {round_id} is {state['stage']}"}
    if proposal_id is None:
        in_background(f"Round {round_id}", improver.work, round_id)
        return {"accepted": True}
    reviewed = (state["review"] or {}).get("proposal_id")
    if state["stage"] != "improving" or reviewed != proposal_id:
        return {"refused": f"Round {round_id} has no review of proposal {proposal_id}"}
    in_background(f"Round {round_id}", improver.carry_on, round_id)
    return {"accepted": True}


def resume_claim(claim_id: str) -> dict[str, Any]:
    """Resume a paused claim with the handler's answer, or take a sent-back claim,
    beside any run, on the current version."""
    claim = main.read_claim(claim_id)
    if claim["status"] == "sent_back":
        taken = main.begin_work(claim, None)
        if taken.startswith("Refused"):
            return {"refused": taken}
    elif not main.is_paused(claim_id):
        return {"refused": f"{claim_id} isn't waiting for a handler's answer"}
    in_background(f"Resuming {claim_id}", work_claim, claim_id)
    return {"accepted": True}


def work_claim(claim_id: str) -> None:
    print(main.work_claim(claim_id, None), flush=True)


def answer(payload: Any) -> dict[str, Any]:
    """Take one operation's work, or refuse it."""
    match payload:
        case Health():
            return {"healthy": True}
        case WorkRun(run_id=run_id):
            return work_run(run_id)
        case WorkRound(round_id=round_id):
            return work_round(round_id, None)
        case CarryRoundOn(round_id=round_id, proposal_id=proposal_id):
            return work_round(round_id, proposal_id)
        case ResumeClaim(claim_id=claim_id):
            return resume_claim(claim_id)
    raise HTTPException(400, "Unknown operation")


@app.entrypoint
def invoke(request: dict[str, Any], context: RequestContext) -> dict[str, Any]:
    """Take a payload naming an operation and its inputs."""
    try:
        payload = PAYLOAD.validate_python(request)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in found['loc']) or 'payload'}:"
            f" {found['msg']}"
            for found in error.errors()
        )
        raise HTTPException(400, problems) from None
    get_ready()
    if not isinstance(payload, Health):
        check_key(context)
    return answer(payload)
