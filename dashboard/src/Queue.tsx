import { useEffect, useState } from "react";
import { getJson, label, money, type ClaimSummary } from "./api";
import { StatusLabel } from "./StatusLabel";

export function Queue() {
  const [claims, setClaims] = useState<ClaimSummary[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    void getJson<ClaimSummary[]>("/api/claims").then(setClaims, () => {
      setFailed(true);
    });
  }, []);

  if (failed) return <p>The claims could not be loaded.</p>;
  if (!claims) return <p>Loading the queue</p>;

  return (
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
              <td>{claim.decision ? label(claim.decision) : ""}</td>
              <td className="number">
                {claim.payout === null ? "" : money(claim.payout)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
