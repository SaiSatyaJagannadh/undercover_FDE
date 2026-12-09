import { duration, money, type ClaimSummary, type Run } from "./api";

interface Tile {
  label: string;
  value: string;
  note: string;
  color: string;
}

export function Overview({
  claims,
  run,
}: Readonly<{ claims: ClaimSummary[]; run: Run | null }>) {
  const count = (test: (claim: ClaimSummary) => boolean) =>
    claims.filter(test).length;
  const sum = (amounts: (number | null)[]) =>
    amounts.reduce<number>((total, amount) => total + (amount ?? 0), 0);

  const signOff = claims.filter((c) => c.status === "waiting_for_signoff");
  const tiles: Tile[] = [
    {
      label: "New claims",
      value: String(count((c) => c.status === "waiting")),
      note: "waiting for the agent",
      color: "marigold",
    },
    {
      label: "Worked by the agent",
      value: String(count((c) => c.decision !== null)),
      note: `of ${String(claims.length)} claims`,
      color: "cerulean",
    },
    {
      label: "Approved",
      value: String(count((c) => c.decision === "approve")),
      note: `${money(sum(claims.map((c) => c.paid_amount)))} paid`,
      color: "sea-green",
    },
    {
      label: "Rejected",
      value: String(count((c) => c.decision === "decline")),
      note: "declined under the wording",
      color: "raspberry",
    },
    {
      label: "Referred",
      value: String(count((c) => c.decision === "refer")),
      note: "need more information",
      color: "cerulean",
    },
    {
      label: "Waiting for sign-off",
      value: String(signOff.length),
      note: `${money(sum(signOff.map((c) => c.payout)))} to release`,
      color: "coral",
    },
    {
      label: "Left for a handler",
      value: String(count((c) => c.status === "needs_handler")),
      note: "failed twice",
      color: "raspberry",
    },
  ];

  return (
    <section className="panel overview">
      <AgentStatus claims={claims} run={run} />
      <div className="tiles">
        {tiles.map((tile) => (
          <div className="tile" key={tile.label}>
            <span className={`dot dot-${tile.color}`} />
            <span className="tile-label">{tile.label}</span>
            <span className="tile-value mono">{tile.value}</span>
            <span className="tile-note">{tile.note}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

function AgentStatus({
  claims,
  run,
}: Readonly<{ claims: ClaimSummary[]; run: Run | null }>) {
  const current = claims.find((claim) => claim.status === "in_progress");
  const running = run !== null && !run.finished_at;
  if (running || current) {
    const done = running
      ? run.todos.filter(
          (t) => t.status === "completed" || t.status === "left_for_handler",
        ).length
      : 0;
    const total = running ? Math.min(run.todos.length, run.cap) : 0;
    return (
      <div className="agent-status working" role="status">
        <span className="pulse" />
        <div>
          <strong>
            The agent is working
            {current ? (
              <>
                {" "}
                on{" "}
                <a href={`#/claims/${current.claim_id}`}>{current.claim_id}</a>
              </>
            ) : (
              ""
            )}
          </strong>
          {running && (
            <p className="facts">
              Still working: this run has been going for{" "}
              {duration(run.started_at, null)}.
            </p>
          )}
          {total > 0 && (
            <>
              <p className="facts">
                {done} of {total} claims done in this run
              </p>
              <progress value={done} max={total} />
            </>
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="agent-status" role="status">
      <span className="dot dot-sea-mist" />
      <div>
        <strong>The agent is idle</strong>
        <p className="facts">
          {run?.finished_at
            ? `Last run finished ${run.finished_at.replace("T", " ").slice(0, 16)} UTC and took ${duration(run.started_at, run.finished_at)}.`
            : "No runs yet."}{" "}
          Start one with <span className="mono">uv run -m agent --cap 5</span>.
        </p>
      </div>
    </div>
  );
}
