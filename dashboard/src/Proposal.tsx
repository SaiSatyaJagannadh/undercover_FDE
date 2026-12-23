import { useState } from "react";
import { Confirm } from "./Confirm";
import { Diff } from "./Diff";
import { post, STAGES, type Round } from "./api";

/** The proposal waiting in a round, with approve and reject. */
export function Proposal({
  round,
  canDecide,
  onDone,
}: Readonly<{ round: Round; canDecide: boolean; onDone: () => void }>) {
  const [confirming, setConfirming] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const proposal = round.proposal;
  if (!proposal) return null;
  const isChange = proposal.kind === "change";
  const url = `/api/rounds/${String(round.round_id)}`;

  async function decide(action: "approve" | "reject") {
    setConfirming(false);
    const body = action === "reject" ? { message: reason } : {};
    const refusal = await post(`${url}/${action}`, body);
    setMessage(refusal);
    if (!refusal) {
      setReason("");
      setRejecting(false);
    }
    onDone();
  }

  return (
    <section className="proposal" aria-label="The proposal">
      <h3>{STAGES[round.stage]}</h3>
      <p>{proposal.args.reason}</p>
      {isChange && (
        <dl className="round-facts">
          <div>
            <dt>Model before</dt>
            <dd className="mono">
              {proposal.model_before} at {proposal.reasoning_effort_before}
            </dd>
          </div>
          <div>
            <dt>Model after</dt>
            <dd className="mono">
              {proposal.args.model} at {proposal.args.reasoning_effort}
            </dd>
          </div>
        </dl>
      )}
      <Diff changes={proposal.changes} />
      {canDecide ? (
        <div className="decide">
          <button
            type="button"
            onClick={() => {
              setConfirming(true);
            }}
          >
            Approve
          </button>
          <button
            type="button"
            className="secondary"
            aria-expanded={rejecting}
            onClick={() => {
              setRejecting(!rejecting);
            }}
          >
            Reject
          </button>
          {rejecting && (
            <div className="rejection">
              <label>
                Why you reject it, for the improver to read
                <textarea
                  value={reason}
                  rows={2}
                  onChange={(event) => {
                    setReason(event.target.value);
                  }}
                />
              </label>
              <button
                type="button"
                className="secondary"
                disabled={!reason.trim()}
                onClick={() => void decide("reject")}
              >
                Send the rejection
              </button>
            </div>
          )}
        </div>
      ) : (
        <p className="notice">
          Only a handler who can sign off payouts over the limit can approve or
          reject the improver's proposals.
        </p>
      )}
      {message && (
        <p role="alert" className="error">
          {message}
        </p>
      )}
      {confirming && (
        <Confirm
          title={isChange ? "Approve this change?" : "Approve this recipe?"}
          confirm="Approve"
          onConfirm={() => void decide("approve")}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            {isChange
              ? "It's saved as a new version and evaluated. The rule keeps it only if it does better on the held-out set."
              : "The next round follows the new recipe."}
          </p>
        </Confirm>
      )}
    </section>
  );
}
