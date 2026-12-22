import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Evaluation, EvaluationDetail } from "./api";
import { claim, decision, run, stubApi } from "./testing";

beforeEach(() => {
  window.location.hash = "#/scoreboard";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const evaluation: Evaluation = {
  ...run,
  run_id: 7,
  kind: "evaluation",
  dataset: "held_out",
  tiny: true,
  n: 5,
  status: "finished",
  finished_at: "2026-12-08T10:01:30+00:00",
  version: 1,
  judge_cost: 0.0004,
  measures: {
    grade: 1.85,
    decision_accuracy: 0.8,
    accuracy: 0.6,
    cost_of_mistakes: 1560,
    straight_through: 0.8,
    cost_per_claim: 0.0123,
    seconds_per_claim: 42,
    run_seconds: 90,
  },
};

const detail: EvaluationDetail = {
  ...evaluation,
  claims: [
    {
      ...run.claims[0],
      claim_id: "CLM-1104-E7",
      original_id: "CLM-1104",
      reason: "Covered by trip delay.",
      handler_decision: "approve",
      handler_payout: 420,
      right: true,
      mistake_cost: 0,
      grade: 2.7,
      letter: "A",
      same_grounds: 0.9,
      same_section: 0.3,
    },
    {
      ...run.claims[0],
      claim_id: "CLM-1109-E7",
      original_id: "CLM-1109",
      decision: "decline",
      payout: 0,
      reason: "Not covered.",
      handler_decision: "approve",
      handler_payout: 900,
      right: false,
      mistake_cost: 1500,
      grade: null,
      letter: null,
      same_grounds: null,
      same_section: null,
    },
  ],
};

it("shows each evaluation's measures", async () => {
  stubApi({ "/api/evaluations": [evaluation] });
  render(<App />);
  expect(await screen.findByText("Evaluation 7")).toBeDefined();
  expect(screen.getByText("Held-out set, tiny")).toBeDefined();
  for (const text of [
    "80%",
    "60%",
    "1.85",
    "$1,560.00",
    "$0.0123",
    "42s",
    "1m 30s",
  ])
    expect(screen.getAllByText(text).length).toBeGreaterThan(0);
  expect(screen.getByText("Version 1, low reasoning")).toBeDefined();
});

it("shows a running or stopped evaluation, or none", async () => {
  stubApi({
    "/api/evaluations": [
      { ...evaluation, status: "stopped" },
      {
        ...evaluation,
        run_id: 8,
        status: "running",
        dataset: "evaluation",
        tiny: false,
        measures: { ...evaluation.measures, grade: null, run_seconds: null },
      },
    ],
  });
  render(<App />);
  expect(await screen.findByText(/stopped partway/)).toBeDefined();
  expect(screen.getByText(/, running/)).toBeDefined();
  expect(screen.getByText("Evaluation set")).toBeDefined();
  cleanup();
  stubApi({ "/api/evaluations": [] });
  render(<App />);
  expect(await screen.findByText("No evaluations yet.")).toBeDefined();
});

it("starts an evaluation with N, the set and tiny", async () => {
  const fetchMock = stubApi({
    "/api/evaluations": [],
  });
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Claim agents at once"), {
    target: { value: "25" },
  });
  fireEvent.change(screen.getByLabelText("Set"), {
    target: { value: "held_out" },
  });
  fireEvent.click(screen.getByLabelText("Only its five tiny claims"));
  fireEvent.click(screen.getByRole("button", { name: "Start an evaluation" }));
  await vi.waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/evaluations",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ n: 25, dataset: "held_out", tiny: true }),
      }),
    );
  });
});

it("opens an evaluation to its claims, with the misses marked", async () => {
  stubApi({ "/api/evaluations/7": detail });
  window.location.hash = "#/evaluations/7";
  render(<App />);
  expect(await screen.findByText("Evaluation 7")).toBeDefined();
  expect(screen.getByText(/1 missed/)).toBeDefined();
  expect(screen.getAllByText("Miss")).toHaveLength(1);
  const missed = screen.getByRole("link", { name: "CLM-1109" });
  expect(missed.getAttribute("href")).toBe("#/claims/CLM-1109-E7");
  expect(missed.closest("tr")?.className).toBe("miss");
  expect(screen.getByText("Decline $0.00")).toBeDefined();
  expect(screen.getByText("Approve $900.00")).toBeDefined();
  const graded = screen.getByRole("link", { name: "CLM-1104" }).closest("tr");
  expect(graded?.textContent).toContain("A 2.70");
  expect(graded?.textContent).toContain("YesNo");
  expect(missed.closest("tr")?.textContent).toContain("Not graded");
  expect(screen.getByText(/average grade is 1.85/)).toBeDefined();
});

it("says when an evaluation can't be loaded", async () => {
  stubApi({});
  window.location.hash = "#/evaluations/99";
  render(<App />);
  expect(
    await screen.findByText("The evaluation could not be loaded."),
  ).toBeDefined();
});

it("never offers a sign-off on an evaluation's copy", async () => {
  stubApi({
    "/api/claims/CLM-1104-E7": {
      ...claim,
      claim_id: "CLM-1104-E7",
      status: "waiting_for_signoff",
      evaluation_id: 7,
      decision: { ...decision, payout: 1250, paid_amount: null },
    },
  });
  window.location.hash = "#/claims/CLM-1104-E7";
  render(<App />);
  expect(await screen.findByText(/Nobody signs off/)).toBeDefined();
  expect(screen.getByRole("link", { name: "evaluation 7" })).toBeDefined();
  expect(
    screen.queryByRole("button", { name: "Approve and sign off" }),
  ).toBeNull();
});
