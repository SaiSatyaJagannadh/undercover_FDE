"""One MCP tool call over streamable HTTP, for the agent, which is synchronous."""

import asyncio
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent


def call_tool(
    url: str, name: str, arguments: dict[str, Any], auth: httpx.Auth | None
) -> tuple[bool, str]:
    """Call one tool, in a session of its own, and return whether it failed and its
    text. The Gateway is stateless, so a session for each call works.

    The call runs on an event loop of its own, closed afterwards without touching the
    thread's: asyncio.run would leave the main thread with no loop, and Mangum asks
    for it.
    """
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(session_call(url, name, arguments, auth))
    except BaseExceptionGroup as group:
        # The client's task group wraps an error, such as the Gateway's refusal.
        raise first(group) from None
    finally:
        loop.close()


def first(error: BaseException) -> BaseException:
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return error


async def session_call(
    url: str, name: str, arguments: dict[str, Any], auth: httpx.Auth | None
) -> tuple[bool, str]:
    async with (
        httpx.AsyncClient(auth=auth, timeout=60) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        result = await session.call_tool(name, arguments)
    text = "\n".join(p.text for p in result.content if isinstance(p, TextContent))
    return result.isError, text
