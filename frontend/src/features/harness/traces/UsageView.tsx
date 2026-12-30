import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { usageQuery } from "@/api/queries";
import { ErrorState, Loading } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { costLabel } from "../lib/registry";
import { duration } from "../playground/RunTimeline";
import { DailyChart } from "./DailyChart";

const PERIODS = [7, 30, 90];

export function UsageView() {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const [days, setDays] = useState(30);
  const query = useQuery({ ...usageQuery(workspace.id, harness.id, days), placeholderData: keepPreviousData });
  if (query.isPending) return <Loading />;
  if (!query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  const usage = query.data;
  const kept = harness.config.observability.retention_days;
  const time = (ms: number | null) => (ms === null ? "Not measured" : duration(ms));

  return (
    <>
      <header>
        <h2>Usage</h2>
        <label className="against">
          over the last
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {PERIODS.map((n) => <option key={n} value={n}>{n} days</option>)}
          </select>
        </label>
      </header>
      <p className="outcome-line">{usage.runs === 0 ? "No runs" : `${usage.completed.toLocaleString("en")} of ${plural(usage.runs, "run")} completed`}</p>
      <p className="hint">
        Evaluations are not counted.{kept < days && ` Runs are kept for ${plural(kept, "day")}, so earlier ones are missing.`}
      </p>
      {usage.runs > 0 && (
        <>
          <DailyChart days={usage.days} />
          <div className="usage-tables">
            <table className="measures">
              <caption>How it went</caption>
              <tbody>
                <Row label="Average time" value={time(usage.average_duration_ms)} />
                <Row label="95% took at most" value={time(usage.p95_duration_ms)} />
                <Row label="Input tokens" value={usage.input_tokens.toLocaleString("en")} />
                {usage.cached_tokens > 0 && <Row label="Input read from a cache" value={usage.cached_tokens.toLocaleString("en")} />}
                <Row label="Output tokens" value={usage.output_tokens.toLocaleString("en")} />
                <Row label="Estimated cost" value={costLabel(usage.cost_usd)} />
                <Row label="Tried a call again" value={plural(usage.with_retry, "run")} />
                <Row label="Moved to another model" value={plural(usage.with_fallback, "run")} />
                <Row label="Used a tool" value={plural(usage.with_tools, "run")} />
                <Row label="Came near a limit" value={plural(usage.near_limit, "run")} />
                <Row label="Blocked by a guardrail" value={plural(usage.blocked, "run")} />
              </tbody>
            </table>
            {usage.models.length > 0 && (
              <div className="table-scroll" tabIndex={0} role="group" aria-label="Models">
                <table className="measures">
                  <caption>By model</caption>
                  <thead>
                    <tr><th scope="col">Model</th><th scope="col">Runs</th><th scope="col">Completed</th><th scope="col">Average time</th><th scope="col">Tokens</th><th scope="col">Estimated cost</th></tr>
                  </thead>
                  <tbody>
                    {usage.models.map((m) => (
                      <tr key={m.model}>
                        <th scope="row">{m.model}</th>
                        <td>{m.runs.toLocaleString("en")}</td>
                        <td>{m.completed.toLocaleString("en")}</td>
                        <td>{time(m.average_duration_ms)}</td>
                        <td>{m.tokens.toLocaleString("en")}</td>
                        <td>{costLabel(m.cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <p className="hint">Times are of completed runs. Tokens are what the provider reported. Costs are estimated from list prices, not what you were billed.
            {usage.without_cost > 0 && usage.cost_usd !== null && ` ${plural(usage.without_cost, "run")} with no known price ${usage.without_cost === 1 ? "is" : "are"} left out.`}
          </p>
        </>
      )}
    </>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return <tr><th scope="row">{label}</th><td>{value}</td></tr>;
}
