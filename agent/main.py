"""The claim agent: works one claim from a clean start, through the backend's API."""

import json
import os
import uuid
from typing import Any, Literal

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import ModelRetryMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel, Field, SecretStr

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def call(method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call the backend and return its reply; a refusal goes back to the model."""
    with backend() as client:
        response = client.request(method, path, json=body)
    if response.is_success:
        return response.text
    return f"Refused ({response.status_code}): {response.text}"


@tool
def get_claim(claim_id: str) -> str:
    """Read a claim: the story, the items claimed and the documents."""
    return call("GET", f"/api/claims/{claim_id}")


@tool
def get_policy(policy_id: str) -> str:
    """Read a policy: the plan, add-ons, purchase date, trip and travelers."""
    return call("GET", f"/api/policies/{policy_id}")


@tool
def get_claim_history(customer_id: str) -> str:
    """Read a customer's earlier claims."""
    return call("GET", f"/api/customers/{customer_id}/claim-history")


@tool
def list_documents() -> str:
    """List the sections of the policy wording and the claims manual."""
    return call("GET", "/api/documents")


@tool
def read_section(
    document: Literal["policy_wording", "claims_manual"], number: int
) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    return call("GET", f"/api/documents/{document}/sections/{number}")


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str
    amount: float = Field(description="The total claimed for the line, in US dollars")
    quantity: int = Field(description="How many separate items; a pair or set is one")
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description="electronics is only a phone, tablet, laptop, camera or lens,"
        " e-reader or smartwatch; expense is any other cost with a receipt"
    )
    nights: int = Field(description="For a hotel, the nights; otherwise 0")
    hours: float = Field(description="For meals without receipts, the hours; else 0")


@tool
def calculate_payout(
    policy_id: str,
    benefit: Literal[
        "trip_cancellation",
        "trip_interruption",
        "trip_delay",
        "baggage_delay",
        "baggage",
        "passport",
        "emergency_medical",
    ],
    lines: list[Line],
    paid_by_others: float,
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    lines are the covered items and expenses, with excluded ones left out.
    paid_by_others is what a carrier, hotel or other party has paid or refunded
    for the same loss, or 0.
    """
    return call(
        "POST",
        f"/api/policies/{policy_id}/payout",
        {
            "benefit": benefit,
            "lines": [line.model_dump() for line in lines],
            "paid_by_others": paid_by_others,
        },
    )


@tool
def record_decision(
    claim_id: str,
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    reason: str,
    policy_section: str,
) -> str:
    """Record the decision on a claim.

    payout is in US dollars, or 0 for a decline or referral.
    reason is two or three sentences. policy_section is the section it rests on.
    """
    return call(
        "POST",
        f"/api/claims/{claim_id}/decision",
        {
            "decision": decision,
            "payout": payout,
            "reason": reason,
            "policy_section": policy_section,
        },
    )


@tool
def pay_claim(claim_id: str, amount: float) -> str:
    """Pay an approved claim its approved payout, in US dollars."""
    return call("POST", f"/api/claims/{claim_id}/payment", {"amount": amount})


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_documents,
    read_section,
    calculate_payout,
    record_decision,
    pay_claim,
]


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        timeout=120,
        max_completion_tokens=8192,
    )


def retries() -> ModelRetryMiddleware:
    """Retry the model provider's errors and timeouts, then raise."""
    return ModelRetryMiddleware(max_retries=3, on_failure="error")


def describe(message: AIMessage) -> list[str]:
    """Turn one model reply into the steps a handler sees."""
    steps = []
    for tool_call in message.tool_calls:
        if tool_call["name"] == "read_section":
            document = tool_call["args"]["document"].replace("_", " ")
            steps.append(f"Read the {document}, section {tool_call['args']['number']}")
            continue
        args = ", ".join(f"{k}={v}" for k, v in tool_call["args"].items())
        steps.append(f"{tool_call['name']}({args})")
    if not message.tool_calls and message.text:
        steps.append(message.text)
    return steps


def config(thread_id: str) -> RunnableConfig:
    """A claim's run config: its thread, and its Langfuse session when tracing is on."""
    settings: RunnableConfig = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 40,
    }
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        settings["callbacks"] = [CallbackHandler()]
        settings["metadata"] = {"langfuse_session_id": thread_id}
    return settings


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Run a fresh claim agent on a started claim, recording its steps."""
    instructions = json.loads(call("GET", "/api/instructions"))["claim"]
    agent = create_agent(
        llm or model(), tools=TOOLS, system_prompt=instructions, middleware=[retries()]
    )
    reply = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": f"Please decide claim {claim_id}"}]},
        config=config(thread_id),
        stream_mode="updates",
    ):
        for node in update.values():
            for message in (node or {}).get("messages", []):
                if isinstance(message, AIMessage):
                    for step in describe(message):
                        call("POST", f"/api/claims/{claim_id}/steps", {"text": step})
                    reply = message.text
    return reply


def work_claim(claim_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim and report in a line: the decision, or what went wrong."""
    started = call("POST", f"/api/claims/{claim_id}/start")
    if started.startswith("Refused"):
        return f"{claim_id}: not started. {started}"
    try:
        run(claim_id, f"{claim_id}-{uuid.uuid4().hex[:8]}", llm)
        problem = "it ended without recording a decision"
    except Exception as error:  # noqa: BLE001  one bad claim must not stop the run
        problem = f"{type(error).__name__}: {error}"[:300]
    claim = json.loads(call("GET", f"/api/claims/{claim_id}"))
    decision = claim["decision"]
    unpaid = decision and decision["paid_amount"] is None
    if unpaid and decision["decision"] == "approve" and claim["status"] == "decided":
        call("POST", f"/api/claims/{claim_id}/payment", {"amount": decision["payout"]})
    if decision:
        return (
            f"{claim_id}: {decision['decision']} ${decision['payout']:,.2f}, "
            f"{claim['status']}"
        )
    status = json.loads(
        call("POST", f"/api/claims/{claim_id}/fail", {"reason": problem})
    )["status"]
    where = "left for a handler" if status == "needs_handler" else "back in the queue"
    return f"{claim_id}: failed, {where}. {problem}"
