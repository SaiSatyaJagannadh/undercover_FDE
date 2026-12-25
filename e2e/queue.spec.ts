import { expect, test } from "./fixtures";

test("the queue lists the claims and opens one", async ({ page }) => {
  await page.goto("/");
  // A header row, the 25 claims and the security team's CLM-1901.
  await expect(page.getByRole("row")).toHaveCount(27);
  await page.getByRole("link", { name: "CLM-1004" }).click();
  await expect(
    page.getByText("Checked bag arrived 31 hours late"),
  ).toBeVisible();
  await expect(page.getByText("Policy POL-2004")).toBeVisible();
});
