# Deploying to AWS

## What runs where

| Piece                                 | Service                                                       | Notes                                                                                  |
| ------------------------------------- | ------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| App (FastAPI and the built dashboard) | Lambda + Function URL (`undercover-app`)                      | Mangum. A zip with Linux wheels built by `uv pip install --target … --python-platform` |
| Context layer                         | Lambda + Function URL (`undercover-context`)                  | SigV4 only                                                                             |
| Worker agents                         | AgentCore Runtime `undercover_default_agent`                  | One session per run. Async tasks keep it alive                                         |
| Copilot                               | AgentCore Runtime `undercover_default_copilot`                | Session id = conversation id                                                           |
| Tools for agents                      | AgentCore Gateway (MCP), two targets                          | Cedar Policy engine: allow app tools, allow context tools, forbid payments over $1,000 |
| Memory                                | Two AgentCore Memories                                        | Per customer (Semantic, Summary); per person (User Preference, Semantic)               |
| Secrets                               | AgentCore Identity (credential providers, in Secrets Manager) | Fetched on a session's first request                                                   |
| Database and auth                     | Supabase (transaction pooler on port **6543**, Auth)          | Not on AWS                                                                             |

## The order (as in `labs/week3day5_lab1.ipynb`)

1. **The app.** `npm run build`, then `aws.deploy_app(env)` with `DATABASE_URL` (on :6543), `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY`. It updates the function in place, so the URL is kept.
2. **The context layer:** `aws.deploy_context()`.
3. **The Gateway and the Policy:** `aws.create_gateway(app_url, context_url, API_KEY)`. It creates the API-key credential provider, the role, two targets, the policy engine and three policies. It takes about a minute.
4. **The Memories:** `aws.create_memory()` for the worker agents. The Copilot's Memory is created with `create_memory(name=…, memoryStrategies=[userPreference…, semantic…], namespaceTemplates=["/handlers/{actorId}/…/"])`. Each takes about 2.5 minutes.
5. **`agentcore/.env.local`:** write three secrets (`AGENTCORE_CREDENTIAL_*`) and the settings (`UNDERCOVER_API`, `UNDERCOVER_GATEWAY_URL`, the Memory ids) with `set_key`. Git ignores this file.
6. **`agentcore deploy`:** takes about 10 minutes. It uses the CDK bootstrap and creates the stack `AgentCore-<project>-default` with both runtimes, their roles and the credentials. Each runtime is listed in `agentcore/agentcore.json`, with its entry point and `additionalPolicies` (for example, `copilot_policy.json` for the Gateway and its Memory).
7. **Wire the app to the runtimes:**
   - `iam.put_role_policy` lets the app's role call `bedrock-agentcore:InvokeAgentRuntime` on both ARNs and their `runtime-endpoint/*`.
   - `lambda.update_function_configuration` sets `UNDERCOVER_AGENT_RUNTIME` and `UNDERCOVER_COPILOT_RUNTIME`, then waits for `function_updated_v2`.
8. **Reseed** (`npm run seed`). Then a **health check** on each runtime: `invoke_agent_runtime(payload={"operation":"health"})`, which takes 8 to 10 seconds the first time.
9. **The live handover**, then a check of the Memory records with `list_memory_records(memoryId, namespace=…)`.
10. **Logs:** `agentcore log runtime --name copilot --since 15m`.

## Cost

- **Idle:** about $3 a month. That's $0.40 per secret in Secrets Manager (about 5 of them) plus $1 a month for the CDK bootstrap's KMS key. Lambda and Runtime cost nothing while idle.
- **In use:** a cent or two of Runtime per handover, and models are paid per call.
- **Supabase free plan:** pauses after about 7 days with no activity, with the data kept. Fix it by clicking Restore project in the dashboard within 90 days. To prevent it, a daily ping that reads the database (for example, a GitHub Actions cron). GitHub disables scheduled jobs after 60 days without commits.
- **Showcase mode:** tear down AgentCore and keep the Lambda app and Supabase, for about $0. The agents' features show "isn't running" messages, and the history stays visible.
- **Teardown:** `labs/week3day5_lab2.ipynb` deletes everything.

## Laptop parity

`npm run dev` runs the same pieces locally:

- the backend on :8000;
- the worker agents' AgentCore app on :8080;
- the Copilot on :8081;
- the context layer on :8006;
- the dashboard on :5173.

The service modules switch between laptop URLs and Runtime by whether `*_RUNTIME` is set. `python -m runtime.copilot` runs a runtime's entry point exactly as Runtime would.
