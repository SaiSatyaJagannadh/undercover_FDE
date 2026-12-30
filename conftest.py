import pytest

from backend import agent_service, auth, judge
from signins import API_KEY, B_GRADE, KEY


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give each test a fresh database, seeded from data/."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    monkeypatch.delenv("UNDERCOVER_RESET", raising=False)
    # Tests never reach Supabase, Langfuse or the agent's service.
    for name in [
        "DATABASE_URL",
        "OPENAI_API_KEY",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_BASE_URL",
    ]:
        monkeypatch.delenv(name, raising=False)
    # Never AgentCore Runtime: the app calls the agent at UNDERCOVER_AGENT.
    for name in [
        "UNDERCOVER_AGENT_RUNTIME",
        "UNDERCOVER_COPILOT_RUNTIME",
        "UNDERCOVER_COPILOT_MEMORY_ID",
        "AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME",
        "AGENTCORE_CREDENTIAL_UNDERCOVER_API_KEY_NAME",
        "AGENTCORE_CREDENTIAL_DATABASE_URL_NAME",
        "AGENTCORE_CREDENTIAL_OPENAI_API_KEY_NAME",
    ]:
        monkeypatch.delenv(name, raising=False)
    # Nothing listens on port 1, so a sign-off's call to the agent always fails.
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:1")
    monkeypatch.setenv("UNDERCOVER_COPILOT", "http://127.0.0.1:1")
    monkeypatch.setenv("UNDERCOVER_API_KEY", API_KEY)
    monkeypatch.setattr(auth, "public_key", lambda _: KEY.public_key())
    monkeypatch.setattr(judge, "ask", lambda _: B_GRADE)


@pytest.fixture
def agent_takes(monkeypatch):
    """The agent takes whatever the app asks it to work; lists the payloads."""
    sent = []

    def send(payload):
        sent.append(payload)
        return {"accepted": True}

    monkeypatch.setattr(agent_service, "send", send)
    return sent
