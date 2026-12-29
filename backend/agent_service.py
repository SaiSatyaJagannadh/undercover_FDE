"""The app's calls to the agent, an AgentCore app: each a payload naming an operation.

On a laptop the payload is posted to the agent's /invocations at UNDERCOVER_AGENT,
with the agent's key. With UNDERCOVER_AGENT_RUNTIME set to the runtime's ARN, it goes
to AgentCore Runtime instead, in a new session for each request. Either way, one
attempt and no retries, since a retried call could start the same work twice.
"""

import json
import logging
import os
import uuid
from collections.abc import Callable
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    ParamValidationError,
)
from botocore.exceptions import (
    ConnectionError as NeverConnected,
)
from fastapi import HTTPException

AGENT_URL = "http://127.0.0.1:8080"
log = logging.getLogger("undercover")
UNSURE = (
    "The agent didn't answer in time. Reload the page to see whether it went through."
)


class NotTaken(Exception):
    """The agent didn't take the work: the request never got there, the answer was
    an error, or the agent refused."""

    def __init__(self, reason: str, refused: bool = False) -> None:
        super().__init__(reason)
        self.reason, self.refused = reason, refused


class MaybeTaken(Exception):
    """The request was sent, then something went wrong: the work may have started."""


def on_laptop(payload: dict[str, Any]) -> Any:
    url = os.getenv("UNDERCOVER_AGENT") or AGENT_URL
    key = os.getenv("UNDERCOVER_API_KEY", "")
    try:
        response = httpx.post(
            f"{url}/invocations",
            json=payload,
            headers={"Authorization": f"Bearer {key}"},
            timeout=10,
        )
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise NotTaken("The agent isn't running") from error
    except httpx.HTTPError as error:
        raise MaybeTaken(str(error)) from error
    if not response.is_success:
        raise NotTaken(f"The agent answered {response.status_code}: {response.text}")
    try:
        return response.json()
    except json.JSONDecodeError as error:
        raise MaybeTaken("The agent's answer was cut off") from error


def on_runtime(arn: str, payload: dict[str, Any]) -> Any:
    client = boto3.client(
        "bedrock-agentcore",
        config=Config(
            retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=20
        ),
    )
    try:
        response = client.invoke_agent_runtime(
            agentRuntimeArn=arn,
            runtimeSessionId=f"undercover-{uuid.uuid4()}",
            payload=json.dumps(payload),
        )
    except (NeverConnected, NoCredentialsError, ParamValidationError) as error:
        raise NotTaken(f"The agent couldn't be reached: {error}") from error
    except ClientError as error:
        raise NotTaken(f"The agent's runtime answered: {error}") from error
    except Exception as error:
        raise MaybeTaken(str(error)) from error
    try:
        return json.loads(response["response"].read())
    except Exception as error:
        raise MaybeTaken("The agent's answer was cut off") from error


def send(payload: dict[str, Any]) -> dict[str, Any]:
    """Send a payload to the agent and return its acceptance, or raise."""
    arn = os.getenv("UNDERCOVER_AGENT_RUNTIME")
    answer = on_runtime(arn, payload) if arn else on_laptop(payload)
    if "refused" in answer:
        raise NotTaken(answer["refused"], refused=True)
    return answer


def start(payload: dict[str, Any], undo: Callable[[str], None]) -> None:
    """Ask the agent to work what the app has started. When it didn't take the work,
    undo it, with the reason, and pass the refusal on; when it may have, change
    nothing and tell the handler to reload."""
    try:
        send(payload)
    except NotTaken as error:
        undo(error.reason)
        raise HTTPException(409 if error.refused else 503, error.reason) from error
    except MaybeTaken as error:
        raise HTTPException(504, UNSURE) from error


def tell(payload: dict[str, Any]) -> None:
    """Tell the agent something that stands whether or not it hears."""
    try:
        send(payload)
    except (NotTaken, MaybeTaken) as error:
        log.warning("The agent didn't take %s: %s", payload["operation"], error)


def resume(claim_id: str) -> None:
    """Ask the agent to resume a paused claim. The handler's answer stands whether
    or not it hears; a claim it never resumes isn't saved to memory."""
    tell({"operation": "resume_claim", "claim_id": claim_id})
