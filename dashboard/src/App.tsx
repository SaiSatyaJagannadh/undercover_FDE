import { useEffect, useState } from "react";
import { ClaimView } from "./ClaimView";
import { Queue } from "./Queue";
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
      </header>
      <main>{claimId ? <ClaimView claimId={claimId} /> : <Queue />}</main>
    </>
  );
}
