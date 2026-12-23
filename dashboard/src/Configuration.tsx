import { useEffect, useState } from "react";
import { Diff } from "./Diff";
import { PageHeader } from "./PageHeader";
import {
  getJson,
  when,
  type Configuration as Config,
  type Version,
} from "./api";

const VERDICTS = {
  kept: ["Kept", "status-kept"],
  rolled_back: ["Rolled back", "status-rolled_back"],
  testing: ["Under test", "status-testing"],
} as const;

export function Verdict({
  verdict,
}: Readonly<{ verdict: Version["verdict"] }>) {
  const [word, style] = VERDICTS[verdict ?? "testing"];
  return <span className={`status ${style}`}>{word}</span>;
}

function modelText(model: string, effort: string) {
  return `${model} at ${effort}`;
}

/** What a version changed from the one before: its model and its instructions. */
export function VersionChanges({ version }: Readonly<{ version: Version }>) {
  const before =
    version.model_before &&
    modelText(version.model_before, version.reasoning_effort_before ?? "");
  const after = modelText(version.model, version.reasoning_effort);
  return (
    <>
      <p className="facts">
        Model:{" "}
        {before && before !== after ? (
          <>
            <span className="removed-text">{before}</span> to{" "}
            <span className="added-text">{after}</span>
          </>
        ) : (
          <span className="mono">{after}</span>
        )}
      </p>
      <Diff changes={version.changes} />
    </>
  );
}

/** The versions; a link such as #/configuration/4 opens what version 4 changed. */
export function Configuration({ linked }: Readonly<{ linked: number | null }>) {
  const [config, setConfig] = useState<Config | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState<number | null>(linked);

  useEffect(() => {
    void getJson<Config>("/api/configuration").then(setConfig, () => {
      setFailed(true);
    });
  }, []);

  const header = (
    <PageHeader
      title="Configuration"
      purpose="The claim agent's instructions, model and reasoning effort, in versions. Dispatches and evaluations use the current version."
    />
  );
  if (failed)
    return (
      <>
        {header}
        <p role="alert" className="error">
          The configuration couldn't be loaded. Check that the backend is
          running, then refresh the page.
        </p>
      </>
    );
  if (!config)
    return (
      <>
        {header}
        <p className="muted">Loading the configuration</p>
      </>
    );

  const current = config.versions.find((v) => v.version === config.current);
  const shown = config.versions.find((v) => v.version === open);
  return (
    <>
      {header}
      {current && (
        <section className="panel">
          <h3>Current version: {current.version}</h3>
          <dl className="facts-grid">
            <dt>Model</dt>
            <dd className="mono">{current.model}</dd>
            <dt>Reasoning effort</dt>
            <dd className="mono">{current.reasoning_effort}</dd>
            <dt>Approved by</dt>
            <dd>{current.approved_by}</dd>
            <dt>Since</dt>
            <dd>{when(current.created_at)}</dd>
          </dl>
          <details>
            <summary>The instructions, as the claim agent reads them</summary>
            <pre className="instructions">{current.instructions}</pre>
          </details>
        </section>
      )}
      <section className="panel">
        <h3>Versions</h3>
        <table>
          <thead>
            <tr>
              <th className="number">Version</th>
              <th>Model</th>
              <th>Verdict</th>
              <th>Reason</th>
              <th>Proposed by</th>
              <th>Approved by</th>
              <th>Date</th>
              <th>
                <span className="visually-hidden">Changes</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {config.versions.map((version) => (
              <tr key={version.version}>
                <td className="number">{version.version}</td>
                <td className="mono">
                  {modelText(version.model, version.reasoning_effort)}
                </td>
                <td>
                  <Verdict verdict={version.verdict} />
                </td>
                <td>{version.reason}</td>
                <td>{version.proposed_by}</td>
                <td>{version.approved_by}</td>
                <td>{when(version.created_at)}</td>
                <td>
                  <button
                    type="button"
                    className="secondary"
                    aria-pressed={open === version.version}
                    onClick={() => {
                      setOpen(
                        open === version.version ? null : version.version,
                      );
                    }}
                  >
                    {open === version.version ? "Hide changes" : "Changes"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {shown && (
        <section className="panel">
          <h3>What version {shown.version} changed</h3>
          <VersionChanges version={shown} />
        </section>
      )}
    </>
  );
}
