"""Each kind of step the claim page shows, as the agent records them."""

from agent import main
from agent.tests.conftest import script, stub, tool_call
from agent.tests.test_routes import standin  # noqa: F401  the stand-in Gateway


def steps(api, claim_id="CLM-1001"):
    return api.get(f"/api/claims/{claim_id}").json()["steps"]


def kinds(api, kind):
    return [s for s in steps(api) if s["kind"] == kind]


def test_tool_calls_and_lookups_with_where_each_came_from(api):
    replies = script()
    replies.insert(1, tool_call("lookup_term", {"term": "carrier"}))
    main.work_claim("CLM-1001", None, stub(*replies))
    assert kinds(api, "tool_call")[0]["text"] == "get_claim()"
    term, search, section = kinds(api, "lookup")
    assert term["text"] == "Looked up the term 'carrier', from glossary.yaml"
    assert term["detail"]["files"] == [
        {
            "file": "glossary.yaml",
            "source": {
                "system": "The policy wording, version 2026.1",
                "owner": "Legal",
                "reviewed": "2026-09-01",
            },
        }
    ]
    assert search["text"].startswith("Searched the documents for 'delay', from ")
    assert {f["file"] for f in search["detail"]["files"]} <= {
        "policy_wording.md",
        "claims_manual.md",
    }
    assert section["detail"]["files"][0]["source"]["system"] == "Claims operations"
    assert steps(api)[-1]["kind"] == "step"


def test_a_section_14_refusal_and_the_next_attempt_at_the_record(api):
    replies = script()
    record = replies[-2]
    short = tool_call(
        "record_decision", {**record.tool_calls[0]["args"], "reason": " "}
    )
    replies.insert(-2, short)
    assert main.work_claim("CLM-1001", None, stub(*replies)).endswith("decided")
    (refused,) = kinds(api, "refusal")
    assert refused["text"].startswith("record_decision was refused by the app:")
    assert "section 14" in refused["text"]
    assert refused["detail"] == {"by": "the app", "tool": "record_decision"}
    calls = [s["text"] for s in kinds(api, "tool_call")]
    assert sum(c.startswith("record_decision(") for c in calls) == 2


def test_the_gateway_s_refusal_is_labeled_as_the_gateway_s(api, standin):  # noqa: F811
    standin.refuse = ("lookup_term",)
    replies = script()
    replies.insert(1, tool_call("lookup_term", {"term": "carrier"}))
    main.work_claim("CLM-1001", None, stub(*replies))
    (refused,) = kinds(api, "refusal")
    assert refused["detail"] == {
        "by": "the Gateway",
        "tool": "undercover-context___lookup_term",
    }
    assert (
        kinds(api, "tool_call")[1]["text"]
        == "undercover-context___lookup_term(term=carrier)"
    )


def test_a_context_layer_refusal_is_its_own(api):
    replies = script()
    replies.insert(
        1, tool_call("read_section", {"document": "claims_manual", "number": 99})
    )
    main.work_claim("CLM-1001", None, stub(*replies))
    (refused,) = kinds(api, "refusal")
    assert refused["detail"]["by"] == "the context layer"
    assert "There is no section 99" in refused["text"]
