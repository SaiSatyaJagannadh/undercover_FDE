import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Handler } from "./api";
import { Copilot } from "./Copilot";
import type { Conversation, CopilotStep } from "./copilotApi";
import { HandlerContext } from "./handler";
import { Markdown } from "./Markdown";

const dana: Handler = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  email: "dana.whitfield@undercover.example",
  can_approve_over_limit: true,
};

const at = "2026-12-29T10:00:00+00:00";

function step(fields: Partial<CopilotStep>): CopilotStep {
  return {
    step_id: 1,
    at,
    kind: "tool",
    text: "",
    state: "done",
    seconds: null,
    detail: {},
    ...fields,
  };
}

const steps: CopilotStep[] = [
  step({ step_id: 1, kind: "message", text: "What needs me?" }),
  step({
    step_id: 2,
    kind: "memory",
    text: "Remembered about you",
    seconds: 0.2,
    detail: { found: ["Dana likes amounts first."] },
  }),
  step({
    step_id: 3,
    text: "get_claim CLM-1002",
    seconds: 0.4,
    detail: {
      tool: "get_claim",
      kind: "claims",
      input: { claim_id: "CLM-1002" },
      output: '{"claim_id":"CLM-1002"}',
    },
  }),
  step({
    step_id: 4,
    text: "lookup_term Trip",
    seconds: 0.3,
    detail: {
      kind: "context",
      input: { term: "Trip" },
      output: "{}",
      files: [
        {
          file: "glossary.yaml",
          source: {
            system: "Policy wording",
            owner: "Data governance",
            reviewed: "2026-01-01",
          },
        },
      ],
    },
  }),
  step({
    step_id: 5,
    text: "send_back_claim CLM-1001",
    state: "refused",
    detail: { kind: "action", action: true, output: "Refused (409)" },
  }),
  step({
    step_id: 6,
    kind: "answer",
    text: "**CLM-1002** needs you.\n\n| Claim | Payout |\n|---|---|\n| CLM-1002 | $1,150.00 |",
    detail: { model_calls: 3, cost: 0.0021, seconds: 4.2 },
  }),
];

function conversation(fields: Partial<Conversation>): Conversation {
  return {
    conversation_id: "c1",
    title: "What needs me?",
    status: "idle",
    turn_started_at: at,
    steps,
    ...fields,
  };
}

/** Our app, as the sidebar sees it: answers by method and path. */
function stubCopilot(shown: Conversation, refusal: string | null = null) {
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    let body: unknown = {};
    let status = 200;
    if (method === "POST" && refusal) {
      body = { detail: refusal };
      status = 409;
    } else if (method === "POST" && url === "/api/conversations")
      body = { conversation_id: "c1" };
    else if (url === "/api/conversations")
      body = [
        { conversation_id: "c1", title: "What needs me?", created_at: at },
      ];
    else if (url === "/api/conversations/c1") body = shown;
    return Promise.resolve(new Response(JSON.stringify(body), { status }));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function show() {
  render(
    <HandlerContext value={dana}>
      <Copilot />
    </HandlerContext>,
  );
}

async function ask(text: string) {
  const box = screen.getByLabelText("Ask the Copilot");
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
  await screen.findByText(text);
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("greets the handler by first name with suggestions", () => {
  stubCopilot(conversation({}));
  show();
  expect(screen.getByText("Hello, Dana.")).toBeDefined();
  expect(
    screen.getByRole("button", {
      name: "Are we meeting the success criteria we agreed?",
    }),
  ).toBeDefined();
  expect(screen.getByText("Signed in as Dana Whitfield")).toBeDefined();
});

it("collapses to a tab and remembers it", () => {
  stubCopilot(conversation({}));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Collapse the Copilot" }));
  expect(localStorage.getItem("copilot")).toBe("closed");
  fireEvent.click(screen.getByRole("button", { name: "Open the Copilot" }));
  expect(screen.getByLabelText("Ask the Copilot")).toBeDefined();
  expect(localStorage.getItem("copilot")).toBe("open");
});

it("sends a message with a fresh sign-in and shows each step", async () => {
  const fetchMock = stubCopilot(conversation({}));
  show();
  await ask("What needs me?");
  const sent = fetchMock.mock.calls.find(
    ([url, init]) => url === "/api/conversations" && init?.method === "POST",
  );
  expect(sent?.[1]?.headers).toMatchObject({
    Authorization: "Bearer fresh-token",
  });
  expect(sent?.[1]?.body).toBe(JSON.stringify({ message: "What needs me?" }));
  expect(await screen.findByText("get_claim CLM-1002")).toBeDefined();
  expect(screen.getByText("Refused")).toBeDefined();
  expect(screen.getByText("3 model calls, $0.0021, 4.2s")).toBeDefined();
  const answer = screen.getByText("needs you.").closest(".bubble");
  expect(within(answer as HTMLElement).getByRole("table")).toBeDefined();
  expect(
    within(answer as HTMLElement).getAllByRole("link", { name: "CLM-1002" }),
  ).toHaveLength(2);
});

it("opens a card to show what was asked, what came back and its file", async () => {
  stubCopilot(conversation({}));
  show();
  await ask("What needs me?");
  fireEvent.click(await screen.findByText("lookup_term Trip"));
  expect(
    screen.getByText("From glossary.yaml, Policy wording, owned by", {
      exact: false,
    }),
  ).toBeDefined();
  fireEvent.click(screen.getByText("Remembered about you"));
  expect(screen.getByText("Dana likes amounts first.")).toBeDefined();
});

it("shows a confirmation and sends the answer", async () => {
  const card = step({
    step_id: 7,
    kind: "confirmation",
    state: "waiting",
    text: "Sign off CLM-1002 and pay $1,150.00?",
    detail: {
      claim_id: "CLM-1002",
      customer: "Maya Patel",
      amount: 1150,
      reason: "The suitcase is covered.",
    },
  });
  const fetchMock = stubCopilot(
    conversation({ status: "waiting", steps: [steps[0], card] }),
  );
  show();
  await ask("Sign off CLM-1002");
  expect(await screen.findByText("Maya Patel")).toBeDefined();
  expect(screen.getByText("$1,150.00")).toBeDefined();
  const box = screen.getByLabelText<HTMLTextAreaElement>("Ask the Copilot");
  expect(box.disabled).toBe(true);
  expect(box.placeholder).toBe("Please answer the confirmation first");
  fireEvent.click(screen.getByRole("button", { name: "Sign off and pay" }));
  await vi.waitFor(() => {
    const answered = fetchMock.mock.calls.find(
      ([url]) => url === "/api/conversations/c1/confirmation",
    );
    expect(answered?.[1]?.body).toBe(JSON.stringify({ sign_off: true }));
  });
});

it("shows an answered confirmation", async () => {
  const card = step({
    kind: "confirmation",
    state: "refused",
    detail: { claim_id: "CLM-1002", amount: 1150, answer: "cancel" },
  });
  stubCopilot(conversation({ steps: [card] }));
  show();
  await ask("Again");
  expect(await screen.findByText("You cancelled.")).toBeDefined();
});

it("says when a turn has stopped or failed", async () => {
  const failed = step({ kind: "error", text: "Something went wrong" });
  stubCopilot(conversation({ status: "stopped", steps: [failed] }));
  show();
  await ask("Hello");
  expect(
    await screen.findByText(
      "This turn stopped. Send a new message to carry on.",
    ),
  ).toBeDefined();
  expect(screen.getByRole("alert").textContent).toBe("Something went wrong");
});

it("passes on a refusal", async () => {
  stubCopilot(conversation({}), "The Copilot isn't running");
  show();
  const box = screen.getByLabelText("Ask the Copilot");
  fireEvent.change(box, { target: { value: "Hi" } });
  fireEvent.submit(box);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "The Copilot isn't running",
  );
});

it("checks for new steps every second while the Copilot works", async () => {
  const fetchMock = stubCopilot(
    conversation({
      status: "working",
      steps: [step({ text: "list_claims", state: "working" })],
    }),
  );
  show();
  await ask("Hello");
  expect(await screen.findByText("The Copilot is working")).toBeDefined();
  expect(screen.getByLabelText("Working")).toBeDefined();
  const reads = () =>
    fetchMock.mock.calls.filter(([url]) => url === "/api/conversations/c1")
      .length;
  const before = reads();
  await vi.waitFor(
    () => {
      expect(reads()).toBeGreaterThan(before + 1);
    },
    { timeout: 3000 },
  );
});

it("picks up an earlier conversation", async () => {
  stubCopilot(conversation({}));
  show();
  const earlier = await screen.findByLabelText("Earlier conversations");
  await screen.findByRole("option", { name: "What needs me?" });
  fireEvent.change(earlier, { target: { value: "c1" } });
  expect(await screen.findByText("get_claim CLM-1002")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  expect(screen.getByText("Hello, Dana.")).toBeDefined();
});

it("formats markdown: headings, lists, bold and code", () => {
  render(
    <Markdown
      text={
        "# Today\n\n- one **two**\n- `three`\n\n1. first\n2. second\n\nA line\nand another"
      }
    />,
  );
  expect(screen.getByRole("heading", { name: "Today" })).toBeDefined();
  expect(screen.getAllByRole("list")).toHaveLength(2);
  expect(screen.getByText("two").closest("strong")).not.toBeNull();
  expect(screen.getByText("three").tagName).toBe("CODE");
  expect(screen.getByText("first").closest("ol")).not.toBeNull();
});
