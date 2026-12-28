import { ApiError, HarnessClient, RunFailedError } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

/** @param {string} message */
async function reply(message) {
  try {
    const run = await support.run({ values: { user_message: message } });
    return run.output;
  } catch (error) {
    if (error instanceof RunFailedError) {
      // For your log. The harness's own words are for your user.
      console.error(error.run.id, error.run.status, error.run.error?.code);
      return error.run.failure_message;
    }
    if (error instanceof ApiError) {
      console.error(error.status, error.code, error.requestId);
    }
    throw error;
  }
}

console.log(await reply("Hello"));
