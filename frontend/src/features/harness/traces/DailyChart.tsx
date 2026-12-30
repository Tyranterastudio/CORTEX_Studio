import { useState } from "react";
import type { Usage } from "@/api/client";
import { compactTokens, usd } from "../lib/registry";

type Day = Usage["days"][number];
export type Measure = "runs" | "cost" | "tokens";

const TITLES: Record<Measure, string> = { runs: "Runs a day", cost: "Estimated cost a day", tokens: "Tokens a day" };

export const dayLabel = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en", { day: "numeric", month: "short", timeZone: "UTC" });

const value = (day: Day, measure: Measure) =>
  measure === "runs" ? day.completed + day.unsuccessful : measure === "cost" ? (day.cost_usd ?? 0) : day.tokens;

function reading(day: Day, measure: Measure): string {
  if (measure === "runs") return `${day.completed} completed, ${day.unsuccessful} not`;
  if (measure === "tokens") return `${day.tokens.toLocaleString("en")} tokens`;
  return day.cost_usd === null ? "no known cost" : `about ${usd(day.cost_usd)}`;
}

/** One bar for each day of a period. Hovering reads one out, and the table has them all. */
export function DailyChart({ days, measure = "runs" }: { days: Day[]; measure?: Measure }) {
  const [shown, setShown] = useState<number | null>(null);
  const highest = Math.max(...days.map((d) => value(d, measure)));
  const top = highest || 1;
  const day = shown === null ? undefined : days[shown];
  const height = (part: number) => ({ height: `${(part / top) * 100}%` });
  return (
    <figure className="daily">
      <figcaption>
        <strong>{TITLES[measure]}</strong>
        {measure === "runs" && (
          <>
            <span className="key-completed">Completed</span>
            <span className="key-unsuccessful">Not completed</span>
          </>
        )}
        <span className="daily-reading">{day && `${dayLabel(day.day)}: ${reading(day, measure)}`}</span>
      </figcaption>
      <div className="daily-plot" aria-hidden onPointerLeave={() => setShown(null)}>
        <span className="daily-top">{measure === "cost" ? usd(highest) : compactTokens(highest)}</span>
        {days.map((d, index) => (
          <div key={d.day} className={index === shown ? "is-shown" : ""} onPointerEnter={() => setShown(index)}>
            {measure === "runs" && d.unsuccessful > 0 && <span className="unsuccessful" style={height(d.unsuccessful)} />}
            {measure === "runs"
              ? d.completed > 0 && <span className="completed" style={height(d.completed)} />
              : value(d, measure) > 0 && <span className="completed" style={height(value(d, measure))} />}
          </div>
        ))}
      </div>
      <div className="daily-axis" aria-hidden><span>{days[0] && dayLabel(days[0].day)}</span><span>Today (UTC)</span></div>
      <details>
        <summary>Show as a table</summary>
        <table className="measures">
          <thead>
            <tr>
              <th scope="col">Day</th>
              {measure === "runs" ? <><th scope="col">Completed</th><th scope="col">Not completed</th></> : <th scope="col">{measure === "cost" ? "Estimated cost" : "Tokens"}</th>}
            </tr>
          </thead>
          <tbody>
            {days.filter((d) => d.completed + d.unsuccessful > 0).map((d) => (
              <tr key={d.day}>
                <th scope="row">{dayLabel(d.day)}</th>
                {measure === "runs" ? <><td>{d.completed}</td><td>{d.unsuccessful}</td></> : <td>{measure === "tokens" ? d.tokens.toLocaleString("en") : d.cost_usd === null ? "Not known" : usd(d.cost_usd)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
