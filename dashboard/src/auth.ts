import { createClient } from "@supabase/supabase-js";

// The URL and the publishable key are public; Vite sends only VITE_ variables.
const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL,
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
);

/** Sign in with an email and password; a refusal comes back as its message. */
export async function signIn(
  email: string,
  password: string,
): Promise<string | null> {
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  return error ? error.message : null;
}

export async function signOut(): Promise<void> {
  await supabase.auth.signOut();
}

/** The signed-in handler's access token, sent with each action. */
export async function accessToken(): Promise<string> {
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token ?? "";
}

/** Call back with whether a handler is signed in, now and on every change. */
export function onSignIn(callback: (signedIn: boolean) => void): () => void {
  const { data } = supabase.auth.onAuthStateChange((_, session) => {
    callback(session !== null);
  });
  return () => {
    data.subscription.unsubscribe();
  };
}

// Supabase's sign-ins last an hour; the Copilot may work for 15 minutes or more.
const RENEW_WITHIN_SECONDS = 20 * 60;

/** The handler's access token for the Copilot, renewed first when it has less
 * than 20 minutes left. */
export async function freshToken(): Promise<string> {
  const { data } = await supabase.auth.getSession();
  const session = data.session;
  if (!session) return "";
  const left = (session.expires_at ?? 0) - Date.now() / 1000;
  if (left >= RENEW_WITHIN_SECONDS) return session.access_token;
  const renewed = await supabase.auth.refreshSession();
  return renewed.data.session?.access_token ?? session.access_token;
}
