import { useEffect, useState } from "react";
import { Confirm } from "./Confirm";
import { PageHeader } from "./PageHeader";
import { Proposal } from "./Proposal";
import {
  cost,
  getJson,
  percent,
  post,
  type Recipe,
  type Round,
  type Rounds,
  spentOf,
  STAGES,
  type Stage,
  when,
} from "./api";
import { useHandler } from "./handler";
import {
  Evaluations,
  History,
  RecipeLink,
  Recipes,
  VersionLink,
  Versions,
} from "./RoundHistory";
import { VersionCharts } from "./VersionCharts";

const STEPS: Stage[] = [
  "first_evaluations",
  "improving",
  "waiting_for_change",
  "evaluating",
  "verdict",
  "waiting_for_recipe",
];

const WAITING = new Set<Stage>(["waiting_for_change", "waiting_for_recipe"]);

/** The step a round is at. Once a change is approved, the improver working
 * counts as the step it is working towards. */
function stepOf(round: Round): number {
  if (round.stage !== "improving" || !round.version_tried)
    return STEPS.indexOf(round.stage);
  return STEPS.indexOf(round.verdict ? "waiting_for_recipe" : "evaluating");
}

function stepClass(i: number, at: number): string | undefined {
  if (i < at) return "done";
  if (i === at) return "current";
  return undefined;
}

function Steps({ round }: Readonly<{ round: Round }>) {
  const at = stepOf(round);
  return (
    <ol className="round-steps" aria-label="Where the round has got to">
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

function Facts({ round }: Readonly<{ round: Round }>) {
  return (
    <dl className="round-facts">
      <div>
        <dt>Started</dt>
        <dd>
          {round.started_by}, {when(round.started_at)}
        </dd>
      </div>
      <div>
        <dt>Recipe</dt>
        <dd>
          <RecipeLink version={round.recipe_version} />
        </dd>
      </div>
      <div>
        <dt>Version tried</dt>
        <dd>
          {round.version_tried ? (
            <VersionLink version={round.version_tried} />
          ) : (
            "None yet"
          )}
        </dd>
      </div>
      <div>
        <dt>Cost</dt>
        <dd className="mono">{spentOf(round)}</dd>
      </div>
    </dl>
  );
}

function Spent({ round }: Readonly<{ round: Round }>) {
  const limit = round.settings.round_spending_limit;
  const share = Math.min(1, round.spent.total / limit);
  return (
    <div className="spent">
      <p className="facts">
        The improver {cost(round.spent.improver)}, claim agents{" "}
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
      <Facts round={round} />
      <Spent round={round} />
      {evaluating && (
        <p className="facts">Evaluation {round.evaluations_done} of 3</p>
      )}
      <Evaluations runs={round.evaluations} />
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

/** The rounds; a link such as #/improvement/recipes/3 opens recipe 3. */
export function Improvement({
  linkedRecipe,
}: Readonly<{ linkedRecipe: number | null }>) {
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
        <VersionCharts points={page.chart} />
        <Versions points={page.chart} current={page.current} />
      </section>
      <section className="panel">
        <h3>Rounds</h3>
        <History rounds={page.rounds} />
      </section>
      <h3>The improver's recipe</h3>
      <Recipes recipes={recipes} linked={linkedRecipe} />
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
