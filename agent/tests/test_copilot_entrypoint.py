"""The Copilot as an AgentCore app: one entrypoint, each turn an async task."""

import time

import pytest
from fastapi.testclient import TestClient

from agent import copilot, copilot_entrypoint

CONVERSATION = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setitem(copilot_entrypoint.ready, "done", False)
    for name in copilot_entrypoint.CREDENTIALS:
        monkeypatch.delenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", raising=False)


@pytest.fixture
def turns(monkeypatch):
    """The turns the Copilot works, without working them."""
    worked = []
    monkeypatch.setattr(copilot, "run_turn", lambda *args: worked.append(args))
    return worked


def settle():
    for _ in range(500):
        if not copilot_entrypoint.app.get_async_task_info()["active_count"]:
            return
        time.sleep(0.01)
    raise AssertionError("the turn never ended")


def invoke(payload):
    with TestClient(copilot_entrypoint.app) as client:
        reply = client.post("/invocations", json=payload)
    settle()
    return reply


def test_health():
    assert invoke({"operation": "health"}).json() == {"healthy": True}


def test_a_turn_is_accepted_and_worked(turns):
    payload = {
        "operation": "turn",
        "conversation_id": CONVERSATION,
        "message": "What needs me?",
        "token": "a-sign-in",
    }
    assert invoke(payload).json() == {"accepted": True}
    assert turns == [(CONVERSATION, "a-sign-in", "What needs me?")]


def test_an_answer_is_accepted_and_worked(turns):
    payload = {
        "operation": "answer",
        "conversation_id": CONVERSATION,
        "sign_off": True,
        "token": "a-sign-in",
    }
    assert invoke(payload).json() == {"accepted": True}
    assert turns == [(CONVERSATION, "a-sign-in", None, True)]


def test_a_bad_payload_is_a_400_that_never_echoes_the_sign_in(turns):
    reply = invoke(
        {"operation": "turn", "conversation_id": "short", "token": "a-sign-in"}
    )
    assert reply.status_code == 400
    assert "a-sign-in" not in reply.text
    assert invoke({"operation": "dance"}).status_code == 400
    assert turns == []


def test_a_failed_turn_is_logged_and_ends(monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError("it broke")

    monkeypatch.setattr(copilot, "run_turn", broken)
    payload = {
        "operation": "turn",
        "conversation_id": CONVERSATION,
        "message": "Hi",
        "token": "a-sign-in",
    }
    assert invoke(payload).json() == {"accepted": True}
    assert "failed" in caplog.text


def test_on_runtime_it_fetches_only_its_own_credentials(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "restored after the test")
    fetched = []
    for name in copilot_entrypoint.CREDENTIALS:
        monkeypatch.setenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", name.lower())
    monkeypatch.delenv("AGENTCORE_CREDENTIAL_OPENAI_API_KEY_NAME", raising=False)
    monkeypatch.setattr(
        copilot_entrypoint, "fetch", lambda name: fetched.append(name) or ""
    )
    assert invoke({"operation": "health"}).json() == {"healthy": True}
    assert fetched == ["OPENROUTER_API_KEY", "DATABASE_URL"]
