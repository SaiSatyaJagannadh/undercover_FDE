"""The app's two routes to the agent: its /invocations on a laptop, or AgentCore
Runtime when UNDERCOVER_AGENT_RUNTIME is set."""

import io
import json

import httpx
import pytest
from botocore.exceptions import ClientError, ConnectionError, ReadTimeoutError
from fastapi import HTTPException

from backend import agent_service
from signins import API_KEY

PAYLOAD = {"operation": "start_dispatch", "n": 3, "claims": 3}
ARN = "arn:aws:bedrock-agentcore:us-east-1:000000000000:runtime/agent-test"


def laptop(monkeypatch, answer):
    sent = []

    def post(url, **kwargs):
        sent.append((url, kwargs))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(agent_service.httpx, "post", post)
    return sent


def test_on_a_laptop_the_payload_goes_with_the_key(monkeypatch):
    sent = laptop(monkeypatch, httpx.Response(200, json={"accepted": True}))
    assert agent_service.send(PAYLOAD) == {"accepted": True}
    ((url, kwargs),) = sent
    assert url == "http://127.0.0.1:1/invocations"
    assert kwargs["json"] == PAYLOAD
    assert kwargs["headers"] == {"Authorization": f"Bearer {API_KEY}"}
    assert kwargs["timeout"] == 10


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (httpx.Response(200, json={"refused": "A dispatch is running"}), 409),
        (httpx.ConnectError("refused"), 503),
        (httpx.Response(500, json={"error": "boom"}), 503),
        (httpx.ReadTimeout("slow"), 504),
        (httpx.Response(200, text="{cut"), 504),
    ],
)
def test_on_a_laptop_what_the_agent_didn_t_take(monkeypatch, answer, status):
    laptop(monkeypatch, answer)
    undone = []
    with pytest.raises(HTTPException) as refused:
        agent_service.start(PAYLOAD, undone.append)
    assert refused.value.status_code == status
    if status == 504:
        # The work may have started: nothing is undone, and the handler reloads.
        assert "Reload the page" in refused.value.detail
        assert undone == []
    else:
        assert undone == [refused.value.detail]


class Runtime:
    """A stand-in for boto3's bedrock-agentcore client."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def invoke_agent_runtime(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"response": io.BytesIO(self.answer)}


def runtime(monkeypatch, answer):
    client = Runtime(answer)
    made = []

    def boto_client(service, config):
        made.append((service, config))
        return client

    monkeypatch.setenv("UNDERCOVER_AGENT_RUNTIME", ARN)
    monkeypatch.setattr(agent_service.boto3, "client", boto_client)
    return client, made


def test_on_runtime_each_request_has_a_new_session(monkeypatch):
    client, made = runtime(monkeypatch, json.dumps({"accepted": True}).encode())
    assert agent_service.send(PAYLOAD) == {"accepted": True}
    agent_service.send(PAYLOAD)
    first, second = client.calls
    assert first["agentRuntimeArn"] == ARN
    assert json.loads(first["payload"]) == PAYLOAD
    assert len(first["runtimeSessionId"]) >= 33
    assert first["runtimeSessionId"] != second["runtimeSessionId"]
    service, config = made[0]
    assert service == "bedrock-agentcore"
    assert config.retries == {"total_max_attempts": 1}
    assert (config.connect_timeout, config.read_timeout) == (5, 20)


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (json.dumps({"refused": "A dispatch is running"}).encode(), 409),
        (ConnectionError(error="no route"), 503),
        (ClientError({"Error": {"Code": "AccessDeniedException"}}, "Invoke"), 503),
        (ReadTimeoutError(endpoint_url="https://runtime"), 504),
        (b"{cut", 504),
    ],
)
def test_on_runtime_what_the_agent_didn_t_take(monkeypatch, answer, status):
    runtime(monkeypatch, answer)
    undone = []
    with pytest.raises(HTTPException) as refused:
        agent_service.start(PAYLOAD, undone.append)
    assert refused.value.status_code == status
    assert len(undone) == (0 if status == 504 else 1)


def test_a_tell_logs_what_the_agent_didn_t_take(monkeypatch, caplog):
    laptop(monkeypatch, httpx.Response(200, json={"refused": "Not paused"}))
    agent_service.resume("CLM-1001")
    assert "The agent didn't take resume_claim: Not paused" in caplog.text
