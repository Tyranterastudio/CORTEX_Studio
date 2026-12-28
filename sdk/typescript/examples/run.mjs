import { HarnessClient } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

const run = await support.run({ values: { user_message: "Hello" } });
console.log(run.output);
