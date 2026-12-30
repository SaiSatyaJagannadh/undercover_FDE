import { defineConfig } from "@playwright/test";

// The end-to-end tests run their own backend and dashboard on their own
// ports, with a freshly seeded database, so they never touch the dev database.
export const E2E_BACKEND = "http://127.0.0.1:8100";
// A stand-in for the agent's service, so a sign-off never reaches the real one.
export const E2E_AGENT = "http://127.0.0.1:8003";
// A stand-in for Supabase Auth, so the handlers sign in without reaching Supabase.
export const E2E_AUTH = "http://127.0.0.1:8004";
export const E2E_PASSWORD = "e2e-password";
// The agent's API key on the test backend; the tests send it where they play the agent.
export const E2E_API_KEY = "e2e-api-key-0123456789abcdefghijklmn";
// A stand-in for the Copilot, which plays a scripted turn through the app.
export const E2E_COPILOT = "http://127.0.0.1:8007";
// A stand-in for the judge, so an evaluation is graded without calling Jev.
export const E2E_JUDGE = "http://127.0.0.1:8005";

export default defineConfig({
  testDir: "e2e",
  // One file at a time: the tests share one backend, which keeps one run going.
  workers: 1,
  outputDir: "e2e/test-results",
  reporter: "list",
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    {
      command: "uv run -m uvicorn backend.main:app --port 8100",
      url: `${E2E_BACKEND}/api/health`,
      env: {
        UNDERCOVER_DB: "e2e.db",
        UNDERCOVER_RESET: "1",
        UNDERCOVER_AGENT: E2E_AGENT,
        UNDERCOVER_AGENT_RUNTIME: "",
        UNDERCOVER_COPILOT: E2E_COPILOT,
        UNDERCOVER_COPILOT_RUNTIME: "",
        VITE_SUPABASE_URL: E2E_AUTH,
        OPENROUTER_DECISIONS_URL: E2E_JUDGE,
        OPENROUTER_API_KEY: "e2e",
        UNDERCOVER_API_KEY: E2E_API_KEY,
      },
    },
    {
      command: "node e2e/judge-standin.ts",
      url: `${E2E_JUDGE}/health`,
    },
    {
      command: "node e2e/agent-standin.ts",
      url: `${E2E_AGENT}/calls`,
    },
    {
      command: "node e2e/copilot-standin.ts",
      url: `${E2E_COPILOT}/ping`,
    },
    {
      command: "node e2e/auth-standin.ts",
      url: `${E2E_AUTH}/auth/v1/.well-known/jwks.json`,
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      env: {
        BACKEND_URL: E2E_BACKEND,
        UNDERCOVER_TEST: "1",
        VITE_SUPABASE_URL: E2E_AUTH,
        VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_e2e",
      },
    },
  ],
});
