# Week 3 Day 4: The agent on AgentCore Runtime

The lecture covered production deployment. The day's work was Lab 1 (a hello world on AgentCore Runtime), the RUNTIME build from `docs/RUNTIME.md`, and Lab 2's deployment of the product. The agent's model calls spent $0.00: the free model's key has expired, so no live model run happened today.

## What we did

1. **Lab 1, partly.**
   - Installed the AgentCore CLI 1.0.0-rc.5 globally.
   - Deployed `hellolab`, then removed it at my request (`agentcore remove all --yes`, a deploy, its log group and its folder).
   - The CDK bootstrap (`CDKToolkit`) stayed for Lab 2.
   - The CLI skips Transaction Search: my IAM user may not call `cloudtrail:CreateServiceLinkedChannel`. That's harmless.
2. **Planned and built RUNTIME** in five phases (`docs/PLAN_RUNTIME.md`), each committed and pushed:
   - **Phase 1, the claim approval comes back.**
     - A claim over the limit, or a payment the Gateway refused, pauses with `interrupt()` and waits for a handler. An evaluation's copy never pauses.
     - The sign-off is a conditional update, so two at once can't both pay. It then asks the agent to resume, and the resumed claim is saved to memory at the end.
     - `resume_claim` refuses a claim that isn't paused.
   - **Phase 2, sign off or send back.**
     - A senior handler can send a decision back with a note (required, up to 1,000 characters).
     - The app keeps the decision with its note, who and when (`sent_backs`). It clears the current decision, sets the claim to `sent_back` and asks the agent to resume.
     - The agent reads the note as a message from the handler. How to treat it is written in code (`SENT_BACK`), not in the instructions. The model-call count starts again, and the new decision goes through every check.
     - `take_claim` hands a sent-back claim to the first caller only. A resume says it's still working every minute (`resume_heard_at`), and a dispatch leaves its claim alone for five minutes.
   - **Phase 3, the agent as an AgentCore app.**
     - `agent/entrypoint.py` is a `BedrockAgentCoreApp`: one `/invocations` route taking `{"operation": ...}`.
     - Work runs on a thread registered with `add_async_task`, so `/ping` says HealthyBusy and the Runtime session lasts as long as the work.
     - Nothing happens on import. The first request fetches the three secrets from AgentCore Identity and opens the pool.
     - `agent/service.py` is gone. `npm run dev` serves the agent on :8080.
     - The app reaches the agent two ways: a post to `/invocations` on the laptop, or `invoke_agent_runtime` with `UNDERCOVER_AGENT_RUNTIME` set.
   - **Phase 4, the app keeps one run at a time.**
     - The app creates runs and rounds and records reviews itself, in a short transaction. It first updates the one row of `work_slot`, so two starts at the same moment wait their turn.
     - The agent gets only ids: `work_run`, `work_round`, `carry_round_on`.
     - When the agent doesn't take the work, the app undoes it: the run is stopped with the reason, or the review is cleared.
     - Work the agent hasn't spoken of for five minutes is "The agent stopped answering".
   - **Phase 5, the deployment and the docs.**
   - `npm run check` passed: 238 Python tests, 50 dashboard tests and 11 end-to-end tests.
3. **Ran Lab 2's deployment, Parts 1 to 4**, as `docs/PLAN_RUNTIME.md` Phase 5:
   - **Part 1.** The app and the context layer were updated on Lambda.
     - Day 3's teardown had deleted the rest, so the Gateway, its two targets, the Policy engine with three ACTIVE policies, the credential provider and the Memory were all created again.
     - Day 3's Cedar fix (`validationMode="IGNORE_ALL_FINDINGS"`) was patched in at run time, without editing the lab's file.
   - **Part 2.** I ran `npm ci --prefix agentcore/cdk` and wrote `agentcore/.env.local`: three secrets and three settings. Git ignores the file.
   - **Part 3.** `agentcore deploy` took about 7 minutes. The health check on Runtime said `{'healthy': True}` in 8 seconds, after fetching the secrets and opening the pool on the transaction pooler.
   - **Part 4.** The app's role may invoke the runtime, and the app on Lambda has `UNDERCOVER_AGENT_RUNTIME`.
4. **Live checks on the laptop.** OpenRouter answered 401, "API key expired", so no model run could happen. What I could check without a model:
   - On the dashboard, signed in as Dana, I sent an approval of $1,250 on CLM-1011 back with a note. The claim showed "Sent back", with the decision, the note, who and when.
   - The agent took the claim and resumed it. The model failed, and after its second attempt the claim was left for a handler, as the rules say.
   - A dispatch started, and a second start was refused: "A dispatch is running. Try again after it."
   - The database was reseeded afterwards.

## What I learned

- **On Runtime, each session is its own machine.** A lock inside the agent can't keep one run at a time across sessions, so the app has to keep it, in the database. That also fixes Day 3's finding, where two processes worked one claim.
- **A timeout isn't a refusal.** When the agent's answer is lost after the request was sent, the work may have started. The app changes nothing and tells the handler to reload. Only "never connected", an error or a refusal counts as not taken, and only then does the app undo its part.
- **Async tasks keep a session alive.** Runtime ends an idle session after a minute. With the work registered as a task, the ping says HealthyBusy, so a 25-claim dispatch can run long after the app has its answer.
- **Secrets on Runtime come from Identity, not environment variables.** The deploy gives only each credential's name. The agent fetches the values on its first request, with the token Runtime sends.
- **`MODEL_NAME` doesn't reach Runtime.** The deployed agent uses each version's own model, so working claims there needs OpenRouter credit.

## The architecture

```
  Handler's browser
        |
        v
  App on Lambda (FastAPI + the dashboard, Function URL)
    creates runs and rounds, records reviews and send backs,
    one at a time (the one row of work_slot), in Supabase
        |
        |  boto3 invoke_agent_runtime, a new session per request,
        |  one attempt: {"operation": "work_run", "run_id": 7}
        v
  AgentCore Runtime: runtime undercover_default_agent (V2, from a snapshot)
    runtime/main.py -> agent/entrypoint.py (BedrockAgentCoreApp)
      first request: secrets from AgentCore Identity
        (OPENROUTER_API_KEY, UNDERCOVER_API_KEY, DATABASE_URL on :6543)
      health | work_run | work_round | carry_round_on | resume_claim
      work on a registered async task; tells the app every minute
        |
        |  dispatcher -> up to 25 claim agents, one PostgresSaver each
        |  screen -> agent <-> tools -> check -> pay | wait | remember
        |
        +--> Supabase (the checkpoints, so a pause in one session
        |    resumes in another)
        +--> AgentCore Memory (saved when the claim is done)
        |
        |  tools and the payment, MCP signed with the runtime's role
        v
  AgentCore Gateway + Cedar Policy (forbid pay_claim over $1,000)
        |                          |
        v                          v
  App on Lambda               Context layer on Lambda
```

A sign-off or a send back is its own request, in a new session. That session loads the claim's thread from Supabase. For a sign-off it finishes and saves to memory. For a send back it reads the note and decides again.

On the laptop, `npm run dev` runs the same agent on :8080, and the app posts to its `/invocations` with the API key.

## What's still up on AWS

Everything Lab 2 deployed is still up:

- the app and the context layer on Lambda
- the Gateway with its targets and the Policy engine
- the credential providers, the Memory and the stack `AgentCore-undercover-default` with the runtime
- the CDK bootstrap

The app on Lambda still has `UNDERCOVER_AGENT_RUNTIME`. Runtime charges only while a session works, and the bootstrap's KMS key costs $1 a month.

To finish the swarm (Part 5), I need a new OpenRouter key in `.env`, then `agentcore deploy` again so Identity has it, and credit. Then I run Part 6, the teardown. Check the spend with `uv run monitor.py`.
