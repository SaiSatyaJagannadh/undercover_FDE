import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import text

from agent import improver, improver_api, main
from agent.tests.conftest import ClaimModel, new_round, review, stub, tool_call
from backend import db
from backend.main import app

CHANGE = {
    "instructions": "Read the claims manual's section on exclusions first.",
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
    "reason": "Most mistakes missed an exclusion",
}


@pytest.fixture
def rounds(api, monkeypatch):
    """The improver's client on the test backend, claim agents on a stub, and each
    set cut to its five tiny claims, so a whole-set evaluation is quick."""
    monkeypatch.setattr(improver_api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(main, "model", lambda _: ClaimModel())
    with db.connect() as conn:
        conn.execute(text("DELETE FROM eval_claims WHERE tiny = 0"))
    return api


@pytest.fixture
def proposing(rounds, monkeypatch):
    """A round that goes straight to the improver, as after earlier rounds."""
    monkeypatch.setattr(improver, "first_evaluations", lambda round_id: "")
    return rounds


def state(round_id):
    return improver_api.round_state(round_id)


def test_a_round_waits_for_each_approval_then_decides_by_the_rule(rounds):
    api = rounds
    model = stub(
        tool_call("read_results", {}),
        tool_call("propose_change", CHANGE),
        tool_call("run_evaluation", {}),
        tool_call("propose_recipe", {"recipe": "Look at exclusions", "reason": "R"}),
        AIMessage(content="Done."),
    )
    round_id = new_round(api)
    improver.work(round_id, model)
    waiting = state(round_id)
    assert waiting["stage"] == "waiting_for_change"
    assert waiting["proposal"]["args"]["instructions"] == CHANGE["instructions"]
    # The current version's first evaluations: one on each set, then another.
    assert waiting["base_runs"] == {"evaluation": 1, "held_out": 2}

    review(api, round_id)
    improver.carry_on(round_id, model)
    recipe = state(round_id)
    assert recipe["stage"] == "waiting_for_recipe"
    assert recipe["version_tried"] == 2
    # The stub claim agent approves everything, below the accuracy objective.
    assert recipe["verdict"] == "rolled_back"
    assert recipe["why"] == "it missed the objectives on accuracy"

    review(api, round_id)
    improver.carry_on(round_id, model)
    done = state(round_id)
    assert done["stage"] == "finished"
    page = rounds.get("/api/rounds").json()
    assert page["open"] is None
    assert [kind for kind in (e["kind"] for e in page["rounds"][0]["events"])] == [
        "started",
        "proposed",
        "approve",
        "rolled_back",
        "proposed",
        "approve",
        "finished",
    ]
    assert [r["version"] for r in rounds.get("/api/recipes").json()] == [2, 1]
    assert rounds.get("/api/versions/current").json()["version"] == 1


def test_a_proposal_outside_the_models_allowed_goes_back_to_the_improver(proposing):
    api = proposing
    model = stub(
        tool_call("propose_change", {**CHANGE, "model": "openai/gpt-6-sol"}),
        AIMessage(content="I'll stop here."),
    )
    round_id = new_round(api)
    improver.work(round_id, model)
    done = state(round_id)
    assert done["stage"] == "finished"
    assert done["version_tried"] is None
    assert done["proposal"] is None


def test_a_rejection_reaches_the_improver_with_its_reason(proposing):
    api = proposing
    model = stub(
        tool_call("propose_change", CHANGE),
        AIMessage(content="Understood."),
    )
    round_id = new_round(api)
    improver.work(round_id, model)
    review(api, round_id, "reject", "Name no claim")
    improver.carry_on(round_id, model)
    done = state(round_id)
    assert done["stage"] == "finished"
    assert done["version_tried"] is None
    events = proposing.get("/api/rounds").json()["rounds"][0]["events"]
    assert "Rejected the change: Name no claim" in [e["text"] for e in events]


def test_a_failure_stops_the_round_rather_than_leave_it_open(rounds):
    def broken(*args):
        raise RuntimeError("the database went away")

    round_id = new_round(rounds)
    improver.safely(round_id, broken)
    stopped = state(round_id)
    assert stopped["stage"] == "stopped"
