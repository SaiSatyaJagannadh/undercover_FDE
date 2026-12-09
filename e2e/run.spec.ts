import { expect, test } from "@playwright/test";
import { E2E_BACKEND } from "../playwright.config";

test("the queue page shows the agent's to-do list", async ({
  page,
  request,
}) => {
  const started = await request.post(`${E2E_BACKEND}/api/runs`, {
    data: { cap: 2 },
  });
  const { run_id } = (await started.json()) as { run_id: number };
  await request.put(`${E2E_BACKEND}/api/runs/${String(run_id)}/todos`, {
    data: {
      todos: [
        {
          claim_id: "CLM-1003",
          text: "Decide the medical claim",
          status: "completed",
        },
        {
          claim_id: "CLM-1005",
          text: "Decide the passport claim",
          status: "pending",
        },
      ],
    },
  });
  await page.goto("/");
  await expect(page.getByText("The agent's to-do list")).toBeVisible();
  await expect(page.getByText("Decide the passport claim")).toBeVisible();
  await request.post(`${E2E_BACKEND}/api/runs/${String(run_id)}/finish`, {
    data: { summary: "One claim decided." },
  });
  await expect(page.getByText("One claim decided.")).toBeVisible();
});
