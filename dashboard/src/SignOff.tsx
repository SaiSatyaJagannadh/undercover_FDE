import { useState } from "react";
import { money, post } from "./api";
import { useHandler } from "./handler";

const NOTE_LIMIT = 1000;

export function SignOff({
  claimId,
  payout,
  refused,
  onSignedOff,
}: Readonly<{
  claimId: string;
  payout: number;
  refused: string | null;
  onSignedOff: () => void;
}>) {
  const handler = useHandler();
  const [refusal, setRefusal] = useState<string | null>(null);
  const [sendingBack, setSendingBack] = useState(false);
  const [note, setNote] = useState("");

  async function answer(path: string, body: object) {
    const refused = await post(`/api/claims/${claimId}/${path}`, body);
    if (refused) setRefusal(refused);
    else onSignedOff();
  }

  return (
    <section className="panel">
      <h3>Waiting for sign-off</h3>
      {refused ? (
        <p>
          The agent approved <span className="mono">{money(payout)}</span>, but
          the Gateway refused the payment: {refused}. The payment waits for a
          handler to sign off.
        </p>
      ) : (
        <p>
          The agent approved <span className="mono">{money(payout)}</span>,
          which is over the approval limit. The payment waits for a handler to
          sign off.
        </p>
      )}
      {handler?.can_approve_over_limit === false ? (
        <p className="notice">
          You can't sign off this payout: only a handler who can sign off
          payouts over the limit can. Ask a senior handler to review it.
        </p>
      ) : (
        <div className="decide-buttons">
          <button
            type="button"
            className="primary"
            disabled={!handler}
            onClick={() => void answer("sign-off", {})}
          >
            Approve and sign off
          </button>
          {sendingBack ? (
            <div className="rejection">
              <label>
                What the agent should look at again
                <textarea
                  value={note}
                  rows={3}
                  maxLength={NOTE_LIMIT}
                  onChange={(event) => {
                    setNote(event.target.value);
                  }}
                />
              </label>
              <button
                type="button"
                className="secondary"
                disabled={!note.trim()}
                onClick={() => void answer("send-back", { note })}
              >
                Send back to the agent
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="secondary"
              disabled={!handler}
              onClick={() => {
                setSendingBack(true);
              }}
            >
              Send back
            </button>
          )}
        </div>
      )}
      {refusal && (
        <p role="alert" className="error">
          {refusal}
        </p>
      )}
    </section>
  );
}
