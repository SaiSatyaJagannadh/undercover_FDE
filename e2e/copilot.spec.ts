import { E2E_BACKEND } from "../playwright.config";
import { expect, recordDecision, test } from "./fixtures";

test("the Copilot shows its steps as it goes and a formatted answer", async ({
  page,
}) => {
  const copilot = page.getByRole("complementary", { name: "The Copilot" });
  await expect(copilot.getByText("Hello, Dana.")).toBeVisible();
  await expect(copilot.getByText("Signed in as Dana Whitfield")).toBeVisible();
  const box = copilot.getByLabel("Ask the Copilot");
  await box.fill("What needs me?");
  await box.press("Enter");

  await expect(copilot.getByText("get_claim CLM-1001")).toBeVisible();
  await expect(copilot.getByText("start_dispatch 10")).toBeVisible();
  await expect(copilot.getByText("Refused")).toBeVisible();
  await expect(copilot.getByRole("table")).toBeVisible();
  await expect(copilot.getByText("3 model calls, $0.0012, 1.5s")).toBeVisible();
  await copilot.getByText("send_back_claim CLM-1001").click();
  await expect(copilot.getByText("is not waiting for sign-off")).toBeVisible();

  // A claim id links to the claim's page, beside the sidebar.
  await copilot.getByRole("link", { name: "CLM-1001" }).first().click();
  await expect(page).toHaveURL(/#\/claims\/CLM-1001$/);
  await expect(copilot).toBeVisible();

  // The conversation is kept: after a reload it's an earlier conversation.
  await page.reload();
  await copilot
    .getByLabel("Earlier conversations")
    .selectOption({ label: "What needs me?" });
  await expect(copilot.getByText("get_claim CLM-1001")).toBeVisible();
});

test("the Copilot asks before it signs off and pays", async ({
  page,
  request,
}) => {
  const claim = `${E2E_BACKEND}/api/claims/CLM-1020`;
  await request.post(`${claim}/start`);
  await recordDecision(request, claim, {
    decision: "approve",
    payout: 1200,
    reason: "The treatment is covered.",
    policy_section: "7. Emergency Medical",
  });
  const copilot = page.getByRole("complementary", { name: "The Copilot" });
  const box = copilot.getByLabel("Ask the Copilot");
  await box.fill("Please sign off CLM-1020");
  await box.press("Enter");

  const card = copilot.getByRole("region", { name: "Confirm the sign-off" });
  await expect(card.getByText("$1,200.00")).toBeVisible();
  await expect(card.getByText("The treatment is covered.")).toBeVisible();
  await expect(box).toBeDisabled();
  await expect(box).toHaveAttribute(
    "placeholder",
    "Please answer the confirmation first",
  );
  // Still there after a reload.
  await page.reload();
  await copilot
    .getByLabel("Earlier conversations")
    .selectOption({ label: "Please sign off CLM-1020" });
  await card.getByRole("button", { name: "Sign off and pay" }).click();
  await expect(card.getByText("You signed off.")).toBeVisible();
  await expect(
    copilot.getByText("Signed off CLM-1020 and paid it."),
  ).toBeVisible();
  const paid = (await (await request.get(claim)).json()) as {
    decision: { paid_amount: number; signed_off_by: string };
  };
  expect(paid.decision).toMatchObject({
    paid_amount: 1200,
    signed_off_by: "HND-01",
  });
});

test("the Copilot collapses to a tab and stays collapsed", async ({ page }) => {
  await page.getByRole("button", { name: "Collapse the Copilot" }).click();
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Open the Copilot" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Open the Copilot" }).click();
  await expect(
    page.getByRole("complementary", { name: "The Copilot" }),
  ).toBeVisible();
});
