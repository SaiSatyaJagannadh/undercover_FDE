import { useState } from "react";
import { signIn } from "./auth";

/** The sign-in page: every page needs a signed-in handler. There's no sign-up. */
export function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [refusal, setRefusal] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    setRefusal(await signIn(email, password));
    setBusy(false);
  }

  return (
    <main className="sign-in">
      <form
        className="panel"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2>Sign in</h2>
        <p className="muted">
          Use the email address and password your team lead gave you.
        </p>
        <label>
          Email address
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        </label>
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Signing in" : "Sign in"}
        </button>
        {refusal && (
          <p role="alert" className="error">
            {refusal}. Check the email address and password and try again.
          </p>
        )}
      </form>
    </main>
  );
}
