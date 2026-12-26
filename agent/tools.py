"""The claim agent's tools: thin layers over the app's and the context layer's, the
same names and inputs on both routes.

Each fills in what the agent already knows from the run's config, the claim, its
policy and its customer, so the model acts only on its own claim and reads only its
own customer's data (claims manual section 11).
"""

import os
from types import ModuleType
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from agent import api, direct, gateway

APP = "undercover-app"
CONTEXT = "undercover-context"


def route() -> ModuleType:
    """The Gateway when UNDERCOVER_GATEWAY_URL is set, else the direct route; read
    when a tool is called, so the command line's late .env counts."""
    return gateway if os.getenv("UNDERCOVER_GATEWAY_URL") else direct


def known(config: RunnableConfig) -> dict[str, Any]:
    """What the agent knows about the claim it is working."""
    return config.get("configurable", {})


def use(config: RunnableConfig, target: str, operation: str, **arguments: Any) -> str:
    """Call one tool on the route; the Gateway's refusal is recorded on the claim
    and goes back to the model as a refusal, so the claim's work goes on."""
    way = route()
    try:
        return way.call(target, operation, arguments)
    except gateway.RefusedByGateway as refusal:
        named = way.name(target, operation)
        api.record_step(
            known(config)["claim_id"], f"The Gateway refused {named}: {refusal}"
        )
        return f"Refused by the Gateway: {refusal}"


def pay(config: RunnableConfig, amount: float) -> str:
    """Pay the claim on the route; the Gateway's refusal is raised."""
    claim_id = known(config)["claim_id"]
    return route().call(APP, "pay_claim", {"claim_id": claim_id, "amount": amount})


@tool
def get_claim(config: RunnableConfig) -> str:
    """Read this claim: the story, the items claimed and the documents."""
    return use(config, APP, "get_claim", claim_id=known(config)["claim_id"])


@tool
def get_policy(config: RunnableConfig) -> str:
    """Read this claim's policy: plan, add-ons, purchase date, trip and travelers."""
    return use(config, APP, "get_policy", policy_id=known(config)["policy_id"])


@tool
def get_claim_history(config: RunnableConfig) -> str:
    """Read this claim's customer's earlier claims."""
    customer_id = known(config)["customer_id"]
    return use(config, APP, "get_claim_history", customer_id=customer_id)


@tool
def list_documents(config: RunnableConfig) -> str:
    """List the sections of the policy wording and the claims manual."""
    return use(config, APP, "list_documents")


@tool
def read_section(
    document: Literal["policy_wording", "claims_manual"],
    number: int,
    config: RunnableConfig,
) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    return use(config, APP, "read_section", document=document, number=number)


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


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]


@tool
def calculate_payout(
    benefit: Benefit, lines: list[Line], paid_by_others: float, config: RunnableConfig
) -> str:
    """Work out the payout on this claim, if approved, with UnderCover's payout rules.

    lines are the covered items and expenses, with excluded ones left out.
    paid_by_others is what a carrier, hotel or other party has paid or refunded
    for the same loss, or 0.
    """
    return use(
        config,
        APP,
        "calculate_payout",
        policy_id=known(config)["policy_id"],
        benefit=benefit,
        lines=[line.model_dump() for line in lines],
        paid_by_others=paid_by_others,
    )


@tool
def record_decision(
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    reason: str,
    policy_section: str,
    config: RunnableConfig,
) -> str:
    """Record the decision on this claim.

    payout is in US dollars, or 0 for a decline or referral.
    reason is two or three sentences. policy_section is the section it rests on.
    """
    return use(
        config,
        APP,
        "record_decision",
        claim_id=known(config)["claim_id"],
        decision=decision,
        payout=payout,
        reason=reason,
        policy_section=policy_section,
    )


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_documents,
    read_section,
    calculate_payout,
    record_decision,
]
# Where each of the model's tools lives, for its name on the Gateway.
TARGETS = {t.name: APP for t in TOOLS}


def tool_name(name: str) -> str:
    """A tool's name as the route calls it: on the Gateway, <target>___<operation>."""
    return route().name(TARGETS[name], name) if name in TARGETS else name
