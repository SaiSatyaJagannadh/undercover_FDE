// A stand-in for the judge's Decisions endpoint on port 8005: it grades every
// explanation a B, so the end-to-end tests never call Jev.
import { createServer } from "node:http";

createServer((request, response) => {
  request.resume();
  request.on("end", () => {
    response.setHeader("Content-Type", "application/json");
    if (request.method === "GET") {
      response.end(JSON.stringify({ status: "ok" }));
      return;
    }
    response.end(
      JSON.stringify({
        model: "typesafe/jev-1.13",
        answers: {
          grade: {
            type: "score",
            score: 2,
            probabilities: { "0": 0, "1": 0, "2": 1, "3": 0 },
          },
          same_grounds: { type: "noul", noul: 1 },
          same_section: { type: "noul", noul: 0 },
        },
        usage: { input_tokens: 300, output_tokens: 3, cost: 0.00002 },
      }),
    );
  });
}).listen(8005, "127.0.0.1");
