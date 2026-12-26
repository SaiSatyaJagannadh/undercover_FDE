"""The agent's memory of each customer, in AgentCore Memory when UNDERCOVER_MEMORY_ID
is set: two events after each claim the agent decides, which AgentCore turns into
facts about the customer and a summary of the claim in the background.

The memory is ours, in our own AWS account, and each customer's memories are used
only for that customer's claims (claims manual section 11).
"""

import json
import logging
import os
from typing import Any

import boto3
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.store.base import BaseStore
from langgraph_checkpoint_aws import AgentCoreMemoryStore

log = logging.getLogger(__name__)


def store() -> BaseStore | None:
    """The memory, in the AWS CLI's region, or None when memory is off."""
    memory_id = os.getenv("UNDERCOVER_MEMORY_ID")
    if not memory_id:
        return None
    region = boto3.Session().region_name
    return AgentCoreMemoryStore(memory_id=memory_id, region_name=region)


def the_claim(claim: dict[str, Any]) -> str:
    """What memory keeps of a claim: never the story or the documents, since a
    story is where a customer's text could try to instruct us."""
    kept = {k: claim[k] for k in ["summary", "incident_date", "incident_location"]}
    items = [
        {"description": i["description"], "amount": i["amount"]} for i in claim["items"]
    ]
    return json.dumps({"benefit": claim["claim_type"], **kept, "items": items})


def the_decision(decision: dict[str, Any]) -> str:
    return (
        f"{decision['decision']} ${decision['payout']:,.2f} under"
        f" {decision['policy_section']}. {decision['reason']}"
    )


def save(memory: BaseStore, claim: dict[str, Any]) -> str:
    """Save the claim as the customer's message and its decision as the agent's,
    with the customer as the actor and the claim as the session."""
    session = (claim["customer_id"], claim["claim_id"])
    said = the_claim(claim)
    decided = the_decision(claim["decision"])
    memory.put(session, "claim", {"message": HumanMessage(said)})
    memory.put(session, "decision", {"message": AIMessage(decided)})
    return f"{said} Decision: {decided}"


def search(memory: BaseStore, customer_id: str, claim_id: str, query: str) -> list[str]:
    """What we remember about one customer, and only that customer, leaving out the
    summary of the claim being worked."""
    found = memory.search(("customers", customer_id), query=query, limit=5)
    this_claim = f"/claims/{claim_id}/"
    return [
        item.value["content"]
        for item in found
        if not any(this_claim in n for n in item.value.get("namespaces", []))
    ]


def remember(memory: BaseStore | None, claim: dict[str, Any]) -> str | None:
    """Save a claim the agent decided; a failure is logged and the claim keeps its
    decision. Returns what was saved, or None."""
    if memory is None:
        return None
    try:
        return save(memory, claim)
    except Exception as error:  # noqa: BLE001  the decision stands without memory
        log.warning("%s wasn't saved to memory: %s", claim["claim_id"], error)
        return None
