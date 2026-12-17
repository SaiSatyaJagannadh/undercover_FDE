export type Status =
  | "waiting"
  | "in_progress"
  | "waiting_for_signoff"
  | "decided"
  | "needs_handler";

export interface ClaimSummary {
  claim_id: string;
  summary: string;
  claim_type: string;
  amount_claimed: number;
  submitted_on: string;
  status: Status;
  decision: string | null;
  payout: number | null;
  paid_amount: number | null;
  reason: string | null;
  started_at: string | null;
  decided_at: string | null;
}

export interface Decision {
  decision: string;
  payout: number;
  reason: string;
  policy_section: string;
  decided_at: string;
  signed_off_by: string | null;
  signed_off_at: string | null;
  paid_amount: number | null;
  paid_at: string | null;
}

export interface Step {
  at: string;
  text: string;
}

export interface Claim {
  claim_id: string;
  policy_id: string;
  customer_id: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  summary: string;
  story: string;
  items: { description: string; category: string; amount: number }[];
  amount_claimed: number;
  documents: { name: string; type: string; content: string }[];
  status: Status;
  decision: Decision | null;
  steps: Step[];
}

export interface Policy {
  policy_id: string;
  plan: string;
  add_ons: string[];
  purchased_on: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
}

export async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok)
    throw new Error(`${url} returned ${String(response.status)}`);
  return (await response.json()) as T;
}

export function money(amount: number): string {
  return amount.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

export function duration(from: string, to: string | null): string {
  const end = to ? Date.parse(to) : Date.now();
  const seconds = Math.max(0, Math.round((end - Date.parse(from)) / 1000));
  const minutes = Math.floor(seconds / 60);
  return minutes
    ? `${String(minutes)}m ${String(seconds % 60)}s`
    : `${String(seconds)}s`;
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function label(text: string): string {
  const words = text.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const STATUS_LABELS: Record<Status, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  waiting_for_signoff: "Waiting for sign-off",
  decided: "Decided",
  needs_handler: "Left for a handler",
};

export interface RunClaim {
  claim_id: string;
  status: Status;
  decision: string | null;
  payout: number | null;
  paid_amount: number | null;
  cost: number;
  seconds: number;
  started_at: string | null;
}

export interface RunSummary {
  approved: number;
  declined: number;
  referred: number;
  waiting_for_signoff: { claim_id: string; payout: number }[];
  left_for_handler: string[];
  in_progress: string[];
}

export interface Run {
  run_id: number;
  kind: "dispatch" | "evaluation";
  n: number;
  dataset: string | null;
  tiny: boolean;
  model: string;
  reasoning_effort: string;
  status: "running" | "finished" | "stopped";
  started_at: string;
  finished_at: string | null;
  claims: RunClaim[];
  cost: number;
  seconds: number;
  summary: RunSummary | null;
}

export function seconds(total: number): string {
  const whole = Math.round(total);
  const minutes = Math.floor(whole / 60);
  return minutes
    ? `${String(minutes)}m ${String(whole % 60)}s`
    : `${String(whole)}s`;
}

export function cost(amount: number): string {
  return `$${amount.toFixed(4)}`;
}

/** Post to the backend; a refusal comes back as its detail. */
export async function post(url: string, body: unknown): Promise<string | null> {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.ok) return null;
  const refusal = (await response.json()) as { detail?: unknown };
  return typeof refusal.detail === "string"
    ? refusal.detail
    : `The start was refused (${String(response.status)}).`;
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  can_approve_over_limit: boolean;
}
