import { useState } from "react";
import { money } from "./api";
import type { CardKind, CopilotStep } from "./copilotApi";

// One small line icon for each kind of card, drawn in the text's color.
const ICONS: Record<CardKind, string> = {
  claims: "M6 3h9l4 4v14H6z M14 3v5h5 M9 12h7 M9 16h7",
  customers: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M4 21c0-4 3.6-7 8-7s8 3 8 7",
  context:
    "M4 5c3-1.5 6-1.5 8 0v15c-2-1.5-5-1.5-8 0z M12 5c2-1.5 5-1.5 8 0v15c-3-1.5-6-1.5-8 0",
  work: "M3 12h4l3-7 4 14 3-7h4",
  memory: "M7 3h10v18l-5-4-5 4z",
  action: "M13 2 4 14h7l-1 8 9-12h-7z",
};

export function Icon({ kind }: Readonly<{ kind: CardKind }>) {
  return (
    <svg
      className="card-icon"
      viewBox="0 0 24 24"
      width="16"
      height="16"
      aria-hidden="true"
    >
      <path
        d={ICONS[kind]}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function seconds(total: number): string {
  return `${total.toFixed(1)}s`;
}

function since(at: string, now: number): string {
  return `${String(Math.max(0, Math.round((now - Date.parse(at)) / 1000)))}s`;
}

const STATE_WORDS = { refused: "Refused", failed: "Failed" } as const;

function State({ step, now }: Readonly<{ step: CopilotStep; now: number }>) {
  if (step.state === "working")
    return (
      <span className="card-state">
        <span className="spinner" aria-label="Working" />
        {since(step.at, now)}
      </span>
    );
  if (step.state === "refused" || step.state === "failed")
    return (
      <span className="card-state refused">{STATE_WORDS[step.state]}</span>
    );
  return <span className="card-state">{seconds(step.seconds ?? 0)}</span>;
}

/** A tool call or a memory lookup, as it happens; a click opens what was asked
 * and what came back. */
export function Card({
  step,
  now,
}: Readonly<{ step: CopilotStep; now: number }>) {
  const [open, setOpen] = useState(false);
  const kind: CardKind =
    step.kind === "memory" ? "memory" : (step.detail.kind ?? "work");
  const action = step.detail.action === true;
  const found = step.detail.found;
  return (
    <div className={`card ${action ? "action" : ""} ${step.state}`}>
      <button
        type="button"
        className="card-head"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        <Icon kind={kind} />
        <code className="card-name">{step.text}</code>
        <State step={step} now={now} />
      </button>
      {open && (
        <div className="card-body">
          {step.detail.input && (
            <>
              <div className="muted">Asked</div>
              <pre>{JSON.stringify(step.detail.input, null, 1)}</pre>
            </>
          )}
          {found && (
            <>
              <div className="muted">Found</div>
              {found.length ? (
                <ul>
                  {found.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              ) : (
                <p>Nothing remembered yet.</p>
              )}
            </>
          )}
          {step.detail.output && (
            <>
              <div className="muted">Came back</div>
              <pre>{step.detail.output}</pre>
            </>
          )}
          {step.detail.files?.map((file) => (
            <p key={file.file} className="muted">
              From {file.file}, {file.source.system}, owned by{" "}
              {file.source.owner}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

/** The confirmation before a sign-off: read from our records, never from what
 * the model wrote. */
export function ConfirmationCard({
  step,
  onAnswer,
  busy,
}: Readonly<{
  step: CopilotStep;
  onAnswer: (signOff: boolean) => void;
  busy: boolean;
}>) {
  const { claim_id, customer, amount, reason, answer } = step.detail;
  return (
    <section className="confirmation" aria-label="Confirm the sign-off">
      <h4>Sign off and pay?</h4>
      <dl>
        <dt>Claim</dt>
        <dd>
          <a href={`#/claims/${claim_id ?? ""}`}>{claim_id}</a>
        </dd>
        <dt>Customer</dt>
        <dd>{customer}</dd>
        <dt>Pays</dt>
        <dd className="amount">{money(amount ?? 0)}</dd>
        <dt>The agent's reason</dt>
        <dd>{reason}</dd>
      </dl>
      {step.state === "waiting" ? (
        <div className="confirmation-actions">
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => {
              onAnswer(true);
            }}
          >
            Sign off and pay
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              onAnswer(false);
            }}
          >
            Cancel
          </button>
        </div>
      ) : (
        <p className="muted">
          {answer === "sign_off" ? "You signed off." : "You cancelled."}
        </p>
      )}
    </section>
  );
}
