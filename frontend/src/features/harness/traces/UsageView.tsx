import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { Usage } from "@/api/client";
import { usageQuery } from "@/api/queries";
import { ErrorState, Loading } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { costLabel } from "../lib/registry";
import { duration } from "../playground/RunTimeline";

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
          <DailyRuns days={usage.days} />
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

const dayLabel = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en", { day: "numeric", month: "short", timeZone: "UTC" });

function DailyRuns({ days }: { days: Usage["days"] }) {
  const [shown, setShown] = useState<number | null>(null);
  const most = Math.max(1, ...days.map((d) => d.completed + d.unsuccessful));
  const day = shown === null ? undefined : days[shown];
  return (
    <figure className="daily">
      <figcaption>
        <strong>Runs a day</strong>
        <span className="key-completed">Completed</span>
        <span className="key-unsuccessful">Not completed</span>
        <span className="daily-reading">{day && `${dayLabel(day.day)}: ${day.completed} completed, ${day.unsuccessful} not`}</span>
      </figcaption>
      <div className="daily-plot" aria-hidden onPointerLeave={() => setShown(null)}>
        <span className="daily-top">{most}</span>
        {days.map((d, index) => (
          <div key={d.day} className={index === shown ? "is-shown" : ""} onPointerEnter={() => setShown(index)}>
            {d.unsuccessful > 0 && <span className="unsuccessful" style={{ height: `${(d.unsuccessful / most) * 100}%` }} />}
            {d.completed > 0 && <span className="completed" style={{ height: `${(d.completed / most) * 100}%` }} />}
          </div>
        ))}
      </div>
      <div className="daily-axis" aria-hidden><span>{days[0] && dayLabel(days[0].day)}</span><span>Today (UTC)</span></div>
      <details>
        <summary>Show as a table</summary>
        <table className="measures">
          <thead><tr><th scope="col">Day</th><th scope="col">Completed</th><th scope="col">Not completed</th></tr></thead>
          <tbody>
            {days.filter((d) => d.completed + d.unsuccessful > 0).map((d) => (
              <tr key={d.day}><th scope="row">{dayLabel(d.day)}</th><td>{d.completed}</td><td>{d.unsuccessful}</td></tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
