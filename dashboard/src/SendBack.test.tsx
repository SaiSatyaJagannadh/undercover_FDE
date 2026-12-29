import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Claim } from "./api";
import { claim, decision, stubApi } from "./testing";

const waiting: Claim = {
  ...claim,
  status: "waiting_for_signoff",
  decision: { ...decision, payout: 1250, paid_amount: null, paid_at: null },
};

const dana = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  email: "dana.whitfield@undercover.example",
  can_approve_over_limit: true,
};

beforeEach(() => {
  window.location.hash = "";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("sends an approval back to the agent with a note", async () => {
  const routes: Record<string, unknown> = {
    "/api/claims/CLM-1001": waiting,
    "/api/me": dana,
    "/api/claims/CLM-1001/send-back": { status: "sent_back" },
  };
  const fetchMock = stubApi(routes);
  window.location.hash = "#/claims/CLM-1001";
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Send back" }));
  const send = screen.getByRole("button", { name: "Send back to the agent" });
  expect((send as HTMLButtonElement).disabled).toBe(true);
  const note = "The airline paid $350. Take it off.";
  fireEvent.change(
    screen.getByLabelText("What the agent should look at again"),
    {
      target: { value: note },
    },
  );
  routes["/api/claims/CLM-1001"] = {
    ...claim,
    status: "sent_back",
    decision: null,
    sent_back: [
      {
        decision: { ...decision, payout: 1250 },
        note,
        sent_back_by: "HND-01",
        sent_back_by_name: "Dana Whitfield",
        sent_back_at: "2026-12-15T03:15:00+00:00",
      },
    ],
  };
  fireEvent.click(send);
  expect(await screen.findByText("Sent back to the agent")).toBeDefined();
  expect(screen.getByText(/Sent back by Dana Whitfield on/)).toBeDefined();
  expect(screen.getByText(note)).toBeDefined();
  expect(screen.getAllByText("Sent back").length).toBeGreaterThan(0);
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/claims/CLM-1001/send-back",
    expect.objectContaining({ body: JSON.stringify({ note }) }),
  );
});
