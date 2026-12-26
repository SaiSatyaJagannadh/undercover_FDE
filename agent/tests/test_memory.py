"""The agent's memory of each customer, on a stand-in for AgentCore Memory."""

import logging

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import SearchItem
from langgraph.store.memory import InMemoryStore

from agent import main, memory, tools
from agent.tests.conftest import StubModel, script, stub, tool_call


class StandInMemory(InMemoryStore):
    """Records the events the agent saves, and answers searches as AgentCore does:
    each memory's text, with the namespaces it sits under."""

    def __init__(self, memories=(), broken=False):
        super().__init__()
        self.events, self.searches = [], []
        self.memories, self.broken = list(memories), broken

    def put(self, namespace, key, value, index=None, *, ttl=None):
        if self.broken:
            raise ConnectionError("AgentCore can't be reached")
        self.events.append((namespace, value["message"]))

    def search(self, namespace_prefix, /, *, query=None, limit=10, **kwargs):
        if self.broken:
            raise ConnectionError("AgentCore can't be reached")
        self.searches.append((namespace_prefix, query))
        return [
            SearchItem(
                namespace=namespace_prefix,
                key=str(n),
                value={"content": text, "namespaces": [where]},
                created_at=None,  # pyright: ignore[reportArgumentType]
                updated_at=None,  # pyright: ignore[reportArgumentType]
            )
            for n, (where, text) in enumerate(self.memories)
            if where.startswith(f"/{'/'.join(namespace_prefix)}/")
        ]


def memory_on(monkeypatch, store):
    monkeypatch.setattr(memory, "store", lambda: store)
    return store


def steps(api, claim_id="CLM-1001"):
    return [s["text"] for s in api.get(f"/api/claims/{claim_id}").json()["steps"]]


def test_a_decided_claim_is_saved_as_two_events(api, monkeypatch):
    saved = memory_on(monkeypatch, StandInMemory())
    main.work_claim("CLM-1001", None, stub(*script()))
    (claim_ns, said), (decision_ns, decided) = saved.events
    assert claim_ns == decision_ns == ("CUS-3001", "CLM-1001")
    assert isinstance(said, HumanMessage)
    assert isinstance(decided, AIMessage)
    claim = api.get("/api/claims/CLM-1001").json()
    assert claim["summary"] in said.text
    assert claim["story"] not in said.text
    assert all(d["content"] not in said.text for d in claim["documents"])
    assert decided.text.startswith("approve $420.00 under 3. Trip Delay.")
    assert any(text.startswith("Saved to memory:") for text in steps(api))


def test_nothing_is_saved_for_a_claim_the_check_referred(api, monkeypatch, checker):
    saved = memory_on(monkeypatch, StandInMemory())
    checker.found = True
    main.work_claim("CLM-1001", None, stub())
    assert saved.events == []


def test_nothing_is_saved_for_an_evaluation_s_copy(api, monkeypatch):
    saved = memory_on(monkeypatch, StandInMemory())
    body = {
        "n": 1,
        "version": 1,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "dataset": "evaluation",
        "tiny": True,
        "round_id": None,
    }
    run = api.post("/api/runs/evaluations", json=body).json()
    copy_id = run["claims"][0]["claim_id"]
    line = main.work_claim(copy_id, run["run_id"], stub(*script(copy_id)))
    assert "approve" in line
    assert saved.events == []


def test_a_search_is_kept_to_the_claim_s_customer(api, monkeypatch):
    saved = memory_on(
        monkeypatch,
        StandInMemory(
            [
                ("/customers/CUS-3001/facts/", "Travels with a cello."),
                ("/customers/CUS-3001/claims/CLM-0412/", "A delayed flight, paid."),
                ("/customers/CUS-3001/claims/CLM-1001/", "This very claim."),
                ("/customers/CUS-3002/facts/", "Someone else entirely."),
            ]
        ),
    )
    replies = script()
    replies.insert(1, tool_call("search_memory", {"query": "earlier claims"}))
    main.work_claim("CLM-1001", None, stub(*replies))
    assert saved.searches == [(("customers", "CUS-3001"), "earlier claims")]
    config = RunnableConfig(
        configurable={"claim_id": "CLM-1001", "customer_id": "CUS-3001"}
    )
    found = tools.search_memory.invoke(
        {"query": "earlier claims", "store": saved}, config
    )
    assert found == "Travels with a cello.\nA delayed flight, paid."
    assert "Searched memory for 'earlier claims': 2 found" in steps(api)
    recorded = api.get("/api/claims/CLM-1001").json()["steps"]
    searched, saved_step, _ = [st for st in recorded if st["kind"] == "memory"]
    assert searched["detail"]["found"] == [
        "Travels with a cello.",
        "A delayed flight, paid.",
    ]
    assert saved_step["detail"]["saved"].startswith('{"benefit"')


class ToolsSeen(StubModel):
    seen: list = []

    def bind_tools(self, tools, **kwargs):
        self.seen.extend(t.name for t in tools)
        return self


def test_no_memory_tool_when_memory_is_off(api, monkeypatch):
    monkeypatch.setattr(memory, "store", lambda: None)
    model = ToolsSeen(messages=iter(script()))
    main.work_claim("CLM-1001", None, model)
    assert "search_memory" not in model.seen
    assert "get_claim" in model.seen
    memory_on(monkeypatch, StandInMemory())
    model = ToolsSeen(messages=iter(script("CLM-1002")))
    model.seen = []
    main.work_claim("CLM-1002", None, model)
    assert "search_memory" in model.seen


def test_memory_out_of_reach_leaves_the_decision_and_refuses_the_search(
    api, monkeypatch, caplog
):
    broken = memory_on(monkeypatch, StandInMemory(broken=True))
    with caplog.at_level(logging.WARNING):
        line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    assert "wasn't saved to memory" in caplog.text
    config = RunnableConfig(
        configurable={"claim_id": "CLM-1001", "customer_id": "CUS-3001"}
    )
    refused = tools.search_memory.invoke({"query": "x", "store": broken}, config)
    assert refused.startswith("Refused: memory couldn't be searched.")


def test_the_memory_is_agentcore_s_in_the_cli_s_region(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_MEMORY_ID", raising=False)
    assert memory.store() is None
    made = {}
    monkeypatch.setenv("UNDERCOVER_MEMORY_ID", "undercover_memory-abc")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setattr(
        memory, "AgentCoreMemoryStore", lambda **kwargs: made.update(kwargs)
    )
    memory.store()
    assert made == {"memory_id": "undercover_memory-abc", "region_name": "us-east-1"}
