import { useEffect, useState } from "react";
import { ClaimView } from "./ClaimView";
import { Copilot } from "./Copilot";
import { EvaluationView } from "./EvaluationView";
import { Configuration } from "./Configuration";
import { Queue } from "./Queue";
import { Scoreboard } from "./Scoreboard";
import { Improvement } from "./Improvement";
import { Settings } from "./Settings";
import { SignIn } from "./SignIn";
import { getJson, type Handler } from "./api";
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

const PAGES = [
  ["#/", "Queue"],
  ["#/scoreboard", "Scoreboard"],
  ["#/improvement", "Improvement"],
  ["#/configuration", "Configuration"],
  ["#/settings", "Settings"],
] as const;

/** The navigation link for the page a hash shows: a claim belongs to the queue. */
function section(hash: string): string {
  if (hash.startsWith("#/evaluations")) return "#/scoreboard";
  return (
    PAGES.find(([href]) => href !== "#/" && hash.startsWith(href))?.[0] ?? "#/"
  );
}

/** Whether a handler is signed in, and who, once the backend says. */
function useSignedIn() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [handler, setHandler] = useState<Handler | null>(null);
  useEffect(() => onSignIn(setSignedIn), []);
  useEffect(() => {
    if (signedIn)
      void getJson<Handler>("/api/me").then(setHandler, () => {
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
            <nav aria-label="Pages">
              {PAGES.map(([href, name]) => (
                <a
                  key={href}
                  href={href}
                  aria-current={section(hash) === href ? "page" : undefined}
                >
                  {name}
                </a>
              ))}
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
      {signedIn ? (
        <div className="workspace">
          <main>{page(hash, claimId)}</main>
          <Copilot />
        </div>
      ) : (
        <SignIn />
      )}
    </HandlerContext>
  );
}

function page(hash: string, claimId: string | undefined) {
  if (claimId) return <ClaimView claimId={claimId} />;
  const version = /^#\/configuration(?:\/(\d+))?$/.exec(hash);
  if (version)
    return <Configuration key={hash} linked={Number(version[1]) || null} />;
  if (hash === "#/settings") return <Settings />;
  const recipe = /^#\/improvement(?:\/recipes\/(\d+))?$/.exec(hash);
  if (recipe) return <Improvement linkedRecipe={Number(recipe[1]) || null} />;
  if (hash === "#/scoreboard") return <Scoreboard />;
  const evaluationId = /^#\/evaluations\/(\d+)$/.exec(hash)?.[1];
  if (evaluationId) return <EvaluationView runId={evaluationId} />;
  return <Queue />;
}
