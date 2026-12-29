// A stand-in for the agent, an AgentCore app, on port 8003: it records the
// payload of each call to /invocations and lists them at GET /calls, and
// answers /ping, so the end-to-end tests never reach the real agent.
import { createServer } from "node:http";

const calls: string[] = [];

createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  if (request.method === "GET" && request.url === "/calls") {
    response.end(JSON.stringify(calls));
    return;
  }
  if (request.method === "GET" && request.url === "/ping") {
    response.end(JSON.stringify({ status: "Healthy" }));
    return;
  }
  let body = "";
  request.on("data", (chunk: Buffer) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    if (request.method === "POST" && request.url === "/invocations") {
      calls.push(body);
      response.end(JSON.stringify({ accepted: true }));
      return;
    }
    response.statusCode = 404;
    response.end(JSON.stringify({ error: "Not found" }));
  });
}).listen(8003, "127.0.0.1");
