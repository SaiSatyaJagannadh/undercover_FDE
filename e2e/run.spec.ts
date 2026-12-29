import { asHandler, expect, recordDecision, test } from "./fixtures";
import { E2E_AGENT, E2E_BACKEND } from "../playwright.config";

test("starting a dispatch creates it and asks the agent to work it", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByLabel("Claim agents at once").fill("7");
  await page.getByLabel("Claims to work").fill("6");
  await page.getByRole("button", { name: "Start a dispatch" }).click();
  await expect(page.getByText("Started.")).toBeVisible();
  const headers = await asHandler(request);
  const latest = await request.get(`${E2E_BACKEND}/api/dispatches/latest`, {
    headers,
  });
  const run = (await latest.json()) as { run_id: number; n: number };
  expect(run.n).toBe(7);
  const calls = await request.get(`${E2E_AGENT}/calls`);
  expect(await calls.json()).toContain(
    `{"operation":"work_run","run_id":${String(run.run_id)}}`,
  );
  // A second start is refused while it runs.
  await page.getByRole("button", { name: "Start a dispatch" }).click();
  await expect(
    page.getByText("A dispatch is running. Try again after it."),
  ).toBeVisible();
  await request.post(`${E2E_BACKEND}/api/dispatches/stop`, { headers });
});

test("the queue page shows the latest dispatch and its summary", async ({
  page,
  request,
}) => {
  const created = await request.post(`${E2E_BACKEND}/api/dispatches`, {
    data: { n: 3, claims: 25 },
    headers: await asHandler(request),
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
