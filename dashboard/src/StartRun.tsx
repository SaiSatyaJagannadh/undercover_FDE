import { useState, type ReactNode } from "react";
import { post } from "./api";

/** A form that asks the backend to start a dispatch or an evaluation. */
export function StartRun({
  url,
  button,
  body,
  children,
}: Readonly<{
  url: string;
  button: string;
  body: object;
  children?: ReactNode;
}>) {
  const [n, setN] = useState(3);
  const [message, setMessage] = useState<string | null>(null);

  async function start() {
    const refusal = await post(url, { n, ...body });
    setMessage(refusal ?? "Started.");
  }

  return (
    <form
      className="start-run"
      onSubmit={(event) => {
        event.preventDefault();
        void start();
      }}
    >
      <label>
        Claim agents at once{" "}
        <input
          type="number"
          min={1}
          max={25}
          value={n}
          onChange={(event) => {
            setN(Number(event.target.value));
          }}
        />
      </label>
      {children}
      <button type="submit">{button}</button>
      {message && <p role="status">{message}</p>}
    </form>
  );
}
