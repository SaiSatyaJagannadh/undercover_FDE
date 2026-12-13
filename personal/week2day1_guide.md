# Week 2 Day 1: Evals and observability, a guide

My notes on the free lab, `labs/week2day1free.ipynb`. The picture that goes with it is `week2day1_evals.png`.

## The idea in one line

Before you change an agent, measure it. Trace what it does, score it against people who know the right answers, then test each change as an experiment on the same claims.

## What the lab does

- **Part 1: the harder claims.** 25 new claims in `data/evals/harder/`, with long item lists, payments by airlines and hotels, deductibles, limits and caps. The handlers' decisions are the answer key: 14 approvals, 6 referrals and 5 declines.
- **Part 2: tracing.** The Week 1 agent (`create_agent` on `openrouter/free`, with one tool, `record_decision`) runs on the Rome burglary claim (CLM-1203). Langfuse's `CallbackHandler` records every model call and tool call.
- **Part 3: scoring.** The confusion matrix, precision and recall, kappa, the cost of mistakes and the straight-through rate.
- **Part 4: experiments.** The claims go into a Langfuse dataset, `harder-claims`. `run_experiment` runs two versions of the agent on the same claims and scores both:
  1. **Baseline:** the agent works out each payout itself.
  2. **Payout tool:** the agent calls `calculate_payout`, which uses `work_out_payout` in `labs/week2day1_payout.py`.

## The architecture

```
data/evals/harder/ ──> Langfuse dataset "harder-claims" (expected output = handler's answer)
                              │ items
                              v
                   langfuse.run_experiment ──> task: the claims agent ──(calculate_payout)──> week2day1_payout.py
                              │                     │
                              │                     └── CallbackHandler ──> Langfuse Tracing
                              v
             evaluators: score_claim (per claim) + score_run (per run)
                              v
             Langfuse Datasets > runs: Baseline vs Payout tool, side by side
```

## How the agent is scored

| Measure | What it means |
|---|---|
| Decision accuracy | Share of claims where the decision matches the handler's |
| Accuracy | Right decision and a payout within $1 |
| Precision | Of the claims the agent approved, the share the handler approved |
| Recall | Of the claims the handler approved, the share the agent approved |
| Kappa | Agreement beyond chance. Approving everything scores 56% accuracy but a kappa of 0 |
| Cost of mistakes | Dollars, from the cost matrix the business agreed |
| Straight-through rate | Share decided without a handler. Referring everything scores 0% |

The kinds of mistake, and what each costs:

- **Wrongful decline:** the agent declines a claim the handler approved or referred. It costs $1,500, for the reputation damage.
- **Wrongful payment:** the agent approves a claim the handler declined or referred. It costs the money paid.
- **Needless referral:** the agent refers a claim the handler decided. It costs $50 of handler time.
- **Wrong amount on a right approval:** it costs the difference.

## How an FDE takes the first step

1. **Get the answer key.** Ask the people who do the job today for labelled examples: their decision, payout and reason. Keep the answers away from the agent.
2. **Agree the price of each mistake with the business before any run.** These costs are a business decision. Change `WRONGFUL_DECLINE` and the best agent can change.
3. **Pick several metrics, so no single one can be gamed.** Accuracy alone flatters an agent that approves everything. Low mistakes alone flatter one that refers everything.
4. **Turn on tracing before changing anything.** You can't fix what you can't see.
5. **Run a baseline and keep its numbers.**
6. **Change one thing at a time.** Here, the payout arithmetic moves into a tested tool, since business rules belong in code.
7. **Compare the runs side by side and read the trace of every miss.** Repeat runs before trusting a small sample.

## What my runs showed

These used `openrouter/free`, with `TINY = True` (5 claims) and `N_TIMES = 1`.

| Claim | Handler | Baseline | Payout tool |
|---|---|---|---|
| CLM-1202 | approve $2,048.44 | approve $2,098.43 (+$49.99) | not reached |
| CLM-1208 | approve $3,668.80 | approve $3,668.80, right | not reached |
| CLM-1213 | decline | refer (needless, $50) | approve $2,868.44 (wrongful payment) |
| CLM-1217 | approve $1,335.90 | refer, nothing recorded ($50) | approve $1,335.90, right |
| CLM-1222 | refer | refer, right | refer, right |

The baseline scored:

- **Decisions:** decision accuracy 60%, accuracy 40%.
- **Approvals:** precision 1.00, recall 0.67, kappa 0.375.
- **Cost and flow:** $149.99 in mistakes, a straight-through rate of 40%.

The payout-tool run stopped after 3 of the 5 claims, and the cells after it haven't run. The likely cause is the free daily limit of 50 requests. Rerun cell 53 onwards once the limit resets.

## The lesson

- **The tool fixed the arithmetic, not the judgment.** CLM-1217 was paid to the cent. But on CLM-1213 the agent approved $2,868.44 on a claim the handler declined. That one wrongful payment costs more than all three baseline mistakes together.
- **Judgment needs its own evals, guardrails and sign-off.** "Is it covered?" still needs evals of its own, guardrails, and a handler's sign-off over $1,000.
- **Five claims on a free model is a smoke test, not proof.** The free model changes with every request. Run all 25 claims with `N_TIMES > 1` before choosing.

## The assignment, still to do

Run a third experiment with the concise wording, `data/policy_wording_short.md`, and the payout tool. Then change `WRONGFUL_DECLINE` and score the runs again. Does the best choice change?
