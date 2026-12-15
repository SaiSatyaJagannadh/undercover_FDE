import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Claim, ClaimSummary, Decision, Policy, Run } from "./api";

const summary: ClaimSummary = {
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
  started_at: "2026-12-09T03:15:10+00:00",
  decided_at: "2026-12-09T03:16:22+00:00",
};

const decision: Decision = {
  decision: "approve",
  payout: 420,
  reason: "Covered by trip delay.",
  policy_section: "3. Trip Delay",
  decided_at: "2026-12-03T10:00:00+00:00",
  signed_off_by: null,
  signed_off_at: null,
  paid_amount: 420,
  paid_at: "2026-12-03T10:00:00+00:00",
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
  decision,
  steps: [],
};

const policy: Policy = {
  policy_id: "POL-2001",
  plan: "premium",
  add_ons: [],
  purchased_on: "2026-04-22",
  trip: {
    destination: "Rome, Italy",
    departs_on: "2026-06-10",
    returns_on: "2026-06-18",
    trip_cost: 3100,
  },
  travelers: ["Maya Patel"],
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

beforeEach(() => {
  window.location.hash = "";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the queue", async () => {
  stubApi({ "/api/claims": [summary] });
  render(<App />);
  expect(await screen.findByText("Flight home canceled")).toBeDefined();
  expect(screen.getByText("Decided")).toBeDefined();
  expect(screen.getAllByText("$420.00")).toHaveLength(2);
});

it("says when the queue cannot be loaded", async () => {
  stubApi({});
  render(<App />);
  expect(
    await screen.findByText("The claims could not be loaded."),
  ).toBeDefined();
});

it("shows a claim in full", async () => {
  stubApi({ "/api/claims/CLM-1001": claim, "/api/policies/POL-2001": policy });
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(await screen.findByText(claim.story)).toBeDefined();
  expect(screen.getByText("Covered by trip delay.")).toBeDefined();
  expect(screen.getByText("Hotel receipt")).toBeDefined();
  expect(await screen.findByText("Maya Patel")).toBeDefined();
});

it("opens a claim when the hash changes", async () => {
  stubApi({ "/api/claims": [summary] });
  render(<App />);
  await screen.findByText("Flight home canceled");
  window.location.hash = "#/claims/CLM-1001";
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  expect(
    await screen.findByText("Claim CLM-1001 could not be loaded."),
  ).toBeDefined();
});

const waiting: Claim = {
  ...claim,
  status: "waiting_for_signoff",
  decision: {
    ...decision,
    payout: 1250,
    paid_amount: null,
    paid_at: null,
  },
};

const handlers = [
  {
    handler_id: "HND-01",
    name: "Dana Whitfield",
    role: "Senior",
    can_approve_over_limit: true,
  },
  {
    handler_id: "HND-02",
    name: "Marcus Oyelaran",
    role: "Handler",
    can_approve_over_limit: true,
  },
];

it("signs off an approval over the limit", async () => {
  const routes: Record<string, unknown> = {
    "/api/claims/CLM-1001": waiting,
    "/api/handlers": handlers,
    "/api/claims/CLM-1001/sign-off": { status: "paid" },
  };
  const fetchMock = stubApi(routes);
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(
    await screen.findByText("Waiting for sign-off", { selector: "h3" }),
  ).toBeDefined();
  fireEvent.change(await screen.findByRole("combobox"), {
    target: { value: "HND-02" },
  });
  routes["/api/claims/CLM-1001"] = {
    ...claim,
    decision: {
      ...decision,
      payout: 1250,
      paid_amount: 1250,
      signed_off_by: "HND-02",
      signed_off_at: "2026-12-15T03:15:00+00:00",
    },
  };
  fireEvent.click(screen.getByRole("button", { name: "Approve and sign off" }));
  expect(await screen.findByText(/Signed off by HND-02/)).toBeDefined();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/claims/CLM-1001/sign-off",
    expect.objectContaining({ body: JSON.stringify({ handler_id: "HND-02" }) }),
  );
});

it("says when a sign-off is refused", async () => {
  stubApi({ "/api/claims/CLM-1001": waiting, "/api/handlers": handlers });
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Approve and sign off" }),
  );
  expect(await screen.findByRole("alert")).toBeDefined();
});

it("shows the agent's steps as they arrive", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const routes: Record<string, unknown> = {
    "/api/claims/CLM-1001": {
      ...claim,
      status: "in_progress",
      decision: null,
      steps: [{ at: "1", text: "get_claim(claim_id=CLM-1001)" }],
    },
  };
  stubApi(routes);
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(await screen.findByText("The agent is working.")).toBeDefined();
  routes["/api/claims/CLM-1001"] = {
    ...claim,
    steps: [
      { at: "1", text: "get_claim(claim_id=CLM-1001)" },
      { at: "2", text: "get_policy(policy_id=POL-2001)" },
    ],
  };
  await vi.advanceTimersByTimeAsync(2000);
  expect(
    await screen.findByText("get_policy(policy_id=POL-2001)"),
  ).toBeDefined();
  vi.useRealTimers();
});

it("shows the instructions", async () => {
  stubApi({
    "/api/instructions": {
      queue: "You run the queue.",
      claim: "You are a claims handler.",
    },
  });
  window.location.hash = "#/instructions";
  render(<App />);
  expect(await screen.findByText("You run the queue.")).toBeDefined();
  expect(screen.getByText("You are a claims handler.")).toBeDefined();
});

const run: Run = {
  run_id: 1,
  cap: 5,
  started_at: "2026-12-08T10:00:00+00:00",
  finished_at: null,
  summary: null,
  todos: [
    {
      claim_id: "CLM-1001",
      text: "Decide the delay claim",
      status: "completed",
    },
    {
      claim_id: "CLM-1002",
      text: "Decide the bag claim",
      status: "in_progress",
    },
    {
      claim_id: "CLM-1003",
      text: "Decide the medical claim",
      status: "pending",
    },
    {
      claim_id: "CLM-1004",
      text: "Decide the late bag claim",
      status: "left_for_handler",
    },
  ],
};

it("shows the agent's to-do list on the queue", async () => {
  stubApi({ "/api/claims": [summary], "/api/runs/latest": run });
  render(<App />);
  expect(await screen.findByText("Decide the bag claim")).toBeDefined();
  expect(screen.getByText("Done")).toBeDefined();
  expect(screen.getByText("To do")).toBeDefined();
  expect(screen.getAllByText("In progress")).toHaveLength(1);
  expect(screen.getAllByText("Left for a handler")).toHaveLength(2);
  expect(screen.getByText(/Working: 3 of 4 started/)).toBeDefined();
});

it("shows a finished run's summary", async () => {
  stubApi({
    "/api/claims": [{ ...summary, status: "needs_handler" }],
    "/api/runs/latest": {
      ...run,
      todos: [],
      finished_at: "2026-12-08T10:05:00+00:00",
      summary: "Four claims worked.",
    },
  });
  render(<App />);
  expect(await screen.findByText("Four claims worked.")).toBeDefined();
  expect(screen.getByText(/Finished/)).toBeDefined();
  expect(screen.getByText("The agent is planning its work.")).toBeDefined();
  expect(screen.getAllByText("Left for a handler")).toHaveLength(2);
});

it("shows no to-do list before the first run", async () => {
  stubApi({ "/api/claims": [summary], "/api/runs/latest": null });
  render(<App />);
  await screen.findByText("Flight home canceled");
  expect(screen.queryByText("The agent's to-do list")).toBeNull();
});

it("shows the sections the agent read", async () => {
  stubApi({
    "/api/claims/CLM-1001": {
      ...claim,
      steps: [
        { at: "1", text: "get_claim(claim_id=CLM-1001)" },
        { at: "2", text: "Read the claims manual, section 7" },
        { at: "3", text: "Read the claims manual, section 7" },
      ],
    },
  });
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(await screen.findByText("What the agent read")).toBeDefined();
  expect(screen.getByText("the claims manual, section 7")).toBeDefined();
});

function tile(name: string) {
  const label = screen.getByText(name, { selector: ".tile-label" });
  return label.parentElement?.textContent;
}

it("shows the overview of the queue", async () => {
  stubApi({
    "/api/claims": [
      summary,
      {
        ...summary,
        claim_id: "CLM-1002",
        status: "waiting",
        decision: null,
        payout: null,
        paid_amount: null,
      },
      {
        ...summary,
        claim_id: "CLM-1003",
        decision: "decline",
        payout: 0,
        paid_amount: null,
      },
      {
        ...summary,
        claim_id: "CLM-1004",
        status: "waiting_for_signoff",
        payout: 1250,
        paid_amount: null,
      },
    ],
    "/api/runs/latest": null,
  });
  render(<App />);
  expect(await screen.findByText("The agent is idle")).toBeDefined();
  expect(screen.getByText(/No runs yet/)).toBeDefined();
  expect(tile("New claims")).toContain("1");
  expect(tile("Worked by the agent")).toContain("3of 4 claims");
  expect(tile("Approved")).toContain("$420.00 paid");
  expect(tile("Rejected")).toContain("1");
  expect(tile("Waiting for sign-off")).toContain("$1,250.00 to release");
});

it("says what the agent is working on", async () => {
  stubApi({
    "/api/claims": [
      {
        ...summary,
        claim_id: "CLM-1002",
        status: "in_progress",
        decision: null,
      },
    ],
    "/api/runs/latest": run,
  });
  render(<App />);
  expect(await screen.findByText(/The agent is working/)).toBeDefined();
  expect(screen.getByRole("status").textContent).toContain(
    "The agent is working on CLM-1002",
  );
  expect(screen.getByText("2 of 4 claims done in this run")).toBeDefined();
});

it("says when the last run finished", async () => {
  stubApi({
    "/api/claims": [summary],
    "/api/runs/latest": { ...run, finished_at: "2026-12-09T03:16:16+00:00" },
  });
  render(<App />);
  expect(
    await screen.findByText(/Last run finished 2026-12-09 03:16 UTC and took/),
  ).toBeDefined();
});

it("shows each decision's reason and how long it took", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date("2026-12-09T03:20:00+00:00"));
  stubApi({
    "/api/claims": [
      summary,
      {
        ...summary,
        claim_id: "CLM-1002",
        status: "in_progress",
        decision: null,
        reason: null,
        decided_at: null,
        started_at: "2026-12-09T03:19:15+00:00",
      },
    ],
    "/api/runs/latest": { ...run, started_at: "2026-12-09T03:17:00+00:00" },
  });
  render(<App />);
  expect(
    await screen.findByText("Delay of 14 hours, covered under section 3."),
  ).toBeDefined();
  expect(screen.getByText("1m 12s")).toBeDefined();
  expect(screen.getByText("working 45s")).toBeDefined();
  expect(screen.getByText(/this run has been going for 3m 0s/)).toBeDefined();
  vi.useRealTimers();
});

it("reviews and approves a payout from the queue page", async () => {
  const fetchMock = stubApi({
    "/api/claims": [
      {
        ...summary,
        claim_id: "CLM-1003",
        summary: "Fractured wrist",
        status: "waiting_for_signoff",
        payout: 3750,
        paid_amount: null,
        reason: "Covered under section 7, less the $50 deductible.",
      },
    ],
    "/api/runs/latest": null,
    "/api/handlers": handlers,
    "/api/claims/CLM-1003/sign-off": { status: "paid" },
  });
  render(<App />);
  expect(await screen.findByText("Waiting for your approval")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Review" }));
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("Why it needs your approval");
  expect(dialog.textContent).toContain("less the $50 deductible");
  fireEvent.click(
    await screen.findByRole("button", { name: "Approve and sign off" }),
  );
  await vi.waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/claims/CLM-1003/sign-off",
    expect.objectContaining({ method: "POST" }),
  );
});

it("closes the review popup", async () => {
  stubApi({
    "/api/claims": [{ ...summary, status: "waiting_for_signoff" }],
    "/api/handlers": handlers,
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Review" }));
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Review" }));
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Review" }));
  fireEvent.click(screen.getByRole("link", { name: "Open the full claim" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
