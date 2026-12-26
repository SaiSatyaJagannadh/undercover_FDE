# Week 3 Day 3: The enterprise context layer

The lecture covered the enterprise context layer and integrations. The day's work was the lab, `labs/week3day3.ipynb`, and the CONTEXT build from `docs/CONTEXT.md`. The lab ran mostly on AWS, and the agent ran on `openrouter/free`, so the model spent $0.00.

## What we did

1. **Fixed the lab's two errors.**
   - **The kernel couldn't find `uv`.** VS Code started the kernel without `~/.local/bin` on its PATH. The app's zip came out at 0.3 MB with no Python packages, and the health check got an error page instead of JSON. The imports cell now adds that folder to the PATH and prints which `uv` and `node` it found. Week 3 Day 2's Lab 2 had the same problem and the same fix.
   - **AWS refused the Cedar policies.** AWS now checks each new policy and refuses it if it finds anything. The two policies that permit every tool on a target are broad on purpose, so both were refused (`CREATE_FAILED`, "Overly Permissive"). With no policy active, the Gateway in ENFORCE mode listed no tools. The policy cell now creates policies with `validationMode="IGNORE_ALL_FINDINGS"`, and first deletes any policy that failed on an earlier run.
   - **A field name.** The record_decision cell said `section=`. Our build calls the field `policy_section`.
2. **Planned and built CONTEXT** in five phases (`docs/PLAN_CONTEXT.md`), each committed and pushed:
   - **Phase 1, the Gateway route.** With `UNDERCOVER_GATEWAY_URL` set, the model's tools and the payment go through the AgentCore Gateway, signed for AWS. Without it, they go straight to the app. The model no longer passes claim, policy or customer ids; the agent fills them in from the run's config.
   - **Phase 2, the context layer.** `context/server.py` is an MCP server of data governance's seven files, with seven read-only tools. Every answer names its file, its source system, its owner and when it was reviewed. Seeding now loads the plans and the two documents from these files.
   - **Phase 3, a complete decision record** (claims manual section 14). An approval needs a payout calculation, and it must record exactly that amount. A record missing a reason, a section or who made the decision is refused with a 422 that names section 14.
   - **Phase 4, memory.** With `UNDERCOVER_MEMORY_ID` set, the agent saves each decided claim to AgentCore Memory. It saves the claim's summary, never the story or the documents. It can search only the current customer's memories.
   - **Phase 5, the claim page.** Each step shows its kind, refusals stand out in red, and "Context used" groups the lookups by file. The decision panel shows the calculation line by line, who decided and the manual's version.
   - `npm run check` passed: 195 Python tests, 49 dashboard tests and 10 end-to-end tests.
3. **Ran the lab through Part 5 on AWS**, stopping before the teardown:
   - **Part 1.** The new app went to Lambda as a 21 MB zip. The health check said `{'status': 'ok'}`, and the agent's API lists six operations.
   - **Part 2.** The context layer went to Lambda. Without a signature it says 403, and with one it says 200.
   - **Part 3.** The Gateway has two targets, `undercover-app` and `undercover-context`, and three Cedar policies that are all ACTIVE.
     - Through the Gateway, `lookup_term`, `read_section` and `search_reference_data` each answered with their source.
     - **The Policy refused a $4,800 payment** before it reached the app.
     - **The app refused a referral that paid $243** under section 14.
   - **Part 4.** The Memory is ACTIVE, with two strategies: a summary of each claim and facts about each customer.
   - **Part 5, Oliver Grant (CUS-3005).**
     - **CLM-1005:** a giraffe ate his passport. It was approved for $243 and paid through the Gateway. The Memory then held 5 records about him, including a summary of the claim and its items as facts. A search under another customer (CUS-3001) found nothing.
     - **CLM-1006:** the coconut claim. It **stopped on the free model's daily limit** (429, 50 requests a day), so it is still in progress. Run it again after 00:00 UTC.

## What I learned

- **Two layers say no, and they guard different things.** The Gateway's Cedar Policy guards what the agent *does*: it refuses a payment over $1,000. The app's own check guards what the agent *writes*: it refuses a decision record that section 14 wouldn't accept. Both refuse before anything changes.
- **The free model needed the section 14 check on day one.** On CLM-1005 and CLM-1006, it first tried to approve without working out the payout. It was refused, worked the payout out, and recorded it again.
- **The context layer is the business's own files with their owners.** Each lookup on the claim page says it came from `claims_manual.md`, owned by the head of claims operations and reviewed on 2026-09-01. A handler can see what the decision rested on.
- **Memory is extracted in the background.** AgentCore turns the two saved events into memories a minute or two later. The agent decides for itself whether to search them.
- **A finding.** The lock that stops two runs working one claim only works inside one process. When two processes worked CLM-1005 together (the lab and the notebook open in VS Code), they shared one thread and the claim was saved to memory twice.

## The architecture

```
  Handler's browser
        |
        v
  App on Lambda (FastAPI + the dashboard, behind a Function URL)
        |  Supabase Postgres: claims, decisions with their calculation,
        |  steps with their kind, documents and payout rules
        |
        |  the agent's own records (steps, work, usage) with the API key
        |
  The UnderCover Agent (LangGraph, on my laptop for now)
    screen -> agent <-> tools -> remember -> check -> pay / wait for sign-off
        |                           |
        |                           +--> AgentCore Memory
        |                                  events under (customer, claim);
        |                                  Semantic: /customers/{id}/facts/
        |                                  Summary:  /customers/{id}/claims/{claim}/
        |                                  search only under the claim's customer
        |
        |  tools and the payment, MCP signed with SigV4
        v
  AgentCore Gateway
    Cedar Policy (ENFORCE): permit each target's tools;
    forbid pay_claim over $1,000
        |                                   |
        | target undercover-app             | target undercover-context
        | (OpenAPI, the API key from        | (MCP, invoked with the
        |  a credential provider)           |  Gateway's IAM role)
        v                                   v
  App on Lambda                        Context layer on Lambda
    get_claim, get_policy,               lookup_term, describe_fields,
    get_claim_history,                   get_plan, get_claim_rules,
    calculate_payout,                    search_reference_data,
    record_decision (section 14),        search_documents, read_section
    pay_claim                            every answer names its file,
                                         source, owner and review date
```

Without `UNDERCOVER_GATEWAY_URL`, the same tools go straight to the app over HTTP and to the context layer on `localhost:8006`, which `npm run dev` starts. Without `UNDERCOVER_MEMORY_ID`, the agent has no memory tool and saves nothing. The tests use stand-ins for the Gateway and the Memory, and never call AWS or a model.

## What's still up on AWS

The lab's Part 6, the teardown, hasn't run. The app and the context layer stay on Lambda for Day 4, and cost nothing while nobody calls them. The Gateway, its Policy engine, the credential provider and the Memory are still up, and Part 6 deletes them. `.env` still has `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_MEMORY_ID`, which Part 6 also removes. Check the spend with `uv run monitor.py`.
