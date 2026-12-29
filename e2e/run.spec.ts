import { expect, recordDecision, test } from "./fixtures";
import { E2E_AGENT, E2E_BACKEND } from "../playwright.config";

test("starting a dispatch reaches the agent's service with N and its claims", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByLabel("Claim agents at once").fill("7");
  await page.getByLabel("Claims to work").fill("6");
  await page.getByRole("button", { name: "Start a dispatch" }).click();
  await expect(page.getByText("Started.")).toBeVisible();
  const calls = await request.get(`${E2E_AGENT}/calls`);
  expect(await calls.json()).toContain(
    '{"operation":"start_dispatch","n":7,"claims":6}',
  );
});

test("the queue page shows the latest dispatch and its summary", async ({
  page,
  request,
}) => {
  const settings = {
    n: 3,
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    version: 1,
    claims: 25,
  };
  const created = await request.post(`${E2E_BACKEND}/api/runs/dispatches`, {
    data: settings,
  });
  const { run_id, claims } = (await created.json()) as {
    run_id: number;
    claims: { claim_id: string }[];
  };
  const first = claims[0].claim_id;
  await request.post(`${E2E_BACKEND}/api/claims/${first}/start`);
  await request.post(`${E2E_BACKEND}/api/claims/${first}/model-calls`, {
    data: { run_id, input_tokens: 900, output_tokens: 40, cost: 0.0125 },
  });
  await page.goto("/");
  await expect(page.getByText("The latest dispatch")).toBeVisible();
  await expect(page.getByText(/Working: 0 of \d+ claims done/)).toBeVisible();
  await recordDecision(request, `${E2E_BACKEND}/api/claims/${first}`, {
    decision: "decline",
    payout: 0,
    reason: "Not covered.",
    policy_section: "9",
  });
  await request.post(`${E2E_BACKEND}/api/runs/${String(run_id)}/finish`);
  await expect(
    page.getByText(/approved, 1 declined, 0 referred/),
  ).toBeVisible();
  await expect(page.getByText("$0.0125").first()).toBeVisible();
});
