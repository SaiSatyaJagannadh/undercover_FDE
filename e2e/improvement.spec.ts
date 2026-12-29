import { E2E_AGENT, E2E_BACKEND } from "../playwright.config";
import { expect, test } from "./fixtures";

// The agent's service is a stand-in here, so the improver's part of the round is
// played out through the backend's API, as the service would record it.
test("a senior handler approves the improver's change, then stops the round", async ({
  page,
  request,
}) => {
  const created = await request.post(`${E2E_BACKEND}/api/runs/rounds`, {
    data: { thread_id: "round-e2e", started_by: "HND-01" },
  });
  const { round_id } = (await created.json()) as { round_id: number };
  const rounds = `${E2E_BACKEND}/api/runs/rounds/${String(round_id)}`;
  const change = {
    instructions: "Read the exclusions before deciding.",
    model: "openai/gpt-6-luna",
    reasoning_effort: "medium",
    reason: "Most mistakes missed an exclusion",
  };
  await request.post(`${rounds}/proposal`, {
    data: { kind: "change", args: change },
  });

  await page.goto("/#/improvement");
  await expect(
    page.getByText("A change is waiting for approval").first(),
  ).toBeVisible();
  await expect(
    page.getByText("openai/gpt-6-luna at medium", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("None yet")).toBeVisible();
  await page.getByRole("button", { name: "Approve" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Approve" })
    .click();
  await expect
    .poll(
      async () =>
        (await (await request.get(`${E2E_AGENT}/calls`)).json()) as string[],
    )
    .toContainEqual(
      `{"operation":"decide_proposal","round_id":${String(round_id)},"decision":"approve","message":"","handler_id":"HND-01"}`,
    );

  // The agent's service records the decision and the improver saves the version.
  await request.post(`${rounds}/decision`, {
    data: { decision: "approve", message: "", handler_id: "HND-01" },
  });
  await request.post(`${rounds}/versions`, {
    data: { ...change, approved_by: "HND-01" },
  });
  await request.post(`${rounds}/stage`, {
    data: { stage: "evaluating", evaluations_done: 1 },
  });
  await expect(page.getByText("Evaluation 1 of 3")).toBeVisible();

  await page.getByRole("button", { name: "Stop the round" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Stop the round" })
    .click();
  await expect(page.getByText("Stopped by Dana Whitfield")).toBeHidden();
  const history = page.getByRole("table", { name: "Rounds" });
  await expect(
    history.getByText("the round ended before its verdict"),
  ).toBeVisible();
  await expect(
    history.getByText("Dana Whitfield: Approved the change"),
  ).toBeVisible();
  await expect(page.getByText("Rolled back").first()).toBeVisible();

  await page
    .getByRole("link", { name: /^Version \d+$/ })
    .first()
    .click();
  await expect(
    page.getByRole("heading", { name: /^What version \d+ changed$/ }),
  ).toBeVisible();
});
