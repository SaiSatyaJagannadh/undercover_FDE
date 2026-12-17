import { useEffect, useState } from "react";
import { getJson } from "./api";

interface AgentInstructions {
  claim: string;
}

export function Instructions() {
  const [text, setText] = useState<AgentInstructions | null>(null);

  useEffect(() => {
    void getJson<AgentInstructions>("/api/instructions").then(setText);
  }, []);

  return (
    <section className="panel">
      <h2>The claim agent's instructions</h2>
      <p className="facts">Read only. This is exactly what the agent reads.</p>
      {text === null ? (
        <p>Loading the instructions</p>
      ) : (
        <pre className="instructions">{text.claim}</pre>
      )}
    </section>
  );
}
