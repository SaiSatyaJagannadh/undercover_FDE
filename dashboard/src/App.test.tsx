import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { onSignIn, signIn, signOut } from "./auth";
import type { Claim, Policy } from "./api";
import { claim, decision, run, stubApi, summary } from "./testing";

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

const dana = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  email: "dana.whitfield@undercover.example",
  can_approve_over_limit: true,
};
const marcus = {
  ...dana,
  handler_id: "HND-02",
  name: "Marcus Oyelaran",
  role: "Claims Handler",
  can_approve_over_limit: false,
};

it("signs off an approval over the limit", async () => {
  const routes: Record<string, unknown> = {
    "/api/claims/CLM-1001": waiting,
    "/api/me": dana,
    "/api/claims/CLM-1001/sign-off": { status: "paid" },
  };
  const fetchMock = stubApi(routes);
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(
    await screen.findByText("Waiting for sign-off", { selector: "h3" }),
  ).toBeDefined();
  routes["/api/claims/CLM-1001"] = {
    ...claim,
    decision: {
      ...decision,
      payout: 1250,
      paid_amount: 1250,
      signed_off_by: "HND-01",
      signed_off_at: "2026-12-15T03:15:00+00:00",
    },
  };
  fireEvent.click(screen.getByRole("button", { name: "Approve and sign off" }));
  expect(await screen.findByText(/Signed off by HND-01/)).toBeDefined();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/claims/CLM-1001/sign-off",
    expect.objectContaining({
      headers: expect.objectContaining({
        Authorization: "Bearer test-token",
      }) as unknown,
    }),
  );
});

it("tells a handler who can't sign off over the limit why", async () => {
  stubApi({ "/api/claims/CLM-1001": waiting, "/api/me": marcus });
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(
    await screen.findByText(/You can't sign off this payout/),
  ).toBeDefined();
  expect(
    screen.queryByRole("button", { name: "Approve and sign off" }),
  ).toBeNull();
});

it("says when the Gateway refused the payment", async () => {
  const held: Claim = {
    ...waiting,
    decision: {
      ...decision,
      paid_amount: null,
      paid_at: null,
      payment_refused: "Tool Execution Denied",
    },
  };
  stubApi({ "/api/claims/CLM-1001": held, "/api/me": dana });
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  expect(
    await screen.findByText(/the Gateway refused the payment: Tool Execution/),
  ).toBeDefined();
  expect(screen.queryByText(/over the approval limit/)).toBeNull();
});

it("shows who is signed in and signs out", async () => {
  stubApi({
    "/api/claims": [],
    "/api/dispatches/latest": null,
    "/api/me": dana,
  });
  render(<App />);
  expect(await screen.findByText("Dana Whitfield")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(signOut).toHaveBeenCalled();
});

it("asks for a sign-in before any page", async () => {
  vi.mocked(onSignIn).mockImplementationOnce((callback) => {
    callback(false);
    return () => undefined;
  });
  vi.mocked(signIn).mockResolvedValueOnce("Invalid login credentials");
  stubApi({});
  render(<App />);
  expect(screen.queryByRole("link", { name: "Queue" })).toBeNull();
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: "dana.whitfield@undercover.example" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "wrong" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Invalid login credentials",
  );
  expect(signIn).toHaveBeenCalledWith(
    "dana.whitfield@undercover.example",
    "wrong",
  );
});

it("says when a sign-off is refused", async () => {
  stubApi({ "/api/claims/CLM-1001": waiting, "/api/me": dana });
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  const button = await screen.findByRole("button", {
    name: "Approve and sign off",
  });
  // The button waits for the handlers to load.
  await vi.waitFor(() => {
    expect((button as HTMLButtonElement).disabled).toBe(false);
  });
  fireEvent.click(button);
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
    "/api/dispatches/latest": null,
  });
  render(<App />);
  expect(await screen.findByText("The agent is idle")).toBeDefined();
  expect(screen.getByText(/No dispatches yet/)).toBeDefined();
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
    "/api/dispatches/latest": run,
  });
  render(<App />);
  expect(await screen.findByText(/The agent is working/)).toBeDefined();
  expect(screen.getByRole("status").textContent).toContain(
    "The agent is working on CLM-1002",
  );
  expect(screen.getByText("2 of 4 claims done in this dispatch")).toBeDefined();
});

it("says when the last dispatch finished", async () => {
  stubApi({
    "/api/claims": [summary],
    "/api/dispatches/latest": {
      ...run,
      status: "finished",
      finished_at: "2026-12-09T03:16:16+00:00",
    },
  });
  render(<App />);
  expect(
    await screen.findByText(
      /Last dispatch finished 2026-12-09 03:16 UTC and took/,
    ),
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
    "/api/dispatches/latest": {
      ...run,
      started_at: "2026-12-09T03:17:00+00:00",
    },
  });
  render(<App />);
  expect(
    await screen.findByText("Delay of 14 hours, covered under section 3."),
  ).toBeDefined();
  expect(screen.getByText("1m 12s")).toBeDefined();
  expect(screen.getByText("working 45s")).toBeDefined();
  expect(
    screen.getByText(/this dispatch has been going for 3m 0s/),
  ).toBeDefined();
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
    "/api/dispatches/latest": null,
    "/api/me": dana,
    "/api/claims/CLM-1003/sign-off": { status: "paid" },
  });
  render(<App />);
  expect(await screen.findByText("Waiting for your approval")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Review" }));
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("Why it needs your approval");
  expect(dialog.textContent).toContain("less the $50 deductible");
  const button = await screen.findByRole("button", {
    name: "Approve and sign off",
  });
  await vi.waitFor(() => {
    expect((button as HTMLButtonElement).disabled).toBe(false);
  });
  fireEvent.click(button);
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
    "/api/me": dana,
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
