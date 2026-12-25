import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Configuration, SettingsPage, Version } from "./api";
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

const first: Version = {
  version: 1,
  instructions: "You are a claims handler.",
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  reason: "The claim agent as it was before the improver",
  proposed_by: "UnderCover",
  approved_by: "UnderCover",
  created_at: "2026-12-20T10:00:00+00:00",
  verdict: "kept",
  changes: [{ kind: "added", text: "You are a claims handler." }],
};

const configuration: Configuration = {
  current: 1,
  versions: [
    {
      ...first,
      version: 2,
      reasoning_effort: "medium",
      verdict: "rolled_back",
      reason: "A rule for wild animals",
      model_before: "openai/gpt-6-luna",
      reasoning_effort_before: "low",
      changes: [
        { kind: "same", text: "You are a claims handler." },
        { kind: "removed", text: "Refer a theft without a police report." },
        { kind: "added", text: "A wild animal's theft is an accidental loss." },
      ],
    },
    first,
  ],
};

const settings: SettingsPage = {
  settings: {
    approval_limit: 1000,
    objectives: { accuracy: 0.6, grade: 1 },
    noise: {
      accuracy: 0.1,
      grade: 0.15,
      cost_per_claim: 0.15,
      seconds_per_claim: 0.15,
    },
    tolerance: {
      accuracy: 0.1,
      grade: 0.15,
      cost_per_claim: 1,
      seconds_per_claim: 0.25,
    },
    round_spending_limit: 0.5,
    agents_at_once: 25,
  },
  models_allowed: [
    {
      model: "openai/gpt-6-luna",
      reasoning_efforts: ["none", "low", "medium"],
      input_price: 0.1,
      output_price: 0.5,
    },
  ],
  changes: [],
};

beforeEach(() => {
  window.location.hash = "";
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the current version and what a version changed", async () => {
  stubApi({ "/api/configuration": configuration, "/api/me": dana });
  window.location.hash = "#/configuration";
  render(<App />);
  expect(await screen.findByText("Current version: 1")).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "Configuration" })
      .getAttribute("aria-current"),
  ).toBe("page");
  expect(screen.getByText("Rolled back")).toBeDefined();
  fireEvent.click(screen.getAllByRole("button", { name: "Changes" })[0]);
  const diff = screen.getByRole("table", { name: "Changes" });
  expect(
    within(diff).getByLabelText("added").parentElement?.textContent,
  ).toContain("A wild animal's theft");
  expect(within(diff).getByLabelText("removed")).toBeDefined();
  expect(
    screen.getByText("openai/gpt-6-luna at low", { selector: ".removed-text" }),
  ).toBeDefined();
  expect(
    screen.getByText("openai/gpt-6-luna at medium", {
      selector: ".added-text",
    }),
  ).toBeDefined();
});

it("says what to do when the configuration can't load", async () => {
  stubApi({ "/api/me": dana });
  window.location.hash = "#/configuration";
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain(
    "refresh the page",
  );
});

it("changes a setting after a confirmation", async () => {
  const fetchMock = stubApi({ "/api/settings": settings, "/api/me": dana });
  window.location.hash = "#/settings";
  render(<App />);
  const agents = await screen.findByLabelText(/Claim agents at once/);
  const save = screen.getByRole("button", { name: "Save changes" });
  expect((save as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(agents, { target: { value: "10" } });
  fireEvent.change(screen.getAllByLabelText(/Held-out accuracy/)[0], {
    target: { value: "65" },
  });
  fireEvent.click(save);
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("Save the new settings?");
  fireEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
  await vi.waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/settings",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({
          ...settings.settings,
          objectives: { accuracy: 0.65, grade: 1 },
          agents_at_once: 10,
        }),
      }),
    );
  });
});

it("cancels a change and discards it", async () => {
  const fetchMock = stubApi({ "/api/settings": settings, "/api/me": dana });
  window.location.hash = "#/settings";
  render(<App />);
  fireEvent.change(await screen.findByLabelText(/Claim agents at once/), {
    target: { value: "10" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Discard" }));
  expect(screen.getByLabelText(/Claim agents at once/)).toHaveProperty(
    "value",
    "25",
  );
  expect(fetchMock).not.toHaveBeenCalledWith(
    "/api/settings",
    expect.objectContaining({ method: "PUT" }),
  );
});

it("shows the settings to a handler who can't change them, and why", async () => {
  stubApi({ "/api/settings": settings, "/api/me": marcus });
  window.location.hash = "#/settings";
  render(<App />);
  expect(
    await screen.findByText(/You can see the settings but not change them/),
  ).toBeDefined();
  expect(
    screen.getByLabelText(/Claim agents at once/).matches(":disabled"),
  ).toBe(true);
  expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  expect(screen.getByText("$0.10")).toBeDefined();
});

it("switches the appearance and remembers it", async () => {
  stubApi({ "/api/settings": settings, "/api/me": dana });
  window.location.hash = "#/settings";
  render(<App />);
  fireEvent.click(await screen.findByLabelText("Dark"));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("theme")).toBe("dark");
  fireEvent.click(screen.getByLabelText("Same as the computer"));
  expect(document.documentElement.dataset.theme).toBeUndefined();
});
