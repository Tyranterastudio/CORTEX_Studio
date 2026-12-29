import { ArrowLeft, Check, Square } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Run } from "@/api/client";
import { plural } from "../lib/modules";
import { costLabel } from "../lib/registry";
import { Answer, Verdict } from "./Answer";
import { isRunning, lowest, schemaVerdict, waitedMs, type Comparison, type Variant } from "./compare";
import { describe, duration, RunTimeline, THEN } from "./RunTimeline";

interface Props {
  comparison: Comparison;
  onStop: () => void;
  onRetry: (variant: Variant) => void;
  onClose: () => void;
}

/** One message and what each variant made of it, a column each. On a small screen each row stacks. */
export function CompareView({ comparison, onStop, onRetry, onClose }: Props) {
  const { variants, kind, history } = comparison;
  const running = isRunning(comparison);
  const again = kind === "again";
  // One revision against itself has no winner.
  const { fastest, cheapest } = lowest(again ? [] : variants);
  const finished = variants.filter((v) => !v.exchange.running).length;
  const values = Object.entries(comparison.values ?? {}).map(([name, value]) => [name, comparison.hidden?.includes(name) ? "(sensitive, not shown)" : value]);

  const full = (v: Variant) => (kind === "models" ? `${v.name}, ${v.detail}` : v.name);

  const row = (label: string, cell: (variant: Variant) => ReactNode, className?: string) => (
    <tr className={className}>
      <th scope="row">{label}</th>
      {variants.map((v) => (
        <td key={v.exchange.id}>
          <span className="compare-of" aria-hidden>{full(v)}</span>
          <div>{cell(v)}</div>
        </td>
      ))}
    </tr>
  );
  const measured = (label: string, cell: (run: Run, id: string) => ReactNode) =>
    row(label, ({ exchange: { id, result, running: going } }) => (result ? cell(result.run, id) : going ? <><span aria-hidden>…</span><span className="visually-hidden">Not finished</span></> : <span className="hint">Not measured</span>));

  return (
    <main className="compare" id="main">
      <header>
        <h2>{again ? `Revision ${variants[0]?.revision}, recorded and run again` : `${plural(variants.length, kind === "models" ? "model" : "revision")}, one message`}</h2>
        {running ? (
          <button type="button" className="button" onClick={onStop}><Square size={14} aria-hidden /> Stop all</button>
        ) : (
          <button type="button" className="button" onClick={onClose}><ArrowLeft size={15} aria-hidden /> Back to conversation</button>
        )}
      </header>
      <p className="said">{comparison.message}</p>
      <p className="hint">
        {again
          ? "The recorded run is as it was stored. The other asked the model anew, so its answer can differ. "
          : kind === "models"
            ? `All ran revision ${variants[0]?.revision}. Only the model and its own parameters differ. `
            : "Only the revision differs, with everything saved in it. "}
        {again ? "Both" : "Every run"} got the same message{values.length > 0 && (history.length > 0 ? ", values" : " and values")}{history.length > 0 && ` and ${plural(history.length, "earlier message")}`}.
        {comparison.entered && " What was not stored whole is as you entered it now, which nobody can compare with the original."}
      </p>
      {values.length > 0 && (
        <details className="more">
          <summary>Values that were sent</summary>
          <pre tabIndex={0} aria-label="Values that were sent">{JSON.stringify(Object.fromEntries(values), null, 2)}</pre>
        </details>
      )}
      <p className="visually-hidden" role="status">{running ? `${finished} of ${plural(variants.length, "run")} finished` : "All runs ended"}</p>
      <table aria-busy={running}>
        <caption className="visually-hidden">Results, one column for each {again ? "run" : kind === "models" ? "model" : "revision"}</caption>
        <thead>
          <tr>
            <td />
            {variants.map((v) => (
              <th key={v.exchange.id} scope="col">{v.name}<span>{v.detail}</span></th>
            ))}
          </tr>
        </thead>
        <tbody>
          {row(
            "Response",
            (v) => (
              <div className="answer">
                <Answer exchange={v.exchange} json={v.json} of={full(v)} />
                <p className="answer-state">
                  <Verdict exchange={v.exchange} json={v.json} />
                  {!v.exchange.running && v.exchange.runId === null && <button type="button" className="link" onClick={() => onRetry(v)}>Try again<span className="visually-hidden"> with {full(v)}</span></button>}
                </p>
              </div>
            ),
            "compare-responses",
          )}
          {variants.some((v) => v.json) && row("Matches the schema", (v) => {
            const { text, ok } = schemaVerdict(v);
            return ok === null ? <span className="hint">{text}</span> : <span className={`verdict ${ok ? "ok" : "bad"}`}>{text}</span>;
          })}
          {kind !== "models" && measured("Model", (run) => run.model ?? "None called")}
          {measured("Total time", (run, id) => {
            const waited = waitedMs(run.steps);
            return <>{duration(run.duration_ms)} {fastest.has(id) && <Mark>Fastest</Mark>}{waited > 0 && <span className="hint">{duration(waited)} of it waiting for a person</span>}</>;
          })}
          {measured("First words after", (run) => (run.first_token_ms === null ? "None" : duration(run.first_token_ms)))}
          {measured("Input", (run) => <>{tokens(run.input_tokens)}{!!run.cached_tokens && <span className="hint">{run.cached_tokens.toLocaleString("en")} from the cache</span>}</>)}
          {measured("Output", (run) => <>{tokens(run.output_tokens)}{run.cut_off && <span className="warning">Cut off at the output limit</span>}</>)}
          {measured("Estimated cost", (run, id) => <>{run.model_calls === 0 ? "None" : costLabel(run.cost_usd)} {cheapest.has(id) && <Mark>Cheapest</Mark>}</>)}
          {measured("Model calls", (run) => run.model_calls ?? "Not known")}
          {row("Tool calls", ({ exchange }) => {
            const steps = exchange.steps.filter((s) => s.type === "tool");
            return steps.length ? <ul>{steps.map((s, i) => <li key={i}>{describe(s).title}</li>)}</ul> : "None";
          })}
          {row("Errors", ({ exchange }) => {
            const failures = exchange.steps.filter((s) => s.type === "failure");
            const other = exchange.interrupted ?? (failures.length ? null : exchange.result?.run.error_message);
            if (!failures.length && !other) return "None";
            return <ul>{failures.map((f, i) => <li key={i}>{f.detail} {THEN[f.then]}</li>)}{other && <li>{other}</li>}</ul>;
          })}
          {row("Policy decisions", ({ exchange }) => {
            const steps = exchange.steps.filter((s) => s.type === "policy");
            return steps.length ? <ul>{steps.map((s, i) => <li key={i}>{describe(s).title}</li>)}</ul> : "None";
          })}
          {row("Trace", (v) => (
            <>
              {v.exchange.steps.length > 0 && (
                <details>
                  <summary>Steps<span className="visually-hidden"> of {full(v)}</span></summary>
                  <RunTimeline steps={v.exchange.steps} running={v.exchange.running} />
                </details>
              )}
              {v.exchange.result?.recorded && <Link to={`../traces/${v.exchange.result.run.id}`} relative="path">Open trace<span className="visually-hidden"> of {full(v)}</span></Link>}
              {v.exchange.result && !v.exchange.result.recorded && <span className="error">This run could not be saved to the history.</span>}
              {!v.exchange.result && !v.exchange.steps.length && <span className="hint">None</span>}
            </>
          ))}
        </tbody>
      </table>
      <p className="hint">
        {!again && "Times and costs are marked among accepted answers, and only when all of them are known. "}
        One {again ? "more answer says little about how much answers vary" : "message says little about which is better"}. To measure that, evaluate test cases.
      </p>
    </main>
  );
}

function Mark({ children }: { children: string }) {
  return <strong className="lowest"><Check size={13} aria-hidden /> {children}</strong>;
}

const tokens = (count: number | null) => (count === null ? "Not reported" : plural(count, "token"));
