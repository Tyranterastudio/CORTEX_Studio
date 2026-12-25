import type { Module, ModuleStatus } from "@/api/client";
import { moduleInfo } from "@/features/harness/lib/modules";

export const STATUS_LABEL: Record<ModuleStatus, string> = {
  configured: "Configured",
  default: "Using defaults",
  needs_attention: "Needs attention",
  invalid: "Has errors",
};

/** A short length of the module's wire: solid when set, dashed on defaults, cut when invalid. */
export function Wire({ module, status, width = 26 }: { module: Module; status: ModuleStatus; width?: number }) {
  const cut = status === "invalid";
  const mid = width / 2;
  return (
    <svg
      className={`wire wire-${moduleInfo(module).group}`}
      width={width}
      height={10}
      viewBox={`0 0 ${width} 10`}
      aria-hidden
    >
      {cut ? (
        <>
          <path d={`M1 5H${mid - 4}l2 -3`} />
          <path d={`M${width - 1} 5H${mid + 4}l-2 3`} />
        </>
      ) : (
        <path d={`M1 5H${width - 1}`} strokeDasharray={status === "default" ? "2 4.5" : undefined} />
      )}
      {status === "needs_attention" && <circle cx={mid} cy={5} r={3.2} />}
    </svg>
  );
}
