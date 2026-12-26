"""The direct route, when UNDERCOVER_GATEWAY_URL isn't set: the app over HTTP with
the agent's API key, and the context layer over MCP at UNDERCOVER_CONTEXT, unsigned."""

import os
import re
from typing import Any

from agent import api, mcp_client

CONTEXT_URL = "http://127.0.0.1:8006/mcp"
# The app's operations the Gateway makes tools of, as the app serves them.
APP = {
    "get_claim": ("GET", "/api/claims/{claim_id}"),
    "get_policy": ("GET", "/api/policies/{policy_id}"),
    "get_claim_history": ("GET", "/api/customers/{customer_id}/claim-history"),
    "list_documents": ("GET", "/api/documents"),
    "read_section": ("GET", "/api/documents/{document}/sections/{number}"),
    "calculate_payout": ("POST", "/api/policies/{policy_id}/payout"),
    "record_decision": ("POST", "/api/claims/{claim_id}/decision"),
    "pay_claim": ("POST", "/api/claims/{claim_id}/payment"),
}


def name(target: str, operation: str) -> str:
    """Off the Gateway, each tool keeps its own name."""
    return operation


def call(target: str, operation: str, arguments: dict[str, Any]) -> str:
    """Call one tool on the app or the context layer; a refusal comes back as text."""
    if target == "undercover-app":
        method, path = APP[operation]
        in_path = re.findall(r"{(\w+)}", path)
        body = {k: v for k, v in arguments.items() if k not in in_path}
        return api.call(method, path.format(**arguments), body or None)
    url = os.getenv("UNDERCOVER_CONTEXT") or CONTEXT_URL
    failed, text = mcp_client.call_tool(url, operation, arguments, None)
    return f"Refused: {text}" if failed else text
