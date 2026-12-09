"""The queue agent: plans a run and hands each claim to a fresh claim agent."""

import json
from typing import Any, Literal

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from agent import main

ROUNDS = 3


class Todo(BaseModel):
    claim_id: str
    text: str
    status: Literal["pending", "in_progress", "completed", "left_for_handler"]


def waiting() -> list[dict[str, str]]:
    claims = json.loads(main.call("GET", "/api/claims"))
    return [claim for claim in claims if claim["status"] == "waiting"]


def missed(taken: set[str], cap: int) -> list[str]:
    """The waiting claims the run should still work: retries, then new ones."""
    ids = [claim["claim_id"] for claim in waiting()]
    retries = [claim_id for claim_id in ids if claim_id in taken]
    fresh = [claim_id for claim_id in ids if claim_id not in taken]
    return retries + fresh[: cap - len(taken)]


def tools(run_id: int, cap: int, taken: set[str]) -> list[BaseTool]:
    @tool
    def list_waiting_claims() -> str:
        """List the claims waiting in the queue, oldest first in queue order."""
        return json.dumps(
            [
                {key: claim[key] for key in ("claim_id", "summary", "submitted_on")}
                for claim in waiting()
            ]
        )

    @tool
    def write_todos(todos: list[Todo]) -> str:
        """Replace the run's to-do list with the whole new list."""
        body = {"todos": [todo.model_dump() for todo in todos]}
        return main.call("PUT", f"/api/runs/{run_id}/todos", body)

    @tool
    def work_claim(claim_id: str) -> str:
        """Hand one claim to a fresh claim handler and get its one-line report."""
        if claim_id not in taken and len(taken) >= cap:
            return f"Refused: the run has reached its cap of {cap} claims."
        taken.add(claim_id)
        line = main.work_claim(claim_id)
        print(line)
        return line

    return [list_waiting_claims, write_todos, work_claim]


def run_queue(cap: int, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Work up to cap waiting claims, then finish the run with a summary."""
    run_id = json.loads(main.call("POST", "/api/runs", {"cap": cap}))["run_id"]
    taken: set[str] = set()
    agent = create_agent(
        llm or main.model(),
        tools=tools(run_id, cap, taken),
        system_prompt=json.loads(main.call("GET", "/api/instructions"))["queue"],
        middleware=[main.retries()],
        checkpointer=InMemorySaver(),
    )
    message = f"Please run the queue. The cap for this run is {cap} claims."
    reply = ""
    try:
        for _ in range(ROUNDS):
            reply = ask(agent, message, thread_id) or reply
            left = missed(taken, cap)
            if not left:
                break
            message = (
                f"These claims are still waiting within the cap: {', '.join(left)}. "
                "Work them, then finish with your summary."
            )
    except Exception as error:  # noqa: BLE001  the run must still finish and say why
        reply = f"The run stopped early: {type(error).__name__}: {error}"[:500]
    main.call("POST", f"/api/runs/{run_id}/finish", {"summary": reply})
    return reply


def ask(agent: Any, message: str, thread_id: str) -> str:
    """Send the queue agent a message and return its last reply."""
    reply = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": message}]},
        config={"configurable": {"thread_id": thread_id}, "recursion_limit": 500},
        stream_mode="updates",
    ):
        for node in update.values():
            for answer in (node or {}).get("messages", []):
                if isinstance(answer, AIMessage) and not answer.tool_calls:
                    reply = answer.text
    return reply
