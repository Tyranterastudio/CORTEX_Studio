import type { Dispatch, SetStateAction } from "react";
import type { Run, RunEvent, RunInput } from "@/api/client";
import type { Comparison } from "./compare";

export type Step = Run["steps"][number];

export type Call = Extract<RunEvent, { type: "tool_call" }> & { result: string | null };

/** What a policy asks a person about. Its text is shown here and stored nowhere. */
export type Question = Extract<RunEvent, { type: "approval" }>;

/** One message and what the harness did with it. */
export interface Exchange {
  id: string;
  message: string;
  revision: number;
  running: boolean;
  steps: Step[];
  thinking: string;
  /** Tool calls with their content, which is shown here and stored nowhere. */
  calls: Call[];
  question: Question | null;
  runId: string | null;
  /** Text as it arrives. It is not a response until the run accepts it. */
  provisional: string;
  result: Extract<RunEvent, { type: "result" }> | null;
  /** Why there is no result: stopped here, or the connection broke. */
  interrupted: string | null;
}

export interface Session {
  exchanges: Exchange[];
  message: string;
  inputs: Record<string, string>;
  /** The latest one, kept until the next. */
  comparison: Comparison | null;
  /** It is on screen instead of the conversation. */
  comparing: boolean;
}

export type SessionState = [Session, Dispatch<SetStateAction<Session>>];

export const EMPTY_SESSION: Session = { exchanges: [], message: "", inputs: {}, comparison: null, comparing: false };

/** Why a run that had begun has no result. */
export const lostBecause = {
  stopped: "You stopped this run.",
  broken: "The connection to the server broke, so the run was stopped.",
  noResult: "The server ended the run without a result.",
};

/** The server notices a closed connection within a second, then records the run. */
export const RECORDED_AFTER_STOP_MS = 1_500;

export function newExchange(message: string, revision: number): Exchange {
  return {
    id: crypto.randomUUID(),
    message,
    revision,
    running: true,
    steps: [],
    thinking: "",
    calls: [],
    question: null,
    runId: null,
    provisional: "",
    result: null,
    interrupted: null,
  };
}

export function applyEvents(exchange: Exchange, events: readonly RunEvent[]): Exchange {
  const next = { ...exchange, steps: [...exchange.steps] };
  for (const event of events) {
    switch (event.type) {
      case "started":
        next.runId = event.run_id;
        break;
      case "tool_call":
        next.calls = [...next.calls, { ...event, result: null }];
        break;
      case "tool_result":
        next.calls = next.calls.map((c) => (c.call_id === event.call_id ? { ...c, result: event.text } : c));
        break;
      case "approval":
        next.question = event;
        break;
      case "stage":
      case "tool":
      case "failure":
      case "warning":
      case "policy":
        if (event.type === "policy" && (event.decision === "approved" || event.decision === "declined")) next.question = null;
        next.steps.push(event);
        break;
      case "delta":
        if (event.thinking) next.thinking += event.text;
        else next.provisional += event.text;
        break;
      case "reset":
        next.thinking = "";
        next.provisional = "";
        break;
      case "result":
        next.result = event;
        next.running = false;
    }
  }
  return next;
}

/** Earlier turns to send. A response that was not accepted is not part of the conversation. */
export function historyOf(exchanges: readonly Exchange[]): NonNullable<RunInput["history"]> {
  return exchanges.flatMap((e) =>
    e.result?.output == null
      ? []
      : [
          { role: "user" as const, text: e.message },
          { role: "assistant" as const, text: e.result.output },
        ],
  );
}
