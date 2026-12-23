import { useEffect, useRef } from "react";
import { Diff } from "./Diff";
import { Verdict } from "./Configuration";
import {
  grade,
  label,
  percent,
  setName,
  spentOf,
  when,
  STAGES,
  type ChartPoint,
  type HeldOutScores,
  type Recipe,
  type Round,
  type RoundEvaluation,
} from "./api";

export function VersionLink({ version }: Readonly<{ version: number }>) {
  return <a href={`#/configuration/${String(version)}`}>Version {version}</a>;
}

export function RecipeLink({ version }: Readonly<{ version: number }>) {
  return (
    <a href={`#/improvement/recipes/${String(version)}`}>Recipe {version}</a>
  );
}

/** The evaluations a round has run, each linked to its claims. */
export function Evaluations({ runs }: Readonly<{ runs: RoundEvaluation[] }>) {
  if (runs.length === 0) return null;
  return (
    <>
      <h4>The round's evaluations</h4>
      <table>
        <thead>
          <tr>
            <th>Run</th>
            <th>Version</th>
            <th>Set</th>
            <th>Status</th>
            <th className="number">Accuracy</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.run_id}>
              <td>
                <a
                  href={`#/evaluations/${String(run.run_id)}`}
                  aria-label={`Evaluation ${String(run.run_id)}`}
                >
                  {run.run_id}
                </a>
              </td>
              <td className="mono">{run.version}</td>
              <td>
                {setName({ ...run, tiny: false })}, {run.claims} claims
              </td>
              <td>
                <span className={`status run-${run.status}`}>
                  {label(run.status)}
                </span>
              </td>
              <td className="number">
                {run.measures && percent(run.measures.accuracy)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** Each version with held-out scores: the current one is the best kept so far,
 * since a version is kept only when it beats the one before it. */
export function Versions({
  points,
  current,
}: Readonly<{ points: ChartPoint[]; current: number }>) {
  return (
    <>
      <p className="facts">
        Version {current} is current: the best kept so far, since a version is
        kept only when it beats the current one on the held-out claims. The next
        round builds on it.
      </p>
      {points.length > 0 && (
        <table>
          <thead>
            <tr>
              <th className="number">Version</th>
              <th>Model</th>
              <th className="number">Held-out accuracy</th>
              <th className="number">Grade</th>
              <th>Verdict</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr
                key={point.version}
                className={point.version === current ? "current" : undefined}
              >
                <td className="number">
                  {point.version}
                  {point.version === current && " (current)"}
                </td>
                <td className="mono">{point.model}</td>
                <td className="number">{percent(point.accuracy)}</td>
                <td className="number">{grade(point.grade)}</td>
                <td>
                  <Verdict verdict={point.verdict} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

/** A held-out score before and after a round, once it has a verdict. */
function change(
  round: Round,
  show: (scores: HeldOutScores) => string,
): string | null {
  if (!round.before || !round.after) return null;
  return `${show(round.before)} to ${show(round.after)}`;
}

function RoundState({ round }: Readonly<{ round: Round }>) {
  if (round.stage === "finished" || round.stage === "stopped")
    return (
      <span className={`status run-${round.stage}`}>{STAGES[round.stage]}</span>
    );
  return (
    <>
      <span className="status run-open">Open</span>
      <p className="facts">{STAGES[round.stage]}</p>
    </>
  );
}

function RoundRows({ round }: Readonly<{ round: Round }>) {
  const decided = round.events.filter((event) =>
    ["approve", "reject"].includes(event.kind),
  );
  return (
    <tbody>
      <tr>
        <td>
          <span className="mono">{round.round_id}</span>{" "}
          <RoundState round={round} />
        </td>
        <td>
          <RecipeLink version={round.recipe_version} />
        </td>
        <td>
          {round.version_tried ? (
            <VersionLink version={round.version_tried} />
          ) : (
            "None"
          )}
        </td>
        <td className="number">{change(round, (s) => percent(s.accuracy))}</td>
        <td className="number">{change(round, (s) => grade(s.grade))}</td>
        <td>
          {round.version_tried && <Verdict verdict={round.verdict} />}{" "}
          {round.why}
        </td>
        <td className="number">{spentOf(round)}</td>
      </tr>
      <tr>
        <td colSpan={7}>
          {round.reason && (
            <p className="facts">The improver's reason: {round.reason}</p>
          )}
          {decided.length > 0 && (
            <ul className="events">
              {decided.map((event) => (
                <li key={event.at}>
                  {event.handler}: {event.text}, {when(event.at)}
                </li>
              ))}
            </ul>
          )}
          <details>
            <summary>
              Everything that happened in round {round.round_id}
            </summary>
            <ol className="events">
              {round.events.map((event, i) => (
                <li key={i}>
                  <span className="muted">{when(event.at)}</span> {event.text}
                  {event.handler && ` (${event.handler})`}
                </li>
              ))}
            </ol>
            <Evaluations runs={round.evaluations} />
          </details>
        </td>
      </tr>
    </tbody>
  );
}

/** Every round, newest first, the open one included. */
export function History({ rounds }: Readonly<{ rounds: Round[] }>) {
  if (rounds.length === 0)
    return <p className="muted">No round has run yet.</p>;
  return (
    <table className="round-table" aria-label="Rounds">
      <thead>
        <tr>
          <th>Round</th>
          <th>Recipe</th>
          <th>Version tried</th>
          <th className="number">Held-out accuracy</th>
          <th className="number">Held-out grade</th>
          <th>Verdict</th>
          <th className="number">Cost</th>
        </tr>
      </thead>
      {rounds.map((round) => (
        <RoundRows key={round.round_id} round={round} />
      ))}
    </table>
  );
}

function RecipeItem({
  recipe,
  linked,
}: Readonly<{ recipe: Recipe; linked: boolean }>) {
  const details = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (!linked || !details.current) return;
    details.current.open = true;
    details.current.scrollIntoView();
  }, [linked]);
  return (
    <li className="panel">
      <details ref={details}>
        <summary>
          <strong>Recipe version {recipe.version}</strong>{" "}
          <span className="muted">
            {recipe.proposed_by}
            {recipe.approved_by && `, approved by ${recipe.approved_by}`},{" "}
            {when(recipe.created_at)}
          </span>
        </summary>
        {recipe.reason && <p className="facts">{recipe.reason}</p>}
        <Diff changes={recipe.changes} />
      </details>
    </li>
  );
}

export function Recipes({
  recipes,
  linked,
}: Readonly<{ recipes: Recipe[]; linked: number | null }>) {
  return (
    <ul className="rounds">
      {recipes.map((recipe) => (
        <RecipeItem
          key={recipe.version}
          recipe={recipe}
          linked={recipe.version === linked}
        />
      ))}
    </ul>
  );
}
