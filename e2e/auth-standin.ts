// A stand-in for Supabase Auth on port 8004: it signs the handlers in with a
// key of its own, serves the public key the backend checks tokens with, and
// answers the browser's cross-origin checks, so the tests never reach Supabase.
import { generateKeyPairSync, randomUUID, sign } from "node:crypto";
import { readFileSync } from "node:fs";
import { createServer, type ServerResponse } from "node:http";
// E2E_PASSWORD in playwright.config.ts.
const PASSWORD = "e2e-password";

const handlers = JSON.parse(
  readFileSync(new URL("../data/handlers.json", import.meta.url), "utf8"),
) as { email: string }[];
const { privateKey, publicKey } = generateKeyPairSync("ec", {
  namedCurve: "P-256",
});
const jwk = {
  ...publicKey.export({ format: "jwk" }),
  kid: "e2e",
  alg: "ES256",
};

function base64url(value: object | Buffer): string {
  const bytes = Buffer.isBuffer(value)
    ? value
    : Buffer.from(JSON.stringify(value));
  return bytes.toString("base64url");
}

function accessToken(email: string, expiresAt: number): string {
  const header = base64url({ alg: "ES256", typ: "JWT", kid: "e2e" });
  const claims = base64url({
    email,
    aud: "authenticated",
    sub: email,
    exp: expiresAt,
  });
  const signature = sign("sha256", Buffer.from(`${header}.${claims}`), {
    key: privateKey,
    dsaEncoding: "ieee-p1363",
  });
  return `${header}.${claims}.${base64url(signature)}`;
}

function reply(response: ServerResponse, status: number, body: unknown) {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body));
}

createServer((request, response) => {
  response.setHeader(
    "Access-Control-Allow-Origin",
    request.headers.origin ?? "*",
  );
  response.setHeader(
    "Access-Control-Allow-Headers",
    request.headers["access-control-request-headers"] ?? "*",
  );
  response.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  const path = request.url?.split("?")[0];
  if (request.method === "OPTIONS") {
    response.writeHead(204).end();
    return;
  }
  if (path === "/auth/v1/.well-known/jwks.json") {
    reply(response, 200, { keys: [jwk] });
    return;
  }
  let body = "";
  request.on("data", (chunk: Buffer) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    if (path === "/auth/v1/logout") {
      response.writeHead(204).end();
      return;
    }
    const { email, password } = JSON.parse(body || "{}") as {
      email?: string;
      password?: string;
    };
    if (
      path !== "/auth/v1/token" ||
      password !== PASSWORD ||
      !handlers.some((handler) => handler.email === email)
    ) {
      reply(response, 400, {
        code: "invalid_credentials",
        error_code: "invalid_credentials",
        msg: "Invalid login credentials",
      });
      return;
    }
    const expiresAt = Math.floor(Date.now() / 1000) + 3600;
    reply(response, 200, {
      access_token: accessToken(email ?? "", expiresAt),
      token_type: "bearer",
      expires_in: 3600,
      expires_at: expiresAt,
      refresh_token: randomUUID(),
      user: {
        id: randomUUID(),
        aud: "authenticated",
        role: "authenticated",
        email,
      },
    });
  });
}).listen(8004, "127.0.0.1");
