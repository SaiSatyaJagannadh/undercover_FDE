import { useEffect, useState } from "react";
import { getJson, money, type Handler } from "./api";

export function SignOff({
  claimId,
  payout,
  onSignedOff,
}: Readonly<{ claimId: string; payout: number; onSignedOff: () => void }>) {
  const [handlers, setHandlers] = useState<Handler[]>([]);
  const [handlerId, setHandlerId] = useState("");
  const [refused, setRefused] = useState(false);

  useEffect(() => {
    void getJson<Handler[]>("/api/handlers").then((all) => {
      const able = all.filter((handler) => handler.can_approve_over_limit);
      setHandlers(able);
      setHandlerId(able.at(0)?.handler_id ?? "");
    });
  }, []);

  async function signOff() {
    const response = await fetch(`/api/claims/${claimId}/sign-off`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ handler_id: handlerId }),
    });
    if (response.ok) onSignedOff();
    else setRefused(true);
  }

  return (
    <section className="panel">
      <h3>Waiting for sign-off</h3>
      <p>
        The agent approved <span className="mono">{money(payout)}</span>, which
        is over the $1,000.00 limit. The payment waits for a handler to sign
        off.
      </p>
      <label>
        Handler{" "}
        <select
          value={handlerId}
          onChange={(event) => {
            setHandlerId(event.target.value);
          }}
        >
          {handlers.map((handler) => (
            <option key={handler.handler_id} value={handler.handler_id}>
              {handler.name}
            </option>
          ))}
        </select>
      </label>{" "}
      <button
        type="button"
        disabled={!handlerId}
        onClick={() => void signOff()}
      >
        Approve and sign off
      </button>
      {refused && <p role="alert">The sign-off was refused.</p>}
    </section>
  );
}
