import { useState } from "react";
import { money, post } from "./api";
import { useHandler } from "./handler";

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

  async function signOff() {
    const refused = await post(`/api/claims/${claimId}/sign-off`, {});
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
        <button
          type="button"
          className="primary"
          disabled={!handler}
          onClick={() => void signOff()}
        >
          Approve and sign off
        </button>
      )}
      {refusal && (
        <p role="alert" className="error">
          {refusal}
        </p>
      )}
    </section>
  );
}
