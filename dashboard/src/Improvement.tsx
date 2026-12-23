import { useEffect, useState } from "react";
import { Confirm } from "./Confirm";
import { Diff } from "./Diff";
import { PageHeader } from "./PageHeader";
import {
  cost,
  getJson,
  percent,
  post,
  type Recipe,
  type Round,
  type Rounds,
  STAGES,
  type Stage,
} from "./api";
import { useHandler } from "./handler";
import { Chart, History, Recipes, Versions } from "./RoundHistory";

const STEPS: Stage[] = [
  "first_evaluations",
  "waiting_for_change",
  "evaluating",
  "waiting_for_recipe",
  "finished",
];

const WAITING = new Set<Stage>(["waiting_for_change", "waiting_for_recipe"]);

/** Where an open round has got to, as steps. */
/** The step a round is at: working between steps counts as the next. */
function stepOf(round: Round): number {
  if (round.stage !== "improving" && round.stage !== "verdict")
    return STEPS.indexOf(round.stage);
  return STEPS.indexOf(
    round.version_tried ? "waiting_for_recipe" : "waiting_for_change",
  );
}

function stepClass(i: number, at: number): string | undefined {
  if (i < at) return "done";
  if (i === at) return "current";
  return undefined;
}

function Steps({ round }: Readonly<{ round: Round }>) {
  const at = stepOf(round);
  return (
    <ol className="steps" aria-label="Where the round has got to">
      {STEPS.map((step, i) => (
        <li
          key={step}
          className={stepClass(i, at)}
          aria-current={i === at ? "step" : undefined}
        >
          {STAGES[step]}
        </li>
      ))}
    </ol>
  );
}

/** The proposal waiting in a round, with approve and reject. */
function Proposal({
  round,
  canDecide,
  onDone,
}: Readonly<{ round: Round; canDecide: boolean; onDone: () => void }>) {
  const [confirming, setConfirming] = useState(false);
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const proposal = round.proposal;
  if (!proposal) return null;
  const isChange = proposal.kind === "change";
  const url = `/api/rounds/${String(round.round_id)}`;

  async function decide(action: "approve" | "reject") {
    setConfirming(false);
    const body = action === "reject" ? { message: reason } : {};
    const refusal = await post(`${url}/${action}`, body);
    setMessage(refusal);
    if (!refusal) setReason("");
    onDone();
  }

  return (
    <section className="panel proposal" aria-label="The proposal">
      <h3>{isChange ? "A change to the claim agent" : "A new recipe"}</h3>
      <p className="facts">{proposal.args.reason}</p>
      {isChange && (
        <p className="facts">
          Model:{" "}
          {proposal.model_before !== proposal.args.model ||
          proposal.reasoning_effort_before !==
            proposal.args.reasoning_effort ? (
            <>
              <span className="removed-text">
                {proposal.model_before} at {proposal.reasoning_effort_before}
              </span>{" "}
              to{" "}
              <span className="added-text">
                {proposal.args.model} at {proposal.args.reasoning_effort}
              </span>
            </>
          ) : (
            <span className="mono">
              {proposal.args.model} at {proposal.args.reasoning_effort}
            </span>
          )}
        </p>
      )}
      <Diff changes={proposal.changes} />
      {canDecide ? (
        <div className="decide">
          <label>
            Why you reject it, for the improver to read
            <textarea
              value={reason}
              rows={2}
              onChange={(event) => {
                setReason(event.target.value);
              }}
            />
          </label>
          <div className="dialog-actions">
            <button
              type="button"
              className="secondary"
              disabled={!reason.trim()}
              onClick={() => void decide("reject")}
            >
              Reject
            </button>
            <button
              type="button"
              className="primary"
              onClick={() => {
                setConfirming(true);
              }}
            >
              Approve
            </button>
          </div>
        </div>
      ) : (
        <p className="notice">
          Only a handler who can sign off payouts over the limit can approve or
          reject the improver's proposals.
        </p>
      )}
      {message && (
        <p role="alert" className="error">
          {message}
        </p>
      )}
      {confirming && (
        <Confirm
          title={isChange ? "Approve this change?" : "Approve this recipe?"}
          confirm="Approve"
          onConfirm={() => void decide("approve")}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            {isChange
              ? "It's saved as a new version and evaluated. The rule keeps it only if it does better on the held-out set."
              : "The next round follows the new recipe."}
          </p>
        </Confirm>
      )}
    </section>
  );
}

function Spent({ round }: Readonly<{ round: Round }>) {
  const limit = round.settings.round_spending_limit;
  const share = Math.min(1, round.spent.total / limit);
  return (
    <div className="spent">
      <p className="facts">
        Spent {cost(round.spent.total)} of ${limit.toFixed(2)}: the improver{" "}
        {cost(round.spent.improver)}, claim agents{" "}
        {cost(round.spent.evaluations)}, the judge {cost(round.spent.judge)}
      </p>
      <div
        className="meter"
        role="meter"
        aria-label="Spent of the round's limit"
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={round.spent.total}
      >
        <span style={{ width: percent(share) }} />
      </div>
    </div>
  );
}

function OpenRound({
  round,
  canDecide,
  onChange,
}: Readonly<{ round: Round; canDecide: boolean; onChange: () => void }>) {
  const [confirming, setConfirming] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const evaluating =
    round.stage === "first_evaluations" || round.stage === "evaluating";

  async function stop() {
    setConfirming(false);
    setMessage(await post(`/api/rounds/${String(round.round_id)}/stop`, {}));
    onChange();
  }

  return (
    <section className="panel" aria-label="The round in progress">
      <div className="panel-title">
        <h3>
          Round {round.round_id}: {STAGES[round.stage]}
        </h3>
        {canDecide && (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setConfirming(true);
            }}
          >
            Stop the round
          </button>
        )}
      </div>
      <Steps round={round} />
      {evaluating && (
        <p className="facts">Evaluation {round.evaluations_done} of 3</p>
      )}
      <Spent round={round} />
      {message && (
        <p role="alert" className="error">
          {message}
        </p>
      )}
      {WAITING.has(round.stage) && (
        <Proposal round={round} canDecide={canDecide} onDone={onChange} />
      )}
      {confirming && (
        <Confirm
          title={`Stop round ${String(round.round_id)}?`}
          confirm="Stop the round"
          onConfirm={() => void stop()}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            Nothing more starts for it. A version it was trying is rolled back,
            and the current version stays as it is.
          </p>
        </Confirm>
      )}
    </section>
  );
}

export function Improvement() {
  const handler = useHandler();
  const [page, setPage] = useState<Rounds | null>(null);
  const [recipes, setRecipes] = useState<Recipe[]>([]);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const canDecide = handler?.can_approve_over_limit === true;

  useEffect(() => {
    void getJson<Rounds>("/api/rounds").then(setPage, () => {
      setFailed(true);
    });
    void getJson<Recipe[]>("/api/recipes").then(setRecipes, () => {
      setFailed(true);
    });
  }, [refresh]);

  // A round moves on its own while the improver and the evaluations work.
  useEffect(() => {
    const timer = setInterval(() => {
      setRefresh((count) => count + 1);
    }, 2000);
    return () => {
      clearInterval(timer);
    };
  }, []);

  async function start() {
    setConfirming(false);
    setMessage((await post("/api/rounds", {})) ?? "Starting the round.");
    setRefresh((count) => count + 1);
  }

  const open = page?.rounds.find((round) => round.round_id === page.open);
  const header = (
    <PageHeader
      title="Improvement"
      purpose="The improver proposes better versions of the claim agent, one round at a time. A handler approves each proposal, and a fixed rule keeps a version only if it does better on the held-out set."
    >
      {canDecide && page && !open && (
        <button
          type="button"
          className="primary"
          onClick={() => {
            setConfirming(true);
          }}
        >
          Start a round
        </button>
      )}
    </PageHeader>
  );

  if (failed)
    return (
      <>
        {header}
        <p role="alert" className="error">
          The rounds couldn't be loaded. Check that the backend is running, then
          refresh the page.
        </p>
      </>
    );
  if (!page)
    return (
      <>
        {header}
        <p className="muted">Loading the rounds</p>
      </>
    );

  return (
    <>
      {header}
      {!canDecide && (
        <p className="notice">
          You can follow the rounds, but only a handler who can sign off payouts
          over the limit can start, stop or decide them.
        </p>
      )}
      {message && (
        <p role="status" className="facts">
          {message}
        </p>
      )}
      {open && (
        <OpenRound
          round={open}
          canDecide={canDecide}
          onChange={() => {
            setRefresh((count) => count + 1);
          }}
        />
      )}
      <section className="panel">
        <h3>Versions: which is best</h3>
        <Chart points={page.chart} />
        <Versions points={page.chart} current={page.current} />
      </section>
      <h3>Rounds</h3>
      <History rounds={page.rounds.filter((round) => round !== open)} />
      <h3>The improver's recipe</h3>
      <Recipes recipes={recipes} />
      {confirming && (
        <Confirm
          title="Start a round?"
          confirm="Start the round"
          onConfirm={() => void start()}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            The round evaluates the current version if it needs to, then the
            improver proposes a change for you to review. It spends at most the
            round's spending limit.
          </p>
        </Confirm>
      )}
    </>
  );
}
