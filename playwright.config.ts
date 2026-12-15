import { defineConfig } from "@playwright/test";

// The end-to-end tests run their own backend and dashboard on their own
// ports, with a freshly seeded database, so they never touch the dev database.
export const E2E_BACKEND = "http://127.0.0.1:8100";
// A stand-in for the agent's service, so a sign-off never reaches the real one.
export const E2E_AGENT = "http://127.0.0.1:8003";

export default defineConfig({
  testDir: "e2e",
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
      },
    },
    {
      command: "node e2e/agent-standin.ts",
      url: `${E2E_AGENT}/calls`,
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      env: { BACKEND_URL: E2E_BACKEND },
    },
  ],
});
