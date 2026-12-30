import { vi } from "vitest";

// The unit tests never reach Supabase Auth: a handler is always signed in.
vi.mock("./auth", () => ({
  signIn: vi.fn(() => Promise.resolve(null)),
  signOut: vi.fn(() => Promise.resolve()),
  accessToken: () => Promise.resolve("test-token"),
  freshToken: () => Promise.resolve("fresh-token"),
  onSignIn: vi.fn((callback: (signedIn: boolean) => void) => {
    callback(true);
    return () => undefined;
  }),
}));
