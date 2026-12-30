import { freshToken } from "./auth";
import type { Source } from "./api";

export type CardKind =
  "claims" | "customers" | "context" | "work" | "memory" | "action";

export type StepState = "working" | "done" | "refused" | "failed" | "waiting";

export interface CopilotStep {
  step_id: number;
  at: string;
  kind: "message" | "answer" | "tool" | "memory" | "confirmation" | "error";
  text: string;
  state: StepState;
  seconds: number | null;
  detail: {
    tool?: string;
    kind?: CardKind;
    action?: boolean;
    input?: Record<string, unknown>;
    output?: string;
    files?: { file: string; source: Source }[];
    found?: string[];
    query?: string;
    model_calls?: number;
    cost?: number;
    seconds?: number;
    claim_id?: string;
    customer?: string;
    amount?: number;
    reason?: string;
    answer?: "sign_off" | "cancel";
  };
}

export type TurnStatus = "idle" | "working" | "waiting" | "failed" | "stopped";

export interface Conversation {
  conversation_id: string;
  title: string;
  status: TurnStatus;
  turn_started_at: string;
  steps: CopilotStep[];
}

export interface ConversationSummary {
  conversation_id: string;
  title: string;
  created_at: string;
}

/** Send a message or an answer to the Copilot through our app, with a sign-in
 * renewed when it has less than 20 minutes left; a refusal comes back as its
 * detail. */
export async function sendToCopilot(
  url: string,
  body: unknown,
): Promise<{ data: unknown; refusal: string | null }> {
  const response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${await freshToken()}`,
    },
    body: JSON.stringify(body),
  });
  const data: unknown = await response.json();
  if (response.ok) return { data, refusal: null };
  const detail = (data as { detail?: unknown }).detail;
  return {
    data,
    refusal:
      typeof detail === "string"
        ? detail
        : `The request was refused (${String(response.status)}).`,
  };
}

const OPEN_KEY = "copilot";

/** Whether the sidebar is open: open until the handler collapses it, in this
 * browser. */
export function storedOpen(): boolean {
  return localStorage.getItem(OPEN_KEY) !== "closed";
}

export function storeOpen(open: boolean): void {
  localStorage.setItem(OPEN_KEY, open ? "open" : "closed");
}
