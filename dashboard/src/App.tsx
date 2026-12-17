import { useEffect, useState } from "react";
import { ClaimView } from "./ClaimView";
import { EvaluationView } from "./EvaluationView";
import { Instructions } from "./Instructions";
import { Queue } from "./Queue";
import { Scoreboard } from "./Scoreboard";
import "./styles.css";

function useHash() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const update = () => {
      setHash(window.location.hash);
    };
    window.addEventListener("hashchange", update);
    return () => {
      window.removeEventListener("hashchange", update);
    };
  }, []);
  return hash;
}

export function App() {
  const hash = useHash();
  const claimId = /^#\/claims\/(.+)$/.exec(hash)?.[1];

  return (
    <>
      <header>
        <h1>
          <a href="#/">UnderCover</a>
        </h1>
        <span className="tagline">Claims</span>
        <nav>
          <a href="#/">Queue</a>
          <a href="#/scoreboard">Scoreboard</a>
          <a href="#/instructions">Instructions</a>
        </nav>
      </header>
      <main>{page(hash, claimId)}</main>
    </>
  );
}

function page(hash: string, claimId: string | undefined) {
  if (claimId) return <ClaimView claimId={claimId} />;
  if (hash === "#/instructions") return <Instructions />;
  if (hash === "#/scoreboard") return <Scoreboard />;
  const evaluationId = /^#\/evaluations\/(\d+)$/.exec(hash)?.[1];
  if (evaluationId) return <EvaluationView runId={evaluationId} />;
  return <Queue />;
}
