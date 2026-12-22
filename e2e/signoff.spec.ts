import { MARCUS, asHandler, expect, signIn, test } from "./fixtures";
import { E2E_AGENT, E2E_BACKEND } from "../playwright.config";

test("a handler signs off an approval over the limit", async ({
  browser,
  page,
  request,
}) => {
  const claim = `${E2E_BACKEND}/api/claims/CLM-1002`;
  await request.post(`${claim}/start`);
  await request.post(`${claim}/decision`, {
    data: {
      decision: "approve",
      payout: 1150,
      reason: "The suitcase is covered.",
      policy_section: "5. Baggage and Personal Effects",
    },
  });
  expect(
    (
      await request.post(`${claim}/payment`, { data: { amount: 1150 } })
    ).status(),
  ).toBe(403);

  // Marcus can't sign off over the limit: the page says why, the backend refuses.
  const marcus = await browser.newPage();
  await signIn(marcus, MARCUS);
  await marcus.goto("/#/claims/CLM-1002");
  await expect(
    marcus.getByText("You can't sign off this payout"),
  ).toBeVisible();
  await expect(
    marcus.getByRole("button", { name: "Approve and sign off" }),
  ).toHaveCount(0);
  await marcus.close();
  const refused = await request.post(`${claim}/sign-off`, {
    headers: await asHandler(request, MARCUS),
  });
  expect(refused.status()).toBe(403);
  expect((await request.post(`${claim}/sign-off`)).status()).toBe(401);

  await page.goto("/#/claims/CLM-1002");
  await expect(page.getByText("Waiting for sign-off").first()).toBeVisible();
  await page.getByRole("button", { name: "Approve and sign off" }).click();
  // No agent runs in the end-to-end tests, so the claim waits for it to pay.
  await expect(page.getByText(/Signed off by HND-01 on/)).toBeVisible();
  await expect(page.getByText("The agent is working.")).toBeVisible();
  await expect(page.getByText("Not paid.", { exact: false })).toBeVisible();
  const calls = await request.get(`${E2E_AGENT}/calls`);
  expect(await calls.json()).toContain("/claims/CLM-1002/resume");
});

test("the instructions are shown read only", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Instructions" }).click();
  await expect(
    page.getByText("You are a claims handler at UnderCover"),
  ).toBeVisible();
});
