"""The two routes to the model's tools: through a stand-in for the AgentCore Gateway,
which names its tools as the Gateway does, and directly to the app."""

import boto3
import httpx
import pytest
from langchain_core.runnables import RunnableConfig
from langchain_core.utils.function_calling import convert_to_openai_tool
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from agent import direct, gateway, main, mcp_client, tools
from agent.tests.conftest import REAL_CALL_TOOL, context_answer, script, stub
from signins import as_handler


class StandInGateway:
    """Answers <target>___<operation> as the Gateway would, from the direct route.

    refuse names the operations its Policy refuses, as the Gateway does: an error
    raised, not a result.
    """

    def __init__(self, *refuse):
        self.refuse = refuse
        self.names = []

    def __call__(self, url, name, arguments, auth):
        assert url == "https://gateway.example/mcp"
        assert isinstance(auth, gateway.SigV4Auth)
        self.names.append(name)
        target, operation = name.split("___")
        if operation in self.refuse:
            message = "Tool Execution Denied: the policy forbids it"
            raise McpError(ErrorData(code=-32002, message=message))
        if target == "undercover-context":
            return context_answer(operation, arguments)
        reply = direct.call(target, operation, arguments)
        refused = reply.startswith("Refused")
        return refused, reply.partition(": ")[2] if refused else reply


@pytest.fixture
def standin(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    found = StandInGateway()
    monkeypatch.setattr(mcp_client, "call_tool", found)
    return found


def model_sees(found):
    """The inputs the model is shown for a tool."""
    return set(convert_to_openai_tool(found)["function"]["parameters"]["properties"])


def steps(api, claim_id="CLM-1001"):
    return [s["text"] for s in api.get(f"/api/claims/{claim_id}").json()["steps"]]


def test_the_model_s_tools_and_the_payment_go_through_the_gateway(api, standin):
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    assert standin.names == [
        "undercover-app___get_claim",
        "undercover-context___search_documents",
        "undercover-context___read_section",
        "undercover-app___calculate_payout",
        "undercover-app___record_decision",
        "undercover-app___pay_claim",
    ]
    assert "undercover-app___get_claim()" in steps(api)


def test_both_routes_give_the_model_the_same_tools_without_ids(api, standin):
    seen = {t.name: model_sees(t) for t in tools.TOOLS}
    assert seen["get_claim"] == seen["get_policy"] == seen["get_claim_history"] == set()
    assert seen["calculate_payout"] == {"benefit", "lines", "paid_by_others"}
    assert tools.tool_name("get_claim") == "undercover-app___get_claim"
    assert tools.tool_name("unknown") == "unknown"


def test_off_the_gateway_each_tool_keeps_its_name(api, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_GATEWAY_URL", raising=False)
    assert tools.tool_name("get_claim") == "get_claim"
    main.work_claim("CLM-1001", None, stub(*script()))
    assert "get_claim()" in steps(api)


@pytest.mark.parametrize("on_the_gateway", [True, False])
def test_the_app_s_refusal_reaches_the_model_on_each_route(
    api, monkeypatch, on_the_gateway
):
    if on_the_gateway:
        monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.setattr(mcp_client, "call_tool", StandInGateway())
    reply = tools.record_decision.invoke(
        {"decision": "approve", "payout": 1, "reason": "x", "policy_section": "3"},
        RunnableConfig(configurable={"claim_id": "CLM-1001", "decided_by": "x"}),
    )
    assert reply.startswith("Refused")
    assert "is not in progress" in reply


def test_the_gateway_s_refusal_is_recorded_and_the_work_goes_on(api, standin):
    standin.refuse = ("search_documents",)
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, decided"
    assert any(
        text.startswith("The Gateway refused undercover-context___search_documents")
        for text in steps(api)
    )


def test_a_payment_the_gateway_refuses_waits_for_a_sign_off(api, standin):
    standin.refuse = ("pay_claim",)
    line = main.work_claim("CLM-1001", None, stub(*script()))
    assert line == "CLM-1001: approve $420.00, waiting_for_signoff"
    worked = api.get("/api/claims/CLM-1001").json()
    assert worked["decision"]["paid_amount"] is None
    assert worked["decision"]["payment_refused"].startswith("Tool Execution Denied")
    assert any(t.startswith("The Gateway refused the payment") for t in steps(api))
    signed = api.post("/api/claims/CLM-1001/sign-off", headers=as_handler())
    assert signed.json() == {"status": "decided"}
    paid = api.get("/api/claims/CLM-1001").json()["decision"]
    assert paid["paid_amount"] == 420.0
    # The thread waiting for the sign-off ends without paying again.
    standin.names.clear()
    assert main.work_claim("CLM-1001", None, stub()).endswith("decided")
    assert "undercover-app___pay_claim" not in standin.names


def test_only_an_approved_unpaid_claim_can_wait_on_a_refused_payment(api):
    refused = api.post("/api/claims/CLM-1001/payment-refused", json={"reason": "x"})
    assert refused.status_code == 409


def test_the_mcp_client_unwraps_the_gateway_s_refusal(monkeypatch):
    async def denied(*args):
        message = "Tool Execution Denied"
        raise ExceptionGroup(
            "task group", [McpError(ErrorData(code=1, message=message))]
        )

    monkeypatch.setattr(mcp_client, "session_call", denied)
    with pytest.raises(McpError, match="Tool Execution Denied"):
        REAL_CALL_TOOL("https://gateway.example/mcp", "x___y", {}, None)


def test_the_gateway_signs_its_requests(standin):
    session = boto3.Session()
    request = httpx.Request("POST", "https://gateway.example/mcp", content=b"{}")
    signed = next(gateway.SigV4Auth(session).auth_flow(request))
    assert signed.headers["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert "bedrock-agentcore" in signed.headers["Authorization"]
