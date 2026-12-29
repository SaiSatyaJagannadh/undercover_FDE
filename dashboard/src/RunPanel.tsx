import {
  cost,
  duration,
  label,
  money,
  seconds,
  when,
  type Run,
  type RunSummary,
} from "./api";
import { StatusLabel } from "./StatusLabel";

export function RunPanel({ run }: Readonly<{ run: Run }>) {
  return (
    <section className="panel">
      <h2>The latest dispatch</h2>
      <p className="facts">
        Dispatch {run.run_id}: {run.n} claim agents at once on{" "}
        <span className="mono">{run.model}</span>, started{" "}
        {when(run.started_at)}. {progress(run)}
      </p>
      <p className="facts">
        Model cost <span className="mono">{cost(run.cost)}</span>. Agent time{" "}
        <span className="mono">{seconds(run.seconds)}</span> across its claims
        {run.finished_at &&
          `, in ${duration(run.started_at, run.finished_at)} from start to finish`}
        .
      </p>
      {run.summary && <Summary summary={run.summary} />}
      {run.claims.length === 0 ? (
        <p>There were no claims to work.</p>
      ) : (
        <details>
          <summary>The dispatch's {run.claims.length} claims</summary>
          <table>
            <thead>
              <tr>
                <th>Claim</th>
                <th>Status</th>
                <th>Decision</th>
                <th className="number">Payout</th>
                <th className="number">Cost</th>
                <th className="number">Time</th>
              </tr>
            </thead>
            <tbody>
              {run.claims.map((claim) => (
                <tr key={claim.claim_id}>
                  <td className="mono">
                    <a href={`#/claims/${claim.claim_id}`}>{claim.claim_id}</a>
                  </td>
                  <td>
                    <StatusLabel status={claim.status} />
                  </td>
                  <td>{claim.decision && label(claim.decision)}</td>
                  <td className="number">
                    {claim.payout === null ? "" : money(claim.payout)}
                  </td>
                  <td className="number mono">{cost(claim.cost)}</td>
                  <td className="number">{seconds(claim.seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </section>
  );
}

function progress(run: Run): string {
  if (run.status === "stopped")
    return run.stopped_why
      ? `It stopped partway: ${run.stopped_why}.`
      : "It stopped partway.";
  if (run.status === "finished") return "Finished.";
  const done = run.claims.filter(
    (claim) => !["waiting", "in_progress"].includes(claim.status),
  ).length;
  return `Working: ${String(done)} of ${String(run.claims.length)} claims done.`;
}

function Summary({ summary }: Readonly<{ summary: RunSummary }>) {
  return (
    <div className="summary">
      <p>
        {summary.approved} approved, {summary.declined} declined,{" "}
        {summary.referred} referred.
      </p>
      {summary.waiting_for_signoff.length > 0 && (
        <p>
          Waiting for sign-off:{" "}
          {summary.waiting_for_signoff
            .map((held) => `${held.claim_id} ${money(held.payout)}`)
            .join(", ")}
          .
        </p>
      )}
      {summary.left_for_handler.length > 0 && (
        <p>Left for a handler: {summary.left_for_handler.join(", ")}.</p>
      )}
      {summary.in_progress.length > 0 && (
        <p>
          Still in progress, for the next dispatch:{" "}
          {summary.in_progress.join(", ")}.
        </p>
      )}
    </div>
  );
}
