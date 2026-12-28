import type { Evaluation } from "@/api/client";
import { plural } from "../lib/modules";
import { duration } from "../playground/RunTimeline";

export const percent = (rate: number) => `${Math.floor(rate * 1000) / 10}%`;

/** What a release bar asks for, and what was measured. */
export function barText(bar: Evaluation["bars"][number]): string {
  switch (bar.bar) {
    case "min_pass_rate":
      return `At least ${percent(bar.limit)} pass${bar.actual === null ? "" : `: ${percent(bar.actual)}`}`;
    case "max_regressions":
      return `At most ${plural(bar.limit, "regression")}${bar.actual === null ? ": needs an evaluation to compare with" : `: ${bar.actual}`}`;
    case "max_p95_latency_ms":
      return `95% within ${duration(bar.limit)}${bar.actual === null ? "" : `: ${duration(bar.actual)}`}`;
  }
}
