"""The improver: an agent that improves the claim agent's configuration, one round
at a time, following its recipe.

It reads the results, proposes a change and waits for a handler, asks for the new
version's evaluations, then proposes a better recipe. Code in the backend keeps or
rolls back each version; nothing the improver proposes takes effect until a
handler approves it. Its progress is saved, so a round waiting for a handler
survives a restart.
"""

import contextvars
import json
import os
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
    after_model,
    before_model,
    wrap_model_call,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from agent import api, dispatcher, improver_api, main
from agent.improver_api import Refused

MODEL = "openai/gpt-6-luna"
MAX_MODEL_CALLS = 30
START = "Please carry out one round of your recipe."

# The handler who approved the proposal a round is resuming with.
approvers: dict[int, str] = {}

INSTRUCTIONS = """You improve the configuration of UnderCover's claim agent, an AI \
agent that decides travel insurance claims. Your goal is a better version of it: more \
accurate, closer to our handlers' reasoning, cheaper or faster, and never below \
UnderCover's business objectives.

The claim agent works from its instructions, and from the claim, the customer's policy \
and the customer's earlier claims. Its tools read the claim, the policy and the claim \
history, work out a payout with UnderCover's payout rules and record the decision; \
from the context layer they look up the wording's defined terms, the fields of a \
record, a plan, the claim rules and outside reference data, and search and read \
sections of the policy wording and the claims manual. Outside evaluations it can also \
search its memory of the customer's earlier claims.

A change you propose is a complete set of instructions with a model and a reasoning \
effort from the models allowed. A change never names a claim: a rule written for one \
claim teaches nothing about the claims the agent hasn't seen, and the held-out set \
decides whether a change is kept. A handler approves or rejects each proposal. When \
one is rejected, read the handler's reason and do better.

Follow your recipe one step at a time.

# Your recipe

{recipe}
"""


def model(on_openai: bool = False) -> ChatOpenAI:
    """GPT-6 Luna at medium, or MODEL_NAME's model; one tool call to a reply. On
    OpenAI, always GPT-6 Luna at medium."""
    name = None if on_openai else os.getenv("MODEL_NAME")
    return main.chat(
        name or MODEL,
        "default" if name else "medium",
        on_openai,
        # OpenRouter reserves credit for the longest reply allowed; keep it modest.
        max_completion_tokens=16_000,
        timeout=300,
        max_retries=3,
        model_kwargs={"parallel_tool_calls": False},
    )


def allowed(model_name: str, effort: str, models: list[dict[str, Any]]) -> bool:
    return any(
        m["model"] == model_name and effort in m["reasoning_efforts"] for m in models
    )


def evaluate(round_id: int, version: dict[str, Any], dataset: str, n: int) -> str:
    """One whole-set evaluation for a round, in a fresh context: a graph compiled
    without a checkpointer otherwise saves into its caller's thread."""
    found = contextvars.Context().run(
        dispatcher.evaluate, n, dataset, False, version, round_id
    )
    return found if isinstance(found, str) else ""


def evaluations(round_id: int, version: dict[str, Any], plan: list[str]) -> str:
    """Run a round's evaluations in turn, counting them; the first refusal stops."""
    state = improver_api.round_state(round_id)
    n = state["settings"]["agents_at_once"]
    stage = state["stage"]
    for done, dataset in enumerate(plan):
        improver_api.set_stage(round_id, stage, done + 1)
        refused = evaluate(round_id, version, dataset, n)
        if refused:
            return refused
    return ""


def tools(round_id: int) -> list[Any]:
    """The lab's four tools, for one round."""

    @tool
    def read_results() -> str:
        """Read the current version of the claim agent's configuration, its scores, its mistakes and weakest explanations on the evaluation set, the earlier rounds, the objectives, the noise and tolerance, the rule, the spending left and the models allowed."""  # noqa: E501
        return json.dumps(improver_api.view(round_id), indent=2)

    @tool(parse_docstring=True)
    def propose_change(
        instructions: str, model: str, reasoning_effort: str, reason: str
    ) -> str:
        """Propose a new version of the claim agent's configuration. A handler reviews it before it's saved.

        Args:
            instructions: The claim agent's complete instructions
            model: One of the models allowed
            reasoning_effort: A reasoning effort allowed for that model
            reason: Why this change should improve the scores
        """  # noqa: E501
        change = {
            "instructions": instructions,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "reason": reason,
            "approved_by": approvers[round_id],
        }
        version = improver_api.create_version(round_id, change)
        return f"Saved as version {version['version']}. Run the evaluation next."

    @tool
    def run_evaluation() -> str:
        """Run the new version once on the evaluation set and twice on the held-out set, then keep it or roll it back."""  # noqa: E501
        state = improver_api.round_state(round_id)
        if state["version_tried"] is None or state["verdict"] is not None:
            return "There's no new version to evaluate. Propose a change first."
        improver_api.set_stage(round_id, "evaluating", 0)
        version = improver_api.call("GET", f"/api/versions/{state['version_tried']}")
        refused = evaluations(round_id, version, ["evaluation", "held_out", "held_out"])
        result = improver_api.verdict(round_id)
        word = "Kept" if result["verdict"] == "kept" else "Rolled back"
        lines = [
            f"{word} version {state['version_tried']}: {result['why']}.",
            f"Version {result['current_version']} is now the current version.",
        ]
        if refused:
            lines.insert(0, refused)
        scores = {
            key: result[key] for key in result if key.endswith(("before", "after"))
        }
        return "\n".join([*lines, json.dumps(scores, indent=2)])

    @tool(parse_docstring=True)
    def propose_recipe(recipe: str, reason: str) -> str:
        """Propose a new version of your recipe for improving the claim agent. A handler reviews it before it's saved.

        Args:
            recipe: The complete new recipe
            reason: What this round showed, and why the new recipe should lead to better changes
        """  # noqa: E501
        body = {"recipe": recipe, "reason": reason, "approved_by": approvers[round_id]}
        saved = improver_api.create_recipe(round_id, body)
        return f"Saved as recipe version {saved['version']}."

    return [read_results, propose_change, run_evaluation, propose_recipe]


def build(
    round_id: int, recipe: str, llm: BaseChatModel | None = None
) -> CompiledStateGraph:
    """The improver for one round, with its recipe in its instructions."""

    @before_model(can_jump_to=["end"])
    def unless_stopped(state: Any, runtime: Any) -> dict[str, Any] | None:
        """Make no model call for a round that has been stopped."""
        if improver_api.round_state(round_id)["stage"] == "stopped":
            return {"jump_to": "end"}
        return None

    @after_model
    def record_cost(state: Any, runtime: Any) -> None:
        """Record each model call's cost with the round, as OpenRouter reports it."""
        reply = state["messages"][-1]
        if isinstance(reply, AIMessage):
            cost = reply.response_metadata.get("token_usage", {}).get("cost") or 0.0
            improver_api.record_cost(round_id, cost)

    @wrap_model_call
    def or_openai(request: Any, handler: Any) -> Any:
        """OpenRouter first, every call; OpenAI when OpenRouter's limit is used up."""
        try:
            return handler(request)
        except Exception as error:
            if not os.getenv("OPENAI_API_KEY") or not main.exhausted(error):
                raise
            main.log.warning("OpenRouter's limit is used up (%s): asking OpenAI", error)
            return handler(request.override(model=model(on_openai=True)))

    approval = {"allowed_decisions": ["approve", "reject"]}
    return create_agent(
        model=llm or model(),
        tools=tools(round_id),
        system_prompt=INSTRUCTIONS.format(recipe=recipe),
        middleware=[
            unless_stopped,
            or_openai,
            record_cost,
            ModelCallLimitMiddleware(thread_limit=MAX_MODEL_CALLS),
            HumanInTheLoopMiddleware(
                interrupt_on={"propose_change": approval, "propose_recipe": approval}  # type: ignore[dict-item]
            ),
        ],
        checkpointer=main.checkpointer(),
    )


def config(round_id: int, thread_id: str) -> RunnableConfig:
    """The round's thread, with all its work in one Langfuse session."""
    settings: RunnableConfig = {
        "configurable": {"thread_id": thread_id},
        "run_name": f"Improver round {round_id}",
    }
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        settings["callbacks"] = [CallbackHandler()]
        settings["metadata"] = {
            "langfuse_session_id": f"round-{round_id}",
            "langfuse_tags": [f"round-{round_id}"],
        }
    return settings


def stretch(round_id: int, start: Any, llm: BaseChatModel | None = None) -> None:
    """Work a round until it waits for a handler or finishes.

    A proposal outside the models allowed goes back to the improver without
    reaching a handler.
    """
    state = improver_api.round_state(round_id)
    improver_api.set_stage(round_id, "improving", 0)
    improver = build(round_id, state["recipe"], llm)
    settings = config(round_id, state["thread_id"])
    result = improver.invoke(start, settings, durability="sync")
    while "__interrupt__" in result:
        request = result["__interrupt__"][0].value["action_requests"][0]
        args = request["args"]
        if request["name"] == "propose_change":
            models = improver_api.view(round_id)["models_allowed"]
            if not allowed(args["model"], args["reasoning_effort"], models):
                message = (
                    f"{args['model']} at {args['reasoning_effort']} isn't allowed."
                    " Choose from the models allowed."
                )
                back = {"decisions": [{"type": "reject", "message": message}]}
                result = improver.invoke(
                    Command(resume=back), settings, durability="sync"
                )
                continue
        kind = "change" if request["name"] == "propose_change" else "recipe"
        improver_api.record_proposal(round_id, kind, args)
        return
    state = improver_api.round_state(round_id)
    if state["stage"] == "stopped":
        return
    why = "The round is finished"
    if state["version_tried"] is None:
        why = "The improver proposed nothing, so the round tried no version"
    improver_api.finish(round_id, "finished", why)


def first_evaluations(round_id: int) -> str:
    """The current version's evaluations the round needs first: one on the
    evaluation set and two on the held-out set, less those rounds have run."""
    state = improver_api.round_state(round_id)
    plan = ["evaluation"] * max(0, 1 - state["base_runs"]["evaluation"])
    plan += ["held_out"] * max(0, 2 - state["base_runs"]["held_out"])
    if not plan:
        return ""
    version = improver_api.call("GET", f"/api/versions/{state['base_version']}")
    return evaluations(round_id, version, plan)


def safely(round_id: int, work: Any, *args: Any) -> None:
    """Do a round's work; anything unexpected stops the round rather than leave it
    open. A refusal means the round was stopped, which already says why."""
    try:
        work(round_id, *args)
    except Refused:
        return
    except Exception as error:  # noqa: BLE001  a round must never be left at work
        improver_api.finish(
            round_id, "stopped", f"{type(error).__name__}: {error}"[:300]
        )


def begin(round_id: int, llm: BaseChatModel | None = None) -> None:
    refused = first_evaluations(round_id)
    if refused:
        improver_api.finish(round_id, "stopped", f"The first evaluations: {refused}")
        return
    stretch(round_id, {"messages": [{"role": "user", "content": START}]}, llm)


def work(round_id: int, llm: BaseChatModel | None = None) -> None:
    """Work a round the app has created, telling it every minute that it's at it."""
    with api.heartbeat(f"/api/runs/rounds/{round_id}/heard"):
        safely(round_id, begin, llm)


def carry_on(round_id: int, llm: BaseChatModel | None = None) -> None:
    """Resume a round from the handler's review of its proposal, which the app has
    recorded."""
    review = improver_api.round_state(round_id)["review"]
    approvers[round_id] = review["handler_id"]
    answer = {"type": review["decision"]}
    if review["decision"] == "reject":
        answer["message"] = review["message"]
    with api.heartbeat(f"/api/runs/rounds/{round_id}/heard"):
        safely(round_id, stretch, Command(resume={"decisions": [answer]}), llm)
