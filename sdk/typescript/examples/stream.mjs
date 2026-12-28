import { HarnessClient } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

for await (const event of support.stream({ values: { user_message: "Hello" } })) {
  if (event.type === "delta") console.log("So far:", event.provisional);
  if (event.type === "reset") console.log("That is taken back. Trying again.");
  if (event.type === "waiting") console.log("Someone has to check this first.");
  if (event.type === "result") console.log("Accepted:", event.run.output);
}
