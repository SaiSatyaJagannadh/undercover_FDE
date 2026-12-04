import { useEffect, useState } from "react";
import { getJson } from "./api";

export function Instructions() {
  const [text, setText] = useState<string | null>(null);

  useEffect(() => {
    void getJson<{ text: string }>("/api/instructions").then((body) => {
      setText(body.text);
    });
  }, []);

  return (
    <section className="panel">
      <h2>The agent's instructions</h2>
      <p className="facts">Read only. This is exactly what the agent reads.</p>
      {text === null ? (
        <p>Loading the instructions</p>
      ) : (
        <pre className="instructions">{text}</pre>
      )}
    </section>
  );
}
