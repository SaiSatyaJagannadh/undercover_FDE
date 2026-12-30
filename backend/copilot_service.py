"""The app's calls to the Copilot, an AgentCore app of its own: each turn of a
conversation, and each answer to a confirmation, with the handler's sign-in.

On a laptop the payload is posted to UNDERCOVER_COPILOT/invocations with no key: the
Copilot listens only on 127.0.0.1, and everything it does carries the handler's
sign-in, which the app checks. With UNDERCOVER_COPILOT_RUNTIME set, it goes to
AgentCore Runtime with the conversation's id as the session id, so a turn soon after
the last one reaches the same session.
"""

import json
import os
import time
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import ClientError

from backend.agent_service import MaybeTaken, NotTaken

COPILOT_URL = "http://127.0.0.1:8081"
# Runtime answers a conflict while it starts or stops a session; the call hasn't
# reached the Copilot, so it's safe to try again.
CONFLICT_TRIES = 4
CONFLICT_WAIT = 2.0


def on_laptop(payload: dict[str, Any]) -> Any:
    url = os.getenv("UNDERCOVER_COPILOT") or COPILOT_URL
    try:
        response = httpx.post(f"{url}/invocations", json=payload, timeout=10)
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise NotTaken("The Copilot isn't running") from error
    except httpx.HTTPError as error:
        raise MaybeTaken(str(error)) from error
    if not response.is_success:
        raise NotTaken(f"The Copilot answered {response.status_code}")
    return response.json()


def on_runtime(arn: str, payload: dict[str, Any]) -> Any:
    client = boto3.client(
        "bedrock-agentcore",
        config=Config(
            retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=20
        ),
    )
    for attempt in range(CONFLICT_TRIES):
        try:
            response = client.invoke_agent_runtime(
                agentRuntimeArn=arn,
                runtimeSessionId=payload["conversation_id"],
                payload=json.dumps(payload),
            )
            return json.loads(response["response"].read())
        except ClientError as error:
            conflict = error.response["Error"]["Code"] == "ConflictException"
            if not conflict or attempt == CONFLICT_TRIES - 1:
                raise NotTaken(f"The Copilot's runtime answered: {error}") from error
            time.sleep(CONFLICT_WAIT)
        except Exception as error:
            raise MaybeTaken(str(error)) from error
    raise NotTaken("The Copilot's runtime was busy")  # pragma: no cover


def send(payload: dict[str, Any]) -> None:
    """Send a turn or an answer to the Copilot, or raise when it isn't taken."""
    arn = os.getenv("UNDERCOVER_COPILOT_RUNTIME")
    answer = on_runtime(arn, payload) if arn else on_laptop(payload)
    if "refused" in answer:
        raise NotTaken(answer["refused"], refused=True)
