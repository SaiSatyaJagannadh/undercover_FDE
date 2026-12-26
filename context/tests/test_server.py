"""The context layer's tools against data governance's real files, its Lambda
handler, and the agent's MCP client talking to it."""

import asyncio
import json
import socket
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest
import uvicorn

from agent import direct, mcp_client
from context import server

HOST = "context.lambda-url.us-east-1.on.aws"


def test_a_term_whatever_its_case_with_its_file_and_source():
    found = server.lookup_term("carrier")
    assert found["term"] == "Carrier"
    assert found["sections"] == [12]
    assert found["file"] == "glossary.yaml"
    assert found["source"]["owner"] == "Legal"


def test_an_unknown_term_gets_the_terms_the_glossary_defines():
    found = server.lookup_term("Spaceship")
    assert found["found"] is False
    assert "Covered trip" in found["terms"]


def test_the_fields_of_each_record():
    for record in ("claim", "policy", "previous_claim"):
        found = server.describe_fields(record)
        assert found["record"] == record
        assert found["fields"]
    assert server.describe_fields("claim")["file"] == "data_dictionary.yaml"


def test_a_plan_with_the_deductible_benefits_and_add_ons():
    found = server.get_plan("economy")
    assert found["plan"]["deductible"] == 100.0
    assert "baggage" in found["deductible_applies_to"]
    assert {a["add_on"] for a in found["add_ons"]} >= {"electronics_plus"}
    assert found["source"]["system"] == "Policy administration"


def test_the_claim_rules():
    rules = {r["rule"] for r in server.get_claim_rules()["rules"]}
    assert "filing_window" in rules


def test_reference_data_needs_every_word_whatever_its_case():
    facts = server.search_reference_data("lisbon STRIKE")["facts"]
    assert facts
    assert all("lisbon" in f["fact"].lower() for f in facts)
    assert facts[0]["topic"] == "events"
    assert server.search_reference_data("lisbon spaceship")["facts"] == []


def test_a_search_of_the_documents_names_each_section_s_file():
    found = server.search_documents("unattended")["sections"]
    assert found
    assert {s["file"] for s in found} <= {"policy_wording.md", "claims_manual.md"}
    assert all(s["source"]["owner"] for s in found)


def test_a_section_with_its_document_version_and_no_front_matter():
    found = server.read_section("claims_manual", 14)
    assert found["title"] == "Records"
    assert found["text"].startswith("## 14. Records")
    assert found["version"] == "2026.2"
    assert found["file"] == "claims_manual.md"
    assert "reviewed:" not in server.read_section("policy_wording", 1)["text"]


def test_a_section_that_doesnt_exist():
    with pytest.raises(ValueError, match="There is no section 99 in claims_manual"):
        server.read_section("claims_manual", 99)


def mcp_event(body: dict[str, Any]) -> dict[str, Any]:
    """A request to /mcp as a Lambda Function URL sends it, with its own host."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": "/mcp",
        "rawQueryString": "",
        "headers": {
            "host": HOST,
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        },
        "requestContext": {
            "domainName": HOST,
            "http": {
                "method": "POST",
                "path": "/mcp",
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "request",
            "routeKey": "$default",
            "stage": "$default",
        },
        "body": json.dumps(body),
        "isBase64Encoded": False,
    }


def on_lambda(method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    # Mangum reads nothing from the context.
    reply = server.handler(mcp_event(body), cast("Any", SimpleNamespace()))
    assert reply["statusCode"] == 200, reply
    return json.loads(reply["body"])["result"]


def test_the_lambda_handler_answers_twice_in_one_process():
    listed = on_lambda("tools/list", {})
    assert {t["name"] for t in listed["tools"]} == {t.__name__ for t in server.TOOLS}
    assert all(t["annotations"]["readOnlyHint"] for t in listed["tools"])
    called = on_lambda(
        "tools/call", {"name": "lookup_term", "arguments": {"term": "Carrier"}}
    )
    assert json.loads(called["content"][0]["text"])["term"] == "Carrier"


@pytest.fixture(scope="module")
def laptop():
    """The context layer served on the laptop, as uv run -m context serves it."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    app = server.build_server(on_lambda=False).streamable_http_app()
    running = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    running.should_exit = True
    thread.join()


def test_the_agent_reads_the_context_layer_on_the_direct_route(laptop, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_CONTEXT", laptop)
    found = json.loads(direct.call("undercover-context", "get_plan", {"plan": "first"}))
    assert found["plan"]["name"] == "UnderCover First"
    refused = direct.call(
        "undercover-context",
        "read_section",
        {"document": "claims_manual", "number": 99},
    )
    assert refused.startswith("Refused: ")
    assert "There is no section 99" in refused


def test_the_client_leaves_the_thread_s_event_loop_alone(laptop):
    asyncio.set_event_loop(loop := asyncio.new_event_loop())
    try:
        mcp_client.call_tool(laptop, "get_claim_rules", {}, None)
        assert asyncio.get_event_loop() is loop
    finally:
        loop.close()
        asyncio.set_event_loop(None)
