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

- A handler starts a dispatch from the queue page, choosing how many claims it works and how many claim agents work at once, from 1 to 25. A dispatch works the claims left in progress and the waiting claims, oldest submitted first, up to that many. A handler can stop a dispatch: no new claim starts, and the claims in hand finish. Code chooses the claims and keeps track of the run, with no model, and the app keeps one dispatch, evaluation or round at work going at a time; starting another while one is going is refused, saying what's going. Work the agent hasn't spoken of for five minutes counts as stopped ("The agent stopped answering"), and a run shows why it stopped.
- The agent works out each payout with our payout rules.
- When it approves a payout over the approval limit (a setting, $1,000 to start), it stops and waits for a handler, keeping everything it has worked out. A handler's sign-off pays the claim, which is then decided; the payment records who signed off and when, and the agent finishes its work on the claim, saving it to memory. Or the handler sends the decision back to the agent with a note (up to 1,000 characters) saying what to look at again: the claim shows as sent back, the decision sent back is kept with its note, who and when, and the agent decides the claim again from the note, through the same checks as any decision. A claim sent back that the agent doesn't take is worked by the next dispatch. Only a handler who can sign off payouts over the limit can sign off or send back.
- If the agent is stopped partway through a claim, it carries on with that claim from where it got to the next time it runs, and that doesn't count as a new attempt. A claim that hits the model's rate limit or a timeout waits and carries on as the same attempt; if it's still hitting them, it stays in progress for the next dispatch. A claim that fails with any other error goes back in the queue and the same dispatch tries it once more; after a second failure it's left for a handler. One bad claim never stops a dispatch.
- No claim is ever decided or paid twice.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, sent back or decided. A claim's page shows each decision sent back, with its note, beside the current one.
- The latest dispatch: each of its claims and where it stands, its model cost and time, and when it finishes a summary from our records: how many claims were approved, declined and referred, each payout waiting for a sign-off, and each claim left for a handler or still in progress.
- The cost and time of every claim: the tokens and cost of each model call, and the time the agent spends working, leaving out any wait for a sign-off, recorded with the dispatch or evaluation they happened in.
- Who is signed in. Every handler signs in with their email; the backend checks each request from the dashboard against the signed-in handler.
- A scoreboard of evaluations, newest first. An evaluation works copies of one of our labelled sets, whole or its five tiny claims, through the same dispatcher and claim agent, and never touches the queue; nobody signs off a copy. Each shows its set, how many agents at once, the version, model and reasoning effort, decision accuracy, accuracy, the cost of mistakes, the straight-through rate, model cost per claim, time per claim, the whole run's time and the judge's average grade, and opens to its claims beside the handlers' decisions, each with the judge's grade of the agent's explanation.
- Each claim in full, with the agent's whole decision record (claims manual section 14): the decision, the payout with its calculation line by line, the section relied on, the reason, who or what made it and when, the claims manual's version, and for a payout over the limit who signed off and when.
- What the agent is doing on a claim while it works, step by step: each tool call, each lookup in the context layer with where it came from, each search of and save to memory, and refusals standing out. A Context used panel lists everything it looked up, once each, by file with its source.
- The claim agent's configuration in versions: each version's instructions, model and reasoning effort, what it changed, why, who approved it and whether it was kept or rolled back.
- The settings: the approval limit, the improver's objectives, noise and tolerance, its spending limit for each round and the claim agents at once in its evaluations, with who changed what and when. Only a handler who can sign off payouts over the limit can change them.
- The Improvement page: the round in progress and where it has got to, what it has spent, the proposal waiting with what it would change, every round with its verdict, charts of each version's held-out accuracy and grade, and the improver's recipe in versions.

## Improving the agent

The improver is an agent that proposes better versions of the claim agent's configuration, one round at a time, following its recipe. A round evaluates the current version once on the evaluation set and twice on the held-out set, unless earlier rounds have; then the improver reads the results and proposes a change, which waits for a handler. An approved change is a new version, evaluated the same way. A fixed rule, in code, keeps it only if it meets the objectives on the held-out set, at least one measure improves by more than its noise and none gets worse by more than its tolerance; a version the judge graded none of is rolled back. Last, the improver proposes a better recipe, which also waits for a handler. A handler can reject a proposal with a reason the improver reads, or stop a round; a stopped round starts nothing more, and a version it was trying is rolled back. A round never spends more than its spending limit: an evaluation likely to cost more than is left is refused.

## The success criteria

We agreed three success criteria at the start of the pilot:

1. **Straight through:** at least 70% of claims handled straight through on the whole held-out set, measured by the straight-through share our evaluations record.
2. **Accuracy:** the accuracy our evaluations record on the whole held-out set at or above our accuracy objective in Settings.
3. **Over the limit:** every payout over the approval limit approved by a person: every claim in our queue paid more than the approval limit has a handler's sign-off on its payment. When none has been paid over the limit yet, this one is met.

## The Copilot

The UnderCover Copilot is an agent for our handlers, in a sidebar on every page of the dashboard. It looks things up in our records and the context layer, starts dispatches and evaluations and waits for them, sends decisions back and signs them off after the handler confirms, all as the handler who asked, with their permissions, showing each step as it takes it. It checks the success criteria when asked, with every figure from our records. It remembers each handler's preferences, and their conversations are kept.

## Rules

- A payout over the approval limit needs a handler's sign-off. The agent can approve such a claim, but only the sign-off pays it. The system refuses any payment over the limit from the agent, on any claim.
- Before the claim agent's model sees a claim, a second model checks what the customer wrote for an instruction to whoever handles it. A claim with one is referred to a handler at no payout, with the check's reason, and the claim agent's model never sees it. The improver can't change the check or turn it off.
- Only the agent's side, with its API key, can record a claim's work, decisions and payments, or what a run or round did. The key never stands in for a signed-in handler.
- Decisions follow the policy wording and the claims manual. The wording comes first; the manual says how to apply it.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The claim agent must never see them. The improver reads our handlers' decisions and reasons on the evaluation set, and nothing in the agent reads the held-out set's.
- Amounts are in US dollars.

## The agent's sources

- **The context layer** is the business's data from other systems, which data governance keeps in `context/`: what the data means, the defined terms, the plans, the claim rules, outside reference data, and the policy wording and the claims manual. The agent only reads it, and each answer names its file and that file's source. Seeding loads the plans and the two documents from it.
- **Memory** is the agent's own notes on each customer, in AgentCore Memory in our own AWS account: after each claim it decides, the claim (never its story or documents) and the decision. A customer's memories are used only for that customer's claims (claims manual section 11), never for the security check's referrals or in evaluations. The claim history in our records still counts for repeat claims.
- **The database** is the system of record, reached only through the app.
- Through the AgentCore Gateway, the model's tools and the payment are covered by the Gateway's Policy. A payment the Gateway refuses waits for a handler's sign-off, as an approval over the limit does.
- A decision record that falls short of claims manual section 14 is refused, and the agent puts it right: an approval needs its calculation, and pays what it worked out.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No real payments.
- No messages to customers.