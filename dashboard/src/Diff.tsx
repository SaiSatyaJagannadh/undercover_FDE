import type { Change } from "./api";

const CONTEXT = 2;
const MARK = { added: "+", removed: "−", same: " " } as const;

type Row = Change | { kind: "skipped"; count: number };

/** Keep the changed lines with a little context; fold long runs of the same. */
function fold(changes: readonly Change[]): Row[] {
  const near = changes.map((_, i) =>
    changes
      .slice(Math.max(0, i - CONTEXT), i + CONTEXT + 1)
      .some((c) => c.kind !== "same"),
  );
  const rows: Row[] = [];
  changes.forEach((change, i) => {
    if (change.kind !== "same" || near[i]) {
      rows.push(change);
      return;
    }
    const last = rows.at(-1);
    if (last?.kind === "skipped") last.count += 1;
    else rows.push({ kind: "skipped", count: 1 });
  });
  return rows;
}

/** What a text changed: additions and removals in color, unchanged runs folded. */
export function Diff({ changes }: Readonly<{ changes: readonly Change[] }>) {
  if (!changes.some((change) => change.kind !== "same"))
    return <p className="muted">The text didn't change.</p>;
  return (
    <div className="diff" role="table" aria-label="Changes">
      {fold(changes).map((row, i) =>
        row.kind === "skipped" ? (
          <div key={i} className="diff-line skipped" role="row">
            <span role="cell">
              {row.count} unchanged {row.count === 1 ? "line" : "lines"}
            </span>
          </div>
        ) : (
          <div key={i} className={`diff-line ${row.kind}`} role="row">
            <span className="diff-mark" role="cell" aria-label={row.kind}>
              {MARK[row.kind]}
            </span>
            <span role="cell">{row.text || " "}</span>
          </div>
        ),
      )}
    </div>
  );
}
