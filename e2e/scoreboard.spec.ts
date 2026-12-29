import { asHandler, expect, recordDecision, test } from "./fixtures";
import { E2E_AGENT, E2E_BACKEND } from "../playwright.config";

test("starting an evaluation creates it and asks the agent to work it", async ({
  page,
  request,
}) => {
  await page.goto("/#/scoreboard");
  await page.getByLabel("Claim agents at once").fill("5");
  await page.getByLabel("Set").selectOption("held_out");
  await page.getByLabel("Only its five tiny claims").check();
  await page.getByRole("button", { name: "Start an evaluation" }).click();
  await expect(page.getByText("Started.")).toBeVisible();
  const listed = await request.get(`${E2E_BACKEND}/api/evaluations`, {
    headers: await asHandler(request),
  });
  const [run] = (await listed.json()) as {
    run_id: number;
    dataset: string;
    tiny: boolean;
  }[];
  expect([run.dataset, run.tiny]).toEqual(["held_out", true]);
  const calls = await request.get(`${E2E_AGENT}/calls`);
  expect(await calls.json()).toContain(
    `{"operation":"work_run","run_id":${String(run.run_id)}}`,
  );
  await request.post(`${E2E_BACKEND}/api/runs/${String(run.run_id)}/finish`);
});

test("the scoreboard shows an evaluation played out through the API", async ({
  page,
  request,
}) => {
  const created = await request.post(`${E2E_BACKEND}/api/runs/evaluations`, {
    data: {
      n: 5,
      model: "openai/gpt-6-luna",
      reasoning_effort: "low",
      version: 1,
      dataset: "evaluation",
      tiny: true,
      round_id: null,
    },
  });
  const { run_id, claims } = (await created.json()) as {
    run_id: number;
    claims: { claim_id: string }[];
  };
  // Decline every copy: the handlers declined one of the five.
  for (const { claim_id } of claims) {
    await request.post(`${E2E_BACKEND}/api/claims/${claim_id}/start`);
    await recordDecision(request, `${E2E_BACKEND}/api/claims/${claim_id}`, {
      decision: "decline",
      payout: 0,
      reason: "Not covered.",
      policy_section: "9",
    });
  }
  await request.post(`${E2E_BACKEND}/api/runs/${String(run_id)}/finish`);
  await page.goto("/#/scoreboard");
  const row = page.getByRole("row", { name: `Evaluation ${String(run_id)}` });
  await expect(row).toContainText("Evaluation set, tiny");
  await expect(row).toContainText("20%");
  await expect(row).toContainText("100%");
  await row.getByRole("link").click();
  await expect(page.getByText(/4 missed/)).toBeVisible();
  // The judge's stand-in grades every decided claim a B; the rest are Fs.
  await expect(page.getByText(/average grade is/)).toBeVisible();
  await expect(page.getByText("B 2.00").first()).toBeVisible();
  await page.getByRole("link", { name: "CLM-1015" }).click();
  await expect(page.getByText(/Nobody signs off/)).toBeVisible();
});
