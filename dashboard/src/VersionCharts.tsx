import { grade, percent, type ChartPoint } from "./api";

const WIDTH = 480;
const HEIGHT = 230;
const LEFT = 44;
const RIGHT = 62;
const TOP = 24;
const BOTTOM = 44;

const VERDICTS = [
  ["kept", "Kept"],
  ["rolled_back", "Rolled back"],
  ["testing", "Under test"],
] as const;

interface Measure {
  name: string;
  top: number;
  step: number;
  value: (point: ChartPoint) => number | null;
  show: (value: number) => string;
}

const MEASURES: Measure[] = [
  {
    name: "Held-out accuracy",
    top: 1,
    step: 0.1,
    value: (point) => point.accuracy,
    show: percent,
  },
  {
    name: "Held-out grade",
    top: 3,
    step: 0.5,
    value: (point) => point.grade,
    show: grade,
  },
];

/** A version's mark: a diamond when rolled back, so color isn't the only sign. */
function Dot({
  verdict,
  x,
  y,
}: Readonly<{ verdict: string; x: number; y: number }>) {
  if (verdict !== "rolled_back")
    return <circle className={`dot ${verdict}`} cx={x} cy={y} r={5} />;
  return (
    <rect
      className={`dot ${verdict}`}
      x={x - 5}
      y={y - 5}
      width={10}
      height={10}
      transform={`rotate(45 ${String(x)} ${String(y)})`}
    />
  );
}

/** One measure of each version tried, with version 1 as a dashed line. */
function VersionChart({
  points,
  measure,
}: Readonly<{ points: ChartPoint[]; measure: Measure }>) {
  const { name, top, step, value, show } = measure;
  const scored = points.flatMap((point) => {
    const at = value(point);
    return at === null ? [] : [{ ...point, at }];
  });
  if (scored.length === 0)
    return <p className="muted">{name}: not graded yet.</p>;
  const first = scored.find((point) => point.version === 1);
  const tried = scored.filter((point) => point.version !== 1);

  // Dots need no zero baseline: start a step below the lowest score.
  const lowest = Math.min(...scored.map((point) => point.at));
  const steps = Math.min(
    Math.round(top / step),
    Math.ceil((top - lowest) / step) + 1,
  );
  const bottom = top - steps * step;
  const x = (i: number) =>
    LEFT + ((i + 0.5) * (WIDTH - LEFT - RIGHT)) / tried.length;
  const y = (score: number) =>
    TOP + ((top - score) / (top - bottom)) * (HEIGHT - TOP - BOTTOM);

  return (
    <figure>
      <figcaption>{name}</figcaption>
      <svg
        className="chart"
        viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT)}`}
        role="img"
        aria-label={`${name} of each version tried`}
      >
        {Array.from({ length: steps + 1 }, (_, i) => top - i * step).map(
          (score) => (
            <g key={score}>
              <line
                className="gridline"
                x1={LEFT}
                x2={WIDTH - RIGHT}
                y1={y(score)}
                y2={y(score)}
              />
              <text className="axis end" x={LEFT - 8} y={y(score) + 4}>
                {show(score)}
              </text>
            </g>
          ),
        )}
        {first && (
          <g>
            <title>Version 1: {show(first.at)}</title>
            <line
              className="baseline"
              x1={LEFT}
              x2={WIDTH - RIGHT}
              y1={y(first.at)}
              y2={y(first.at)}
            />
            <text x={WIDTH - RIGHT + 6} y={y(first.at) + 4}>
              Version 1
            </text>
          </g>
        )}
        {tried.map((point, i) => (
          <g key={point.version}>
            <title>
              Version {point.version}: {show(point.at)}
            </title>
            <circle className="target" cx={x(i)} cy={y(point.at)} r={14} />
            <Dot
              verdict={point.verdict ?? "testing"}
              x={x(i)}
              y={y(point.at)}
            />
            <text className="score middle" x={x(i)} y={y(point.at) - 11}>
              {show(point.at)}
            </text>
            <text className="axis middle" x={x(i)} y={HEIGHT - BOTTOM + 18}>
              {point.version}
            </text>
          </g>
        ))}
        <text
          className="axis middle"
          x={(LEFT + WIDTH - RIGHT) / 2}
          y={HEIGHT - 6}
        >
          Version tried
        </text>
      </svg>
    </figure>
  );
}

/** Each version's held-out accuracy and grade across the rounds. */
export function VersionCharts({ points }: Readonly<{ points: ChartPoint[] }>) {
  if (points.length === 0)
    return (
      <p className="muted">
        The charts fill in once a round has evaluated a version.
      </p>
    );
  return (
    <>
      <div className="charts">
        {MEASURES.map((measure) => (
          <VersionChart key={measure.name} points={points} measure={measure} />
        ))}
      </div>
      <ul className="legend" aria-label="Legend">
        {VERDICTS.map(([verdict, word]) => (
          <li key={verdict}>
            <span className={`key ${verdict}`} />
            {word}
          </li>
        ))}
        <li>
          <span className="key-line" />
          Version 1
        </li>
      </ul>
    </>
  );
}
