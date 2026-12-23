import { useState } from "react";
import { post } from "./api";

/** Put worked claims back in the queue as new, waiting claims: N of them, or all. */
export function ResetClaims({ worked }: Readonly<{ worked: number }>) {
  const [n, setN] = useState(1);
  const [message, setMessage] = useState<string | null>(null);

  async function reset(count: number) {
    const refusal = await post("/api/claims/reset", { n: count });
    setMessage(
      refusal ?? `Put ${String(Math.min(count, worked))} back as new claims.`,
    );
  }

  return (
    <section className="panel">
      <h2>Reset claims</h2>
      <p className="facts">
        Puts worked claims back in the queue as new, waiting claims, first in
        queue order, clearing their decisions and steps. {worked} worked now.
      </p>
      <form
        className="start-run"
        onSubmit={(event) => {
          event.preventDefault();
          void reset(n);
        }}
      >
        <label>
          How many{" "}
          <input
            type="number"
            min={1}
            value={n}
            onChange={(event) => {
              setN(Number(event.target.value));
            }}
          />
        </label>
        <button type="submit">Reset claims</button>
        <button
          type="button"
          disabled={worked === 0}
          onClick={() => {
            void reset(Math.max(worked, 1));
          }}
        >
          Reset all
        </button>
        {message && <p role="status">{message}</p>}
      </form>
    </section>
  );
}
