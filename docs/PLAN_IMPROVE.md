# Plan: the improver, the judge, versions and sign-in (docs/IMPROVE.md)

SIDENOTE: For consistency with the course, please read `labs/week2day5.ipynb` and build the judge, the configuration's versions and the improver in the same style as the lab. Where the lab and this brief differ, follow the brief.

This plan is ticked off here. Each phase ships with tests on stub models and a stub judge, ticks STATUS.md, and commits through the pre-commit hook.

## Phase 1: Sign-in
- Seed handler emails; Marcus and Priya get `can_approve_over_limit: false` in `data/handlers.json`.
- `backend/auth.py`: `PyJWKClient` on `VITE_SUPABASE_URL/auth/v1/.well-known/jwks.json`, audience `authenticated`, finds the handler by email. A `Handler` dependency goes on `start_dispatch`, `start_evaluation` and `sign_off_claim`, and later on every new handler action. `sign_off_claim` drops `handler_id`.
- Dashboard: `@supabase/supabase-js` with `signInWithPassword`, a sign-in page, the header showing who is signed in plus a Sign out button, and the token sent on every action. SignOffForm uses the signed-in handler.
- e2e: an Auth stand-in that signs tokens with its own key, serves JWKS and answers CORS. Every spec signs in.
- [x] Every handler action is refused (401) without a valid token. A sign-off over the limit is refused (403) for Marcus. All the existing tests and e2e specs pass signed in.

## Phase 2: Configuration versions and Settings
- Tables: `config_versions` (instructions, model, effort, reason, proposed_by, approved_by, at), `recipes`, `settings` (with a change log), `models.json` in `data/`. Seeding makes version 1 of each (Luna at low; recipe from `backend/instructions/recipe.md`). Runs record `version`.
- The service builds the claim agent from the run's version. Without a model it records `default`, never `none`. `MODEL_NAME` makes that model the only one allowed, at price 0.
- The approval limit moves from `company.json` into settings, so a new limit applies to the next decision.
- Pages: Configuration (replaces Instructions: current version, all versions with held-out scores, a `difflib` diff) and Settings (read by all, edited by senior handlers, each change confirmed in a dialog). The light, dark or system appearance is kept in localStorage via a `data-theme` attribute.
- [x] A dispatch and an evaluation record their version. A settings change is refused for Marcus and logged for Dana. The new limit applies to the next decision. The fetch the claim agent uses for its version holds no scores.

## Phase 3: The judge
- Seed `reason` and `reference` into `handler_decisions` from `data/evals/`.
- `backend/judge.py`: Jev through `openrouter`'s Decisions endpoint, the lab's three questions, `server_url` read once from the environment, a 10-second timeout, no retries, claims graded in parallel inside `finish_run`. An undecided claim gets F with no call; a failed call is shown as not graded. The judge's cost is stored with the evaluation.
- The scoreboard gains an average grade column. An evaluation's page shows each claim's grade, its letter and the yes/no checks.
- [x] The letter is the most likely level, an undecided claim is graded F, and an ungraded claim is left out of the average, all tested with a stub. `finish_run` stays under 20 seconds.

## Phase 4: Rounds in the backend
- Tables: `rounds` (recipe version, settings snapshot, version tried, reason, before and after scores, verdict and why, approvals, cost, stage, thread id). Proposals and decisions are recorded per round.
- `backend/improve.py`: version scores (only whole-set evaluations from rounds), `compare`/`keep_or_roll_back` as in the lab, plus "no grade means rolled back". The spending estimate and the limit check. The improver's view: eval-set misses and the 5 least-well-explained right claims, with no held-out data except scores.
- Routes: start a round, stop it, approve, reject, the round list and details, all senior-only. A stopped round refuses further writes.
- [x] Every "What done looks like" rule test listed for kept/rolled back, scores, the view, the limit and stop/settings snapshot passes.

## Phase 5: The improver agent and its page
- `agent/improver.py`: `create_agent` on Luna at medium with `parallel_tool_calls=False`, a model-call cap, and `HumanInTheLoopMiddleware` on its own `PostgresSaver` with sync durability. A new thread per round, one Langfuse session per round, and the four tools from the lab through `agent/improver_api.py`.
- The service: round start, approve and reject, the first evaluations, then `run_evaluation` through the dispatcher in a fresh `contextvars.Context`, under the one-run lock. Out-of-allowed proposals bounce back to the improver. A restart resumes a waiting round.
- Improvement page: the live stage (evaluations n of 3, working, waiting, verdict, recipe waiting, finished or stopped), the proposal diff with model and effort before and after, approve or reject with a reason, rounds newest first, an SVG chart of held-out accuracy and grade, and the recipe versions.
- [x] Rejected reason reaches the improver; approval refused while a dispatch runs, nothing recorded; e2e approves a proposal played out via the API; the claim agent's client still can't reach scores (existing test kept).

## Phase 6: Enterprise look, docs, live runs
- A shared page header, spacing, active nav, right-aligned numbers with units, status chips, consistent buttons, an in-app confirm dialog, and loading, empty and error states, all to BRAND.md in light and dark.
- Update SPEC, TECH_STACK, PROCESS, CODE_STANDARDS (rules 7 and 13), STATUS and `data/README.md`.
- Live checks (after one reseed, on Luna): two rounds as Dana (reject, then approve), version 1's held-out spread against the noise, Langfuse sessions, an N=25 dispatch, the Marcus refusals and Dana's sign-off. Screenshots of every page in both modes go to one designer-review subagent, then fixes. Spend is reported (target under $1).
- [ ] `npm run check` is green with `.env` moved away, and every live check is reported.

Prerequisite from the lab's last section: Supabase users, three `.env` lines (`VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`, `HANDLER_PASSWORD`) and an OpenRouter credit limit.
