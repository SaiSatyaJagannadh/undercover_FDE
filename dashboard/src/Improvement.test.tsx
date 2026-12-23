import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Recipe, Round, Rounds, PlatformSettings } from "./api";
import { stubApi } from "./testing";

const dana = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  email: "dana.whitfield@undercover.example",
  can_approve_over_limit: true,
};
const marcus = {
  ...dana,
  name: "Marcus Oyelaran",
  can_approve_over_limit: false,
};

const margins = {
  accuracy: 0.1,
  grade: 0.15,
  cost_per_claim: 0.15,
  seconds_per_claim: 0.15,
};
const settings: PlatformSettings = {
  approval_limit: 1000,
  objectives: { accuracy: 0.6, grade: 1 },
  noise: margins,
  tolerance: margins,
  round_spending_limit: 0.5,
  agents_at_once: 25,
};

const finished: Round = {
  round_id: 1,
  stage: "finished",
  evaluations_done: 3,
  recipe_version: 1,
  base_version: 1,
  settings,
  version_tried: 2,
  reason: "Read the exclusions first",
  before: { runs: 2, accuracy: 0.64, grade: 1.8, cost_per_claim: 0.002 },
  after: { runs: 2, accuracy: 0.76, grade: 2.1, cost_per_claim: 0.002 },
  verdict: "kept",
  why: "accuracy improved by more than the noise",
  proposal: null,
  started_by: "Dana Whitfield",
  started_at: "2026-12-21T10:00:00+00:00",
  finished_at: "2026-12-21T10:20:00+00:00",
  events: [
    {
      at: "2026-12-21T10:05:00+00:00",
      kind: "approve",
      text: "Approved the change",
      handler: "Dana Whitfield",
    },
  ],
  evaluations: [],
  spent: { improver: 0.01, evaluations: 0.2, judge: 0.001, total: 0.211 },
};

const waiting: Round = {
  ...finished,
  round_id: 2,
  stage: "waiting_for_change",
  base_version: 2,
  version_tried: null,
  verdict: null,
  why: null,
  before: null,
  after: null,
  finished_at: null,
  events: [],
  proposal: {
    kind: "change",
    args: {
      instructions: "Check the dates.",
      model: "openai/gpt-6-luna",
      reasoning_effort: "medium",
      reason: "Dates decide many claims",
    },
    changes: [{ kind: "added", text: "Check the dates." }],
    model_before: "openai/gpt-6-luna",
    reasoning_effort_before: "low",
  },
};

const recipes: Recipe[] = [
  {
    version: 1,
    recipe: "Read the results.",
    reason: "The lab's first recipe",
    proposed_by: "UnderCover",
    approved_by: null,
    created_at: "2026-12-20T10:00:00+00:00",
    changes: [{ kind: "added", text: "Read the results." }],
  },
];

function page(open: boolean): Rounds {
  return {
    rounds: open ? [waiting, finished] : [finished],
    open: open ? 2 : null,
    chart: [
      { version: 1, model: "m", accuracy: 0.64, grade: 1.8, verdict: "kept" },
      { version: 2, model: "m", accuracy: 0.76, grade: 2.1, verdict: "kept" },
    ],
    current: 2,
  };
}

beforeEach(() => {
  window.location.hash = "#/improvement";
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the rounds, the chart and the recipe, and starts a round", async () => {
  const fetchMock = stubApi({
    "/api/rounds": page(false),
    "/api/recipes": recipes,
    "/api/me": dana,
  });
  render(<App />);
  expect(await screen.findByText("Round 1")).toBeDefined();
  expect(screen.getAllByText("Kept").length).toBeGreaterThan(0);
  expect(screen.getByText("2 (current)")).toBeDefined();
  expect(screen.getByText(/The next round builds on it/)).toBeDefined();
  expect(
    screen.getByRole("img", { name: "Held-out accuracy of each version" }),
  ).toBeDefined();
  expect(screen.getByText("Recipe version 1")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Start a round" }));
  fireEvent.click(screen.getByRole("button", { name: "Start the round" }));
  await screen.findByRole("status");
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/rounds",
    expect.objectContaining({ method: "POST" }),
  );
});

it("lets a senior handler approve or reject a waiting change", async () => {
  const fetchMock = stubApi({
    "/api/rounds": page(true),
    "/api/recipes": recipes,
    "/api/me": dana,
  });
  render(<App />);
  expect(
    await screen.findByText(
      "Round 2: Waiting for a handler to review a change",
    ),
  ).toBeDefined();
  expect(
    screen.getByText("Spent $0.2110 of $0.50", { exact: false }),
  ).toBeDefined();
  expect(screen.getByText("openai/gpt-6-luna at medium")).toBeDefined();
  const reject = screen.getByRole("button", { name: "Reject" });
  expect(reject.matches(":disabled")).toBe(true);
  fireEvent.change(screen.getByLabelText(/Why you reject it/), {
    target: { value: "Too vague" },
  });
  fireEvent.click(reject);
  await vi.waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/rounds/2/reject",
      expect.objectContaining({
        body: JSON.stringify({ message: "Too vague" }),
      }),
    );
  });
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  fireEvent.click(screen.getAllByRole("button", { name: "Approve" })[1]);
  await vi.waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/rounds/2/approve",
      expect.objectContaining({ method: "POST" }),
    );
  });
  fireEvent.click(screen.getByRole("button", { name: "Stop the round" }));
  expect(screen.getByRole("dialog", { name: "Stop round 2?" })).toBeDefined();
});

it("shows Marcus the rounds without the actions", async () => {
  stubApi({
    "/api/rounds": page(true),
    "/api/recipes": recipes,
    "/api/me": marcus,
  });
  render(<App />);
  expect(
    await screen.findByText(/only a handler who can sign off/),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop the round" })).toBeNull();
});

it("says what to do when the rounds can't load", async () => {
  stubApi({ "/api/me": dana });
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain(
    "refresh the page",
  );
});
