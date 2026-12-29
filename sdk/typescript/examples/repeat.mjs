import { HarnessClient } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

const order = "A7";
const call = { values: { user_message: "Hello" }, idempotencyKey: `welcome-${order}` };

const run = await support.run(call);
const again = await support.run(call);
console.log(again.id === run.id, again.replayed);

const found = await support.getRun(run.id);
console.log(found.status);
