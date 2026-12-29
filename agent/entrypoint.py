"""The UnderCover Agent as an AgentCore app, the same on a laptop and on AgentCore
Runtime: npm run dev serves it with uvicorn on port 8080, and runtime/main.py runs it
on Runtime.

Each request is a payload naming an operation, with its inputs. An operation checks
what it must, answers at once, and does its work on a thread of its own, registered
with the app as an async task, so the app's ping says HealthyBusy while work goes on
and a Runtime session lasts as long as its work.

Nothing happens on import: on Runtime every session starts from one snapshot, so the
agent gets ready on its first request instead.
"""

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

from agent import api, dispatcher, improver, main

# The agent's secrets: on Runtime, credentials in AgentCore Identity, each fetched
# into the setting of its name; on a laptop, .env puts them there.
CREDENTIALS = ("OPENROUTER_API_KEY", "UNDERCOVER_API_KEY", "DATABASE_URL")
log = logging.getLogger("undercover")
app = BedrockAgentCoreApp()


class Health(BaseModel):
    operation: Literal["health"]


class StartDispatch(BaseModel):
    operation: Literal["start_dispatch"]
    n: int = Field(ge=1, le=25, description="How many claim agents work at once")
    claims: int = Field(ge=1, description="How many claims it works, oldest first")


class StartEvaluation(BaseModel):
    operation: Literal["start_evaluation"]
    n: int = Field(ge=1, le=25)
    dataset: Literal["evaluation", "held_out"]
    tiny: bool


class StartRound(BaseModel):
    operation: Literal["start_round"]
    handler_id: str


class DecideProposal(BaseModel):
    operation: Literal["decide_proposal"]
    round_id: int
    decision: Literal["approve", "reject"]
    message: str
    handler_id: str


class ResumeClaim(BaseModel):
    operation: Literal["resume_claim"]
    claim_id: str


Payload = Annotated[
    Health
    | StartDispatch
    | StartEvaluation
    | StartRound
    | DecideProposal
    | ResumeClaim,
    Field(discriminator="operation"),
]
PAYLOAD = TypeAdapter(Payload)

# Held while a dispatch, an evaluation or a stretch of the improver's work runs, so
# only one runs at a time in this process. A resume runs beside them.
running = threading.Lock()
working_on = {"what": "Nothing"}
ready_lock = threading.Lock()
ready = {"done": False, "cleaned_up": False}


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


def in_turn(what: str, work: Callable[..., Any], *args: Any) -> dict[str, Any]:
    """Start work in the background, or refuse, saying what is running."""
    if not running.acquire(blocking=False):
        return {"refused": f"{working_on['what']} is running. Try again after it."}
    working_on["what"] = what
    try:
        clean_up()
    except Exception:
        running.release()
        raise

    def then_release(*given: Any) -> None:
        try:
            work(*given)
        finally:
            running.release()

    in_background(what, then_release, *args)
    return {"accepted": True}


def clean_up() -> None:
    """Before the process's first run, mark stopped the runs a stopped agent left."""
    if not ready["cleaned_up"]:
        api.call("POST", "/api/runs/stop")
        ready["cleaned_up"] = True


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
        case StartDispatch(n=n, claims=claims):
            return in_turn("A dispatch", dispatcher.dispatch, n, claims)
        case StartEvaluation(n=n, dataset=dataset, tiny=tiny):
            return in_turn("An evaluation", dispatcher.evaluate, n, dataset, tiny)
        case StartRound(handler_id=handler_id):
            return in_turn("An improvement round", improver.start, handler_id)
        case DecideProposal():
            return in_turn(
                f"Round {payload.round_id}",
                improver.decide,
                payload.round_id,
                payload.decision,
                payload.message,
                payload.handler_id,
            )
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
