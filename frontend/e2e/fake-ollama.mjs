// A stand-in for Ollama, so tests do not need a model. It is never used outside the e2e tests.
import { createServer } from "node:http";
import process from "node:process";

const MODEL = "llama3.2:latest";
const details = { parameter_size: "3.2B", quantization_level: "Q4_K_M" };

createServer(async (request, response) => {
  let text = "";
  for await (const chunk of request) text += chunk;
  const body = text ? JSON.parse(text) : {};
  const json = (status, value) => response.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(value));

  if (request.url === "/api/tags") return json(200, { models: [{ name: MODEL, size: 2_019_393_189, details }] });
  if (`${body.model}:latest` !== MODEL && body.model !== MODEL) return json(404, { error: `model '${body.model}' not found` });
  if (request.url === "/api/show") return json(200, { model_info: { "general.architecture": "llama", "llama.context_length": 131_072 } });

  const said = body.messages.at(-1).content;
  const turns = body.messages.filter((m) => m.role === "user").length;
  const words = body.format ? ['{"answer":', ' "yes"}'] : [`Turn ${turns}. `, `You said: ${said}`];
  const send = (part) => response.write(`${JSON.stringify(part)}\n`);
  response.writeHead(200, { "content-type": "application/x-ndjson" });
  for (const content of words) send({ message: { role: "assistant", content }, done: false });
  if (said.includes("forever")) return;
  send({ message: { role: "assistant", content: "" }, done: true, done_reason: "stop", prompt_eval_count: 42, eval_count: 7 });
  response.end();
}).listen(Number(process.env.PORT), "127.0.0.1");
