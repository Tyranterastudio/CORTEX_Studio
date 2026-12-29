import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleSlash, Columns3, Play, Square } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Link, useOutletContext, useSearchParams } from "react-router";
import { ApiError, errorMessage, streamRun, type CaseContent, type Run } from "@/api/client";
import { harnessKeys, runsQuery } from "@/api/queries";
import { TimeAgo } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { ValueField, valueHint } from "../builder/PreviewDialog";
import { CaseDialog } from "../evaluations/CaseDialog";
import { moduleInfo } from "../lib/modules";
import { parseTestValues } from "../lib/testValues";
import { Answer, outcomeOf, Verdict } from "./Answer";
import { CompareDialog } from "./CompareDialog";
import { CompareView } from "./CompareView";
import { RunAgain } from "./RunAgain";
import { duration, RunFacts, RunTimeline, statusLabel } from "./RunTimeline";
import { ToolTest } from "./Tools";
import { applyEvents, historyOf, lostBecause, newExchange, RECORDED_AFTER_STOP_MS, type Exchange, type SessionState } from "./session";
import { useComparison } from "./useComparison";

/** Runs the saved harness against a real model and shows each thing it did. */
export function PlaygroundPage() {
  const { harness, dirtyModules } = useDraft();
  const { workspace, can } = useWorkspace();
  const [session, setSession] = useOutletContext<SessionState>();
  const client = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; fields: Record<string, string> } | null>(null);
  const [saving, setSaving] = useState<CaseContent | null>(null);
  const active = useRef<AbortController | null>(null);
  const [starting, setStarting] = useState(false);
  const [choosing, setChoosing] = useState(false);
  // Only the id of a run is in the address. What it was sent stays on the server.
  const [params, setParams] = useSearchParams();
  const again = params.get("again");
  const compare = useComparison({ workspace_id: workspace.id, harness_id: harness.id }, setSession);

  // Leaving the page stops the model, which would otherwise keep the machine busy.
  useEffect(() => () => active.current?.abort(), []);

  const { exchanges, inputs, message } = session;
  useFollowEnd(exchanges);
  const { instructions } = harness.config;
  const { values, problems } = parseTestValues(instructions.variables, inputs);
  const fields = { ...error?.fields, ...problems };
  const running = starting || exchanges.some((e) => e.running);
  const findings = [...harness.report.issues.filter((i) => i.severity === "error"), ...harness.report.run_blockers];
  const reason = harness.archived_at
    ? "This harness is archived. Restore it to run it."
    : !can("harness:run")
      ? "Your role can read this harness but not run it."
      : null;
  const ready = !reason && !findings.length;

  const update = (id: string, change: (exchange: Exchange) => Exchange) =>
    setSession((s) => ({ ...s, exchanges: s.exchanges.map((e) => (e.id === id ? change(e) : e)) }));

  const run = async () => {
    if (!ready || running || !message.trim() || Object.keys(problems).length) return;
    const exchange = newExchange(message, harness.head_revision);
    const abort = new AbortController();
    active.current = abort;
    setError(null);
    setStarting(true);
    setSelected(null);
    let shown = false;
    try {
      await streamRun(
        { workspace_id: workspace.id, harness_id: harness.id },
        { revision: harness.head_revision, values: { ...values, user_message: message }, history: historyOf(exchanges) },
        abort.signal,
        (events) => {
          if (shown) {
            update(exchange.id, (e) => applyEvents(e, events));
            return;
          }
          shown = true;
          setSession((s) => ({ ...s, message: "", exchanges: [...s.exchanges, applyEvents(exchange, events)] }));
        },
      );
      if (shown) update(exchange.id, (e) => (e.running ? { ...e, running: false, interrupted: lostBecause.noResult } : e));
    } catch (failure) {
      if (shown) {
        const interrupted = abort.signal.aborted ? lostBecause.stopped : lostBecause.broken;
        update(exchange.id, (e) => ({ ...e, running: false, interrupted }));
      } else if (!abort.signal.aborted) {
        setError({ message: errorMessage(failure), fields: fieldProblems(failure) });
      }
    } finally {
      active.current = null;
      setStarting(false);
      if (abort.signal.aborted) await new Promise((resolve) => setTimeout(resolve, RECORDED_AFTER_STOP_MS));
      void client.invalidateQueries({ queryKey: harnessKeys.runs(workspace.id, harness.id) });
    }
  };

  const templates = [instructions.system, instructions.developer, instructions.task, ...instructions.conditional.map((c) => c.text)].join("\n");
  const setInput = (name: string, text: string) => setSession((s) => ({ ...s, inputs: { ...s.inputs, [name]: text } }));
  const variables = instructions.variables.filter((v) => !v.sensitive);
  const latest = exchanges.at(-1);
  const current = exchanges.find((e) => e.id === selected) ?? latest;

  if (again) {
    return (
      <RunAgain
        key={again}
        runId={again}
        onStart={(conditions, subjects, recorded) => {
          compare.start(conditions, subjects, recorded);
          setParams({}, { replace: true });
        }}
      />
    );
  }
  if (session.comparison && session.comparing) {
    const { comparison } = session;
    return (
      <CompareView
        key={comparison.id}
        comparison={comparison}
        onStop={compare.stop}
        onRetry={(variant) => compare.retry(comparison, variant)}
        onClose={() => setSession((s) => ({ ...s, comparing: false }))}
      />
    );
  }

  return (
    <div className="playground">
      <aside className="play-side" aria-label="Values and recent runs">
        <section>
          <h2>Values</h2>
          {templates.includes("retrieved_context") && (
            <ValueField label="Retrieved context" value={inputs.retrieved_context ?? ""} problem={fields.retrieved_context} onChange={(text) => setInput("retrieved_context", text)} />
          )}
          {variables.map((v) => (
            <ValueField key={v.name} label={v.name} hint={valueHint(v)} value={inputs[v.name] ?? ""} problem={fields[v.name]} onChange={(text) => setInput(v.name, text)} />
          ))}
          {!variables.length && <p className="hint">This harness has no variables to fill in.</p>}
        </section>
        {harness.config.tools.items.some((t) => t.enabled) && !reason && <ToolTest key={harness.head_revision} />}
        <RecentRuns />
      </aside>

      <main className="play-main" id="main">
        <div className="conversation" role="log" aria-label="Conversation" aria-busy={running}>
          {exchanges.length === 0 && (
            <div className="empty">
              <h2>{ready ? "Send the first message" : "Not ready to run"}</h2>
              <p>
                {reason ??
                  (ready
                    ? `It runs revision ${harness.head_revision} on ${harness.config.models.strategy === "cheapest" ? "the cheapest model that fits" : harness.config.models.bindings[0]?.model}. ${harness.config.observability.capture_content ? "Prompts and accepted responses are stored in its traces." : "Prompts and responses stay in this tab and are not stored."}`
                    : "Fix these in the Builder, then save.")}
              </p>
              {!reason && findings.length > 0 && (
                <ul className="finding-list">
                  {findings.map((issue) => (
                    <li key={issue.path + issue.code}>
                      <CircleSlash size={15} aria-hidden />
                      <Link to={`../build/${issue.module}`} relative="path">
                        <strong>{moduleInfo(issue.module).label}</strong>
                        <span>{issue.message}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {exchanges.map((exchange) => (
            <ExchangeView key={exchange.id} exchange={exchange} json={harness.config.output.format === "json"} selected={exchange === current && exchanges.length > 1} onSelect={() => setSelected(exchange.id)}
              onSave={
                can("evaluation:write") && !harness.archived_at
                  ? () =>
                      setSaving({
                        name: exchange.message.slice(0, 80),
                        values: { ...values, user_message: exchange.message } as CaseContent["values"],
                        history: historyOf(exchanges.slice(0, exchanges.indexOf(exchange))),
                        expect: exchange.result?.run.error_code === "policy_blocked" ? "blocked" : "answer",
                        checks: [],
                        tags: [],
                      })
                  : undefined
              }
            />
          ))}
        </div>
        {session.comparison && (
          <p className="compare-last">
            <button type="button" className="link" onClick={() => setSession((s) => ({ ...s, comparing: true }))}>Show the last comparison</button>
          </p>
        )}
        <p className="visually-hidden" role="status">{running ? "Running" : latest && `The run ended. ${outcomeOf(latest, harness.config.output.format === "json")}`}</p>
        <Composer
          message={message}
          onMessage={(text) => setSession((s) => ({ ...s, message: text }))}
          running={running}
          disabled={!ready}
          note={
            exchanges.length > 0 && !ready
              ? (reason ?? findings[0]?.message)
              : dirtyModules.length > 0
                ? `Runs saved revision ${harness.head_revision}. Your unsaved changes are not in it.`
                : undefined
          }
          error={error?.message ?? (Object.keys(problems).length ? "Fix the values marked as errors first." : undefined)}
          onRun={() => void run()}
          onCompare={() => {
            if (!Object.keys(problems).length) setChoosing(true);
          }}
          onStop={() => active.current?.abort()}
          onClear={exchanges.length && !running ? () => setSession((s) => ({ ...s, exchanges: [], comparison: null })) : undefined}
        />
      </main>

      <aside className="inspector" aria-label="Run details">
        <section>
          <h2>What happened</h2>
          {current ? <RunTimeline steps={current.result?.run.steps ?? current.steps} running={current.running} /> : <p className="hint">Each step of a run appears here as it happens.</p>}
        </section>
        {current?.result && (
          <section>
            <h2>Measured</h2>
            <RunFacts run={current.result.run} />
            {!current.result.recorded && <p className="error">This run could not be saved to the history.</p>}
          </section>
        )}
      </aside>
      {choosing && (
        <CompareDialog
          earlier={historyOf(exchanges).length}
          onClose={() => setChoosing(false)}
          onStart={(kind, subjects) => {
            setChoosing(false);
            compare.start({ kind, message, values: values as CaseContent["values"], history: historyOf(exchanges) }, subjects);
          }}
        />
      )}
      {saving && <CaseDialog title="New test case" start={saving} onClose={() => setSaving(null)} />}
    </div>
  );
}

/** Keeps the end of the answer in view, unless the reader has scrolled up. The details beside it may be longer. */
function useFollowEnd(content: unknown) {
  const atEnd = useRef(true);
  const end = () => [...document.querySelectorAll(".answer-foot")].at(-1);
  useEffect(() => {
    let before = window.scrollY;
    const onScroll = () => {
      const top = end()?.getBoundingClientRect().top;
      const up = window.scrollY < before;
      before = window.scrollY;
      // Text may arrive while this page scrolls down to the last of it, which is not someone reading back.
      if (top === undefined || top < window.innerHeight) atEnd.current = true;
      else if (up) atEnd.current = false;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);
  useEffect(() => {
    if (atEnd.current) end()?.scrollIntoView({ block: "nearest" });
  }, [content]);
}

function fieldProblems(error: unknown): Record<string, string> {
  return error instanceof ApiError && error.code === "values_invalid" ? (error.details as Record<string, string>) : {};
}

interface ComposerProps {
  message: string;
  onMessage: (text: string) => void;
  running: boolean;
  disabled: boolean;
  note: string | undefined;
  error: string | undefined;
  onRun: () => void;
  onCompare: () => void;
  onStop: () => void;
  onClear: (() => void) | undefined;
}

function Composer(props: ComposerProps) {
  const id = useId();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    props.onRun();
  };
  return (
    <form className="composer" onSubmit={submit}>
      {props.error && <p className="form-error" role="alert">{props.error}</p>}
      <label className="visually-hidden" htmlFor={id}>User message</label>
      <textarea
        id={id}
        rows={3}
        placeholder="Write as your user would"
        value={props.message}
        disabled={props.disabled}
        aria-describedby={`${id}-note`}
        onChange={(e) => props.onMessage(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
          e.preventDefault();
          props.onRun();
        }}
      />
      <div className="composer-row">
        <p className="hint" id={`${id}-note`}>{props.note ?? "Enter runs it. Shift and Enter starts a new line."}</p>
        {props.onClear && <button type="button" className="button quiet" onClick={props.onClear}>Clear conversation</button>}
        {props.running ? (
          <button type="button" className="button" onClick={props.onStop}><Square size={14} aria-hidden /> Stop</button>
        ) : (
          <>
            <button type="button" className="button" disabled={props.disabled || !props.message.trim()} onClick={props.onCompare}><Columns3 size={15} aria-hidden /> Compare</button>
            <button type="submit" className="button primary" disabled={props.disabled || !props.message.trim()}><Play size={14} aria-hidden /> Run</button>
          </>
        )}
      </div>
    </form>
  );
}

function ExchangeView({ exchange, json, selected, onSelect, onSave }: { exchange: Exchange; json: boolean; selected: boolean; onSelect: () => void; onSave: (() => void) | undefined }) {
  const { result, running } = exchange;
  return (
    <article className={`exchange${selected ? " selected" : ""}`}>
      <p className="said">{exchange.message}</p>
      <div className="answer">
        <Answer exchange={exchange} json={json} />
        <div className="answer-foot">
          <Verdict exchange={exchange} json={json} />
          {result && <span>{duration(result.run.duration_ms)}</span>}
          {result?.run.cut_off && <span className="warning">Cut off at the output limit</span>}
          <button type="button" className="link" aria-pressed={selected} onClick={onSelect}>Show steps</button>
          {onSave && !running && <button type="button" className="link" onClick={onSave}>Save as test case</button>}
        </div>
      </div>
    </article>
  );
}

function RecentRuns() {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const runs = useQuery(runsQuery(workspace.id, harness.id));
  return (
    <section>
      <h2>Recent runs</h2>
      <p className="hint">Kept for {harness.config.observability.retention_days} days. <Link to="../traces" relative="path">See all traces</Link></p>
      {runs.error && <p className="error" role="alert">{errorMessage(runs.error)}</p>}
      {runs.data?.items.length === 0 && <p className="hint">None yet.</p>}
      <ul className="recent-runs">{runs.data?.items.map((run) => <RecentRun key={run.id} run={run} />)}</ul>
    </section>
  );
}

function RecentRun({ run }: { run: Run }) {
  return (
    <li>
      <details>
        <summary>
          <span className={`verdict ${run.status === "completed" ? "ok" : "bad"}`}>{statusLabel(run.status)}</span>
          <TimeAgo iso={run.started_at} />
        </summary>
        <RunFacts run={run} />
        <RunTimeline steps={run.steps} running={false} />
      </details>
    </li>
  );
}
