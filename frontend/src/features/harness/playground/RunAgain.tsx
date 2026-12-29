import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Play } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { Link } from "react-router";
import type { HarnessConfig, Trace } from "@/api/client";
import { readinessQuery, revisionQuery, traceQuery } from "@/api/queries";
import { ErrorState, Loading } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { valueHint } from "../builder/PreviewDialog";
import { plural } from "../lib/modules";
import { conditionsFrom, missingFrom, recordedVariant, type Missing, type Recorded } from "./again";
import { changingTools, isJson, type Conditions, type Subject, type Variant } from "./compare";

type Start = (conditions: Conditions, subjects: Subject[], recorded: Variant[]) => void;

/** Asks a stored run once more. Its content comes from the server, so a reload loses only what was typed. */
export function RunAgain({ runId, onStart }: { runId: string; onStart: Start }) {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const trace = useQuery(traceQuery(workspace.id, harness.id, runId));
  const number = trace.data?.run.revision ?? 0;
  const revision = useQuery({ ...revisionQuery(workspace.id, harness.id, number), enabled: number > 0 });
  const failed = trace.error ?? revision.error;
  const recorded = trace.data?.content?.request;

  return (
    <main className="compare" id="main">
      <header>
        <h2>{number ? `Run revision ${number} again` : "Run again"}</h2>
        <Link className="button" to={`/w/${workspace.id}/h/${harness.id}/traces/${runId}`}><ArrowLeft size={15} aria-hidden /> Back to the trace</Link>
      </header>
      {trace.data && !recorded ? (
        <p>What this run was sent is not stored, so it cannot be run again. Its trace says why.</p>
      ) : trace.data && recorded && revision.data ? (
        <Again trace={trace.data} recorded={recorded} config={revision.data.config} onStart={onStart} />
      ) : failed ? (
        <ErrorState error={failed} onRetry={() => void (trace.error ? trace : revision).refetch()} />
      ) : (
        <Loading />
      )}
    </main>
  );
}

function Again({ trace, recorded, config, onStart }: { trace: Trace; recorded: Recorded; config: HarnessConfig; onStart: Start }) {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [tried, setTried] = useState(false);
  const { run } = trace;
  const { variables } = config.instructions;
  // The same question a stage asks: a key may be gone since, or a model withdrawn. It is about every
  // model of the revision, so for a run with one picked model only the server can say, once it starts.
  const check = useQuery({ ...readinessQuery(workspace.id, harness.id, "staging", run.revision), enabled: recorded.model === null });
  const refused = harness.archived_at
    ? "This harness is archived. Restore it to run it."
    : !can("harness:run")
      ? "Your role can read this run but not run it again."
      : check.data?.problems[0] && `Revision ${run.revision} cannot run any more. ${check.data.problems[0]}`;
  const missing = missingFrom(recorded);
  const { conditions, problems } = conditionsFrom(recorded, variables, typed);
  const tools = config.tools.items.filter((t) => t.enabled).map((t) => t.name);
  const changing = changingTools([config]);
  const picked = config.models.bindings.find((b) => b.id === recorded.model);
  const { user_message, ...values } = recorded.values;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (refused || !conditions) return;
    const subject = { revision: run.revision, model: recorded.model, name: "Run again", detail: "Just now", json: isJson(config) };
    onStart(conditions, [subject], [recordedVariant(trace, config, conditions.message)]);
  };

  return (
    <form className="run-again" onSubmit={submit} noValidate>
      <p>
        This sends what was recorded to the same revision and asks the model anew. It is not a playback, so the answer can differ.
        You see both side by side.
      </p>
      {tools.length > 0 && (
        <p className={changing.length ? "notice-text" : undefined}>
          Tools run again too: {tools.join(", ")}.
          {changing.length > 0 && <> <strong>{changing.join(", ")}</strong> {changing.length === 1 ? "changes" : "change"} data, so the same change could happen twice.</>}
        </p>
      )}
      {picked && <p>Only {picked.model} answers, because it was picked for the recorded run.</p>}
      {(run.access_key_id || run.stage) && (
        <p>
          {run.access_key_id && "An application started the recorded run. The new one is yours, so you are asked about calls that need approval. For the application they were declined. "}
          {run.stage && `It runs revision ${run.revision}, whatever is in ${run.stage} now.`}
        </p>
      )}
      <section aria-label="What is sent">
        {typeof user_message === "string" && <p className="said">{user_message}</p>}
        {Object.keys(values).length > 0 && (
          <details className="more">
            <summary>{plural(Object.keys(values).length, "recorded value")}</summary>
            <pre tabIndex={0} aria-label="Recorded values">{JSON.stringify(values, null, 2)}</pre>
          </details>
        )}
        {recorded.history.length > 0 && (
          <details className="more">
            <summary>{plural(recorded.history.length, "earlier message")}</summary>
            <pre tabIndex={0} aria-label="Earlier messages">{recorded.history.map((t) => `${t.role === "user" ? "User" : "Assistant"}: ${t.text}`).join("\n\n")}</pre>
          </details>
        )}
      </section>
      {missing.length > 0 && (
        <section aria-label="Enter again">
          <h3>Enter again</h3>
          <p className="hint">These were not stored as they were given. Enter the originals. They are not stored this time either.</p>
          {missing.map((m) => {
            const variable = variables.find((v) => v.name === m.key);
            return (
              <MissingField
                key={m.key}
                missing={m}
                hint={variable && valueHint(variable)}
                value={typed[m.key] ?? ""}
                problem={tried ? problems[m.key] : undefined}
                onChange={(text) => setTyped((t) => ({ ...t, [m.key]: text }))}
              />
            );
          })}
        </section>
      )}
      {tried && !conditions && <p className="form-error" role="alert">Enter {missing.length === 1 ? "the missing text" : "what is missing"} first.</p>}
      {refused && <p className="form-error">{refused}</p>}
      <button type="submit" className="button primary" disabled={Boolean(refused) || check.isLoading}><Play size={14} aria-hidden /> Run again</button>
    </form>
  );
}

function MissingField({ missing, hint, value, problem, onChange }: { missing: Missing; hint: string | undefined; value: string; problem: string | undefined; onChange: (text: string) => void }) {
  const id = useId();
  const sensitive = missing.why === "sensitive";
  const field = {
    id,
    value,
    "aria-invalid": problem ? true : undefined,
    "aria-describedby": `${id}-why${problem ? ` ${id}-problem` : ""}`,
  };
  return (
    <div className="field">
      <label htmlFor={id}>{missing.label}</label>
      <p className="hint" id={`${id}-why`}>
        {sensitive ? "Sensitive, so it is never stored." : "Part of this was removed before it was stored, for example by a policy."} {hint}
      </p>
      {!sensitive && <pre tabIndex={0} aria-label={`What was stored of ${missing.label}`}>{missing.left}</pre>}
      {sensitive ? (
        <input type="password" autoComplete="off" {...field} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <textarea rows={3} {...field} onChange={(e) => onChange(e.target.value)} />
      )}
      {problem && <p className="field-issues error" id={`${id}-problem`}>{problem}</p>}
    </div>
  );
}
