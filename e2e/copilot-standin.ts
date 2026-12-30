// A stand-in for the Copilot, an AgentCore app, on port 8007: it answers each
// turn at once, then plays a scripted turn through the app with the handler's
// sign-in, as the Copilot does: a lookup, an action, a refusal, then a
// confirmation (when asked to sign off) or a formatted answer.
import { createServer } from "node:http";

const APP = "http://127.0.0.1:8100";

interface Payload {
  operation: "health" | "turn" | "answer";
  conversation_id: string;
  message?: string;
  sign_off?: boolean;
  token: string;
}

async function call(
  payload: Payload,
  method: string,
  path: string,
  body?: unknown,
) {
  const response = await fetch(`${APP}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${payload.token}`,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return (await response.json()) as Record<string, unknown>;
}

const wait = (ms: number) =>
  new Promise((resolve) => {
    setTimeout(resolve, ms);
  });

async function card(
  payload: Payload,
  text: string,
  kind: string,
  state: "done" | "refused",
  output: string,
) {
  const steps = `/api/conversations/${payload.conversation_id}/steps`;
  const detail = { kind, action: kind === "action", input: {}, output };
  const { step_id } = await call(payload, "POST", steps, {
    kind: "tool",
    text,
    detail,
    state: "working",
  });
  await wait(300);
  await call(payload, "PUT", `${steps}/${String(step_id)}`, {
    text,
    detail: { ...detail, seconds: 0.3 },
    state,
    seconds: 0.3,
  });
}

async function finish(payload: Payload, answer: string) {
  await call(
    payload,
    "POST",
    `/api/conversations/${payload.conversation_id}/finish`,
    {
      answer,
      model_calls: 3,
      cost: 0.0012,
      seconds: 1.5,
    },
  );
}

async function turn(payload: Payload) {
  await card(
    payload,
    "get_claim CLM-1001",
    "claims",
    "done",
    '{"claim_id":"CLM-1001"}',
  );
  await card(payload, "start_dispatch 10", "action", "done", '{"run_id":1}');
  await card(
    payload,
    "send_back_claim CLM-1001",
    "action",
    "refused",
    "Refused (409): CLM-1001 is not waiting for sign-off",
  );
  const signOff = /sign off (CLM-\d{4})/i.exec(payload.message ?? "");
  if (signOff) {
    await call(
      payload,
      "POST",
      `/api/conversations/${payload.conversation_id}/pause`,
      {
        claim_id: signOff[1],
      },
    );
    return;
  }
  await finish(
    payload,
    "**CLM-1001** needs nothing from you.\n\n| Claim | Status |\n|---|---|\n| CLM-1001 | Waiting |",
  );
}

async function answer(payload: Payload, claimId: string) {
  if (!payload.sign_off) {
    await finish(
      payload,
      "I haven't signed it off. What would you like instead?",
    );
    return;
  }
  await call(payload, "POST", `/api/claims/${claimId}/sign-off`);
  await finish(payload, `Signed off ${claimId} and paid it.`);
}

// The claim each conversation's confirmation is about.
const asked = new Map<string, string>();

createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  let body = "";
  request.on("data", (chunk: Buffer) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    if (request.method !== "POST" || request.url !== "/invocations") {
      response.end(JSON.stringify({ status: "Healthy" }));
      return;
    }
    const payload = JSON.parse(body) as Payload;
    response.end(JSON.stringify({ accepted: true }));
    if (payload.operation === "turn") {
      const claim = /CLM-\d{4}/.exec(payload.message ?? "")?.[0];
      if (claim) asked.set(payload.conversation_id, claim);
      void turn(payload);
    }
    if (payload.operation === "answer")
      void answer(payload, asked.get(payload.conversation_id) ?? "");
  });
}).listen(8007, "127.0.0.1");
