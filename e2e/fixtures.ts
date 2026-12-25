import {
  expect,
  test as base,
  type APIRequestContext,
  type Page,
} from "@playwright/test";
import {
  E2E_API_KEY,
  E2E_AUTH,
  E2E_PASSWORD as PASSWORD,
} from "../playwright.config";

export const DANA = "dana.whitfield@undercover.example";
export const MARCUS = "marcus.oyelaran@undercover.example";

/** Sign in on the dashboard's sign-in page. */
export async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** The headers of an API request from a signed-in handler. */
export async function asHandler(request: APIRequestContext, email = DANA) {
  const response = await request.post(
    `${E2E_AUTH}/auth/v1/token?grant_type=password`,
    {
      data: { email, password: PASSWORD },
    },
  );
  const { access_token } = (await response.json()) as { access_token: string };
  return { Authorization: `Bearer ${access_token}` };
}

/** Every page needs a signed-in handler: each test's page starts signed in as Dana.
 * The tests' own API requests play the agent's side, so they carry its key. */
export const test = base.extend({
  page: async ({ page }, use) => {
    await signIn(page, DANA);
    await use(page);
  },
  request: async ({ playwright }, use) => {
    const request = await playwright.request.newContext({
      extraHTTPHeaders: { "X-API-Key": E2E_API_KEY },
    });
    await use(request);
    await request.dispose();
  },
});

export { expect };
