// A stand-in for the agent's service on port 8003: it records each call it
// gets, with its body, and lists them at GET /calls, so the end-to-end tests
// never reach the real agent that npm run dev starts.
import { createServer } from "node:http";

const calls: string[] = [];

createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  if (request.method === "GET" && request.url === "/calls") {
    response.end(JSON.stringify(calls));
    return;
  }
  let body = "";
  request.on("data", (chunk: Buffer) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    if (request.method === "POST" && request.url)
      calls.push(`${request.url} ${body}`.trim());
    response.end(JSON.stringify({ status: "starting" }));
  });
}).listen(8003, "127.0.0.1");
