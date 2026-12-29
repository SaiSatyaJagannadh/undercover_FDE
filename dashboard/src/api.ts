import { accessToken } from "./auth";

export type Status =
  | "waiting"
  | "in_progress"
  | "waiting_for_signoff"
  | "sent_back"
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
  payment_refused: string | null;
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
  payment_refused: string | null;
  calculation: Calculation | null;
  decided_by: string | null;
  manual_version: string | null;
}

/** An approval's calculation, as calculate_payout worked it out. */
export interface Calculation {
  lines: { step: string; amount: number }[];
  payout: number;
}

export interface Source {
  system: string;
  owner: string;
  reviewed: string;
}

export interface Step {
  at: string;
  text: string;
  kind: "step" | "tool_call" | "lookup" | "memory" | "refusal";
  detail: {
    looked_up?: string;
    files?: { file: string; source: Source }[];
    by?: string;
  };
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
  evaluation_id: number | null;
  decision: Decision | null;
  sent_back: SentBack[];
  steps: Step[];
}

/** A decision a senior handler sent back to the agent, with their note. */
export interface SentBack {
  decision: Decision;
  note: string;
  sent_back_by: string;
  sent_back_by_name: string | null;
  sent_back_at: string;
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

/** Get from the backend as the signed-in handler. */
export async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url, {
    headers: { Authorization: `Bearer ${await accessToken()}` },
  });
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
  sent_back: "Sent back",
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
  stopped_why: string | null;
  started_at: string;
  finished_at: string | null;
  claims: RunClaim[];
  cost: number;
  seconds: number;
  summary: RunSummary | null;
}

export interface Measures {
  grade: number | null;
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  cost_per_claim: number;
  seconds_per_claim: number;
  run_seconds: number | null;
}

export interface ScoredClaim extends RunClaim {
  original_id: string;
  reason: string | null;
  handler_decision: string;
  handler_payout: number;
  right: boolean;
  mistake_cost: number;
  grade: number | null;
  letter: "F" | "C" | "B" | "A" | null;
  same_grounds: number | null;
  same_section: number | null;
}

export type Evaluation = Omit<Run, "claims" | "summary"> & {
  version: number;
  judge_cost: number;
  measures: Measures;
};

/** The judge's average grade, from 0 (F) to 3 (A). */
export function grade(average: number | null): string {
  return average === null ? "Not graded" : average.toFixed(2);
}

/** One of the judge's checks, kept as a probability and shown as yes or no. */
export function yesNo(probability: number | null): string {
  if (probability === null) return "Not graded";
  return probability >= 0.5 ? "Yes" : "No";
}

export type EvaluationDetail = Evaluation & { claims: ScoredClaim[] };

export function percent(share: number): string {
  return `${String(Math.round(share * 100))}%`;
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

/** Post a handler's action to the backend, signed in; a refusal comes back as its detail. */
export function post(url: string, body: unknown): Promise<string | null> {
  return send("POST", url, body);
}

/** Send a handler's action to the backend, signed in; a refusal comes back as its detail. */
export async function send(
  method: "POST" | "PUT",
  url: string,
  body: unknown,
): Promise<string | null> {
  const response = await fetch(url, {
    method,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${await accessToken()}`,
    },
    body: JSON.stringify(body),
  });
  if (response.ok) return null;
  const refusal = (await response.json()) as { detail?: unknown };
  return typeof refusal.detail === "string"
    ? refusal.detail
    : `The request was refused (${String(response.status)}).`;
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  email: string;
  can_approve_over_limit: boolean;
}

const SETS: Record<string, string> = {
  evaluation: "Evaluation set",
  held_out: "Held-out set",
};

export function setName(
  run: Readonly<{ dataset: string | null; tiny: boolean }>,
) {
  const name = SETS[run.dataset ?? ""] ?? "";
  return run.tiny ? `${name}, tiny` : name;
}

export interface Change {
  kind: "added" | "removed" | "same";
  text: string;
}

export interface Version {
  version: number;
  instructions: string;
  model: string;
  reasoning_effort: string;
  reason: string;
  proposed_by: string;
  approved_by: string;
  created_at: string;
  verdict: "kept" | "rolled_back" | null;
  changes: Change[];
  model_before?: string;
  reasoning_effort_before?: string;
}

export interface Configuration {
  current: number;
  versions: Version[];
}

export interface ModelAllowed {
  model: string;
  reasoning_efforts: string[];
  input_price: number;
  output_price: number;
}

export interface Margins {
  accuracy: number;
  grade: number;
  cost_per_claim: number;
  seconds_per_claim: number;
}

export interface PlatformSettings {
  approval_limit: number;
  objectives: { accuracy: number; grade: number };
  noise: Margins;
  tolerance: Margins;
  round_spending_limit: number;
  agents_at_once: number;
}

export interface SettingsChange {
  name: keyof PlatformSettings;
  value: unknown;
  at: string;
  handler: string;
}

export interface SettingsPage {
  settings: PlatformSettings;
  models_allowed: ModelAllowed[];
  changes: SettingsChange[];
}

export type Stage =
  | "first_evaluations"
  | "improving"
  | "waiting_for_change"
  | "evaluating"
  | "verdict"
  | "waiting_for_recipe"
  | "finished"
  | "stopped";

export interface RoundEvent {
  at: string;
  kind: string;
  text: string;
  handler: string | null;
}

export interface HeldOutScores {
  runs: number;
  accuracy: number;
  grade: number | null;
  cost_per_claim: number;
}

export type RoundVerdict = "kept" | "rolled_back" | null;

export interface RoundEvaluation {
  run_id: number;
  dataset: string;
  version: number;
  status: Run["status"];
  claims: number;
  /** The measures, once the evaluation has finished. */
  measures: Measures | null;
}

export interface Round {
  round_id: number;
  stage: Stage;
  evaluations_done: number;
  recipe_version: number;
  base_version: number;
  settings: PlatformSettings;
  version_tried: number | null;
  reason: string | null;
  before: HeldOutScores | null;
  after: HeldOutScores | null;
  verdict: RoundVerdict;
  why: string | null;
  proposal: {
    kind: "change" | "recipe";
    args: Record<string, string>;
    changes: Change[];
    model_before?: string;
    reasoning_effort_before?: string;
  } | null;
  started_by: string;
  started_at: string;
  finished_at: string | null;
  events: RoundEvent[];
  evaluations: RoundEvaluation[];
  spent: {
    improver: number;
    evaluations: number;
    judge: number;
    total: number;
  };
}

/** What a round has cost, beside its spending limit. */
export function spentOf(round: Round): string {
  const limit = round.settings.round_spending_limit;
  return `${cost(round.spent.total)} of $${limit.toFixed(2)}`;
}

export interface ChartPoint {
  version: number;
  model: string;
  accuracy: number;
  grade: number | null;
  verdict: RoundVerdict;
}

export interface Rounds {
  rounds: Round[];
  open: number | null;
  chart: ChartPoint[];
  current: number;
}

export interface Recipe {
  version: number;
  recipe: string;
  reason: string;
  proposed_by: string;
  approved_by: string | null;
  created_at: string;
  changes: Change[];
}

/** What each stage of a round means, as the Improvement page says it. */
export const STAGES: Record<Stage, string> = {
  first_evaluations: "First evaluations",
  improving: "The improver is working",
  waiting_for_change: "A change is waiting for approval",
  evaluating: "Evaluations",
  verdict: "Verdict",
  waiting_for_recipe: "A new recipe is waiting for approval",
  finished: "Finished",
  stopped: "Stopped",
};
