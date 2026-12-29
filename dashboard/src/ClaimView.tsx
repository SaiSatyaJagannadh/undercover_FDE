import { useEffect, useState } from "react";
import {
  getJson,
  label,
  money,
  when,
  type Claim,
  type Decision,
  type Policy,
  type SentBack,
  type Source,
  type Step,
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
      {claim.status === "sent_back" && (
        <section className="panel">
          <h3>Sent back to the agent</h3>
          <p>
            The agent decides the claim again with the handler's note. If it
            can't be reached, the next dispatch works the claim.
          </p>
        </section>
      )}
      {claim.decision && <DecisionPanel decision={claim.decision} />}
      {claim.sent_back.map((back) => (
        <SentBackPanel key={back.sent_back_at} back={back} />
      ))}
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
            {claim.steps.map((step, index) => (
              <StepItem key={`${String(index)} ${step.at}`} step={step} />
            ))}
          </ol>
        </section>
      )}
      <ContextUsed steps={claim.steps} />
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

const KIND_LABELS: Record<Step["kind"], string | null> = {
  step: null,
  tool_call: "Tool",
  lookup: "Context",
  memory: "Memory",
  refusal: "Refused",
};

function StepItem({ step }: Readonly<{ step: Step }>) {
  const kind = KIND_LABELS[step.kind];
  const refusal = step.kind === "refusal";
  return (
    <li className={`step step-${step.kind}`}>
      {kind && (
        <span className="step-kind">
          {refusal && step.detail.by ? `Refused by ${step.detail.by}` : kind}
        </span>
      )}{" "}
      {step.text}
    </li>
  );
}

/** Everything the agent looked up in the context layer, once each, by file. */
function ContextUsed({ steps }: Readonly<{ steps: Step[] }>) {
  const files = new Map<string, { source: Source; lookups: Set<string> }>();
  for (const step of steps) {
    if (step.kind !== "lookup") continue;
    for (const { file, source } of step.detail.files ?? []) {
      const found = files.get(file) ?? { source, lookups: new Set<string>() };
      found.lookups.add(
        (step.detail.looked_up ?? step.text).replace(/, from .*$/, ""),
      );
      files.set(file, found);
    }
  }
  if (files.size === 0) return null;
  return (
    <section className="panel">
      <h3>Context used</h3>
      {[...files].map(([file, { source, lookups }]) => (
        <div key={file}>
          <h4>
            <span className="mono">{file}</span>
          </h4>
          <p className="facts">
            From {source.system}, owned by {source.owner}, reviewed{" "}
            {source.reviewed}.
          </p>
          <ul>
            {[...lookups].map((lookup) => (
              <li key={lookup}>{lookup}</li>
            ))}
          </ul>
        </div>
      ))}
    </section>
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
      {decision.calculation && (
        <table className="calculation">
          <caption>How the payout was worked out</caption>
          <tbody>
            {decision.calculation.lines.map((line, index) => (
              <tr key={`${String(index)} ${line.step}`}>
                <td>{line.step}</td>
                <td className="mono">{money(line.amount)}</td>
              </tr>
            ))}
            <tr>
              <th scope="row">Payout</th>
              <td className="mono">{money(decision.calculation.payout)}</td>
            </tr>
          </tbody>
        </table>
      )}
      <p className="facts">
        {decision.decided_by && `Decided by ${decision.decided_by}`}
        {decision.decided_by && ` on ${when(decision.decided_at)}`}
        {decision.manual_version &&
          `, under claims manual version ${decision.manual_version}`}
        {decision.decided_by && ". "}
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

function SentBackPanel({ back }: Readonly<{ back: SentBack }>) {
  return (
    <section className="panel">
      <h3>
        Sent back: {label(back.decision.decision)}{" "}
        <span className="mono">{money(back.decision.payout)}</span>
      </h3>
      <p>{back.decision.reason}</p>
      <p>
        <strong>Note:</strong> {back.note}
      </p>
      <p className="facts">
        Sent back by {back.sent_back_by_name ?? back.sent_back_by} on{" "}
        {when(back.sent_back_at)}. Policy section:{" "}
        {back.decision.policy_section}.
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
