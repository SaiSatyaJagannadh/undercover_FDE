# Week 2 Day 5: Self-improvement

The lecture covered self-improvement and RSI (recursive self-improvement). The day's work was the free lab, `labs/week2day5free.ipynb`, the setup for the product, and the plan for the IMPROVE build.

## What we did

1. **Fixed the notebook kernel.** VS Code had picked the conda `base (Python 3.11.7)` kernel, which failed with `spawn Unknown system error -86`. That error is macOS's "Bad CPU type": the conda Python is an Intel build, and this Mac has an Apple chip. We switched to the project's `.venv` kernel (Python 3.12.12, built for this chip).
2. **Ran the free lab.** Everything ran on `openrouter/free`, so it spent $0.00. The lab ran with `TINY = True`, so each set held one claim: CLM-1020 for the evaluation set and CLM-1106 for the held-out set.
   - **Part 1, the judge.** A free model graded each rationale against the handler's reason, using F, C, B and A for 0 to 3. Its test grades looked sensible: the handler's own reason got a B, another claim's reason an F and a vague reason a C.
   - **Part 2, version 1.** It scored 0 accuracy. On CLM-1020, a monkey that stole prescription sunglasses, the agent referred the claim because it expected a police report. The handler approved it for $240.
   - **Part 3, round 1.** The improver added a rule: loss caused by a wild animal counts as accidental loss, not theft, and needs no police report. After approval, version 2 scored 1.0 accuracy and a 1.0 grade on both sets, so it was **kept**.
   - **Part 4, improving the recipe.** The improver proposed recipe version 2, and round 2 followed it. The rounds ended with version 2 still current.
3. **Set up for the product.** We created the three handlers in Supabase Auth and turned sign-ups off. We added `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` and `HANDLER_PASSWORD` to `.env`. The check cell showed all three handlers can sign in and that Supabase signs sign-ins with ES256. The last step was the credit limit on the OpenRouter key.
4. **Copied the brief** `labs/week2day5_product_IMPROVE.md` to `docs/IMPROVE.md` **and planned the build** in six phases: sign-in, versions and settings, the judge, rounds in the backend, the improver and its page, then the look of the dashboard, the docs and the live runs. Nothing is built yet.

## The lab's architecture

```
                    recipe (versioned, improvable)
                              |
                              v
  +-------------------------------------------------------+
  | Improver: create_agent + HumanInTheLoopMiddleware      |
  |   tools: read_results  propose_change*                 |
  |          run_evaluation  propose_recipe*               |
  |   (* pauses for a human to approve or reject)          |
  +-------------------------------------------------------+
        | reads                       | runs
        v                             v
  scoreboard, mistakes        dispatcher (LangGraph, Send per claim)
  on the evaluation set,           |
  held-out scores only             v
                              claim agents (one config version)
                                   |
                                   v
                              score_table: code checks + judge grade
                                   |
                                   v
                     keep_or_roll_back (code, not a model):
                     meets the objectives, at least one score better
                     than the noise, none worse than the tolerance
```

Key ideas:

- **The configuration** (instructions, model, reasoning effort) is kept in versions, and every change makes a new one.
- **The judge with a reference answer**: it grades the agent's rationale against the handler's reason, and also checks whether the agent gave the same grounds and the same section. (The free lab uses a free model; the full lab uses Jev.)
- **Two sets**: the improver learns from the evaluation set. The held-out set decides whether a change is kept, and the improver only ever sees its scores. This guards against overfitting.
- **Noise and tolerance**: the lab runs the held-out set twice to see how much the scores move with no change at all.
- **The business owns the guardrails**: the objectives, noise, tolerance, budget and the models allowed live in code the improver can't change.
- **RSI on a small scale**: the recipe's last step is to improve the recipe.

## Where it goes in the product (planned, docs/IMPROVE.md)

```
 Dashboard (React)  --sign in-->  Supabase Auth (email + password, ES256 JWT)
     | token on every action
     v
 Backend (FastAPI)
   - checks the JWT with JWKS (PyJWT) and finds the handler by email
   - config_versions, recipes, settings, rounds tables
   - backend/judge.py: Jev through OpenRouter Decisions, run in finish_run
   - keep or roll back by the rule; the spending limit for each round
     | starts rounds, approvals and rejections
     v
 Agent service
   - agent/improver.py: create_agent, HITL, its own PostgresSaver
   - agent/improver_api.py: the improver's own client (scores and decisions)
   - dispatcher + claim agents built from the run's version
```

New pages: Sign in, Configuration (replacing Instructions), Improvement and Settings. The whole dashboard gets an enterprise-style tidy-up. Only a handler who can sign off over the limit (Dana) can run rounds, approve proposals or change settings; Marcus and Priya can only look.
