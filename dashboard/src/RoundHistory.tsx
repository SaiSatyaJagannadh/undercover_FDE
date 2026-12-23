import { Diff } from "./Diff";
import { Verdict } from "./Configuration";
import {
  cost,
  grade,
  percent,
  when,
  STAGES,
  type ChartPoint,
  type Recipe,
  type Round,
} from "./api";

const WIDTH = 480;
const HEIGHT = 160;
const PAD = 28;

/** Each version's held-out accuracy across the rounds, kept or rolled back. */
export function Chart({ points }: Readonly<{ points: ChartPoint[] }>) {
  if (points.length === 0)
    return (
      <p className="muted">
        The chart fills in once a round has evaluated a version.
      </p>
    );
  const x = (i: number) =>
    PAD +
    (points.length === 1 ? 0 : (i * (WIDTH - 2 * PAD)) / (points.length - 1));
  const y = (share: number) => HEIGHT - PAD - share * (HEIGHT - 2 * PAD);
  return (
    <svg
      className="chart"
      viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT)}`}
      role="img"
      aria-label="Held-out accuracy of each version"
    >
      {[0, 0.5, 1].map((share) => (
        <g key={share}>
          <line
            className="gridline"
            x1={PAD}
            x2={WIDTH - PAD}
            y1={y(share)}
            y2={y(share)}
          />
          <text className="axis" x={2} y={y(share) + 4}>
            {percent(share)}
          </text>
        </g>
      ))}
      <polyline
        className="trend"
        points={points
          .map((p, i) => `${String(x(i))},${String(y(p.accuracy))}`)
          .join(" ")}
      />
      {points.map((point, i) => (
        <g key={point.version}>
          <circle
            className={`dot ${point.verdict ?? "testing"}`}
            cx={x(i)}
            cy={y(point.accuracy)}
            r={5}
          >
            <title>
              Version {point.version}: {percent(point.accuracy)} accurate, grade{" "}
              {grade(point.grade)}
            </title>
          </circle>
          <text className="axis" x={x(i) - 6} y={HEIGHT - 6}>
            v{point.version}
          </text>
        </g>
      ))}
    </svg>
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

function scores(held: Round["before"]) {
  if (!held) return "none";
  return `${percent(held.accuracy)} accurate, grade ${grade(held.grade)}`;
}

export function History({ rounds }: Readonly<{ rounds: Round[] }>) {
  if (rounds.length === 0)
    return <p className="muted">No round has run yet.</p>;
  return (
    <ul className="rounds">
      {rounds.map((round) => (
        <li key={round.round_id} className="panel">
          <details>
            <summary>
              <strong>Round {round.round_id}</strong>{" "}
              {round.version_tried ? (
                <>
                  tried version {round.version_tried}{" "}
                  <Verdict verdict={round.verdict} />
                </>
              ) : (
                <span className="muted">tried no version</span>
              )}{" "}
              <span className="muted">
                {STAGES[round.stage]}, {when(round.started_at)}, started by{" "}
                {round.started_by}
              </span>
            </summary>
            {round.reason && <p className="facts">Why: {round.reason}</p>}
            {round.why && <p className="facts">The rule: {round.why}</p>}
            <p className="facts">
              Held-out before: {scores(round.before)}. After:{" "}
              {scores(round.after)}. Spent {cost(round.spent.total)}, recipe
              version {round.recipe_version}.
            </p>
            <ol className="events">
              {round.events.map((event, i) => (
                <li key={i}>
                  <span className="muted">{when(event.at)}</span> {event.text}
                  {event.handler && ` (${event.handler})`}
                </li>
              ))}
            </ol>
          </details>
        </li>
      ))}
    </ul>
  );
}

export function Recipes({ recipes }: Readonly<{ recipes: Recipe[] }>) {
  return (
    <ul className="rounds">
      {recipes.map((recipe) => (
        <li key={recipe.version} className="panel">
          <details>
            <summary>
              <strong>Recipe version {recipe.version}</strong>{" "}
              <span className="muted">
                {recipe.proposed_by}
                {recipe.approved_by &&
                  `, approved by ${recipe.approved_by}`},{" "}
                {when(recipe.created_at)}
              </span>
            </summary>
            {recipe.reason && <p className="facts">{recipe.reason}</p>}
            <Diff changes={recipe.changes} />
          </details>
        </li>
      ))}
    </ul>
  );
}
