import { useEffect, useState } from "react";
import { Confirm } from "./Confirm";
import { PageHeader } from "./PageHeader";
import {
  getJson,
  money,
  send,
  when,
  type PlatformSettings,
  type SettingsPage,
} from "./api";
import { useHandler } from "./handler";
import { applyTheme, storedTheme, type Theme } from "./theme";

type Path = [keyof PlatformSettings] | [keyof PlatformSettings, string];

interface Field {
  path: Path;
  label: string;
  unit: string;
  // Shown as a percentage when the setting is a fraction.
  percent?: boolean;
  step: number;
}

const MEASURES = [
  ["accuracy", "Held-out accuracy", "percentage points", true],
  ["grade", "Judge's grade", "grade points, 0 to 3", false],
  ["cost_per_claim", "Cost per claim", "% of the old value", true],
  ["seconds_per_claim", "Time per claim", "% of the old value", true],
] as const;

const GROUPS: { title: string; help: string; fields: Field[] }[] = [
  {
    title: "Payouts",
    help: "A payout over the approval limit waits for a handler's sign-off. A new limit applies to the decisions recorded after it.",
    fields: [
      {
        path: ["approval_limit"],
        label: "Approval limit",
        unit: "US dollars",
        step: 50,
      },
    ],
  },
  {
    title: "Business objectives",
    help: "A new version is kept only if it meets these floors on the held-out set.",
    fields: [
      {
        path: ["objectives", "accuracy"],
        label: "Held-out accuracy",
        unit: "%",
        percent: true,
        step: 1,
      },
      {
        path: ["objectives", "grade"],
        label: "Judge's grade",
        unit: "0 to 3",
        step: 0.05,
      },
    ],
  },
  {
    title: "Noise",
    help: "How far a measure has to improve before it counts.",
    fields: MEASURES.map(([key, label, unit, percent]) => ({
      path: ["noise", key],
      label,
      unit,
      percent,
      step: percent ? 1 : 0.05,
    })),
  },
  {
    title: "Tolerance",
    help: "How far a measure can get worse in a version that improves another.",
    fields: MEASURES.map(([key, label, unit, percent]) => ({
      path: ["tolerance", key],
      label,
      unit,
      percent,
      step: percent ? 1 : 0.05,
    })),
  },
  {
    title: "Improvement rounds",
    help: "A round's spending limit covers the improver, all of its evaluations and the judge.",
    fields: [
      {
        path: ["round_spending_limit"],
        label: "Spending limit for each round",
        unit: "US dollars",
        step: 0.1,
      },
      {
        path: ["agents_at_once"],
        label: "Claim agents at once in the improver's evaluations",
        unit: "1 to 25",
        step: 1,
      },
    ],
  },
];

function read(settings: PlatformSettings, path: Path): number {
  const [key, inner] = path;
  const value = settings[key];
  return typeof value === "number"
    ? value
    : (value as Record<string, number>)[inner ?? ""];
}

function write(
  settings: PlatformSettings,
  path: Path,
  value: number,
): PlatformSettings {
  const [key, inner] = path;
  if (inner === undefined) return { ...settings, [key]: value };
  return {
    ...settings,
    [key]: { ...(settings[key] as object), [inner]: value },
  };
}

const shown = (value: number, field: Field) =>
  field.percent ? Math.round(value * 10000) / 100 : value;

const THEMES: Record<Theme, string> = {
  light: "Light",
  dark: "Dark",
  system: "Same as the computer",
};

export function Appearance() {
  const [theme, setTheme] = useState<Theme>(storedTheme);
  return (
    <section className="panel">
      <h3>Appearance</h3>
      <p className="muted">This browser remembers your choice.</p>
      <div className="segmented" role="radiogroup" aria-label="Appearance">
        {(Object.keys(THEMES) as Theme[]).map((choice) => (
          <label key={choice}>
            <input
              type="radio"
              name="theme"
              value={choice}
              checked={theme === choice}
              onChange={() => {
                applyTheme(choice);
                setTheme(choice);
              }}
            />
            {THEMES[choice]}
          </label>
        ))}
      </div>
    </section>
  );
}

export function Settings() {
  const handler = useHandler();
  const [page, setPage] = useState<SettingsPage | null>(null);
  const [draft, setDraft] = useState<PlatformSettings | null>(null);
  const [failed, setFailed] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  function load() {
    void getJson<SettingsPage>("/api/settings").then(
      (loaded) => {
        setPage(loaded);
        setDraft(loaded.settings);
      },
      () => {
        setFailed(true);
      },
    );
  }
  useEffect(load, []);

  const canChange = handler?.can_approve_over_limit === true;
  const changed =
    page && draft && JSON.stringify(page.settings) !== JSON.stringify(draft);

  async function save() {
    setConfirming(false);
    const refusal = await send("PUT", "/api/settings", draft);
    setMessage(refusal ?? "Saved. The new settings apply from now on.");
    load();
  }

  const header = (
    <PageHeader
      title="Settings"
      purpose="The rules the platform and the improver work to. Only a handler who can sign off payouts over the limit can change them."
    />
  );
  if (failed)
    return (
      <>
        {header}
        <p role="alert" className="error">
          The settings couldn't be loaded. Check that the backend is running,
          then refresh the page.
        </p>
        <Appearance />
      </>
    );
  if (!page || !draft)
    return (
      <>
        {header}
        <p className="muted">Loading the settings</p>
      </>
    );

  return (
    <>
      {header}
      {!canChange && (
        <p className="notice">
          You can see the settings but not change them: only a handler who can
          sign off payouts over the limit can.
        </p>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          setConfirming(true);
        }}
      >
        <div className="settings-grid">
          {GROUPS.map((group) => (
            <fieldset key={group.title} className="panel" disabled={!canChange}>
              <legend>{group.title}</legend>
              <p className="muted">{group.help}</p>
              {group.fields.map((field) => (
                <label key={field.path.join(".")} className="setting">
                  <span>{field.label}</span>
                  <span className="with-unit">
                    <input
                      type="number"
                      className="number"
                      step={field.step}
                      min={0}
                      value={shown(read(draft, field.path), field)}
                      onChange={(event) => {
                        const value = Number(event.target.value);
                        setDraft(
                          write(
                            draft,
                            field.path,
                            field.percent ? value / 100 : value,
                          ),
                        );
                      }}
                    />
                    <span className="unit">{field.unit}</span>
                  </span>
                </label>
              ))}
            </fieldset>
          ))}
        </div>
        {canChange && (
          <div className="form-actions">
            <button type="submit" className="primary" disabled={!changed}>
              Save changes
            </button>
            <button
              type="button"
              className="secondary"
              disabled={!changed}
              onClick={() => {
                setDraft(page.settings);
              }}
            >
              Discard
            </button>
            {message && <p role="status">{message}</p>}
          </div>
        )}
      </form>
      {confirming && (
        <Confirm
          title="Save the new settings?"
          confirm="Save changes"
          onConfirm={() => void save()}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            They apply from now on to the platform and to rounds that start
            after this. A round already open keeps the settings it started with.
          </p>
        </Confirm>
      )}
      <section className="panel">
        <h3>Models the claim agent may use</h3>
        <p className="muted">
          Set in a file in data/, and can't be changed here.
        </p>
        <table>
          <thead>
            <tr>
              <th>Model</th>
              <th>Reasoning efforts</th>
              <th className="number">Input, per million tokens</th>
              <th className="number">Output, per million tokens</th>
            </tr>
          </thead>
          <tbody>
            {page.models_allowed.map((model) => (
              <tr key={model.model}>
                <td className="mono">{model.model}</td>
                <td>{model.reasoning_efforts.join(", ")}</td>
                <td className="number">{money(model.input_price)}</td>
                <td className="number">{money(model.output_price)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="panel">
        <h3>Recent changes</h3>
        {page.changes.length === 0 ? (
          <p className="muted">Nobody has changed a setting yet.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Setting</th>
                <th>New value</th>
                <th>Changed by</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {page.changes.map((change) => (
                <tr key={`${change.name}-${change.at}`}>
                  <td>{change.name.replaceAll("_", " ")}</td>
                  <td className="mono">{JSON.stringify(change.value)}</td>
                  <td>{change.handler}</td>
                  <td>{when(change.at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <Appearance />
    </>
  );
}
