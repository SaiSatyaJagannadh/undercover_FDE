import {
  MARCUS,
  asHandler,
  expect,
  recordDecision,
  signIn,
  test,
} from "./fixtures";
import { E2E_AGENT, E2E_BACKEND } from "../playwright.config";

test("a handler signs off an approval over the limit", async ({
  browser,
  page,
  request,
}) => {
  const claim = `${E2E_BACKEND}/api/claims/CLM-1002`;
  await request.post(`${claim}/start`);
  await recordDecision(request, claim, {
    decision: "approve",
    payout: 1150,
    reason: "The suitcase is covered.",
    policy_section: "5. Baggage and Personal Effects",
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
  // The sign-off pays the claim itself, then asks the agent to carry on.
  await expect(page.getByText(/Signed off by HND-01 on/)).toBeVisible();
  await expect(
    page.getByText("Paid $1,150.00.", { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByText("Signed off by Dana Whitfield and paid $1,150.00"),
  ).toBeVisible();
  const calls = await request.get(`${E2E_AGENT}/calls`);
  expect(await calls.json()).toContain(
    '{"operation":"resume_claim","claim_id":"CLM-1002"}',
  );
});

test("a senior handler sends an approval back with a note", async ({
  page,
  request,
}) => {
  const claim = `${E2E_BACKEND}/api/claims/CLM-1006`;
  await request.post(`${claim}/start`);
  await recordDecision(request, claim, {
    decision: "approve",
    payout: 1100,
    reason: "The treatment is covered.",
    policy_section: "7. Emergency Medical",
  });
  await page.goto("/#/claims/CLM-1006");
  await page.getByRole("button", { name: "Send back" }).click();
  const note = "Check the clinic bill against the pharmacy receipt.";
  await page.getByLabel("What the agent should look at again").fill(note);
  await page.getByRole("button", { name: "Send back to the agent" }).click();
  await expect(page.getByText("Sent back to the agent")).toBeVisible();
  await expect(page.getByText(/Sent back by Dana Whitfield on/)).toBeVisible();
  await expect(
    page.getByText(`Sent back by Dana Whitfield: ${note}`),
  ).toBeVisible();
  const calls = await request.get(`${E2E_AGENT}/calls`);
  expect(await calls.json()).toContain(
    '{"operation":"resume_claim","claim_id":"CLM-1006"}',
  );
  // Sent back once: it no longer waits for sign-off.
  const again = await request.post(`${claim}/send-back`, {
    data: { note },
    headers: await asHandler(request),
  });
  expect(again.status()).toBe(409);
});
