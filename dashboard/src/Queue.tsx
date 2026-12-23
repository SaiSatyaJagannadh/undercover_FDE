import { useEffect, useState } from "react";
import {
  duration,
  getJson,
  label,
  money,
  type ClaimSummary,
  type Run,
} from "./api";
import { Approvals } from "./Approvals";
import { Overview } from "./Overview";
import { ResetClaims } from "./ResetClaims";
import { RunPanel } from "./RunPanel";
import { StartRun } from "./StartRun";
import { StopDispatch } from "./StopDispatch";
import { StatusLabel } from "./StatusLabel";

export function Queue() {
  const [claims, setClaims] = useState<ClaimSummary[] | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [count, setCount] = useState(5);

  useEffect(() => {
    void getJson<ClaimSummary[]>("/api/claims").then(setClaims, () => {
      setFailed(true);
    });
    void getJson<Run | null>("/api/dispatches/latest").then(setRun, () => {
      setRun(null);
    });
  }, [refresh]);

  // The dispatch and the statuses change while the claim agents work.
  useEffect(() => {
    const timer = setInterval(() => {
      setRefresh((count) => count + 1);
    }, 2000);
    return () => {
      clearInterval(timer);
    };
  }, []);

  if (failed) return <p>The claims could not be loaded.</p>;
  if (!claims) return <p>Loading the queue</p>;

  return (
    <>
      <Overview claims={claims} run={run} />
      <Approvals claims={claims} />
      <section className="panel">
        <h2>Dispatch the queue</h2>
        <p className="facts">
          A dispatch works the oldest claims waiting or in progress: as many as
          you ask for, with up to 25 claim agents at once.
        </p>
        <StartRun
          url="/api/dispatches"
          button="Start a dispatch"
          body={{ claims: count }}
        >
          <label>
            Claims to work{" "}
            <input
              type="number"
              min={1}
              value={count}
              onChange={(event) => {
                setCount(Number(event.target.value));
              }}
            />
          </label>
        </StartRun>
        {run?.status === "running" && <StopDispatch />}
        <ResetClaims
          worked={claims.filter((claim) => claim.status !== "waiting").length}
        />
      </section>
      {run && <RunPanel run={run} />}
      <section className="panel">
        <h2>Claims queue</h2>
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Summary</th>
              <th>Type</th>
              <th className="number">Claimed</th>
              <th>Status</th>
              <th>Decision</th>
              <th className="number">Payout</th>
              <th className="number">Time</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => (
              <tr key={claim.claim_id}>
                <td className="mono">
                  <a href={`#/claims/${claim.claim_id}`}>{claim.claim_id}</a>
                </td>
                <td>{claim.summary}</td>
                <td>{label(claim.claim_type)}</td>
                <td className="number">{money(claim.amount_claimed)}</td>
                <td>
                  <StatusLabel status={claim.status} />
                </td>
                <td>
                  {claim.decision && <strong>{label(claim.decision)}</strong>}
                  {claim.reason && (
                    <p className="reason" title={claim.reason}>
                      {claim.reason}
                    </p>
                  )}
                </td>
                <td className="number">
                  {claim.payout === null ? "" : money(claim.payout)}
                </td>
                <td className="number">
                  <ClaimTime claim={claim} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}

function ClaimTime({ claim }: Readonly<{ claim: ClaimSummary }>) {
  if (!claim.started_at) return null;
  if (claim.status === "in_progress")
    return (
      <span className="working-time">
        working {duration(claim.started_at, null)}
      </span>
    );
  if (!claim.decided_at) return null;
  return <>{duration(claim.started_at, claim.decided_at)}</>;
}
