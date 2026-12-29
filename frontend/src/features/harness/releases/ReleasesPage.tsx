import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Check, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import type { Release } from "@/api/client";
import { readinessQuery, releasesQuery } from "@/api/queries";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { barText, changesText } from "../evaluations/bars";
import { plural } from "../lib/modules";
import { AccessKeys } from "./AccessKeys";
import { ReleaseDialog, type ReleaseTask } from "./ReleaseDialog";

const DONE: Record<Release["kind"], (r: Release) => string> = {
  promoted: (r) => `Revision ${r.revision} went to ${r.stage}`,
  rolled_back: (r) => `${r.stage === "production" ? "Production" : "Staging"} went back to revision ${r.revision}`,
  withdrawn: (r) => `Revision ${r.replaced} was taken out of ${r.stage}`,
};

/** What each stage runs, what stands between them, and how it got there. */
export function ReleasesPage() {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const [task, setTask] = useState<ReleaseTask | null>(null);
  const query = useQuery(releasesQuery(workspace.id, harness.id));

  if (query.isPending) return <Loading />;
  if (!query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  const { staging, production, earlier, history } = query.data;
  const open = harness.archived_at === null;
  const canStage = open && can("release:staging");
  const canRelease = open && can("release:production");
  const latest = (stage: Release["stage"]) => history.find((r) => r.stage === stage);

  return (
    <main className="releases" id="main">
      <ol className="stages" aria-label="Stages">
        <StageCell title="Saved" revision={harness.head_revision} note="The latest revision. Only the Playground and evaluations run it.">
          {canStage && (
            <button type="button" className="button" onClick={() => setTask({ kind: "stage" })}>Put a revision in staging</button>
          )}
        </StageCell>
        <StageCell title="Staging" revision={staging} last={latest("staging")} note="Try a revision here before it goes live.">
          {canRelease && staging !== null && staging !== production && (
            <button type="button" className="button primary" onClick={() => setTask({ kind: "promote", revision: staging })}>Promote to production</button>
          )}
          {canStage && staging !== null && (
            <button type="button" className="button quiet" onClick={() => setTask({ kind: "withdraw", stage: "staging", revision: staging })}>Take out of staging</button>
          )}
        </StageCell>
        <StageCell title="Production" revision={production} last={latest("production")} note="What your application gets when it asks for production.">
          {canRelease && earlier.length > 0 && (
            <button type="button" className="button" onClick={() => setTask({ kind: "rollback", earlier })}>Roll back</button>
          )}
          {canRelease && production !== null && (
            <button type="button" className="button quiet" onClick={() => setTask({ kind: "withdraw", stage: "production", revision: production })}>Take out of production</button>
          )}
        </StageCell>
      </ol>

      {staging !== null && staging !== production && <Before revision={staging} />}

      <AccessKeys />

      <section aria-labelledby="release-history">
        <h2 id="release-history">History</h2>
        {history.length === 0 ? (
          <p className="hint">Nothing has been released yet. Start by putting a revision in staging.</p>
        ) : (
          <ol className="release-log" reversed>
            {history.map((r) => (
              <li key={r.number}>
                <strong>{DONE[r.kind](r)}</strong>
                <span className="hint">{r.user_name}, <TimeAgo iso={r.created_at} />{r.kind !== "withdrawn" && r.replaced !== null && `, in place of revision ${r.replaced}`}</span>
                {r.note && <p>{r.note}</p>}
                {r.evidence.map((e) => <p key={e.evaluation_id} className="hint">{e.set_name}: {e.passed} of {plural(e.total, "case")} passed{e.set_since && changesText(e.set_since) && `. The test set had changed since: ${changesText(e.set_since)}`}</p>)}
              </li>
            ))}
          </ol>
        )}
      </section>
      {task && <ReleaseDialog task={task} now={query.data} onClose={() => setTask(null)} />}
    </main>
  );
}

function StageCell({ title, revision, last, note, children }: { title: string; revision: number | null; last?: Release | undefined; note: string; children: ReactNode }) {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  return (
    <li aria-label={title} className={revision === null ? "is-empty" : undefined}>
      <ArrowRight className="stage-arrow" size={18} aria-hidden />
      <h2>{title}</h2>
      <p className="stage-revision">{revision === null ? "Empty" : <Link to={`/w/${workspace.id}/h/${harness.id}/revisions`}>Revision {revision}</Link>}</p>
      <p className="hint">{last && revision !== null ? <>{last.user_name}, <TimeAgo iso={last.created_at} /></> : note}</p>
      <div className="stage-actions">{children}</div>
    </li>
  );
}

/** What the server will check when someone promotes, shown before they do. */
function Before({ revision }: { revision: number }) {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const base = `/w/${workspace.id}/h/${harness.id}/evaluations`;
  const query = useQuery(readinessQuery(workspace.id, harness.id, "production", revision));
  if (query.isPending) return <Loading rows={2} />;
  if (!query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  const { problems, evidence, has_bars } = query.data;
  return (
    <section aria-labelledby="release-before" className="release-before">
      <h2 id="release-before">Before revision {revision} goes live</h2>
      <p className={`verdict ${problems.length ? "bad" : has_bars ? "ok" : ""}`} role="status">
        {problems.length ? `${plural(problems.length, "thing")} in the way` : has_bars ? "It clears every release bar" : "Nothing is set to hold it back"}
      </p>
      {problems.length > 0 && <ul className="release-problems">{problems.map((p) => <li key={p}><X size={15} aria-hidden /> {p}</li>)}</ul>}
      {evidence.map((e) => (
        <div key={e.evaluation_id} className="release-evidence">
          <h3><Link to={`${base}/${e.evaluation_id}`}>{e.set_name}</Link></h3>
          <p>{e.passed} of {plural(e.total, "case")} passed</p>
          {e.set_since && changesText(e.set_since) && <p className="notice-text">The test set has changed since: {changesText(e.set_since)}. This evaluation still counts.</p>}
          <ul className="bars">
            {e.bars.map((bar) => (
              <li key={bar.bar}>
                <span className={`verdict ${bar.met === null ? "" : bar.met ? "ok" : "bad"}`}>{bar.met && <Check size={15} aria-hidden />}{bar.met === false && <X size={15} aria-hidden />} {bar.met === null ? "Not measured" : bar.met ? "Met" : "Not met"}</span> {barText(bar)}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {!has_bars && <p className="hint">This revision sets no release bar, so its evaluations do not hold it back. You can add bars in the Builder, under Evaluation.</p>}
      {can("harness:run") && harness.archived_at === null && <p><Link to={`${base}?revision=${revision}`}>Evaluate revision {revision}</Link></p>}
    </section>
  );
}

