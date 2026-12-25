import { Braces, PanelRightClose, PanelRightOpen } from "lucide-react";
import { useState } from "react";
import { Navigate, useParams } from "react-router";
import type { Module } from "@/api/client";
import { isModule, moduleInfo } from "../lib/modules";
import { useDraft } from "./draft";
import { EDITORS } from "./editors";
import { Inspector } from "./Inspector";
import { ModuleRail } from "./ModuleRail";
import { Overview } from "./Overview";
import { SourceDialog } from "./SourceDialog";

const INSPECTOR_KEY = "tyr.inspector";

export function BuilderPage() {
  const { module } = useParams();
  const { epoch } = useDraft();
  const [inspector, setInspector] = useState(() => localStorage.getItem(INSPECTOR_KEY) !== "closed");
  if (module !== undefined && !isModule(module)) return <Navigate to="../build" replace />;

  const toggle = () => {
    localStorage.setItem(INSPECTOR_KEY, inspector ? "closed" : "open");
    setInspector(!inspector);
  };

  return (
    <div className={`builder${inspector ? "" : " no-inspector"}`}>
      <ModuleRail />
      <main className="workbench" id="main">
        <button
          type="button"
          className="icon-button inspector-toggle"
          onClick={toggle}
          aria-expanded={inspector}
          aria-label={inspector ? "Hide inspector" : "Show inspector"}
        >
          {inspector ? <PanelRightClose size={18} /> : <PanelRightOpen size={18} />}
        </button>
        {module ? <ModuleEditor key={`${module}:${epoch}`} module={module} /> : <Overview />}
      </main>
      {inspector && <Inspector />}
    </div>
  );
}

function ModuleEditor({ module }: { module: Module }) {
  const { canEdit } = useDraft();
  const [source, setSource] = useState(false);
  const info = moduleInfo(module);
  const Editor = EDITORS[module];
  return (
    <>
      <header className="module-head">
        <h2>{info.label}</h2>
        <p>{info.purpose}</p>
        <button type="button" className="button quiet" onClick={() => setSource(true)}>
          <Braces size={15} aria-hidden /> {canEdit ? "Edit as JSON" : "View as JSON"}
        </button>
      </header>
      <Editor />
      {source && <SourceDialog module={module} onClose={() => setSource(false)} />}
    </>
  );
}
