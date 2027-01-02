# The build sequence

## The process for every build

1. **The brief goes in `docs/`.** Treat it as the customer's requirements and build only what it asks for.
2. **Plan** in `docs/PLAN_<NAME>.md`. Write no code at this step.
   - Use 5 or 6 phases, each building on the last.
   - Give each phase success criteria you can verify yourself: tests, commands and their output, API calls, and pages checked in a browser.
   - Then stop for review.
3. **Implement** phase by phase:
   - build, with tests;
   - check every criterion and fix what fails;
   - tick the plan and update `docs/STATUS.md`;
   - commit, letting the pre-commit hook run every check.
4. **At the end,** run `npm run check` in a clean copy with no `.env` (this proves the tests use no real services). Then do the live checks.
5. **Never:**
   - `--no-verify`;
   - lowering a threshold or excluding a file to get green;
   - creating cloud resources without asking first.

Keep these documents: `SPEC.md`, `TECH_STACK.md`, `CODE_STANDARDS.md`, `PROCESS.md`, `BRAND.md`, `STATUS.md`, and one plan per build.

## The nine builds, in order

| #   | Build       | What it adds                                                                                                                                                     | Why at this point                              |
| --- | ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| 1   | **Pilot**   | The backend with SQLite and the state machine, the dashboard (queue and item page), and a first agent with `create_agent` working one item from the command line | A thin vertical slice, end to end              |
| 2   | **Harness** | Tools, middleware (a model-call cap, a backup model, refusals as text), and instructions served by the backend                                                   | Make the agent dependable before it scales     |
| 3   | **Durable** | Supabase Postgres, and the agent as a LangGraph graph with a PostgresSaver checkpoint per item                                                                   | Work survives crashes and pauses               |
| 4   | **Swarm**   | A dispatcher and N agents at once, runs, and evaluations against the answer key with the scoreboard                                                              | Throughput and measurement                     |
| 5   | **Improve** | Configuration versions, an LLM judge, the improver agent with rounds, a held-out set, and sign-in                                                                | Get better safely, with people approving       |
| 6   | **Secure**  | An API key for the agent, a screen for hidden instructions, and the app ready for Lambda (Mangum)                                                                | The trust boundaries before production         |
| 7   | **Context** | The context layer as an MCP server, AgentCore Memory, the Gateway with a Cedar policy, and complete decision records                                             | Governed knowledge and a second guard on money |
| 8   | **Runtime** | The agent as an AgentCore app on Runtime, `interrupt()` for sign-off, and send back with a note                                                                  | Production hosting and human-in-the-loop       |
| 9   | **Copilot** | A chat agent for people as a second runtime, acting with their sign-in, with confirmation cards and memory per person                                            | People drive the platform in plain language    |

For a new domain, keep this order. Each step makes the next one safe.

## The Copilot build's phases (an example plan)

1. **The app's side:**
   - the tables (`conversations`, `copilot_steps`);
   - routes for the dashboard and for the Copilot;
   - one turn at a time;
   - a stopped turn after 20 minutes;
   - new read routes;
   - the service module to reach the Copilot.
2. **The graph:** the nodes, the tools with the person's sign-in, the pause before the risky action, memory, and the success criteria.
3. **Its AgentCore app:** an entry point with health, turn and answer, served on :8081 under `npm run dev`, and a second runtime in `agentcore.json`.
4. **The sidebar:** cards, markdown, the confirmation card, collapse, earlier conversations, a stand-in Copilot for end-to-end tests, and all the old end-to-end tests still passing.
5. **The docs:** the spec, the tech stack, the code standards, the process and the status.
6. **Live:** the handover conversation on the laptop, then on AWS. Fix what the live run finds, then redeploy.

## Testing patterns that worked

- **Agent tests:**
  - Pass a stub model through `llm=`.
  - Replace the backend client with FastAPI's `TestClient`.
  - Use a `Spy` client to assert the headers. For example, the Copilot sends only `Authorization: Bearer`, never `X-API-Key`.
- **Patch `sleep`** in wait loops, and patch `call` or `read` to inject timeouts.
- **End-to-end:**
  - Playwright runs its own backend on another port with its own database.
  - Stand-in servers in Node for the agent, the Copilot, auth and the judge.
  - The Copilot stand-in answers `/invocations` at once, then plays a scripted turn through the app with the person's token.
- **Dashboard:** vitest with a `fetch` stub routed by method and path.
- **Read framework internals from inside a request** (for example, the anyio limiter via `client.portal.call`), not from module level.
