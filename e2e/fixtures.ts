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

interface Decision {
  decision: "approve" | "decline" | "refer";
  payout: number;
  reason: string;
  policy_section: string;
}

/** Work out a payout of exactly `payout` on any claim: one expense under
 * emergency medical for the payout plus the plan's deductible, which a first
 * calculation of a large amount shows in full. */
async function calculate(
  request: APIRequestContext,
  claim: string,
  payout: number,
) {
  const workOut = async (amount: number) => {
    const line = { description: "Treatment", amount, quantity: 1 };
    const response = await request.post(`${claim}/payout`, {
      data: {
        benefit: "emergency_medical",
        lines: [{ ...line, kind: "expense", nights: 0, hours: 0 }],
        paid_by_others: 0,
      },
    });
    return (await response.json()) as {
      calculation: { step: string; amount: number }[];
    };
  };
  const first = await workOut(10_000);
  const deductible = -first.calculation
    .filter((step) => step.step === "Less the deductible")
    .reduce((sum, step) => sum + step.amount, 0);
  await workOut(payout + deductible);
}

/** Record a decision on a claim as the agent does (claims manual section 14): an
 * approval's calculation first, and who made it. `claim` is the claim's URL. */
export async function recordDecision(
  request: APIRequestContext,
  claim: string,
  decision: Decision,
) {
  if (decision.decision === "approve")
    await calculate(request, claim, decision.payout);
  return request.post(`${claim}/decision`, {
    data: { ...decision, decided_by: "The UnderCover Agent, version 1" },
  });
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
