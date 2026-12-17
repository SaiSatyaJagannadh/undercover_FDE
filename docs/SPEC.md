# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history, and the sections of the policy wording and the claims manual it needs
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy

Our goal is to handle claims straight through, as accurately as our handlers do.

## Working the queue

- A handler starts a dispatch from the queue page, choosing how many claim agents work at once, from 1 to 25. A dispatch works every claim left in progress and every waiting claim, oldest submitted first. Code chooses the claims and keeps track of the run, with no model, and only one dispatch or evaluation runs at a time.
- The agent works out each payout with our payout rules.
- When it approves a payout over the limit, it stops and waits for a handler, keeping everything it has worked out. As soon as a handler signs off, it picks the claim back up and pays it. Between the sign-off and the payment the claim shows as in progress. If the agent isn't running at that moment, it picks the claim up the next time it runs. The payment records who signed off and when. For now a handler can only sign off.
- If the agent is stopped partway through a claim, it carries on with that claim from where it got to the next time it runs, and that doesn't count as a new attempt. A claim that hits the model's rate limit or a timeout waits and carries on as the same attempt; if it's still hitting them, it stays in progress for the next dispatch. A claim that fails with any other error goes back in the queue and the same dispatch tries it once more; after a second failure it's left for a handler. One bad claim never stops a dispatch.
- No claim is ever decided or paid twice.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off or decided.
- The latest dispatch: each of its claims and where it stands, its model cost and time, and when it finishes a summary from our records: how many claims were approved, declined and referred, each payout waiting for a sign-off, and each claim left for a handler or still in progress.
- The cost and time of every claim: the tokens and cost of each model call, and the time the agent spends working, leaving out any wait for a sign-off, recorded with the dispatch or evaluation they happened in.
- A scoreboard of evaluations, newest first. An evaluation works copies of one of our labelled sets, whole or its five tiny claims, through the same dispatcher and claim agent, and never touches the queue; nobody signs off a copy. Each shows its set, how many agents at once, the model and reasoning effort, decision accuracy, accuracy, the cost of mistakes, the straight-through rate, model cost per claim, time per claim and the whole run's time, and opens to its claims beside the handlers' decisions.
- Each claim in full, with the agent's decision and its reasons.
- What the agent is doing on a claim while it works, step by step.
- The claim agent's instructions, read only.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording and the claims manual. The wording comes first; the manual says how to apply it.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.