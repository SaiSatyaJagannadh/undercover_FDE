import type { Run, Status, TodoStatus } from "./api";

const TODO_LABELS: Record<TodoStatus, [string, Status]> = {
  pending: ["To do", "waiting"],
  in_progress: ["In progress", "in_progress"],
  completed: ["Done", "decided"],
  left_for_handler: ["Left for a handler", "needs_handler"],
};

export function RunPanel({ run }: Readonly<{ run: Run }>) {
  const done = run.todos.filter((todo) => todo.status !== "pending").length;
  return (
    <section className="panel">
      <h2>The agent's to-do list</h2>
      <p className="facts">
        Run {run.run_id}, started {run.started_at}, capped at {run.cap} claims.{" "}
        {run.finished_at
          ? `Finished ${run.finished_at}.`
          : `Working: ${String(done)} of ${String(run.todos.length)} started.`}
      </p>
      {run.todos.length === 0 ? (
        <p>The agent is planning its work.</p>
      ) : (
        <ol className="todos">
          {run.todos.map((todo) => {
            const [text, status] = TODO_LABELS[todo.status];
            return (
              <li key={todo.claim_id}>
                <span className={`status status-${status}`}>{text}</span>
                <a className="mono" href={`#/claims/${todo.claim_id}`}>
                  {todo.claim_id}
                </a>
                <span>{todo.text}</span>
              </li>
            );
          })}
        </ol>
      )}
      {run.summary && (
        <>
          <h3>Summary</h3>
          <p className="summary">{run.summary}</p>
        </>
      )}
    </section>
  );
}
