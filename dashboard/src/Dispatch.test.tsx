import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { run, stubApi, summary } from "./testing";

beforeEach(() => {
  window.location.hash = "";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the latest dispatch on the queue", async () => {
  stubApi({ "/api/claims": [summary], "/api/dispatches/latest": run });
  render(<App />);
  expect(await screen.findByText("The latest dispatch")).toBeDefined();
  expect(screen.getByText(/3 claim agents at once/)).toBeDefined();
  expect(screen.getByText(/Working: 2 of 4 claims done/)).toBeDefined();
  expect(screen.getByText("$0.0456")).toBeDefined();
  expect(screen.getByText("2m 5s")).toBeDefined();
  expect(screen.getAllByText("$0.0123")).toHaveLength(3);
  expect(screen.getAllByText("Left for a handler")).toHaveLength(2);
});

it("shows a finished dispatch's summary from the records", async () => {
  stubApi({
    "/api/claims": [summary],
    "/api/dispatches/latest": {
      ...run,
      status: "finished",
      finished_at: "2026-12-08T10:05:00+00:00",
      summary: {
        approved: 2,
        declined: 1,
        referred: 1,
        waiting_for_signoff: [{ claim_id: "CLM-1008", payout: 2240 }],
        left_for_handler: ["CLM-1004"],
        in_progress: ["CLM-1002"],
      },
    },
  });
  render(<App />);
  expect(
    await screen.findByText("2 approved, 1 declined, 1 referred."),
  ).toBeDefined();
  expect(
    screen.getByText("Waiting for sign-off: CLM-1008 $2,240.00."),
  ).toBeDefined();
  expect(screen.getByText("Left for a handler: CLM-1004.")).toBeDefined();
  expect(
    screen.getByText(/Still in progress, for the next dispatch: CLM-1002/),
  ).toBeDefined();
  expect(screen.getByText(/in 5m 0s from start to finish/)).toBeDefined();
});

it("shows when a dispatch stopped partway, or had nothing to do", async () => {
  stubApi({
    "/api/claims": [summary],
    "/api/dispatches/latest": {
      ...run,
      status: "stopped",
      stopped_why: "The agent stopped answering",
      claims: [],
    },
  });
  render(<App />);
  expect(
    await screen.findByText(/It stopped partway: The agent stopped answering/),
  ).toBeDefined();
  expect(screen.getByText("There were no claims to work.")).toBeDefined();
});

it("shows no dispatch before the first one", async () => {
  stubApi({ "/api/claims": [summary], "/api/dispatches/latest": null });
  render(<App />);
  await screen.findByText("Flight home canceled");
  expect(screen.queryByText("The latest dispatch")).toBeNull();
});

it("starts a dispatch with N claim agents", async () => {
  const fetchMock = stubApi({
    "/api/claims": [summary],
    "/api/dispatches": { accepted: true },
  });
  render(<App />);
  const n = await screen.findByLabelText("Claim agents at once");
  expect((n as HTMLInputElement).value).toBe("3");
  fireEvent.change(n, { target: { value: "25" } });
  fireEvent.change(screen.getByLabelText("Claims to work"), {
    target: { value: "6" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Start a dispatch" }));
  expect(await screen.findByText("Started.")).toBeDefined();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/dispatches",
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ n: 25, claims: 6 }),
    }),
  );
});

it("says why a dispatch did not start", async () => {
  stubApi({ "/api/claims": [summary] });
  render(<App />);
  const start = await screen.findByRole("button", { name: "Start a dispatch" });
  const refusal = { detail: "The agent isn't running" };
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(new Response(JSON.stringify(refusal), { status: 503 })),
    ),
  );
  fireEvent.click(start);
  expect(await screen.findByText("The agent isn't running")).toBeDefined();
});

it("resets worked claims back to the queue", async () => {
  const fetchMock = stubApi({
    "/api/claims": [{ ...summary, status: "decided" }],
    "/api/claims/reset": { reset: 1 },
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Reset all" }));
  expect(await screen.findByText("Put 1 back as new claims.")).toBeDefined();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/claims/reset",
    expect.objectContaining({ body: JSON.stringify({ n: 1 }) }),
  );
});

it("stops a running dispatch", async () => {
  const fetchMock = stubApi({
    "/api/claims": [summary],
    "/api/dispatches/latest": run,
    "/api/dispatches/stop": { stopped: 1 },
  });
  render(<App />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Stop the dispatch" }),
  );
  expect(await screen.findByText(/^Stopped\./)).toBeDefined();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/dispatches/stop",
    expect.objectContaining({ method: "POST" }),
  );
});
