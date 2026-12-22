import { useEffect, useState } from "react";
import { ClaimView } from "./ClaimView";
import { EvaluationView } from "./EvaluationView";
import { Instructions } from "./Instructions";
import { Queue } from "./Queue";
import { Scoreboard } from "./Scoreboard";
import { SignIn } from "./SignIn";
import { getSignedIn, type Handler } from "./api";
import { onSignIn, signOut } from "./auth";
import { HandlerContext } from "./handler";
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

/** Whether a handler is signed in, and who, once the backend says. */
function useSignedIn() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [handler, setHandler] = useState<Handler | null>(null);
  useEffect(() => onSignIn(setSignedIn), []);
  useEffect(() => {
    if (signedIn)
      void getSignedIn<Handler>("/api/me").then(setHandler, () => {
        setHandler(null);
      });
  }, [signedIn]);
  return { signedIn, handler: signedIn ? handler : null };
}

export function App() {
  const hash = useHash();
  const claimId = /^#\/claims\/(.+)$/.exec(hash)?.[1];
  const { signedIn, handler } = useSignedIn();

  if (signedIn === null) return null;
  return (
    <HandlerContext value={handler}>
      <header>
        <h1>
          <a href="#/">UnderCover</a>
        </h1>
        <span className="tagline">Claims</span>
        {signedIn && (
          <>
            <nav>
              <a href="#/">Queue</a>
              <a href="#/scoreboard">Scoreboard</a>
              <a href="#/instructions">Instructions</a>
            </nav>
            <div className="signed-in">
              {handler && (
                <span>
                  {handler.name}
                  <span className="muted">, {handler.role}</span>
                </span>
              )}
              <button type="button" onClick={() => void signOut()}>
                Sign out
              </button>
            </div>
          </>
        )}
      </header>
      {signedIn ? <main>{page(hash, claimId)}</main> : <SignIn />}
    </HandlerContext>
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
