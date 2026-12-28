import { expect, it } from "vitest";
import { snippet } from "./snippets";

const values = { user_message: "It's me", vip: true, tags: [], address: {} };

it("writes values the way each language does", () => {
  expect(snippet("Python", "http://x/runs", values)).toContain(`json={
        "values": {
            "user_message": "It's me",
            "vip": True,
            "tags": [],
            "address": {},
        },
    },`);
  expect(snippet("curl", "http://x/runs", values)).toContain(`"It'\\''s me"`);
});

it.each(["Python", "JavaScript", "curl"] as const)("never writes a key into the %s example", (language) => {
  expect(snippet(language, "http://x/runs", values)).toContain("TYRANTERA_KEY");
});
