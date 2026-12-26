"""The route through the AgentCore Gateway, when UNDERCOVER_GATEWAY_URL is set: each
of the model's tools and the payment as the Gateway's MCP tool, signed with AWS
Signature Version 4, so the Gateway's Policy covers them."""

import os
from typing import Any

import boto3
import httpx
from botocore.auth import SigV4Auth as BotocoreSigV4Auth
from botocore.awsrequest import AWSRequest
from mcp.shared.exceptions import McpError

from agent import mcp_client


class RefusedByGateway(Exception):
    """The Gateway itself refused a call, such as its Policy refusing a payment."""


class SigV4Auth(httpx.Auth):
    """Sign each request for bedrock-agentcore, with the AWS CLI's credentials."""

    requires_request_body = True

    def __init__(self, session: boto3.Session) -> None:
        self.credentials = session.get_credentials()
        self.region = session.region_name

    def auth_flow(self, request: httpx.Request):  # noqa: ANN201
        signed = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=request.content,
            headers={"Content-Type": request.headers.get("Content-Type", "")},
        )
        BotocoreSigV4Auth(self.credentials, "bedrock-agentcore", self.region).add_auth(
            signed
        )
        request.headers.update(dict(signed.headers))
        yield request


def name(target: str, operation: str) -> str:
    """The Gateway names each tool for its target."""
    return f"{target}___{operation}"


def call(target: str, operation: str, arguments: dict[str, Any]) -> str:
    """Call one tool through the Gateway; a refusal by the app or the context layer
    comes back as text, and the Gateway's own refusal is raised."""
    try:
        failed, text = mcp_client.call_tool(
            os.environ["UNDERCOVER_GATEWAY_URL"],
            name(target, operation),
            arguments,
            SigV4Auth(boto3.Session()),
        )
    except McpError as error:
        raise RefusedByGateway(str(error)) from error
    return f"Refused: {text}" if failed else text
