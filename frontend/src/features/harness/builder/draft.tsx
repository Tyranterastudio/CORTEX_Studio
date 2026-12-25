import { createContext, use } from "react";
import type { Budget, Harness, HarnessConfig, Issue, Module, ModuleStatus, Stage } from "@/api/client";

export interface DraftContext {
  harness: Harness;
  config: HarnessConfig;
  setModule: <M extends Module>(module: M, value: HarnessConfig[M]) => void;
  dirtyModules: Module[];
  canEdit: boolean;
  issues: Issue[];
  statuses: Record<Module, ModuleStatus>;
  pipeline: Stage[];
  budget: Budget;
  /** What stops this configuration from running, besides its errors. */
  runBlockers: Issue[];
  /** Text an editor holds that is not valid JSON yet, so it is not in `config`. */
  setTextError: (path: string, message: string | null) => void;
  epoch: number;
  /** The server could not be reached to check the current edits, so findings may be out of date. */
  unchecked: boolean;
}

export const Draft = createContext<DraftContext | null>(null);

export function useDraft(): DraftContext {
  const draft = use(Draft);
  if (!draft) throw new Error("useDraft needs a HarnessLayout above it");
  return draft;
}

/** Findings at `path`. With `deep`, also those inside it, for a field that edits a whole value. */
export function useIssuesAt(path: string, deep = false): Issue[] {
  return useDraft().issues.filter(
    (issue) =>
      issue.path === path ||
      (deep && (issue.path.startsWith(`${path}.`) || issue.path.startsWith(`${path}[`))),
  );
}
