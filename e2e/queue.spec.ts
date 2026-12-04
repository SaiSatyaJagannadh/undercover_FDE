import { expect, test } from "@playwright/test";

test("the queue lists the claims and opens one", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("row")).toHaveCount(26);
  await page.getByRole("link", { name: "CLM-1004" }).click();
  await expect(
    page.getByText("Checked bag arrived 31 hours late"),
  ).toBeVisible();
  await expect(page.getByText("Policy POL-2004")).toBeVisible();
});
