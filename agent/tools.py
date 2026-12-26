"""The claim agent's tools: thin layers over the app's and the context layer's, the
same names and inputs on both routes.

Each fills in what the agent already knows from the run's config, the claim, its
policy and its customer, so the model acts only on its own claim and reads only its
own customer's data (claims manual section 11).
"""

import json
import os
from types import ModuleType
from typing import Annotated, Any, Literal

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedStore
from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field

from agent import api, direct, gateway, memory

APP = "undercover-app"
CONTEXT = "undercover-context"


def route() -> ModuleType:
    """The Gateway when UNDERCOVER_GATEWAY_URL is set, else the direct route; read
    when a tool is called, so the command line's late .env counts."""
    return gateway if os.getenv("UNDERCOVER_GATEWAY_URL") else direct


def known(config: RunnableConfig) -> dict[str, Any]:
    """What the agent knows about the claim it is working."""
    return config.get("configurable", {})


# What a lookup in the context layer looked up, in words.
LOOKED_UP = {
    "lookup_term": lambda a: f"Looked up the term {a['term']!r}",
    "describe_fields": lambda a: f"Looked up the fields of a {a['record']}",
    "get_plan": lambda a: f"Looked up the {a['plan']} plan",
    "get_claim_rules": lambda a: "Looked up the claim rules",
    "search_reference_data": lambda a: (
        f"Searched the reference data for {a['query']!r}"
    ),
    "search_documents": lambda a: f"Searched the documents for {a['query']!r}",
    "read_section": lambda a: (
        f"Read the {a['document'].replace('_', ' ')}, section {a['number']}"
    ),
}


def files_in(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """The files an answer came from, each with its source, once each."""
    found = answer.get("sections", [answer]) if "file" not in answer else [answer]
    files = {f["file"]: {"file": f["file"], "source": f["source"]} for f in found}
    return list(files.values())


def lookup(
    claim_id: str, operation: str, arguments: dict[str, Any], reply: str
) -> None:
    """Record a lookup in the context layer, with where it came from."""
    try:
        files = files_in(json.loads(reply))
    except (ValueError, KeyError, TypeError):
        files = []
    text = LOOKED_UP[operation](arguments)
    if files:
        text += f", from {', '.join(f['file'] for f in files)}"
    api.record_step(claim_id, text, "lookup", {"looked_up": text, "files": files})


def use(config: RunnableConfig, target: str, operation: str, **arguments: Any) -> str:
    """Call one tool on the route and record what came of it on the claim: a lookup
    with its source, or a refusal. The Gateway's refusal goes back to the model as
    a refusal too, so the claim's work goes on."""
    way = route()
    claim_id = known(config)["claim_id"]
    named = way.name(target, operation)
    try:
        reply = way.call(target, operation, arguments)
    except gateway.RefusedByGateway as refusal:
        text = f"The Gateway refused {named}: {refusal}"
        api.record_step(claim_id, text, "refusal", {"by": "the Gateway", "tool": named})
        return f"Refused by the Gateway: {refusal}"
    if reply.startswith("Refused"):
        by = "the app" if target == APP else "the context layer"
        text = f"{named} was refused by {by}: {reply.partition(': ')[2]}"
        api.record_step(claim_id, text, "refusal", {"by": by, "tool": named})
    elif target == CONTEXT:
        lookup(claim_id, operation, arguments, reply)
    return reply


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
        claim_id=known(config)["claim_id"],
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
        decided_by=known(config)["decided_by"],
    )


@tool
def lookup_term(term: str, config: RunnableConfig) -> str:
    """Look up a term the policy wording defines, with the sections it comes from."""
    return use(config, CONTEXT, "lookup_term", term=term)


@tool
def describe_fields(
    record: Literal["claim", "policy", "previous_claim"], config: RunnableConfig
) -> str:
    """Describe what each field of a claim, a policy or a previous claim means."""
    return use(config, CONTEXT, "describe_fields", record=record)


@tool
def get_plan(
    plan: Literal["economy", "premium", "first"], config: RunnableConfig
) -> str:
    """Get one plan's limits, waiting periods and deductible, and the add-ons."""
    return use(config, CONTEXT, "get_plan", plan=plan)


@tool
def get_claim_rules(config: RunnableConfig) -> str:
    """Get the claim rules: the filing window, look-back, repeat claims and meals."""
    return use(config, CONTEXT, "get_claim_rules")


@tool
def search_reference_data(query: str, config: RunnableConfig) -> str:
    """Search outside events, places and products for facts with every query word."""
    return use(config, CONTEXT, "search_reference_data", query=query)


@tool
def search_documents(query: str, config: RunnableConfig) -> str:
    """Search the policy wording and the claims manual for sections with every word."""
    return use(config, CONTEXT, "search_documents", query=query)


@tool
def read_section(
    document: Literal["policy_wording", "claims_manual"],
    number: int,
    config: RunnableConfig,
) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    return use(config, CONTEXT, "read_section", document=document, number=number)


@tool
def search_memory(
    query: str, config: RunnableConfig, store: Annotated[BaseStore, InjectedStore()]
) -> str:
    """Search what we remember about this claim's customer from their earlier claims."""
    claim = known(config)
    try:
        found = memory.search(store, claim["customer_id"], claim["claim_id"], query)
    except Exception as error:  # noqa: BLE001  the model gets it as a refusal
        return f"Refused: memory couldn't be searched. {error}"
    api.record_step(
        claim["claim_id"],
        f"Searched memory for {query!r}: {len(found)} found",
        "memory",
        {"query": query, "found": found},
    )
    return "\n".join(found) or "Nothing remembered about this customer yet."


APP_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    calculate_payout,
    record_decision,
]
CONTEXT_TOOLS = [
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
]
TOOLS = [*APP_TOOLS, *CONTEXT_TOOLS]
# With memory on, outside evaluations, the model can search it too.
WITH_MEMORY = [*TOOLS, search_memory]
# Where each of the model's tools lives, for its name on the Gateway.
TARGETS = {t.name: APP for t in APP_TOOLS} | {t.name: CONTEXT for t in CONTEXT_TOOLS}


def tool_name(name: str) -> str:
    """A tool's name as the route calls it: on the Gateway, <target>___<operation>."""
    return route().name(TARGETS[name], name) if name in TARGETS else name
