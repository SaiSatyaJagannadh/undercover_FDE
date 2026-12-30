"""The Copilot's graph on a stub model, against the app in this process."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, copilot, copilot_tools, main
from agent.tests.conftest import BrokenModel, StubModel, tool_call
from agent.tests.test_memory import StandInMemory
from backend import agent_service, copilot_service
from backend.main import app
from context import server
from signins import AGENT, MARCUS, as_handler, record_decision

DANA = as_handler()
TOKEN = DANA["Authorization"].removeprefix("Bearer ")


class Spy(TestClient):
    """Our app in this process, noting the headers of every request."""

    headers_sent: list[dict] = []

    def request(self, method, url, **kwargs):  # pyright: ignore[reportIncompatibleMethodOverride]
        Spy.headers_sent.append(dict(kwargs.get("headers") or {}))
        return super().request(method, url, **kwargs)


class Recorder(StubModel):
    """A stub model that keeps what it was sent each time."""

    seen: list = []

    def _generate(self, messages, *args, **kwargs):
        Recorder.seen.append(messages)
        return super()._generate(messages, *args, **kwargs)


def model(*replies):
    Recorder.seen = []
    return Recorder(messages=iter(replies))


async def fake_lookup(term: str) -> str:
    return json.dumps(server.lookup_term(term))


class FakeMCP:
    """MultiServerMCPClient's tools, answered by the context layer in this process."""

    def __init__(self, prefix=""):
        self.prefix = prefix

    async def get_tools(self):
        lookup = StructuredTool.from_function(
            coroutine=fake_lookup,
            name=f"{self.prefix}lookup_term",
            description="Look up a term the policy wording defines.",
        )
        app_tool = StructuredTool.from_function(
            coroutine=fake_lookup,
            name="undercover-app___get_claim",
            description="The app's tool on the Gateway, as the agent.",
        )
        return [lookup, app_tool]


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    saver = InMemorySaver()
    monkeypatch.setattr(main, "checkpointer", lambda: saver)
    monkeypatch.setattr(api, "backend", lambda: Spy(app))
    monkeypatch.setattr(copilot, "store", lambda: None)
    monkeypatch.setattr(copilot_tools, "mcp_client", FakeMCP)
    monkeypatch.setattr(copilot_service, "send", lambda payload: None)
    monkeypatch.setattr(agent_service, "send", lambda payload: {"accepted": True})
    monkeypatch.setattr(copilot_tools, "POLL_SECONDS", 0)
    monkeypatch.delenv("UNDERCOVER_GATEWAY_URL", raising=False)
    copilot_tools.context_tools.cache_clear()
    Spy.headers_sent = []
    return saver


@pytest.fixture
def client():
    with TestClient(app, headers=DANA) as c:
        yield c


def converse(client, message="What needs me?", headers=DANA):
    found = client.post(
        "/api/conversations", json={"message": message}, headers=headers
    )
    return found.json()["conversation_id"]


def shown(client, conversation, headers=DANA):
    return client.get(f"/api/conversations/{conversation}", headers=headers).json()


def cards(client, conversation):
    return [s for s in shown(client, conversation)["steps"] if s["kind"] == "tool"]


def hold_for_sign_off(claim_id="CLM-1002", payout=1150.0):
    agent = TestClient(app, headers=AGENT)
    agent.post(f"/api/claims/{claim_id}/start")
    decision = {
        "decision": "approve",
        "payout": payout,
        "reason": "The suitcase is covered.",
        "policy_section": "5. Baggage",
    }
    record_decision(agent, claim_id, decision)


def test_a_turn_looks_up_a_claim_and_answers(client):
    conversation = converse(client, "Tell me about CLM-1001")
    llm = model(
        tool_call("get_claim", {"claim_id": "CLM-1001"}), AIMessage("It waits.")
    )
    copilot.run_turn(conversation, TOKEN, message="Tell me about CLM-1001", llm=llm)
    found = shown(client, conversation)
    assert found["status"] == "idle"
    assert [s["kind"] for s in found["steps"]] == ["message", "tool", "answer"]
    card = found["steps"][1]
    assert card["text"] == "get_claim CLM-1001"
    assert card["state"] == "done"
    assert card["detail"]["kind"] == "claims"
    assert '"claim_id":"CLM-1001"' in card["detail"]["output"]
    assert found["steps"][-1]["text"] == "It waits."
    assert found["steps"][-1]["detail"]["model_calls"] == 2
    assert "Dana Whitfield" in Recorder.seen[0][0].text


def test_the_sign_in_is_sent_never_the_key_and_never_saved(client, setup):
    hold_for_sign_off()
    conversation = converse(client)
    llm = model(tool_call("sign_off_claim", {"claim_id": "CLM-1002"}))
    copilot.run_turn(conversation, TOKEN, message="Sign off CLM-1002", llm=llm)
    assert Spy.headers_sent
    assert all("X-API-Key" not in h for h in Spy.headers_sent)
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for h in Spy.headers_sent)
    saved = repr(setup.storage) + repr(setup.writes) + repr(setup.blobs)
    assert TOKEN not in saved
    assert TOKEN not in json.dumps(shown(client, conversation))


def test_a_sign_off_pauses_and_a_fresh_copilot_carries_on(client):
    hold_for_sign_off()
    conversation = converse(client, "Sign off CLM-1002")
    first = model(
        tool_call("get_claim", {"claim_id": "CLM-1002"}),
        tool_call("sign_off_claim", {"claim_id": "CLM-1002"}, "2"),
    )
    copilot.run_turn(conversation, TOKEN, message="Sign off CLM-1002", llm=first)
    found = shown(client, conversation)
    assert found["status"] == "waiting"
    card = found["steps"][-1]
    assert card["kind"] == "confirmation"
    assert card["detail"]["amount"] == 1150.0
    assert client.get("/api/claims/CLM-1002").json()["decision"]["paid_amount"] is None

    client.post(
        f"/api/conversations/{conversation}/confirmation", json={"sign_off": True}
    )
    second = model(AIMessage("Signed off and paid $1,150.00."))
    copilot.run_turn(conversation, TOKEN, sign_off=True, llm=second)
    claim = client.get("/api/claims/CLM-1002").json()
    assert claim["decision"]["paid_amount"] == 1150.0
    assert claim["decision"]["signed_off_by"] == "HND-01"
    found = shown(client, conversation)
    assert found["status"] == "idle"
    names = [c["detail"]["tool"] for c in cards(client, conversation)]
    # Nothing done before the pause was done again.
    assert names == ["get_claim", "sign_off_claim", "sign_off_claim"]
    told = Recorder.seen[0][-1].text
    assert "paid $1,150.00" in told
    assert "don't call sign_off_claim for it again" in told


def test_a_cancel_pays_nothing(client):
    hold_for_sign_off()
    conversation = converse(client, "Sign off CLM-1002")
    first = model(tool_call("sign_off_claim", {"claim_id": "CLM-1002"}))
    copilot.run_turn(conversation, TOKEN, message="Sign off CLM-1002", llm=first)
    client.post(
        f"/api/conversations/{conversation}/confirmation", json={"sign_off": False}
    )
    second = model(AIMessage("I haven't signed it off. What would you like instead?"))
    copilot.run_turn(conversation, TOKEN, sign_off=False, llm=second)
    assert client.get("/api/claims/CLM-1002").json()["status"] == "waiting_for_signoff"
    assert "pressed Cancel" in Recorder.seen[0][-1].text
    assert shown(client, conversation)["status"] == "idle"


def test_a_handler_who_can_t_sign_off_is_told_so_without_a_pause(client):
    hold_for_sign_off()
    marcus = as_handler(MARCUS)
    conversation = converse(client, "Sign off CLM-1002", marcus)
    token = marcus["Authorization"].removeprefix("Bearer ")
    llm = model(
        tool_call("sign_off_claim", {"claim_id": "CLM-1002"}),
        AIMessage("You can't sign off payouts over the limit."),
    )
    copilot.run_turn(conversation, token, message="Sign off CLM-1002", llm=llm)
    found = shown(client, conversation, marcus)
    assert found["status"] == "idle"
    card = next(s for s in found["steps"] if s["kind"] == "tool")
    assert card["state"] == "refused"
    assert "can't sign off payouts over the limit" in card["detail"]["output"]


def test_a_refusal_is_passed_on(client):
    conversation = converse(client)
    llm = model(
        tool_call("send_back_claim", {"claim_id": "CLM-1001", "note": "Look again"}),
        AIMessage("It isn't waiting for sign-off."),
    )
    copilot.run_turn(conversation, TOKEN, message="Send back CLM-1001", llm=llm)
    (card,) = cards(client, conversation)
    assert card["state"] == "refused"
    assert card["detail"]["action"] is True
    assert "not waiting for sign-off" in card["detail"]["output"]
    assert "not waiting for sign-off" in Recorder.seen[1][-1].text


def test_a_send_back_goes_through_as_the_handler(client):
    hold_for_sign_off()
    conversation = converse(client)
    note = "Check the receipt."
    llm = model(
        tool_call("send_back_claim", {"claim_id": "CLM-1002", "note": note}),
        AIMessage("Sent back."),
    )
    copilot.run_turn(conversation, TOKEN, message="Send it back", llm=llm)
    claim = client.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "sent_back"
    assert claim["sent_back"][0]["sent_back_by_name"] == "Dana Whitfield"


def finish_runs(monkeypatch, claim_to_hold=None, stop=False):
    """The agent's work, done while the Copilot waits: finish (or stop) every run."""
    agent = TestClient(app, headers=AGENT)

    def work(_seconds):
        for run in agent.get("/api/evaluations", headers=DANA).json():
            if run["status"] == "running" and stop:
                agent.post(f"/api/runs/{run['run_id']}/stop", json={"why": "It broke"})
        if claim_to_hold:
            hold_for_sign_off(claim_to_hold)
        for run_id in range(1, 10):
            agent.post(f"/api/runs/{run_id}/finish")

    monkeypatch.setattr(copilot_tools, "sleep", work)


def test_it_starts_a_dispatch_and_waits_for_it_in_code(client, monkeypatch):
    finish_runs(monkeypatch, claim_to_hold="CLM-1002")
    conversation = converse(client)
    llm = model(
        tool_call("start_dispatch", {"agents": 10}),
        tool_call("wait_for_dispatch", {"run_id": 1}, "2"),
        AIMessage("CLM-1002 needs you."),
    )
    copilot.run_turn(conversation, TOKEN, message="Work the queue", llm=llm)
    started, waited = cards(client, conversation)
    assert json.loads(started["detail"]["output"])["agents"] == 10
    result = json.loads(waited["detail"]["output"])
    assert result["status"] == "finished"
    assert result["needs_a_handler"]["waiting_for_signoff"][0]["claim_id"] == "CLM-1002"
    assert len(Recorder.seen) == 3


def test_a_dispatch_refused_is_passed_on(client, monkeypatch):
    monkeypatch.setattr(agent_service, "send", lambda payload: {"accepted": True})
    client.post("/api/dispatches", json={"n": 1, "claims": 1})
    conversation = converse(client)
    llm = model(tool_call("start_dispatch", {"agents": None}), AIMessage("Busy."))
    copilot.run_turn(conversation, TOKEN, message="Work the queue", llm=llm)
    (card,) = cards(client, conversation)
    assert card["state"] == "refused"
    assert "A dispatch is running" in card["detail"]["output"]


def test_the_success_criteria_from_an_evaluation_with_none_paid_yet(
    client, monkeypatch
):
    finish_runs(monkeypatch)
    conversation = converse(client)
    llm = model(tool_call("check_success_criteria", {}), AIMessage("| Criterion |"))
    copilot.run_turn(conversation, TOKEN, message="Are we meeting them?", llm=llm)
    (card,) = cards(client, conversation)
    result = json.loads(card["detail"]["output"])
    measures = client.get("/api/evaluations/1/measures").json()
    assert measures["dataset"] == "held_out"
    assert measures["tiny"] is False
    assert measures["n"] == 25
    straight, accuracy, over = result["criteria"]
    assert straight["figure"] == f"{measures['measures']['straight_through']:.0%}"
    assert accuracy["figure"] == f"{measures['measures']['accuracy']:.0%}"
    assert accuracy["target"].startswith("at least 60%")
    assert over["met"] is True
    assert "none paid over $1,000.00 yet" in over["figure"]
    assert result["all_met"] == all(c["met"] for c in result["criteria"])


def test_the_success_criteria_when_the_evaluation_fails(client, monkeypatch):
    hold_for_sign_off()
    client.post("/api/claims/CLM-1002/sign-off")
    finish_runs(monkeypatch, stop=True)
    conversation = converse(client)
    llm = model(tool_call("check_success_criteria", {}), AIMessage("It stopped."))
    copilot.run_turn(conversation, TOKEN, message="Are we meeting them?", llm=llm)
    result = json.loads(cards(client, conversation)[0]["detail"]["output"])
    straight, accuracy, over = result["criteria"]
    assert straight["figure"] is None
    assert accuracy["met"] is None
    assert "stopped" in result["note"]
    assert over == {**over, "figure": "1 of 1 signed off", "met": True}
    assert result["all_met"] is False


def test_memory_is_looked_up_and_saved_for_this_handler_only(client, monkeypatch):
    memory = StandInMemory(
        [
            ("/handlers/HND-01/preferences/", "Dana likes amounts first."),
            ("/handlers/HND-02/preferences/", "Marcus likes long answers."),
        ]
    )
    monkeypatch.setattr(copilot, "store", lambda: memory)
    conversation = converse(client)
    llm = model(AIMessage("Nothing needs you."))
    copilot.run_turn(conversation, TOKEN, message="What needs me?", llm=llm)
    assert memory.searches == [(("handlers", "HND-01"), "What needs me?")]
    remembered = shown(client, conversation)["steps"][1]
    assert remembered["kind"] == "memory"
    assert remembered["detail"]["found"] == ["Dana likes amounts first."]
    assert "Dana likes amounts first." in Recorder.seen[0][0].text
    assert "Marcus" not in Recorder.seen[0][0].text
    (asked_ns, asked), (answer_ns, answer) = memory.events
    assert asked_ns == answer_ns == ("HND-01", conversation)
    assert isinstance(asked, HumanMessage)
    assert asked.text == "What needs me?"
    assert answer.text == "Nothing needs you."
    assert TOKEN not in repr(memory.events)


def test_a_failed_turn_then_a_message_after_it(client):
    conversation = converse(client)
    copilot.run_turn(
        conversation, TOKEN, message="Hi", llm=BrokenModel(messages=iter([]))
    )
    found = shown(client, conversation)
    assert found["status"] == "failed"
    assert "the provider timed out" in found["steps"][-1]["text"]
    client.post(
        f"/api/conversations/{conversation}/messages", json={"message": "Again"}
    )
    copilot.run_turn(
        conversation, TOKEN, message="Again", llm=model(AIMessage("Hello."))
    )
    assert shown(client, conversation)["status"] == "idle"


def test_a_turn_stopped_partway_through_a_step_carries_on(client, setup):
    conversation = converse(client)
    graph = copilot.build(model(), setup)
    config = RunnableConfig(configurable={"thread_id": conversation})
    stopped = tool_call("get_claim", {"claim_id": "CLM-1001"})
    graph.update_state(config, {"messages": [HumanMessage("Hi"), stopped]})
    copilot.run_turn(
        conversation, TOKEN, message="Again", llm=model(AIMessage("Here."))
    )
    assert shown(client, conversation)["status"] == "idle"
    assert "stopped before it finished" in Recorder.seen[0][-2].text


def test_a_sign_in_the_app_refuses_ends_the_turn_before_the_model(client):
    conversation = converse(client)
    copilot.run_turn(
        conversation, "not-a-token", message="Hi", llm=BrokenModel(messages=iter([]))
    )
    assert shown(client, conversation)["status"] == "working"
    assert [s["kind"] for s in shown(client, conversation)["steps"]] == ["message"]


def test_more_than_25_model_calls_fail_the_turn(client):
    conversation = converse(client)
    calls = [tool_call("list_claims", {}, str(n)) for n in range(30)]
    copilot.run_turn(conversation, TOKEN, message="Loop", llm=model(*calls))
    found = shown(client, conversation)
    assert found["status"] == "failed"
    assert "more than 25 model calls" in found["steps"][-1]["text"]


def test_a_context_lookup_shows_its_file(client):
    conversation = converse(client)
    llm = model(tool_call("lookup_term", {"term": "Trip"}), AIMessage("Defined."))
    copilot.run_turn(conversation, TOKEN, message="What's a trip?", llm=llm)
    (card,) = cards(client, conversation)
    assert card["detail"]["kind"] == "context"
    assert card["detail"]["files"][0]["file"] == "glossary.yaml"


def test_on_the_gateway_only_the_context_layer_s_tools(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.test/mcp")
    monkeypatch.setattr(
        copilot_tools, "mcp_client", lambda: FakeMCP("undercover-context___")
    )
    names = [t.name for t in copilot_tools.context_tools()]
    assert names == ["lookup_term"]


def test_the_lookups_read_our_records(client):
    conversation = converse(client)
    llm = model(
        tool_call("find_customers", {"name": "Maya Patel"}),
        tool_call("get_customer", {"customer_id": "CUS-3001"}, "2"),
        tool_call("list_claims", {}, "3"),
        tool_call("get_claim_steps", {"claim_id": "CLM-1001"}, "4"),
        tool_call("get_policy", {"policy_id": "POL-2001"}, "5"),
        tool_call("get_latest_dispatch", {}, "6"),
        tool_call("list_evaluations", {}, "7"),
        tool_call("get_settings", {}, "8"),
        tool_call("find_customers", {"name": "Nobody"}, "9"),
        AIMessage("Done."),
    )
    copilot.run_turn(conversation, TOKEN, message="Look things up", llm=llm)
    found = cards(client, conversation)
    assert all(c["state"] == "done" for c in found)
    assert '"customer_id":"CUS-3001"' in found[0]["detail"]["output"].replace(" ", "")
    assert "approval_limit" in found[7]["detail"]["output"]
    assert "No customer" in found[8]["detail"]["output"]


def test_it_starts_an_evaluation_and_waits(client, monkeypatch):
    finish_runs(monkeypatch)
    conversation = converse(client)
    args = {"dataset": "evaluation", "tiny": True, "agents": None}
    llm = model(
        tool_call("start_evaluation", args),
        tool_call("wait_for_evaluation", {"run_id": 1}, "2"),
        AIMessage("Done."),
    )
    copilot.run_turn(conversation, TOKEN, message="Run a tiny evaluation", llm=llm)
    started, waited = cards(client, conversation)
    assert json.loads(started["detail"]["output"])["agents"] == 25
    assert json.loads(waited["detail"]["output"])["status"] == "finished"
    assert "claims" not in json.loads(waited["detail"]["output"])


def test_a_wait_gives_up_after_15_minutes(client, monkeypatch):
    monkeypatch.setattr(copilot_tools, "WAIT_MINUTES", 0)
    client.post("/api/dispatches", json={"n": 1, "claims": 1})
    conversation = converse(client)
    llm = model(
        tool_call("wait_for_dispatch", {"run_id": 1}), AIMessage("Still going.")
    )
    copilot.run_turn(conversation, TOKEN, message="How's it going?", llm=llm)
    (card,) = cards(client, conversation)
    assert "still going after 0 minutes" in card["detail"]["output"]


def test_a_slow_check_while_waiting_is_checked_again(client, monkeypatch):
    finish_runs(monkeypatch)
    real_read = copilot_tools.read
    slow = {"left": 1}

    def read(turn, path):
        if path.endswith("/measures") and slow["left"]:
            slow["left"] -= 1
            raise httpx.ReadTimeout("busy")
        return real_read(turn, path)

    monkeypatch.setattr(copilot_tools, "read", read)
    conversation = converse(client)
    llm = model(tool_call("check_success_criteria", {}), AIMessage("Checked."))
    copilot.run_turn(conversation, TOKEN, message="Are we meeting them?", llm=llm)
    result = json.loads(cards(client, conversation)[0]["detail"]["output"])
    assert result["evaluation"] == 1
    assert slow["left"] == 0


def test_a_card_the_app_is_too_busy_to_record_doesn_t_end_the_turn(client, monkeypatch):
    real_call = copilot_tools.call

    def call(turn, method, path, body=None):
        if path.endswith("/steps"):
            raise httpx.ReadTimeout("busy")
        return real_call(turn, method, path, body)

    monkeypatch.setattr(copilot, "call", call)
    conversation = converse(client)
    llm = model(tool_call("list_claims", {}), AIMessage("Here they are."))
    copilot.run_turn(conversation, TOKEN, message="List them", llm=llm)
    found = shown(client, conversation)
    assert found["status"] == "idle"
    assert found["steps"][-1]["text"] == "Here they are."
