import { Fragment, useRef } from "react";
import { NavLink } from "react-router";
import { useCurrentInView } from "@/components/useCurrentInView";
import { STATUS_LABEL, Wire } from "@/components/Wire";
import { useWorkspace } from "@/features/shell/workspace";
import { GROUPS, MODULES } from "../lib/modules";
import { useDraft } from "./draft";

export function ModuleRail() {
  const { harness, statuses, dirtyModules } = useDraft();
  const { workspace } = useWorkspace();
  const base = `/w/${workspace.id}/h/${harness.id}/build`;
  const rail = useRef<HTMLElement>(null);
  useCurrentInView(rail);
  return (
    <nav ref={rail} className="rail" aria-label="Harness modules">
      <NavLink to={base} end className="rail-link rail-overview">
        Overview
      </NavLink>
      {GROUPS.map((group) => (
        <Fragment key={group.id}>
          <p className="rail-group">{group.label}</p>
          {MODULES.filter((m) => m.group === group.id).map((m) => (
            <NavLink key={m.id} to={`${base}/${m.id}`} className="rail-link">
              <Wire module={m.id} status={statuses[m.id]} />
              <span className="rail-label">
                {m.label}
                {dirtyModules.includes(m.id) && <span className="unsaved-dot" title="Unsaved changes" />}
              </span>
              <span className="visually-hidden">
                , {STATUS_LABEL[statuses[m.id]]}
                {dirtyModules.includes(m.id) && ", unsaved changes"}
              </span>
            </NavLink>
          ))}
        </Fragment>
      ))}
    </nav>
  );
}
