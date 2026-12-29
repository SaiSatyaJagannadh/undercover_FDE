import { useEffect, useState } from "react";
import {
  cost,
  getJson,
  grade,
  money,
  percent,
  seconds,
  setName,
  when,
  type Evaluation,
} from "./api";
import { StartRun } from "./StartRun";

export function Scoreboard() {
  const [evaluations, setEvaluations] = useState<Evaluation[] | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [dataset, setDataset] = useState("evaluation");
  const [tiny, setTiny] = useState(false);

  useEffect(() => {
    void getJson<Evaluation[]>("/api/evaluations").then(setEvaluations);
  }, [refresh]);

  // A running evaluation's measures change as its claims finish.
  useEffect(() => {
    const timer = setInterval(() => {
      setRefresh((count) => count + 1);
    }, 2000);
    return () => {
      clearInterval(timer);
    };
  }, []);

  return (
    <>
      <section className="panel">
        <h2>Start an evaluation</h2>
        <p className="facts">
          Works copies of a labelled set, with the same dispatcher and claim
          agent as a dispatch, and scores them against our handlers' decisions.
          The queue stays as it is.
        </p>
        <StartRun
          url="/api/evaluations"
          button="Start an evaluation"
          body={{ dataset, tiny }}
        >
          <label>
            Set{" "}
            <select
              value={dataset}
              onChange={(event) => {
                setDataset(event.target.value);
              }}
            >
              <option value="evaluation">Evaluation set (the queue)</option>
              <option value="held_out">Held-out set</option>
            </select>
          </label>
          <label>
            <input
              type="checkbox"
              checked={tiny}
              onChange={(event) => {
                setTiny(event.target.checked);
              }}
            />{" "}
            Only its five tiny claims
          </label>
        </StartRun>
      </section>
      <section className="panel">
        <h2>Scoreboard</h2>
        {evaluations === null && <p>Loading the scoreboard</p>}
        {evaluations?.length === 0 && <p>No evaluations yet.</p>}
        {evaluations && evaluations.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Evaluation</th>
                <th>Set</th>
                <th>Model</th>
                <th className="number">N</th>
                <th className="number">Decision accuracy</th>
                <th className="number">Accuracy</th>
                <th className="number">Grade, 0 to 3</th>
                <th className="number">Cost of mistakes</th>
                <th className="number">Straight through</th>
                <th className="number">Model cost per claim</th>
                <th className="number">Time per claim</th>
                <th className="number">Run time</th>
              </tr>
            </thead>
            <tbody>
              {evaluations.map((run) => (
                <tr key={run.run_id}>
                  <td>
                    <a href={`#/evaluations/${String(run.run_id)}`}>
                      Evaluation {run.run_id}
                    </a>
                    <p className="facts">
                      {when(run.started_at)}
                      {run.status === "running" && ", running"}
                      {run.status === "stopped" && ", stopped partway"}
                      {run.status === "stopped" &&
                        run.stopped_why &&
                        `: ${run.stopped_why}`}
                    </p>
                  </td>
                  <td>{setName(run)}</td>
                  <td>
                    <span className="mono">{run.model}</span>
                    <p className="facts">
                      Version {run.version}, {run.reasoning_effort} reasoning
                    </p>
                  </td>
                  <td className="number">{run.n}</td>
                  <td className="number">
                    {percent(run.measures.decision_accuracy)}
                  </td>
                  <td className="number">{percent(run.measures.accuracy)}</td>
                  <td className="number">{grade(run.measures.grade)}</td>
                  <td className="number">
                    {money(run.measures.cost_of_mistakes)}
                  </td>
                  <td className="number">
                    {percent(run.measures.straight_through)}
                  </td>
                  <td className="number mono">
                    {cost(run.measures.cost_per_claim)}
                  </td>
                  <td className="number">
                    {seconds(run.measures.seconds_per_claim)}
                  </td>
                  <td className="number">
                    {run.measures.run_seconds === null
                      ? ""
                      : seconds(run.measures.run_seconds)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
