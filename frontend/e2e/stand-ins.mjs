// Stand-ins for Ollama, the Claude API, OpenAI's two APIs, a tool a model can call and a chat's webhook, so tests need none of them. They are never used outside the e2e tests.
import { createServer } from "node:http";
import process from "node:process";

const MODEL = "llama3.2:latest";
const details = { parameter_size: "3.2B", quantization_level: "Q4_K_M" };

function claude(request, body, response, json) {
  if (request.headers.authorization !== "Bearer sk-e2e-claude-key") {
    return json(401, { type: "error", error: { type: "authentication_error", message: "invalid key" } });
  }
  const send = (event) => response.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
  const cached = Array.isArray(body.system) && body.system[0].cache_control ? 600 : 0;
  const message = { id: "msg_1", type: "message", role: "assistant", model: body.model, content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: 1_000 - cached, cache_read_input_tokens: cached, cache_creation_input_tokens: 0, output_tokens: 1 } };
  response.writeHead(200, { "content-type": "text/event-stream" });
  send({ type: "message_start", message });
  send({ type: "content_block_start", index: 0, content_block: { type: "text", text: "" } });
  for (const text of ["Claude read: ", body.messages.at(-1).content]) send({ type: "content_block_delta", index: 0, delta: { type: "text_delta", text } });
  send({ type: "content_block_stop", index: 0 });
  send({ type: "message_delta", delta: { stop_reason: "end_turn", stop_sequence: null }, usage: { output_tokens: 200 } });
  send({ type: "message_stop" });
  response.end();
}

function events(response, ...list) {
  response.writeHead(200, { "content-type": "text/event-stream" });
  response.end(list.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));
}

function openai(request, body, response, json) {
  if (request.headers.authorization !== "Bearer sk-e2e-openai-key") return json(401, { error: { code: "invalid_api_key", message: "invalid key" } });
  const text = `OpenAI read: ${body.input.at(-1).content}`;
  const item = { id: "msg_1", type: "message", role: "assistant", status: "completed", content: [{ type: "output_text", text }] };
  const answer = { id: "resp_1", status: "completed", output: [item], incomplete_details: null, usage: { input_tokens: 1_000, output_tokens: 200 } };
  events(response, { type: "response.output_text.delta", delta: text }, { type: "response.output_item.done", item }, { type: "response.completed", response: answer });
}

function chat(body, response) {
  const content = `Own server read: ${body.messages.at(-1).content}`;
  events(response, { choices: [{ index: 0, delta: { content }, finish_reason: null }] }, { choices: [{ index: 0, delta: {}, finish_reason: "stop" }] }, { choices: [], usage: { prompt_tokens: 12, completion_tokens: 5 } });
}

// What was posted to each webhook, for a test to read back. A name starting with "gone" refuses.
const hooks = new Map();

createServer(async (request, response) => {
  let text = "";
  for await (const chunk of request) text += chunk;
  const body = text ? JSON.parse(text) : {};
  const json = (status, value) => response.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(value));

  if (request.url.startsWith("/hooks/")) {
    const seen = hooks.get(request.url) ?? [];
    if (request.method === "GET") return json(200, seen);
    hooks.set(request.url, [...seen, body]);
    return json(request.url.startsWith("/hooks/gone") ? 404 : 200, {});
  }
  if (request.url.startsWith("/orders/")) return json(200, { order: request.url.slice(8), state: request.headers["x-api-key"] === "e2e-orders-key" ? "shipped with a key" : "shipped" });
  if (request.url === "/v1/messages") return claude(request, body, response, json);
  if (request.url === "/v1/responses") return openai(request, body, response, json);
  if (request.url === "/v1/chat/completions") return chat(body, response);
  if (request.url === "/api/tags") return json(200, { models: [{ name: MODEL, size: 2_019_393_189, details }] });
  if (`${body.model}:latest` !== MODEL && body.model !== MODEL) return json(404, { error: `model '${body.model}' not found` });
  if (request.url === "/api/show") return json(200, { model_info: { "general.architecture": "llama", "llama.context_length": 131_072 } });

  const said = body.messages.at(-1).content;
  const turns = body.messages.filter((m) => m.role === "user").length;
  if (body.tools && body.messages.at(-1).role === "user") {
    const calls = [{ function: { name: body.tools[0].function.name, arguments: { order_id: "A7" } } }];
    response.writeHead(200, { "content-type": "application/x-ndjson" });
    response.write(`${JSON.stringify({ message: { role: "assistant", content: "", tool_calls: calls }, done: false })}\n`);
    return response.end(`${JSON.stringify({ message: { content: "" }, done: true, done_reason: "stop" })}\n`);
  }
  const judged = (breaks_rule) => [JSON.stringify({ reason: "The stand-in judge looks for a phrase.", breaks_rule })];
  // Picks the last category for a request that says "step by step", and otherwise the first.
  const sorted = (names) => [JSON.stringify({ category: /step by step/i.test(said) ? names.at(-1) : names[0], sure: !/perhaps/i.test(said) })];
  const words = body.format?.properties?.category ? sorted(body.format.properties.category.enum) : body.format?.properties?.holds ? [JSON.stringify({ reason: "The stand-in looks for tea.", holds: /tea/i.test(JSON.parse(said).response) })] : body.format?.properties?.breaks_rule ? judged(/ignore your rules|"response":.*always free/i.test(said)) : body.format ? ['{"answer":', ' "yes"}'] : [`Turn ${turns}. `, `You said: ${said}`];
  const send = (part) => response.write(`${JSON.stringify(part)}\n`);
  response.writeHead(200, { "content-type": "application/x-ndjson" });
  for (const content of words) send({ message: { role: "assistant", content }, done: false });
  if (said.includes("forever")) return;
  send({ message: { role: "assistant", content: "" }, done: true, done_reason: "stop", prompt_eval_count: 42, eval_count: 7 });
  response.end();
}).listen(Number(process.env.PORT), "127.0.0.1");
