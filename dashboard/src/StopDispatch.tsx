import { useState } from "react";
import { post } from "./api";

/** Stop the running dispatch: no new claim starts, and claims in hand finish. */
export function StopDispatch() {
  const [message, setMessage] = useState<string | null>(null);
  return (
    <div className="start-run stop-dispatch">
      <button
        type="button"
        onClick={() => {
          void post("/api/dispatches/stop", {}).then((refusal) => {
            setMessage(
              refusal ??
                "Stopped. No new claim starts; the claims already in hand finish.",
            );
          });
        }}
      >
        Stop the dispatch
      </button>
      {message && <p role="status">{message}</p>}
    </div>
  );
}
