import { useQuery } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import type { Trace } from "@/api/client";
import { accessKeysQuery, traceQuery } from "@/api/queries";
import { ErrorState, Loading } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { CaseDialog } from "../evaluations/CaseDialog";
import { caseFrom } from "../evaluations/cases";
import { duration, RunFacts, statusLabel } from "../playground/RunTimeline";

type Span = Trace["spans"][number];

const KIND: Record<Span["kind"], string> = {
  run: "Run",
  context: "Assemble context",
  classify: "Sort the request",
  routing: "Choose a model",
  model: "Ask the model",
  tool: "Use a tool",
  judge: "Have a model judge",
  approval: "Wait for a person",
  call: "Call it",
  check: "Check the response",
  policy: "Policy",
};

const ROLE = { system: "System", user: "User", assistant: "Assistant", tool: "Tool" };

export function TraceView({ runId }: { runId: string }) {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const [saving, setSaving] = useState(false);
  const trace = useQuery(traceQuery(workspace.id, harness.id, runId));
  if (trace.isPending) return <Loading />;
  if (!trace.data) return <ErrorState error={trace.error} onRetry={() => void trace.refetch()} />;
  const { run, spans, content } = trace.data;
  const stores = harness.config.observability.capture_content;
  const request = content?.request;
  const open = harness.archived_at === null;

  return (
    <>
      <header>
        <h2>{statusLabel(run.status)}</h2>
        <span className="hint">
          <time dateTime={run.started_at}>{new Date(run.started_at).toLocaleString("en", { dateStyle: "medium", timeStyle: "medium" })}</time>
        </span>
        {request && open && (
          <div className="case-actions">
            {can("evaluation:write") && <button type="button" className="button" onClick={() => setSaving(true)}>Save as test case</button>}
            {can("harness:run") && <Link className="button" to={`/w/${workspace.id}/h/${harness.id}/playground?again=${run.id}`}><RotateCcw size={15} aria-hidden /> Run again</Link>}
          </div>
        )}
      </header>
      {run.error_message && <p className="form-error">{run.error_message}</p>}
      {run.steps.map((step, index) => step.type === "warning" && <p key={index} className="warning">Near a limit: {step.detail}</p>)}
      <Waterfall spans={spans} total={run.duration_ms} />
      <div className="trace-parts">
        <section aria-label="Content">
          <h3>What was sent and accepted</h3>
          {content ? (
            <>
              {content.messages.map((m, index) => (
                <div key={index} className="rendered">
                  <h4>{ROLE[m.role]}</h4>
                  <pre tabIndex={0} aria-label={`${ROLE[m.role]} message`}>{m.text}</pre>
                </div>
              ))}
              <div className="rendered">
                <h4>Accepted response</h4>
                {content.output === null ? <p className="hint">None.</p> : <pre tabIndex={0} aria-label="Accepted response">{content.output}</pre>}
              </div>
              {!request && <p className="hint">This run is from before the Studio stored the values that were sent, so it cannot be run again.</p>}
              {request && !open && <p className="hint">This harness is archived. Restore it to run this again.</p>}
            </>
          ) : (
            <p className="hint">
              {run.error_code === "policy_blocked"
                ? "A guardrail blocked this run, so its text is never stored and it cannot be run again."
                : stores
                  ? "This run’s revision did not store prompts and responses, so it cannot be run again."
                  : <>This harness does not store prompts and responses, so this run cannot be run again. You can turn that on for later runs in the Builder, under <Link to={`/w/${workspace.id}/h/${harness.id}/build/observability`}>Observability</Link>.</>}
            </p>
          )}
        </section>
        <section aria-label="Measured">
          <h3>Measured</h3>
          <RunFacts run={run} />
          {run.access_key_id && <CalledBy keyId={run.access_key_id} stage={run.stage} />}
          <p className="trace-id hint">Run <code>{run.id}</code></p>
        </section>
      </div>
      {saving && request && <CaseDialog title="New test case" {...caseFrom(request, harness.config.instructions.variables)} onClose={() => setSaving(false)} />}
    </>
  );
}

function CalledBy({ keyId, stage }: { keyId: string; stage: string | null }) {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const key = useQuery(accessKeysQuery(workspace.id, harness.id)).data?.find((k) => k.id === keyId);
  return <p>Called by an application{key && <>, with the access key <strong>{key.name}</strong></>}, for {stage}.</p>;
}

/** Every span on one time axis, children under their parent. */
function Waterfall({ spans, total }: { spans: Span[]; total: number }) {
  const scale = Math.max(total, 1);
  const rows: { span: Span; depth: number }[] = [];
  const add = (parent: number | null, depth: number) => {
    for (const span of spans) {
      if (span.parent !== parent) continue;
      rows.push({ span, depth });
      add(span.id, depth + 1);
    }
  };
  add(null, 0);
  return (
    <ol className="waterfall" aria-label="Spans">
      {rows.map(({ span, depth }) => {
        const took = span.end_ms - span.start_ms;
        const left = Math.min(100, (span.start_ms / scale) * 100);
        return (
          <li key={span.id} className={`span-${span.kind}${span.failed ? " failed" : ""}`}>
            <div className="span-name" style={{ paddingLeft: depth * 18 }}>
              <strong>{KIND[span.kind]}{span.name && <> <code>{span.name}</code></>}</strong>
              {span.failed && <span className="visually-hidden">, did not succeed</span>}
              <span>{span.detail}</span>
            </div>
            <div className="span-track" aria-hidden>
              <span style={{ left: `${left}%`, width: `${Math.min(100 - left, (took / scale) * 100)}%` }} />
            </div>
            <span className="span-time">{span.kind === "policy" ? `at ${duration(span.start_ms)}` : duration(took)}</span>
          </li>
        );
      })}
    </ol>
  );
}
