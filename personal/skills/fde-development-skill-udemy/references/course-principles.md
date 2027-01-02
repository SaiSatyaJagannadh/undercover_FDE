# The course's principles

The ideas behind the build, from the three weekly summary sheets of Ed Donner's course "AI FDE: The Forward Deployed Engineer & Agentic AI Architect" (in `personal/FDE+Week+N+Summary+Sheet.pdf`) and the notes in `personal/*.md`. Use them to justify a design, to run the engagement, and to challenge a plan.

## 1. Delivering the project (the FDE's job)

- **The FDE** is a customer-facing AI engineer who bridges the business and technical teams in every phase. Three disciplines: AI engineering, AI architecture and forward deployed engineering.
- **The lifecycle:** discovery, R&D, development, implementation, maintenance.
- **Discovery:** list the use cases, measure a baseline, agree the success criteria, and rank with **RICE** (reach, impact, confidence, effort). The bar has risen: first automation, then acceleration, then differentiation.
- **R&D:** always have a plan B and a plan C ready.
- **Governance:** a leadership group, a project committee, a working group, and a sponsor's tollgate after each phase.
- **Success criteria:** agree them at the start and measure them at handover.
- **Handover:** the client runs it without you. Cover knowledge transfer, measurement, ownership and escalation.
- **Adoption:** training, sponsors, proof of accuracy, openness about how the AI is used.
- **Feed back to your employer:** product gaps, and work others can reuse.
- **At a client,** ask their IT team for an IAM user with only the permissions you need.

## 2. Autonomy and responsible AI

- **Decide autonomy per action:** automatic, approval above a threshold, or prohibited. Weigh risk appetite, consequences, verifiability, reversibility, security, privacy and IP.
- **Build it in:** review screens, audit trails, planned delays.
- **When to ask a human:** above a risk threshold, on a low score, or before anything that can't be undone. Design the human's step: what they see, what they can do, what gets recorded. Watch for delays and decision fatigue.
- **The six pillars:** safety, fairness and bias, security, privacy, transparency, accountability. Each needs an owner.
- **Privacy:** review an LLM provider like any other vendor, and send only the personal data the task needs.
- **Accountability is always a human's.** You can't blame the LLM.
- **Many agents** go in an inventory like any other software, not a staff list.

## 3. Agent architecture

- **Three traps:** "the agent for X", human-like agents, and output that merely looks plausible.
- **Start with a business problem you can measure,** and a baseline without agents. A fixed workflow may need only one LLM call, which is faster and cheaper than an agent.
- **Start with one agent.** Add sub-agents only when they measurably help: for context isolation, an independent check, a cheaper model, parallel work, or ring-fenced permissions.
- **Business logic belongs in code,** often as a tool.
- **Priorities:** data science, then system design, then agent roles and protocols.
- **Agent = model + harness.** Harness engineering covers context, workflow, state, sub-agents, permissions, observability and self-improvement.
- **Team, swarm, fleet:** a few agents on one task; many copies in parallel; every agent a company runs. A2A is for agents owned by different teams on different infrastructure. For your own agents, use a tool call.
- **Build or buy:** direct calls, `create_agent`, Deep Agents, the Claude Agent SDK.
- **Structured outputs:** a Pydantic class with the rationale first, so the model reasons before it decides.

## 4. Models and cost

- **Trade off intelligence, speed and cost.** Pick from the Pareto front. Benchmarks such as Artificial Analysis give a shortlist; the customer's own task decides.
- **Score against labels,** and compare with a simple baseline, such as always giving the most common answer.
- **Accuracy first, then the cost of the whole business task.** Mistakes cost differently: weigh false positives and false negatives by what they cost the business.
- **Reasoning effort** costs time and tokens. Test whether it helps.
- **Token pricing:** input, cached input, output. Reasoning is billed as output.
- **OpenRouter:** one model, many providers, which vary in precision and price. Pin them with `order`. Keep a backup model, and make sure the deployed key can pay for the configured model.
- **Open-weight models** bring privacy, control and fine-tuning, but you still pay for compute and admin. Memory in GB ≈ billions of parameters × bits ÷ 8, plus context. MoE is fast but all its parameters must fit. 8-bit quantization loses little, 4-bit more. Run them with Ollama or LM Studio, and serve with vLLM.

## 5. Evaluations and observability

- **Three kinds of evals:** direct measurement, LLM as a judge, human review. Use a portfolio of metrics, from model metrics to business outcomes, so no single one can be gamed.
- **Metrics:** the confusion matrix, precision, recall, **Cohen's kappa** (always giving the most common answer scores 0), the **cost of mistakes** (agreed with the business, tracked beside LLM cost and latency), and the straight-through rate.
- **An LLM judge** also generates plausible tokens. Ground it with a rubric, a different LLM or a reference answer. Decision models that pick a grade make fast, cheap judges.
- **Noise:** repeat each experiment. A proper test needs 1,000 or more cases. Five claims on a free model is a smoke test.
- **Tracing first:** turn on traces (Langfuse or LangSmith) before changing anything. Change one thing at a time, compare runs side by side, and read the trace of every miss.
- **Retrieval evals:** MRR, precision and recall, where recall often matters more.

## 6. Self-improvement

- **The improver** reads results and proposes a change to the prompt, the model or the reasoning effort. A human approves; evals decide.
- **Keep or roll back:** keep a change when one measure improves by more than the noise and nothing gets much worse.
- **Limits:** floors on key measures, a budget, permitted models, and human approval.
- **Decide on held-out data,** or you overfit to the data the improver sees.
- **Recursive:** the improver can also improve its own recipe. The weights never change; the agent rewrites its markdown and memories.

## 7. Durable state, human in the loop and swarms

- **Durable execution:** checkpoints outside the process after every step, on one thread per work item, so a new session can resume by thread ID.
- **After a crash the running node starts again.** Don't act twice: use idempotency keys, check the system of record, use `durability="sync"`, and kill the process to test it.
- **Rewinding to a checkpoint doesn't undo actions** in the outside world.
- **`interrupt()` pauses and `Command(resume=…)` resumes, but the node runs again from the start,** so give side effects their own node.
- **A dispatcher can be LangGraph with no LLM:** one `Send` per item, capped by `max_concurrency`.
- **At scale:** rate limits (429s), database connection limits, and safe retries with `RetryPolicy`. More agents finish sooner, but the slowest item sets the clock and shared resources limit the gain.

## 8. RAG, MCP and memory

- **Agentic RAG:** the agent writes its own queries and decides how often to search. Fine-tuning learns patterns, not facts.
- **MCP:** host, client and server; stdio for local, Streamable HTTP for remote. Its value is tool descriptions an LLM can use. Skip MCP for your own tools on your own agent, and vet third-party servers.
- **Memory:** short-term is the conversation; long-term lives in namespaces (one per customer, one per person) and is searched through tools. The kinds are semantic, preference, summary and episodic. Start with one, and add more when tests show it helps.

## 9. Security and gateways

- **Three risks:** where the agent runs (sandbox it), its APIs (scope them), and prompt injection.
- **The lethal trifecta** (Simon Willison): private data, untrusted content, and external communication together. A wide-scope API, such as one that moves money, can stand in for private data and external communication.
- **Guardrails:** LLM validators, coded checks for PII and keys, user flagging, tests on golden data. Keyword checks fall to rewording; model checks do better, but count their false alarms.
- **Layers:** a model check, a gateway policy, app limits. None is bulletproof alone.
- **Authentication** is who is calling; **authorization** is what they may do.
- **Gateways:** API (keys, logs, rate limits), MCP (tools and who may use them), model (routing, budgets, fallbacks). A gateway call checks identity, checks the policy, then adds the target's credentials. Run policies log-only first, then enforce. Keep gateways light and easy to migrate off.

## 10. Context and integrations

- **The context layer:** what the data means, how work is done, what an agent may see and do, and where data came from. It is mostly established practice: data dictionaries, glossaries, manuals, access controls, lineage.
- **Provenance:** source system, owner, review date. **Data quality is the hard part;** budget for it.
- **Four places:** the gateway (security's rules), the context layer (business data), memory (the agent's notes), the database (the system of record).
- **Ask of every source:** is it the one authoritative source? Read or write? What are the data boundaries and permissions?
- **One MCP gateway** for company APIs, the context layer and tools like Jira. Keep it light: prompts stay in the apps.

## 11. Production deployment

- **Where it runs:** your own infrastructure, a managed runtime, or the model lab's.
- **For production:** settings, a secrets vault, who may call it, limits, logs, cost.
- **Long-running work:** reply at once, keep working, let the app poll. On AgentCore Runtime, register the work as an async task so the ping says HealthyBusy; idle sessions end, and background work runs up to 8 hours.
- **AgentCore:** Gateway (APIs, Lambdas and MCP servers as one set of MCP tools), Policy (Cedar rules on each tool call), Identity (keys and secrets), Memory, Runtime (any framework, a microVM per session). CLI: `agentcore create`, `dev`, `deploy`, `invoke`, `remove all`.
- **Cloud hygiene:** MFA on root, a narrow IAM user, budget alerts (AWS has no hard cap), and a teardown after every lab.

## 12. Working with a coding agent (the ADLC)

- **Be the boss:** you're accountable. Ask hard questions, demand evidence, and review the code even when the tests pass.
- **AGENTS.md:** short, with links to the details (progressive disclosure). The repo is the memory.
- **Practices:** `/clear` often, a plan in phases with success criteria, frequent commits.
- **Harness, harden, humans:** the agent's platform; checks such as linters, types, tests and hooks; and the people accountable.
