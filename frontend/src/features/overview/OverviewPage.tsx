import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Check, Plus } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import type { Overview } from "@/api/client";
import { overviewQuery, projectsQuery } from "@/api/queries";
import { EmptyState, ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { plural } from "@/features/harness/lib/modules";
import { compactTokens, usd } from "@/features/harness/lib/registry";
import { CreateDialog } from "@/features/harness/list/CreateDialog";
import { duration, statusLabel } from "@/features/harness/playground/RunTimeline";
import { DailyChart, type Measure } from "@/features/harness/traces/DailyChart";
import { ProjectSelect } from "@/features/projects/ProjectSelect";
import { useWorkspace } from "@/features/shell/workspace";

const PERIODS = [
  [1, "Today"],
  [7, "Last 7 days"],
  [30, "Last 30 days"],
  [90, "Last 90 days"],
] as const;
const DEFAULT_DAYS = 7;

const time = (ms: number | null) => (ms === null ? "None yet" : duration(ms));
/** For tight places. The page says once that costs are estimates. */
const cost = (amount: number | null) => (amount === null ? "Not known" : amount === 0 ? "$0" : usd(amount));
const share = (part: number, whole: number) => `${Math.floor((part / whole) * 100)}%`;

/** The front page of a workspace: what its harnesses did lately, what it cost and how they scored. */
export function OverviewPage() {
  const { workspace, can } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const asked = Number(params.get("days"));
  const days = PERIODS.some(([n]) => n === asked) ? asked : DEFAULT_DAYS;
  const project = params.get("project") ?? "";
  const projects = useQuery(projectsQuery(workspace.id)).data ?? [];
  const writable = projects.filter((p) => p.permissions.includes("harness:write"));
  const query = useQuery({ ...overviewQuery(workspace.id, days, project), placeholderData: keepPreviousData });

  const choose = (name: string, value: string) =>
    setParams((current) => {
      const next = new URLSearchParams(current);
      if (value) next.set(name, value);
      else next.delete(name);
      return next;
    }, { replace: true });

  const createButton = (can("harness:write") || writable.length > 0) && (
    <button type="button" className="button primary" onClick={() => setCreating(true)}>
      <Plus size={16} aria-hidden /> New harness
    </button>
  );

  return (
    <main className="page overview" id="main">
      <title>Overview · Cortex Studio</title>
      <header className="page-head">
        <h1>Overview</h1>
        <div className="overview-controls">
          {(projects.length > 0 || project) && (
            <ProjectSelect label="Project" projects={projects} value={project} none="All projects" onChange={(id) => choose("project", id)} />
          )}
          {query.data?.setup.run && (
            <select aria-label="Period" value={days} onChange={(e) => choose("days", Number(e.target.value) === DEFAULT_DAYS ? "" : e.target.value)}>
              {PERIODS.map(([n, label]) => <option key={n} value={n}>{label}</option>)}
            </select>
          )}
          {/* Before the first harness, the button is in the first step below. */}
          {query.data?.setup.harness && createButton}
        </div>
      </header>
      {query.isPending ? (
        <Loading />
      ) : !query.data ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.setup.run ? (
        <Dashboard overview={query.data} days={days} />
      ) : (
        <GettingStarted overview={query.data} createButton={createButton} />
      )}
      {creating && <CreateDialog projects={writable} preset={writable.some((p) => p.id === project) ? project : ""} onClose={() => setCreating(false)} />}
    </main>
  );
}

function Dashboard({ overview, days }: { overview: Overview; days: number }) {
  const { workspace } = useWorkspace();
  const [measure, setMeasure] = useState<Measure>("runs");
  const { usage, harnesses, latest_runs: runs, evaluations, kept_days: kept } = overview;
  const base = `/w/${workspace.id}/h`;
  const byCost = [...usage.models].sort((a, b) => (b.cost_usd ?? -1) - (a.cost_usd ?? -1));
  const dearest = Math.max(0, ...usage.models.map((m) => m.cost_usd ?? 0));

  return (
    <>
      <dl className="totals">
        <Total label="Runs" value={usage.runs.toLocaleString("en")} />
        <Total label="Completed" value={usage.runs ? share(usage.completed, usage.runs) : "None yet"} />
        <Total label="95% took at most" value={time(usage.p95_duration_ms)} />
        <Total label="Tokens" value={compactTokens(usage.input_tokens + usage.output_tokens)} />
        <Total label="Estimated cost" value={usage.runs ? cost(usage.cost_usd) : "None yet"} />
        <Total label="Blocked by guardrails" value={usage.blocked.toLocaleString("en")} />
      </dl>

      <div className="overview-grid">
        <section className="panel wide" aria-label="Activity">
          <div className="view-switch" role="group" aria-label="Show">
            {(["runs", "cost", "tokens"] as const).map((m) => (
              <button key={m} type="button" aria-pressed={m === measure} onClick={() => setMeasure(m)}>{m === "runs" ? "Runs" : m === "cost" ? "Cost" : "Tokens"}</button>
            ))}
          </div>
          <DailyChart days={usage.days} measure={measure} />
        </section>

        <Panel title="Cost by model" empty={usage.models.length === 0 && "No model was asked in this period."}>
          <ul className="model-costs">
            {byCost.slice(0, 6).map((m) => (
              <li key={m.model}>
                <span className="cell-name">{m.model}</span>
                <span>{cost(m.cost_usd)}</span>
                <span className="cost-track" aria-hidden><span style={{ width: `${dearest ? ((m.cost_usd ?? 0) / dearest) * 100 : 0}%` }} /></span>
                <span className="hint">{plural(m.runs, "run")}, {compactTokens(m.tokens)} tokens</span>
              </li>
            ))}
          </ul>
        </Panel>

        <Panel wide title="Latest runs" empty={runs.length === 0 && "Nothing ran in this period. Choose a longer one, or run a harness in its Playground."}>
          <Table label="Latest runs" head={["Harness", "Result", "Model", "Time", "Tokens", "Cost", "Started"]}>
            {runs.map((run) => (
              <tr key={run.id}>
                <th scope="row"><Link to={`${base}/${run.harness_id}/traces/${run.id}`}>{run.harness_name}</Link></th>
                <td><span className={`state ${run.status === "completed" ? "ok" : "bad"}`}>{statusLabel(run.status)}</span></td>
                <td className="cell-name">{run.model ?? "No model"}</td>
                <td>{duration(run.duration_ms)}</td>
                <td>{run.tokens === null ? "Not known" : compactTokens(run.tokens)}</td>
                <td>{cost(run.cost_usd)}</td>
                <td><TimeAgo iso={run.started_at} /></td>
              </tr>
            ))}
          </Table>
        </Panel>

        <Panel title="Latest evaluations" empty={evaluations.length === 0 && "No harness has been evaluated. Add test cases under a harness's Evaluations to see how many pass."}>
          <ul className="scores">
            {evaluations.map((e) => (
              <li key={e.id}>
                <Link to={`${base}/${e.harness_id}/evaluations/${e.id}`}>{e.harness_name}</Link>
                <strong>{e.passed} of {e.total} passed</strong>
                <span className="hint">{e.set_name}, revision {e.revision}</span>
                <span className="hint"><TimeAgo iso={e.started_at} /></span>
              </li>
            ))}
          </ul>
        </Panel>

        <Panel wide title="Harnesses" more={<Link to={`/w/${workspace.id}/harnesses`}>All harnesses</Link>} empty={harnesses.length === 0 && "None in this project."}>
          <Table label="Harnesses" head={["Harness", "Runs", "Completed", "95% took at most", "Cost", "In production"]}>
            {harnesses.map((h) => (
              <tr key={h.id}>
                <th scope="row"><Link to={`${base}/${h.id}/build`}>{h.name}</Link></th>
                <td>{h.runs.toLocaleString("en")}</td>
                <td>{h.runs ? share(h.completed, h.runs) : "None yet"}</td>
                <td>{time(h.p95_duration_ms)}</td>
                <td>{h.runs ? cost(h.cost_usd) : "None yet"}</td>
                <td>{h.production_revision === null ? "Not released" : `Revision ${h.production_revision}`}</td>
              </tr>
            ))}
          </Table>
        </Panel>

        <Panel title="Time by model" empty={usage.models.length === 0 && "No model was asked in this period."}>
          <Table label="Time by model" head={["Model", "Half within", "95% within"]}>
            {usage.models.slice(0, 6).map((m) => (
              <tr key={m.model}>
                <th scope="row" className="cell-name">{m.model}</th>
                <td>{time(m.p50_duration_ms)}</td>
                <td>{time(m.p95_duration_ms)}</td>
              </tr>
            ))}
          </Table>
        </Panel>
      </div>

      <p className="hint overview-note">
        Costs are estimated from list prices, not what you were billed. Times are of completed runs. Evaluations are not counted as runs.
        {usage.without_cost > 0 && ` ${plural(usage.without_cost, "run")} with no known price ${usage.without_cost === 1 ? "is" : "are"} left out of the cost.`}
        {kept !== null && kept < days && ` Some harnesses keep runs for only ${plural(kept, "day")}, so earlier ones are missing.`}
      </p>
    </>
  );
}

function Total({ label, value }: { label: string; value: string }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}

function Panel({ title, more, wide, empty, children }: { title: string; more?: ReactNode; wide?: boolean; /** What to say instead when there is nothing. */ empty: string | false; children: ReactNode }) {
  return (
    <section className={wide ? "panel wide" : "panel"} aria-label={title}>
      <header><h2>{title}</h2>{more}</header>
      {empty ? <p className="hint">{empty}</p> : children}
    </section>
  );
}

function Table({ label, head, children }: { label: string; head: string[]; children: ReactNode }) {
  return (
    <div className="table-scroll" tabIndex={0} role="group" aria-label={`${label}, table`}>
      <table className="records">
        <thead><tr>{head.map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

/** Until something has run there is nothing to add up, so this leads to the first run. */
function GettingStarted({ overview, createButton }: { overview: Overview; createButton: ReactNode }) {
  const { workspace } = useWorkspace();
  const { setup, harnesses } = overview;
  const first = harnesses[0];
  const base = first && `/w/${workspace.id}/h/${first.id}`;
  const go = (page: string, label: string) => base && <Link className="button" to={`${base}/${page}`}>{label}</Link>;
  if (!setup.harness && !createButton) {
    return <EmptyState title="Nothing here yet">Your role can look at harnesses but not create them. Runs, costs and scores show up here once someone has made one.</EmptyState>;
  }
  const steps = [
    { done: setup.harness, title: "Create a harness", text: "It holds the instructions, model, tools and limits of one job.", action: createButton },
    { done: setup.run, title: "Run it in the Playground", text: "Choose a model in the Builder and save, then send a first message. You see every step it takes.", action: first && <>{go("build/models", "Choose a model")}{go("playground", "Open the Playground")}</> },
    { done: setup.evaluation, title: "Evaluate it", text: "Write down what good answers look like, and check each revision against them.", action: go("evaluations", "Add test cases") },
    { done: setup.release, title: "Release it", text: "Put a revision in production and call it from your application.", action: go("releases", "Open Releases") },
  ];
  const current = steps.findIndex((s) => !s.done);
  return (
    <section className="getting-started" aria-labelledby="start-title">
      <div className="start-intro">
        <h2 id="start-title">Engineer how intelligence behaves</h2>
        <p>A harness decides what your model sees, what it may do, and what happens when it fails. Once one has run, this page shows its runs, time, cost and scores.</p>
      </div>
      <ol className="start-steps">
        {steps.map((step, index) => (
          <li key={step.title} className={step.done ? "done" : index === current ? "current" : ""} aria-current={index === current ? "step" : undefined}>
            <span className="start-mark" aria-hidden>{step.done ? <Check size={15} /> : index + 1}</span>
            <div>
              <h3>{step.title}{step.done && <span className="visually-hidden"> (done)</span>}</h3>
              <p>{step.text}</p>
              {index === current && step.action && <div className="start-actions">{step.action}</div>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
