---
name: fde-development-skill-udemy
description: Use this skill to build an agentic AI platform for a new business domain the way UnderCover was built, as a forward deployed engineer: from the customer's spec to production on AWS (Lambda, Bedrock AgentCore, Supabase). It covers agents that decide within limits, people who sign off risky actions, a context layer, durable state, memory, evaluations, a Copilot chat, and the deployment. Use it when the user wants to build, plan, design or deploy something "like UnderCover", an FDE project, or an agent platform for a domain such as SRE, incident response, app support, ticket triage, finance ops or claims. Also use it when they ask what was learned building UnderCover or on the AI FDE course, which mistakes to avoid, or how to run an FDE engagement (discovery, success criteria, governance, handover).
---

# FDE Development Skill (Udemy)

UnderCover is a claims platform for a fictional travel insurer, built over three weeks and deployed to production on AWS. It has a FastAPI backend, a React dashboard, a swarm of LangGraph claim agents, and a Copilot chat for handlers. This skill packages how it was designed, built, deployed and fixed, so the same approach can be used in another domain.

The source repo is at `~/Desktop/AI_Agents/undercover_FDE` (GitHub: `SaiSatyaJagannadh/undercover_FDE`). When it's on disk, read its `ARCHITECTURE.md` and `docs/` for real code to copy patterns from.

## The approach in one paragraph

Treat the business as the customer. Get a written spec and an answer key of past human decisions. Build a backend that **owns every rule**. Build agents that are **only clients** of that backend, and that **act within limits**. A **person signs off** anything above the limit. **Code, not the model, computes every number.** Every step is shown to people. Grow it in small phases, each tested and committed, then deploy it.

## How to use this skill

1. **Read the reference that fits the question:**
   - `references/blueprint.md`: the architecture, each component, what is required and why. Read it first for any new build.
   - `references/build-sequence.md`: the order to build in, the 9 builds and what each adds, and the plan-then-build process.
   - `references/context-layer.md`: how to turn the business's own documents into a governed MCP context layer.
   - `references/aws-deploy.md`: deploying to Lambda and AgentCore, wiring it together, cost and teardown.
   - `references/mistakes-and-fixes.md`: every real problem hit and how it was diagnosed. Read it before deploying or load-testing.
   - `references/sre-example.md`: the whole pattern mapped onto SRE and app support, with a ready-to-use spec outline.
   - `references/course-principles.md`: the principles from the course's three weekly summary sheets: running the engagement (discovery, RICE, governance, handover), autonomy per action, agent architecture, model choice and cost, evals, self-improvement, durable state, MCP and memory, security (the lethal trifecta, guardrails, gateways), the context layer, production and working with a coding agent. Read it to justify a design or to plan the engagement around the build.
2. **For a new domain, map it first.** Fill this in with the user before writing code:
   - What is the queue? (claims, tickets, alerts, incidents)
   - What is the decision? (approve or decline, resolve, escalate, roll back)
   - What is the limit above which a person must sign off? ($1,000, a production change, a customer-facing action)
   - Who are the people and their roles, and who may sign off?
   - What documents does the decision rest on? (policy wording, runbooks, service catalogue)
   - Where is the answer key? (past human decisions or resolved incidents)
   - What are the success criteria, agreed with the business before any run?
3. **Then plan in phases** (see `build-sequence.md`), and get the user's review before building.

## The non-negotiable rules

1. **The backend owns the rules.** Enforce the limit in the backend (a 403), again at the Gateway (a Cedar policy), and with a person's sign-off. Never put it only in a prompt.
2. **Agents are clients.** They reach data only over HTTP or MCP. They never import backend code, read the data files or see the answer key. Keep the answer key in a table no agent route reads.
3. **Code does the maths.** Payouts, scores, waits, success criteria and confirmation cards all come from the records. The model explains; code computes.
4. **People stay in charge.** Pause with `interrupt()` before any risky action, and resume from a checkpoint after the person answers. Show every step as a card. A Copilot acts **with the person's own sign-in**, never a service key, so it can do exactly what that person may and no more.
5. **Durable by default.** Every unit of work is a LangGraph thread checkpointed in Postgres, so a session can end and the work resumes elsewhere.
6. **Tests never call a model, AWS or auth.** Use stub models and stand-in servers. A pre-commit hook runs every check. Never skip it or lower a threshold.
7. **Refusals are data.** A backend refusal goes back to the model as text ("Refused (409): …"), not as an exception, so the agent can adapt.

## The stack that worked

- **Python 3.12 with uv:** FastAPI, SQLAlchemy Core and psycopg 3, PyJWT, Mangum (for Lambda).
- **Agents:** LangChain `create_agent` for the first agent. Hand-written LangGraph `StateGraph`s later, using `interrupt`, `Command(resume=…)`, `ToolNode(wrap_tool_call=…)` and `context_schema`.
- **Agent plumbing:** `langchain-mcp-adapters`, `langgraph-checkpoint-postgres` and `langgraph-checkpoint-aws`.
- **Models:** OpenRouter, with `MODEL_NAME=openrouter/free` for free runs, and OpenAI as a backup model.
- **Amazon Bedrock AgentCore:** Runtime, Gateway (MCP), Policy (Cedar), Memory and Identity, deployed with the AgentCore CLI (CDK).
- **Supabase:** Postgres on the transaction pooler at :6543, and Auth.
- **Frontend:** React 19, Vite and TypeScript (strict mode).
- **Quality:** pytest with an 80% coverage floor, ruff, pyright, vitest, ESLint, Prettier, Playwright and lefthook.

## Output expectations

- When planning, write the plan to a document, say what each phase builds and why, give success criteria you can check, then stop for review.
- When building, do phase by phase: tests, checks, tick the plan, update the status doc, commit.
- When deploying, confirm before creating any cloud resource. Report the URLs, the health checks and the spend, and remind the user how to tear it down.
