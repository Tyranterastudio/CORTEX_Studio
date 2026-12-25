import { Link } from "react-router";
import type { Module } from "@/api/client";
import { STATUS_LABEL, Wire } from "@/components/Wire";
import { useWorkspace } from "@/features/shell/workspace";
import { moduleInfo, summarize } from "../lib/modules";
import { useDraft } from "./draft";

const INTO: Module[] = ["instructions", "context", "behaviour", "guardrails"];
const OUT: Module[] = ["tools", "output", "evaluation", "observability"];
const ROW = 64;
const HEIGHT = ROW * INTO.length;

export function Overview() {
  const { harness, pipeline } = useDraft();
  return (
    <>
      <header className="module-head">
        <h2>Overview</h2>
        <p>{harness.description || "Everything wired around the model, and the path a request takes through it."}</p>
      </header>
      <Loom />
      <section className="path">
        <h3>What happens to a request</h3>
        <ol>
          {pipeline.map((stage) => (
            <li key={stage.id} className={`stage ${stage.mode}`}>
              <span className="stage-label">{stage.label}</span>
              <span className="stage-summary">{stage.summary}</span>
              <span className="stage-mode">
                {stage.mode === "always" ? "Every run" : stage.mode === "conditional" ? "If the model asks" : "Skipped"}
              </span>
            </li>
          ))}
        </ol>
      </section>
    </>
  );
}

/** The harness drawn as one: each module is a wire into or out of the model. */
function Loom() {
  return (
    <section className="loom" aria-label="Harness wiring">
      <div className="loom-pins">
        {INTO.map((m) => <Pin key={m} module={m} />)}
      </div>
      <Wires modules={INTO} />
      <div className="loom-core">
        <Pin module="reliability" />
        <Pin module="models" />
        <Pin module="limits" />
      </div>
      <Wires modules={OUT} mirrored />
      <div className="loom-pins">
        {OUT.map((m) => <Pin key={m} module={m} />)}
      </div>
    </section>
  );
}

function Pin({ module }: { module: Module }) {
  const { config, statuses, harness } = useDraft();
  const { workspace } = useWorkspace();
  const info = moduleInfo(module);
  return (
    <Link className={`pin pin-${info.group} is-${statuses[module]}`} to={`/w/${workspace.id}/h/${harness.id}/build/${module}`}>
      <strong>{info.label}</strong>
      <span className="pin-summary">{summarize(module, config)}</span>
      <Wire module={module} status={statuses[module]} />
      <span className="visually-hidden">{STATUS_LABEL[statuses[module]]}</span>
    </Link>
  );
}

function Wires({ modules, mirrored = false }: { modules: Module[]; mirrored?: boolean }) {
  const { statuses } = useDraft();
  return (
    <svg
      className={`loom-wires${mirrored ? " mirrored" : ""}`}
      viewBox={`0 0 100 ${HEIGHT}`}
      preserveAspectRatio="none"
      aria-hidden
    >
      {modules.map((module, i) => {
        const from = ROW * i + ROW / 2;
        const to = HEIGHT / 2 + (i - (modules.length - 1) / 2) * 9;
        const status = statuses[module];
        return (
          <path
            key={module}
            className={`wire-${moduleInfo(module).group} is-${status}`}
            d={`M0 ${from}C55 ${from} 45 ${to} 100 ${to}`}
            pathLength={100}
            vectorEffect="non-scaling-stroke"
          />
        );
      })}
    </svg>
  );
}
