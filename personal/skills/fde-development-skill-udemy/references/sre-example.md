# The pattern for SRE and app support

## The mapping

| UnderCover                                    | SRE / app support                                                                                                                                                                    |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Claims queue                                  | Alerts, tickets and incidents                                                                                                                                                        |
| Claim agent decides approve, decline or refer | The triage agent groups duplicates, finds the likely cause, links the runbook, and proposes an action                                                                                |
| $1,000 sign-off limit                         | **An action-risk limit**: read-only diagnosis and restarting a pod in staging are allowed; a production rollback, a failover or a scale-down waits for on-call sign-off              |
| Cedar forbid on `pay_claim` > $1,000          | A Cedar forbid on `run_action` where `environment == "prod"` and `risk >= high`                                                                                                      |
| The handlers' answer key                      | Resolved past incidents: the real root cause and the fix                                                                                                                             |
| Cost of mistakes                              | A wrong rollback (downtime minutes × cost), a missed escalation (SLA breach), a needless page ($ of engineer time)                                                                   |
| Success criteria                              | % of alerts triaged without a person, root-cause accuracy, every prod change approved by a person                                                                                    |
| Context layer                                 | Runbooks, the service catalogue and owners, architecture docs, SLOs, escalation policy, past postmortems                                                                             |
| Memory per customer                           | Memory per service: past incidents and known flaky dependencies                                                                                                                      |
| Copilot                                       | **An on-call Copilot**: "What changed in payments in the last hour?", "Summarise the incident for handover", "Roll back checkout to the previous release" (with a confirmation card) |
| Memory per handler                            | Each engineer's services, and how they like updates                                                                                                                                  |
| Dispatch of 25 agents                         | A triage swarm working every open alert at once                                                                                                                                      |
| Durable pause and resume                      | An incident spanning shifts hands over with nothing lost                                                                                                                             |
| Improver and versions                         | Tune the triage instructions against replayed incidents, approved by an SRE lead                                                                                                     |

## The tools to give the agents

- **Read** (no limit):
  - get alert;
  - search logs, with a bounded time window and row cap;
  - query metrics;
  - recent deploys and changes;
  - service health;
  - who's on call.
- **Act** (limited, recorded, reversible first):
  - acknowledge;
  - annotate the incident;
  - open or update a ticket;
  - restart in non-prod.
- **Risky** (always `interrupt()` and a confirmation card built from records):
  - roll back a deploy;
  - fail over;
  - scale down;
  - change a feature flag in prod.

The backend enforces the risk policy (403), the Gateway's Cedar policy enforces it again, and the person signs.

## A spec outline to start from

1. **How incidents are handled today:** the queue, the people, and the pain.
2. **The pilot:** which services, which alert sources, and read-only first.
3. **Working the queue:** the triage states (`new → triaging → proposed → waiting_for_approval → resolved | escalated`).
4. **What the team needs to see:** each alert's steps and evidence, with the runbook section used.
5. **The success criteria:** set targets and agree them before any run.
6. **The rules:** the action-risk matrix, who may approve, and change freeze windows.
7. **The sources:** list the runbooks, the catalogue and the SLOs, each with an owner.
8. **Our records:** the incidents, the actions taken, and the approvals.
9. **Not for now:** autonomous production actions.

## The order to build in

Use the same 9 builds as in `build-sequence.md`:

1. A read-only triage pilot on past alerts.
2. The harness.
3. Durability.
4. A swarm, with replay evaluations against resolved incidents.
5. Versions and improvement.
6. Security, including a check for hidden instructions in log lines and ticket text, which attackers control.
7. A context layer of the runbooks.
8. Runtime, with approval for risky actions.
9. The on-call Copilot.

## Watch for

- **Log and ticket text is untrusted input.** Screen it for hidden instructions, the same as claim stories.
- **Cap log and metric queries** (time window, rows), or the model's context and the bill both explode.
- **Replays need frozen snapshots** of logs and metrics at the time of each incident, or the evaluations aren't repeatable.
- **The on-call Copilot acts with the engineer's own identity** (SSO token), so audit trails stay true.
