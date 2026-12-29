"""OpenRouter first on every model call; OpenAI only when OpenRouter's limit is used
up. Every model here is a stub: no test reaches OpenRouter or OpenAI."""

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent import improver, main
from agent.tests.conftest import StubModel, new_round, script, stub
from backend.main import app

REQUEST = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")


def refusal(status):
    """The error OpenRouter's client raises for an answer with this status."""
    response = httpx.Response(status, request=REQUEST)
    kind = openai.RateLimitError if status == 429 else openai.APIStatusError
    return kind(f"Error code: {status}", response=response, body=None)  # pyright: ignore[reportArgumentType]: openai's own httpx


class LimitedModel(StubModel):
    """OpenRouter refusing every call with one status, counting the calls."""

    status: int = 402
    calls: int = 0

    def _generate(self, *args, **kwargs):
        self.calls += 1
        raise refusal(self.status)


def limited(status=402):
    return LimitedModel(messages=iter(()), status=status)


@pytest.mark.parametrize(
    ("status", "used_up"), [(402, True), (429, True), (401, False), (500, False)]
)
def test_only_no_credit_or_the_rate_limit_counts_as_used_up(status, used_up):
    assert main.exhausted(refusal(status)) is used_up
    assert not main.exhausted(TimeoutError("slow"))


def test_or_openai_asks_openai_only_when_openrouter_is_used_up():
    answer = AIMessage(content="From OpenAI.")
    assert main.or_openai(limited(), stub(answer), "hi").content == "From OpenAI."
    with pytest.raises(openai.APIStatusError):
        main.or_openai(limited(401), stub(answer), "hi")
    with pytest.raises(openai.APIStatusError):
        main.or_openai(limited(), None, "hi")
    first = stub(AIMessage(content="From OpenRouter."))
    unused = limited()
    assert main.or_openai(first, unused, "hi").content == "From OpenRouter."
    assert unused.calls == 0


def test_on_openai_a_model_goes_by_its_own_name(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test")
    own = main.chat("openai/gpt-6-luna", "low", on_openai=True)
    assert (own.model_name, own.reasoning_effort, own.openai_api_base) == (
        "gpt-6-luna",
        "low",
        None,
    )
    other = main.chat("openrouter/free", "default", on_openai=True)
    assert (other.model_name, other.reasoning_effort) == (main.OPENAI_MODEL, None)
    assert (
        main.chat("openrouter/free", "default").openai_api_base
        == main.OPENROUTER_BASE_URL
    )
    monkeypatch.delenv("OPENAI_API_KEY")
    assert (
        main.backup({"model": "openai/gpt-6-luna", "reasoning_effort": "low"}) is None
    )


def test_a_claim_is_decided_on_openai_when_openrouter_is_used_up(api, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    refusing = limited()
    monkeypatch.setattr(main, "model", lambda version, on_openai=False: refusing)
    monkeypatch.setattr(main, "backup", lambda version: stub(*script()))
    assert main.work_claim("CLM-1001", None) == "CLM-1001: approve $420.00, decided"
    # Every model call tried OpenRouter first.
    assert refusing.calls == len(script())


def test_the_improver_asks_openai_when_openrouter_is_used_up(api, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(improver, "improver_api", improver.improver_api)
    monkeypatch.setattr(improver.improver_api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(improver, "first_evaluations", lambda round_id: "")
    monkeypatch.setattr(
        improver,
        "model",
        lambda on_openai=False: stub(AIMessage(content="Nothing to change.")),
    )
    round_id = new_round(api)
    improver.work(round_id, limited())
    assert improver.improver_api.round_state(round_id)["stage"] == "finished"
