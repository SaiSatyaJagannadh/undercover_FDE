import { useEffect, useState } from "react";
import {
  getJson,
  label,
  money,
  when,
  type Claim,
  type Decision,
  type Policy,
} from "./api";
import { SignOff } from "./SignOff";
import { StatusLabel } from "./StatusLabel";

export function ClaimView({ claimId }: Readonly<{ claimId: string }>) {
  const [claim, setClaim] = useState<Claim | null>(null);
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    void getJson<Claim>(`/api/claims/${claimId}`).then(setClaim, () => {
      setFailed(true);
    });
  }, [claimId, refresh]);

  // The agent keeps adding steps and paying after the decision is recorded,
  // so the page polls for as long as it is open.
  // ponytail: polling, switch to server-sent events if handlers open many claims.
  useEffect(() => {
    const timer = setInterval(() => {
      setRefresh((count) => count + 1);
    }, 2000);
    return () => {
      clearInterval(timer);
    };
  }, []);

  const policyId = claim?.policy_id;
  useEffect(() => {
    if (policyId)
      void getJson<Policy>(`/api/policies/${policyId}`).then(setPolicy, () => {
        setPolicy(null);
      });
  }, [policyId]);

  if (failed) return <p>Claim {claimId} could not be loaded.</p>;
  if (!claim) return <p>Loading {claimId}</p>;

  const reads = [
    ...new Set(
      claim.steps
        .map((step) => step.text)
        .filter((text) => text.startsWith("Read the ")),
    ),
  ];

  return (
    <>
      <p>
        <a href="#/">Back to the queue</a>
      </p>
      <section className="panel">
        <div className="title-row">
          <h2>
            <span className="mono">{claim.claim_id}</span> {claim.summary}
          </h2>
          <StatusLabel status={claim.status} />
        </div>
        <p className="facts">
          {label(claim.claim_type)} in {claim.incident_location} on{" "}
          {claim.incident_date}, submitted {claim.submitted_on}. Claimed{" "}
          <span className="mono">{money(claim.amount_claimed)}</span>.
        </p>
        <blockquote>{claim.story}</blockquote>
        {claim.evaluation_id !== null && (
          <p className="facts">
            A copy worked in{" "}
            <a href={`#/evaluations/${String(claim.evaluation_id)}`}>
              evaluation {claim.evaluation_id}
            </a>
            . Nobody signs off an evaluation's copy.
          </p>
        )}
      </section>
      {claim.decision && <DecisionPanel decision={claim.decision} />}
      {claim.status === "waiting_for_signoff" &&
        claim.decision &&
        claim.evaluation_id === null && (
          <SignOff
            claimId={claim.claim_id}
            payout={claim.decision.payout}
            refused={claim.decision.payment_refused}
            onSignedOff={() => {
              setRefresh((count) => count + 1);
            }}
          />
        )}
      {(claim.steps.length > 0 || claim.status === "in_progress") && (
        <section className="panel">
          <h3>What the agent did</h3>
          {claim.status === "in_progress" && <p>The agent is working.</p>}
          <ol className="steps">
            {claim.steps.map((step) => (
              <li key={`${step.at} ${step.text}`}>{step.text}</li>
            ))}
          </ol>
        </section>
      )}
      {reads.length > 0 && (
        <section className="panel">
          <h3>What the agent read</h3>
          <ul>
            {reads.map((read) => (
              <li key={read}>{read.replace("Read ", "")}</li>
            ))}
          </ul>
        </section>
      )}
      <div className="columns">
        <section className="panel">
          <h3>Items</h3>
          <ul>
            {claim.items.map((item) => (
              <li key={item.description}>
                {item.description}{" "}
                <span className="mono">{money(item.amount)}</span>
              </li>
            ))}
          </ul>
          <h3>Documents</h3>
          {claim.documents.map((document) => (
            <details key={document.name}>
              <summary>{document.name}</summary>
              <p>{document.content}</p>
            </details>
          ))}
        </section>
        {policy && <PolicyPanel policy={policy} />}
      </div>
    </>
  );
}

function DecisionPanel({ decision }: Readonly<{ decision: Decision }>) {
  return (
    <section className="panel">
      <h3>
        Decision: {label(decision.decision)}{" "}
        <span className="mono">{money(decision.payout)}</span>
      </h3>
      <p>{decision.reason}</p>
      <p className="facts">
        Policy section: {decision.policy_section}.{" "}
        {decision.paid_amount === null
          ? "Not paid."
          : `Paid ${money(decision.paid_amount)}.`}
        {decision.signed_off_by &&
          decision.signed_off_at &&
          ` Signed off by ${decision.signed_off_by} on ${when(decision.signed_off_at)}.`}
      </p>
    </section>
  );
}

function PolicyPanel({ policy }: Readonly<{ policy: Policy }>) {
  return (
    <section className="panel">
      <h3>
        Policy <span className="mono">{policy.policy_id}</span>
      </h3>
      <dl>
        <dt>Plan</dt>
        <dd>{label(policy.plan)}</dd>
        <dt>Add-ons</dt>
        <dd>
          {policy.add_ons.length
            ? policy.add_ons.map(label).join(", ")
            : "None"}
        </dd>
        <dt>Bought</dt>
        <dd>{policy.purchased_on}</dd>
        <dt>Trip</dt>
        <dd>
          {policy.trip.destination}, {policy.trip.departs_on} to{" "}
          {policy.trip.returns_on}, costing{" "}
          <span className="mono">{money(policy.trip.trip_cost)}</span>
        </dd>
        <dt>Travelers</dt>
        <dd>{policy.travelers.join(", ")}</dd>
      </dl>
    </section>
  );
}
