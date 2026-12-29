import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, type Dispatch, type SetStateAction } from "react";
import { ApiError, errorMessage, streamRun } from "@/api/client";
import { harnessKeys } from "@/api/queries";
import { changeRun, inputFor, newComparison, type Comparison, type Conditions, type Subject, type Variant } from "./compare";
import { applyEvents, lostBecause, newExchange, RECORDED_AFTER_STOP_MS, type Exchange, type Session } from "./session";

/** Runs a comparison. One stop ends all of its runs, and so does leaving the page. */
export function useComparison(path: { workspace_id: string; harness_id: string }, setSession: Dispatch<SetStateAction<Session>>) {
  const client = useQueryClient();
  const active = useRef(new AbortController());
  useEffect(() => () => active.current.abort(), []);

  const run = async (comparison: Comparison, subject: Subject, id: string) => {
    const { signal } = active.current;
    const update = (change: (exchange: Exchange) => Exchange) =>
      setSession((s) => (s.comparison?.id === comparison.id ? { ...s, comparison: changeRun(s.comparison, id, change) } : s));
    try {
      await streamRun(path, inputFor(comparison, subject), signal, (events) => update((e) => applyEvents(e, events)));
      update((e) => (e.running ? { ...e, running: false, interrupted: lostBecause.noResult } : e));
    } catch (failure) {
      update((e) => ({ ...e, running: false, interrupted: signal.aborted ? lostBecause.stopped : e.runId ? lostBecause.broken : refusal(failure) }));
    }
    if (signal.aborted) await new Promise((resolve) => setTimeout(resolve, RECORDED_AFTER_STOP_MS));
    void client.invalidateQueries({ queryKey: harnessKeys.runs(path.workspace_id, path.harness_id) });
  };

  return {
    start: (conditions: Conditions, subjects: Subject[], recorded: Variant[] = []) => {
      const comparison = newComparison(conditions, subjects, recorded);
      active.current = new AbortController();
      setSession((s) => ({ ...s, comparison, comparing: true }));
      for (const variant of comparison.variants.filter((v) => v.exchange.running)) void run(comparison, variant, variant.exchange.id);
    },
    /** For a run that the server refused to start. The others are left as they are. */
    retry: (comparison: Comparison, { exchange, ...subject }: Comparison["variants"][number]) => {
      if (active.current.signal.aborted) active.current = new AbortController();
      setSession((s) => ({ ...s, comparison: s.comparison && changeRun(s.comparison, exchange.id, (e) => ({ ...newExchange(e.message, e.revision), id: e.id })) }));
      void run(comparison, subject, exchange.id);
    },
    stop: () => active.current.abort(),
  };
}

/** Why a run did not start, with the values that stood in its way. */
function refusal(failure: unknown): string {
  const problems = failure instanceof ApiError && failure.code === "values_invalid" ? Object.entries(failure.details as Record<string, string>) : [];
  return [errorMessage(failure), ...problems.map(([name, problem]) => `${name}: ${problem}`)].join(" ");
}
