import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Minus, Square, TrendingDown, TrendingUp, X } from "lucide-react";
import { useState } from "react";
import { call, errorMessage, http, type Evaluation, type EvaluationSummary } from "@/api/client";
import { evaluationQuery, harnessKeys } from "@/api/queries";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { costLabel } from "../lib/registry";
import { TagFilter, Tags } from "./Tags";
import { barText, changesText, percent } from "./bars";
import { duration, RunTimeline } from "../playground/RunTimeline";

type Result = Evaluation["results"][number];
type Bar = Evaluation["bars"][number];

const STATUS: Record<Evaluation["status"], string> = {
  running: "Running",
  completed: "Finished",
  cancelled: "Stopped",
  interrupted: "Interrupted",
};

export const statusText = ({ status, waiting }: Pick<Evaluation, "status" | "waiting">) => (waiting ? "Waiting for a server" : STATUS[status]);

export function Report({ id, all }: { id: string; all: EvaluationSummary[] }) {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const client = useQueryClient();
  const [chosen, setChosen] = useState<string | null>(null);
  const [tag, setTag] = useState("");
  const [only, setOnly] = useState<"all" | "failed" | "moved">("all");
  // The one before it that ran to the end is what a change is usually measured against.
  const place = all.findIndex((e) => e.id === id);
  const usual = place < 0 ? undefined : all.slice(place + 1).find((e) => e.status === "completed" && e.set_id === all[place]?.set_id);
  const baseline = chosen ?? usual?.id ?? "";
  const query = useQuery({ ...evaluationQuery(workspace.id, harness.id, id, baseline || null), placeholderData: keepPreviousData });
  const stop = useMutation({
    mutationFn: () =>
      call(
        http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/evaluations/{evaluation_id}/cancel", {
          params: { path: { workspace_id: workspace.id, harness_id: harness.id, evaluation_id: id } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: harnessKeys.evaluations(workspace.id, harness.id) }),
  });

  if (query.isPending) return <Loading />;
  if (!query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  const { data } = query;
  const { summary, comparison } = data;
  const ran = summary.passed + summary.failed;
  const running = data.status === "running";
  const moved = data.set_since && changesText(data.set_since);
  const tags = [...new Set(data.results.flatMap((r) => r.case.tags ?? []))].sort();
  const shown = data.results.filter(
    (r) =>
      (!tags.includes(tag) || r.case.tags?.includes(tag)) &&
      (only === "all" ? true : only === "failed" ? r.status === "failed" : r.change === "regressed" || r.change === "improved"),
  );
  // Two sets share no cases, so there would be nothing to compare.
  const others = all.filter((e) => e.id !== id && e.set_id === data.set_id);

  return (
    <>
      <header>
        <h2>Revision {data.revision}</h2>
        <span className="hint">{data.set_name}, {statusText(data).toLowerCase()}, <TimeAgo iso={data.started_at} /></span>
        {others.length > 0 && (
          <label className="against">
            compared with
            <select value={baseline} onChange={(e) => setChosen(e.target.value)}>
              <option value="">nothing</option>
              {others.map((e) => (
                <option key={e.id} value={e.id}>revision {e.revision}, {new Date(e.started_at).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" })}</option>
              ))}
            </select>
          </label>
        )}
        {running && can("harness:run") && (
          <button type="button" className="button" disabled={stop.isPending} onClick={() => stop.mutate()}><Square size={14} aria-hidden /> Stop</button>
        )}
      </header>
      {stop.error && <p className="form-error" role="alert">{errorMessage(stop.error)}</p>}

      <section className="outcome" aria-label="Outcome">
        <p className="outcome-line" role="status">
          {running ? `${ran} of ${plural(summary.total, "case")} done` : ran === 0 ? "No case ran" : `${summary.passed} of ${ran} passed`}
        </p>
        <ol className="case-strip" aria-hidden>
          {data.results.map((r) => <li key={r.id} className={`is-${r.status}${r.change === "regressed" ? " is-regressed" : ""}`} />)}
        </ol>
        <p>{verdict(data)}</p>
        {data.note && <p className="notice-text">{data.note}</p>}
        {data.bars.length > 0 && <ul className="bars">{data.bars.map((bar) => <BarLine key={bar.bar} bar={bar} />)}</ul>}
        {moved && <p className="notice-text">This test set has changed since: {moved}. This evaluation does not cover that.</p>}
        {data.set_since === null && <p className="hint">This test set has been removed since.</p>}
      </section>

      <table className="measures">
        <thead>
          <tr>
            <td />
            <th scope="col">Revision {data.revision}</th>
            {comparison && <th scope="col">Revision {comparison.baseline.revision}</th>}
          </tr>
        </thead>
        <tbody>
          <Measure label="Pass rate" now={summary.pass_rate} then={comparison?.summary.pass_rate} show={percent} />
          <Measure label="Average time" now={summary.average_duration_ms} then={comparison?.summary.average_duration_ms} show={duration} />
          <Measure label={summary.total < 20 ? "Slowest" : "95% took at most"} now={summary.p95_duration_ms} then={comparison?.summary.p95_duration_ms} show={duration} />
          <Measure label="Average tokens" now={summary.average_tokens} then={comparison?.summary.average_tokens} show={(n) => n.toLocaleString("en")} />
          <Measure label="Average cost, estimated" now={summary.average_cost_usd} then={comparison?.summary.average_cost_usd} show={costLabel} />
        </tbody>
      </table>
      {comparison && comparison.not_comparable > 0 && !running && (
        <p className="hint">{plural(comparison.not_comparable, "case")} could not be compared: new, edited since, or not run both times.</p>
      )}

      <div className="results-head">
        <h3>Cases</h3>
        <div className="view-switch" role="group" aria-label="Show">
          {([["all", "All"], ["failed", "Failed"], ...(comparison ? [["moved", "Changed"] as const] : [])] as const).map(([value, label]) => (
            <button key={value} type="button" aria-pressed={only === value} onClick={() => setOnly(value)}>{label}</button>
          ))}
        </div>
        {tags.length > 0 && <TagFilter tags={tags} value={tag} onChange={setTag} />}
      </div>
      {tags.includes(tag) && <p className="hint">{shown.filter((r) => r.status === "passed").length} of {plural(shown.length, "case")} shown passed.</p>}
      {shown.length === 0 && <p className="hint">{only === "failed" ? "No case failed." : "No case changed its result."}</p>}
      <ul className="results">{shown.map((r) => <ResultRow key={r.id} result={r} running={running} />)}</ul>
    </>
  );
}

function verdict({ recommendation, status, waiting, comparison, bars }: Evaluation): string {
  if (waiting) return "No server is working on it now. The next one with room goes on with it by itself, so you can leave this page.";
  if (status === "running") return "You can leave this page. It keeps running on the server.";
  const moved = comparison
    ? comparison.regressed || comparison.improved
      ? ` Against revision ${comparison.baseline.revision}, ${plural(comparison.regressed, "case")} got worse and ${comparison.improved} got better.`
      : ` No case changed its result against revision ${comparison.baseline.revision}.`
    : "";
  switch (recommendation) {
    case "ready":
      return `It clears every release bar.${moved}`;
    case "not_ready":
      return `It does not clear ${plural(bars.filter((b) => b.met === false).length, "release bar")}.${moved}`;
    case "incomplete":
      return `${status === "completed" ? "One release bar could not be measured." : "It did not finish, so it says nothing about release."}${moved}`;
    default:
      return `This revision sets no release bar. You can add one in the Builder, under Evaluation.${moved}`;
  }
}

function BarLine({ bar }: { bar: Bar }) {
  const [Icon, kind, label] = bar.met === null ? [Minus, "", "Not measured"] : bar.met ? [Check, "ok", "Met"] : [X, "bad", "Not met"];
  return (
    <li>
      <span className={`verdict ${kind}`}><Icon size={15} aria-hidden /> {label}</span> {barText(bar)}
    </li>
  );
}

function Measure({ label, now, then, show }: { label: string; now: number | null; then: number | null | undefined; show: (value: number) => string }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td>{now === null ? "Not measured" : show(now)}</td>
      {then !== undefined && <td>{then === null ? "Not measured" : show(then)}</td>}
    </tr>
  );
}

/** What a model said, and what asking it took. Kept apart from what the harness itself used. */
function Opinion({ judgement }: { judgement: NonNullable<Result["checks"][number]["judgement"]> }) {
  const { reason, input_tokens, output_tokens, cost_usd } = judgement;
  const used = [
    input_tokens !== null && output_tokens !== null && `${(input_tokens + output_tokens).toLocaleString("en")} tokens`,
    cost_usd !== null && cost_usd > 0 && `about ${costLabel(cost_usd)}`,
  ].filter(Boolean);
  return (
    <>
      {reason && <p className="judge-reason">Its reason: {reason}</p>}
      <p className="hint">A model’s opinion, not a measurement.{used.length > 0 && ` Asking took ${used.join(", ")}, on top of the case.`}</p>
    </>
  );
}

function ResultRow({ result, running }: { result: Result; running: boolean }) {
  const label = result.status === "pending" ? (running ? "Waiting" : "Not run") : result.status === "passed" ? "Passed" : "Failed";
  const failed = result.checks.find((c) => !c.passed);
  return (
    <li>
      <details>
        <summary>
          <span className={`verdict ${result.status === "passed" ? "ok" : result.status === "failed" ? "bad" : ""}`}>{label}</span>
          <span className="result-name">
            <strong>{result.case.name}</strong>
            {failed && <span>{failed.detail}</span>}
            <Tags tags={result.case.tags ?? []} />
          </span>
          {result.change === "regressed" && <span className="moved bad"><TrendingDown size={15} aria-hidden /> Got worse</span>}
          {result.change === "improved" && <span className="moved ok"><TrendingUp size={15} aria-hidden /> Got better</span>}
          <span className="hint">{result.duration_ms !== null && duration(result.duration_ms)}</span>
        </summary>
        <div className="result-body">
          <div>
            <h4>User message</h4>
            <pre tabIndex={0} aria-label="User message">{String(result.case.values?.user_message ?? "")}</pre>
            {result.output !== null && (
              <>
                <h4>Response</h4>
                <pre tabIndex={0} aria-label="Response">{result.output}</pre>
              </>
            )}
            {result.checks.length > 0 && (
              <>
                <h4>Checks</h4>
                <ul className="bars">
                  {result.checks.map((c, index) => (
                    <li key={index}>
                      <span className={`verdict ${c.passed ? "ok" : "bad"}`}>{c.passed ? <Check size={15} aria-hidden /> : <X size={15} aria-hidden />} {c.passed ? "Holds" : "Does not hold"}</span> {c.detail}
                      {c.judgement && <Opinion judgement={c.judgement} />}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
          <div>
            <h4>What happened</h4>
            {result.steps.length ? <RunTimeline steps={result.steps} running={false} /> : <p className="hint">No model was called.</p>}
          </div>
        </div>
      </details>
    </li>
  );
}
