"""The UnderCover Copilot as an AgentCore app of its own, the same on a laptop and on
AgentCore Runtime: npm run dev serves it with uvicorn on 127.0.0.1:8081, and
runtime/copilot.py runs it on Runtime.

Each request is a payload naming an operation: a turn of a conversation, or the
handler's answer to a confirmation, each with the handler's sign-in. The Copilot
answers at once and works the turn on a thread of its own, registered with the app as
an async task, so a Runtime session lasts as long as its turn. It asks for no key:
everything it does carries the handler's sign-in, which our app checks.

Nothing happens on import: on Runtime every session starts from one snapshot, so the
Copilot gets ready on its first request instead.
"""

import logging
import os
import random
import threading
from collections.abc import Callable
from typing import Annotated, Any, Literal

from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException

from agent import copilot, main
from agent.entrypoint import fetch

# The Copilot's secrets, on Runtime fetched from AgentCore Identity: never the
# agent's API key.
CREDENTIALS = ("OPENROUTER_API_KEY", "DATABASE_URL")
OPTIONAL = "OPENAI_API_KEY"
log = logging.getLogger("undercover")
app = BedrockAgentCoreApp()


class Health(BaseModel):
    operation: Literal["health"]


class TakeTurn(BaseModel):
    operation: Literal["turn"]
    conversation_id: str = Field(min_length=33, max_length=100, pattern=r"^[\w-]+$")
    message: str = Field(min_length=1)
    token: str = Field(description="The handler's sign-in, never saved")


class Answer(BaseModel):
    operation: Literal["answer"]
    conversation_id: str = Field(min_length=33, max_length=100, pattern=r"^[\w-]+$")
    sign_off: bool
    token: str = Field(description="The handler's sign-in, never saved")


Payload = Annotated[Health | TakeTurn | Answer, Field(discriminator="operation")]
PAYLOAD = TypeAdapter(Payload)
ready_lock = threading.Lock()
ready = {"done": False}


def on_runtime() -> bool:
    return any(os.getenv(f"AGENTCORE_CREDENTIAL_{name}_NAME") for name in CREDENTIALS)


def get_ready() -> None:
    """Get ready once in the process, on its first request: on Runtime, reseed the
    random numbers every session shares and fetch the credentials; then open the
    pool. A failure answers the request, and the next request tries again."""
    with ready_lock:
        if ready["done"]:
            return
        if on_runtime():
            random.seed()
            for name in CREDENTIALS:
                os.environ[name] = fetch(name)
            if os.getenv(f"AGENTCORE_CREDENTIAL_{OPTIONAL}_NAME"):
                os.environ[OPTIONAL] = fetch(OPTIONAL)
        url = os.getenv("DATABASE_URL")
        if url:
            main.pool(url)
        ready["done"] = True


def in_background(name: str, work: Callable[..., Any], *args: Any) -> None:
    """Work the turn on a thread of its own, registered with the app until it ends."""
    task = app.add_async_task(name)

    def run() -> None:
        try:
            work(*args)
        except Exception:
            log.exception("%s failed", name)
        finally:
            app.complete_async_task(task)

    threading.Thread(target=run, daemon=True).start()


def answer(payload: Any) -> dict[str, Any]:
    """Take a turn or an answer and work it as an async task."""
    match payload:
        case Health():
            return {"healthy": True}
        case TakeTurn(conversation_id=conversation, message=message, token=token):
            name = f"Conversation {conversation}"
            in_background(name, copilot.run_turn, conversation, token, message)
        case Answer(conversation_id=conversation, sign_off=sign_off, token=token):
            name = f"Conversation {conversation}"
            in_background(name, copilot.run_turn, conversation, token, None, sign_off)
    return {"accepted": True}


@app.entrypoint
def invoke(request: dict[str, Any], context: RequestContext) -> dict[str, Any]:
    """Take a payload naming an operation and its inputs."""
    try:
        payload = PAYLOAD.validate_python(request)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in found['loc']) or 'payload'}:"
            f" {found['msg']}"
            for found in error.errors(include_input=False)
        )
        raise HTTPException(400, problems) from None
    get_ready()
    return answer(payload)
