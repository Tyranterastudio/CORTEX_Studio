import { createContext, use } from "react";
import type { Permission, Workspace } from "@/api/client";

export interface WorkspaceAccess {
  workspace: Workspace;
  /** For showing the right controls. The server checks every request again. */
  can: (permission: Permission) => boolean;
}

export const WorkspaceContext = createContext<WorkspaceAccess | null>(null);

export function useWorkspace(): WorkspaceAccess {
  const access = use(WorkspaceContext);
  if (!access) throw new Error("useWorkspace needs a WorkspaceRoute above it");
  return access;
}
