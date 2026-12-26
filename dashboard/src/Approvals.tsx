import { useEffect, useState } from "react";
import { money, type ClaimSummary } from "./api";
import { SignOff } from "./SignOff";

export function Approvals({ claims }: Readonly<{ claims: ClaimSummary[] }>) {
  const [open, setOpen] = useState<ClaimSummary | null>(null);
  const waiting = claims.filter((c) => c.status === "waiting_for_signoff");

  useEffect(() => {
    if (!open) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(null);
    };
    window.addEventListener("keydown", close);
    return () => {
      window.removeEventListener("keydown", close);
    };
  }, [open]);

  if (waiting.length === 0) return null;

  return (
    <section className="panel approvals">
      <h2>Waiting for your approval</h2>
      <ul>
        {waiting.map((claim) => (
          <li key={claim.claim_id}>
            <span className="mono">{claim.claim_id}</span>
            <span>{claim.summary}</span>
            <span className="mono">{money(claim.payout ?? 0)}</span>
            <button
              type="button"
              onClick={() => {
                setOpen(claim);
              }}
            >
              Review
            </button>
          </li>
        ))}
      </ul>
      {open && (
        <div className="overlay">
          <div
            className="dialog panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="review-title"
          >
            <h2 id="review-title">
              Review <span className="mono">{open.claim_id}</span>
            </h2>
            <p>{open.summary}</p>
            <h3>Why it needs your approval</h3>
            <p>
              The agent approved a payout of{" "}
              <span className="mono">{money(open.payout ?? 0)}</span>. Payouts
              over the approval limit, set on the Settings page, need a handler
              to check the decision and the calculation before the money is
              released.
            </p>
            <h3>The agent's reason</h3>
            <p>{open.reason}</p>
            <p>
              <a
                href={`#/claims/${open.claim_id}`}
                onClick={() => {
                  setOpen(null);
                }}
              >
                Open the full claim
              </a>
            </p>
            <SignOff
              claimId={open.claim_id}
              payout={open.payout ?? 0}
              refused={open.payment_refused}
              onSignedOff={() => {
                setOpen(null);
              }}
            />
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setOpen(null);
              }}
            >
              Close
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
