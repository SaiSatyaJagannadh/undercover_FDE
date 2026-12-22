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
