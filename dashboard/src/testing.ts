import { vi } from "vitest";
import type { Claim, ClaimSummary, Decision, Run } from "./api";

export const summary: ClaimSummary = {
  claim_id: "CLM-1001",
  summary: "Flight home canceled",
  claim_type: "trip_delay",
  amount_claimed: 420,
  submitted_on: "2026-06-24",
  status: "decided",
  decision: "approve",
  payout: 420,
  paid_amount: 420,
  reason: "Delay of 14 hours, covered under section 3.",
  payment_refused: null,
  started_at: "2026-12-09T03:15:10+00:00",
  decided_at: "2026-12-09T03:16:22+00:00",
};

export function stubApi(routes: Record<string, unknown>) {
  const fetchMock = vi.fn((url: string) => {
    const body = routes[url];
    return Promise.resolve(
      body === undefined
        ? new Response("{}", { status: 404 })
        : new Response(JSON.stringify(body)),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const runClaim = {
  status: "decided" as const,
  decision: "approve",
  payout: 420,
  paid_amount: 420,
  cost: 0.0123,
  seconds: 42,
  started_at: "2026-12-08T10:00:05+00:00",
};

export const run: Run = {
  run_id: 1,
  kind: "dispatch",
  n: 3,
  dataset: null,
  tiny: false,
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  status: "running",
  stopped_why: null,
  started_at: "2026-12-08T10:00:00+00:00",
  finished_at: null,
  cost: 0.0456,
  seconds: 125,
  summary: null,
  claims: [
    { ...runClaim, claim_id: "CLM-1001" },
    {
      ...runClaim,
      claim_id: "CLM-1002",
      status: "in_progress",
      decision: null,
      payout: null,
      paid_amount: null,
    },
    {
      ...runClaim,
      claim_id: "CLM-1003",
      status: "waiting",
      decision: null,
      payout: null,
      paid_amount: null,
      cost: 0,
      seconds: 0,
    },
    {
      ...runClaim,
      claim_id: "CLM-1004",
      status: "needs_handler",
      decision: null,
      payout: null,
      paid_amount: null,
    },
  ],
};

export const decision: Decision = {
  decision: "approve",
  payout: 420,
  reason: "Covered by trip delay.",
  policy_section: "3. Trip Delay",
  decided_at: "2026-12-03T10:00:00+00:00",
  signed_off_by: null,
  signed_off_at: null,
  paid_amount: 420,
  paid_at: "2026-12-03T10:00:00+00:00",
  payment_refused: null,
  calculation: null,
  decided_by: "The UnderCover Agent, version 1",
  manual_version: "2026.2",
};

export const claim: Claim = {
  claim_id: "CLM-1001",
  policy_id: "POL-2001",
  customer_id: "CUS-3001",
  claim_type: "trip_delay",
  submitted_on: "2026-06-24",
  incident_date: "2026-06-18",
  incident_location: "Rome, Italy",
  summary: "Flight home canceled",
  story: "My flight home from Rome was canceled.",
  items: [
    { description: "Airport hotel", category: "accommodation", amount: 245 },
  ],
  amount_claimed: 420,
  documents: [
    { name: "Hotel receipt", type: "receipt", content: "One night." },
  ],
  status: "decided",
  evaluation_id: null,
  decision,
  sent_back: [],
  steps: [],
};
