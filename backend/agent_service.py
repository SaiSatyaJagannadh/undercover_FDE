"""The backend's calls to the agent's service, which works claims and runs.

The dashboard reaches the service only through these calls.
"""

import logging
import os
from typing import Any

import httpx
from fastapi import HTTPException

AGENT_URL = "http://127.0.0.1:8002"
log = logging.getLogger("undercover")


def post(path: str, body: dict[str, Any] | None = None) -> httpx.Response:
    url = os.getenv("UNDERCOVER_AGENT", AGENT_URL)
    return httpx.post(f"{url}{path}", json=body, timeout=5)


def tell(path: str) -> None:
    """Tell the agent's service something that stands whether or not it hears."""
    try:
        response = post(path)
    except httpx.HTTPError as error:
        log.warning("The agent's service could not be reached: %s", error)
        return
    if not response.is_success:
        log.warning("The agent's service refused %s: %s", path, response.text)


def resume(claim_id: str) -> None:
    """Ask the agent to resume a paused claim. The handler's answer stands whether
    or not it hears; a claim it never resumes isn't saved to memory."""
    tell(f"/claims/{claim_id}/resume")


def start(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Ask the service to start a dispatch or evaluation, relaying a refusal."""
    try:
        response = post(path, body)
    except httpx.HTTPError as error:
        raise HTTPException(503, "The agent's service isn't running") from error
    if response.status_code == httpx.codes.CONFLICT:
        raise HTTPException(409, response.json()["detail"])
    response.raise_for_status()
    return response.json()
