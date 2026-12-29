import { HarnessClient, RunFailedError } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

const { id } = await support.startRun({ values: { user_message: "Hello" }, idempotencyKey: "report-A7" });
// Store the id here. Any process with the same key can do the rest, also after a restart.

try {
  const run = await support.waitForRun(id);
  console.log(run.output);
} catch (error) {
  if (!(error instanceof RunFailedError)) throw error;
  console.error(error.run.status, error.run.error?.code);
  console.log(error.run.failure_message);
}
