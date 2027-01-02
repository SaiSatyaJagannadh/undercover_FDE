# The context layer

## What it is

The business's own governed knowledge, served to agents as **read-only MCP tools**. In UnderCover, data governance owned seven files in `context/`:

| File                   | Kind                                                               | Tool                               |
| ---------------------- | ------------------------------------------------------------------ | ---------------------------------- |
| `policy_wording.md`    | Numbered sections (`## 7. Emergency Medical`)                      | `search_documents`, `read_section` |
| `claims_manual.md`     | Numbered sections (§14 sets what a complete decision record needs) | `search_documents`, `read_section` |
| `glossary.yaml`        | Defined terms                                                      | `lookup_term`                      |
| `data_dictionary.yaml` | Field meanings                                                     | `describe_fields`                  |
| `plans.yaml`           | Plan limits (economy, premium, first)                              | `get_plan`                         |
| `claim_rules.yaml`     | Machine-readable rules                                             | `get_claim_rules`                  |
| `reference_data.yaml`  | Outside reference data                                             | `search_reference_data`            |

## How it was built (`context/server.py`)

- Each file carries **front matter or a `source` block**: its system, owner, review date and version.
- On startup, the server reads the YAML files and splits each Markdown document into its numbered sections with a regex on `^## (\d+)\. (.+)$`. It reads everything once, not per request.
- **Every answer goes through one function, `answer(name, **found)`,** which attaches the file name and its source. So every lookup can say "from claims_manual.md, owned by the head of claims operations, reviewed 2026-09-01".
- The server is a `FastMCP` server, with `ToolAnnotations` marking each tool read-only.
  - It runs locally on :8006.
  - On Lambda, it runs through Mangum with `build_server(on_lambda=True)` (stateless HTTP and transport security settings).
- **Access:**
  - On AWS, the Lambda Function URL requires SigV4 (403 without a signature).
  - The agents reach it through the AgentCore Gateway as a second target (`undercover-context___*` tools).
  - The Copilot filters the Gateway's tools to that prefix and strips it.
- **The dashboard shows which files each decision used** ("Context used", grouped by file), so a person can see what the decision rested on.

## Why it matters

- **Agents ground their decisions in the business's words, not the model's memory.**
- **Ownership is visible.** When a rule changes, its owner updates one file, and every agent sees it at once.
- **There are two layers of "no":** the Gateway's Cedar policy guards what the agent _does_ (no payment over the limit). The app's §14 check guards what it _writes_ (no incomplete decision record).

## To build one for a new domain

1. List the documents the human experts use. Get an owner and a review date for each.
2. Convert prose into numbered sections, and rules or limits into YAML.
3. Write one small read-only tool per kind of question, all returning through a single `answer()` that names the source.
4. Serve it with FastMCP. Deploy it to Lambda behind SigV4, and add it as a Gateway target.
5. Show the files used in the UI and in each recorded step.
6. Test the tools directly (no model needed), and test that an unsigned call is refused.
