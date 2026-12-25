import { E2E_BACKEND } from "../playwright.config";
import { asHandler, expect, test } from "./fixtures";

test("the configuration shows the current version and its instructions", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Configuration" }).click();
  await expect(page.getByText("Current version: 1")).toBeVisible();
  await page
    .getByText("The instructions, as the claim agent reads them")
    .click();
  await expect(
    page.getByText("You are a claims handler at UnderCover"),
  ).toBeVisible();
});

test("a senior handler changes a setting after confirming", async ({
  page,
  request,
}) => {
  await page.goto("/#/settings");
  await page.getByLabel(/Claim agents at once/).fill("12");
  await page.getByRole("button", { name: "Save changes" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Save changes" })
    .click();
  await expect(page.getByText("Saved.", { exact: false })).toBeVisible();
  await expect(
    page.getByRole("cell", { name: "Dana Whitfield" }),
  ).toBeVisible();
  const saved = await request.get(`${E2E_BACKEND}/api/settings`, {
    headers: await asHandler(request),
  });
  const { settings } = (await saved.json()) as {
    settings: { agents_at_once: number };
  };
  expect(settings.agents_at_once).toBe(12);
});

test("the appearance switches and the browser remembers it", async ({
  page,
}) => {
  await page.goto("/#/settings");
  await page.getByLabel("Dark").check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByLabel("Dark")).toBeChecked();
});
