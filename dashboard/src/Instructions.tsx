import { useEffect, useState } from "react";
import { getJson } from "./api";

interface AgentInstructions {
  queue: string;
  claim: string;
}

export function Instructions() {
  const [text, setText] = useState<AgentInstructions | null>(null);

  useEffect(() => {
    void getJson<AgentInstructions>("/api/instructions").then(setText);
  }, []);

  return (
    <section className="panel">
      <h2>The agent's instructions</h2>
      <p className="facts">Read only. This is exactly what the agent reads.</p>
      {text === null ? (
        <p>Loading the instructions</p>
      ) : (
        <>
          <h3>Running the queue</h3>
          <pre className="instructions">{text.queue}</pre>
          <h3>Working a claim</h3>
          <pre className="instructions">{text.claim}</pre>
        </>
      )}
    </section>
  );
}
