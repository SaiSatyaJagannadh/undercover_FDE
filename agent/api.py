"""The agent's calls to the app over HTTP with its API key: everything that isn't
one of the model's tools or the payment, on either route."""

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"
# How often work in hand tells the app it's still going.
HEARTBEAT_SECONDS = 60


def backend() -> httpx.Client:
    """A client for the app: UNDERCOVER_API, such as the app on Lambda, or the
    laptop's. Read as each request is sent, since the command line loads .env late."""
    return httpx.Client(base_url=os.getenv("UNDERCOVER_API") or BACKEND_URL, timeout=30)


def key() -> dict[str, str]:
    """The agent's API key, read as each request is sent."""
    return {"X-API-Key": os.getenv("UNDERCOVER_API_KEY", "")}


def call(method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call the app and return its reply; a refusal goes back to the model."""
    with backend() as client:
        response = client.request(method, path, json=body, headers=key())
    if response.is_success:
        return response.text
    return f"Refused ({response.status_code}): {response.text}"


def record_step(
    claim_id: str, text: str, kind: str = "step", detail: dict[str, Any] | None = None
) -> None:
    """Record one step on the claim's page: a step, a tool_call, a lookup, memory or
    a refusal, with its detail."""
    body = {"text": text, "kind": kind, "detail": detail or {}}
    call("POST", f"/api/claims/{claim_id}/steps", body)


@contextmanager
def heartbeat(path: str) -> Iterator[None]:
    """Tell the app every minute, while the work inside goes on, that it's still
    going; work the app hasn't heard about for five minutes counts as stopped."""
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                call("POST", path)
            except httpx.HTTPError:
                continue

    beating = threading.Thread(target=beat, daemon=True)
    beating.start()
    try:
        yield
    finally:
        stop.set()
