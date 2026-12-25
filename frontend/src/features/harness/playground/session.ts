import type { Dispatch, SetStateAction } from "react";
import type { Run, RunEvent, RunInput } from "@/api/client";

export type Step = Run["steps"][number];

/** One message and what the harness did with it. */
export interface Exchange {
  id: string;
  message: string;
  revision: number;
  running: boolean;
  steps: Step[];
  thinking: string;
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
}

export type SessionState = [Session, Dispatch<SetStateAction<Session>>];

export const EMPTY_SESSION: Session = { exchanges: [], message: "", inputs: {} };

export function newExchange(message: string, revision: number): Exchange {
  return {
    id: crypto.randomUUID(),
    message,
    revision,
    running: true,
    steps: [],
    thinking: "",
    provisional: "",
    result: null,
    interrupted: null,
  };
}

export function applyEvents(exchange: Exchange, events: readonly RunEvent[]): Exchange {
  const next = { ...exchange, steps: [...exchange.steps] };
  for (const event of events) {
    switch (event.type) {
      case "stage":
      case "failure":
      case "policy":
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
