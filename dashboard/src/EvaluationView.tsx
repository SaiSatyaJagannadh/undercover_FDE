import { useEffect, useState } from "react";
import {
  cost,
  getJson,
  label,
  money,
  percent,
  seconds,
  setName,
  type EvaluationDetail,
} from "./api";

export function EvaluationView({ runId }: Readonly<{ runId: string }>) {
  const [run, setRun] = useState<EvaluationDetail | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    void getJson<EvaluationDetail>(`/api/evaluations/${runId}`).then(
      setRun,
      () => {
        setFailed(true);
      },
    );
  }, [runId]);

  if (failed) return <p>The evaluation could not be loaded.</p>;
  if (!run) return <p>Loading the evaluation</p>;
  const misses = run.claims.filter((claim) => !claim.right).length;

  return (
    <>
      <p>
        <a href="#/scoreboard">Back to the scoreboard</a>
      </p>
      <section className="panel">
        <h2>Evaluation {run.run_id}</h2>
        <p className="facts">
          {setName(run)}: {run.claims.length} claims, {run.n} at once on{" "}
          <span className="mono">{run.model}</span> ({run.reasoning_effort}{" "}
          reasoning). Decision accuracy{" "}
          {percent(run.measures.decision_accuracy)}, accuracy{" "}
          {percent(run.measures.accuracy)}, {misses} missed.
        </p>
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Handler</th>
              <th>Agent</th>
              <th>Agent's reason</th>
              <th className="number">Cost of the mistake</th>
              <th className="number">Model cost</th>
              <th className="number">Time</th>
            </tr>
          </thead>
          <tbody>
            {run.claims.map((claim) => (
              <tr key={claim.claim_id} className={claim.right ? "" : "miss"}>
                <td className="mono">
                  <a href={`#/claims/${claim.claim_id}`}>{claim.original_id}</a>
                  {!claim.right && <p className="miss-label">Miss</p>}
                </td>
                <td>
                  {label(claim.handler_decision)} {money(claim.handler_payout)}
                </td>
                <td>
                  {label(claim.decision ?? "refer")} {money(claim.payout ?? 0)}
                </td>
                <td>
                  {claim.reason && (
                    <p className="reason" title={claim.reason}>
                      {claim.reason}
                    </p>
                  )}
                </td>
                <td className="number">{money(claim.mistake_cost)}</td>
                <td className="number mono">{cost(claim.cost)}</td>
                <td className="number">{seconds(claim.seconds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
