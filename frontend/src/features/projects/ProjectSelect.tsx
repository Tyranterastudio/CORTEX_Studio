import type { Project } from "@/api/client";

/** "" stands for no project. `none` says what that means here, and leaves it out when null. */
export function ProjectSelect({ id, label, projects, value, none, onChange }: { id?: string; label?: string; projects: Project[]; value: string; none: string | null; onChange: (id: string) => void }) {
  return (
    <select id={id} aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      {none !== null && <option value="">{none}</option>}
      {projects.map((p) => (
        <option key={p.id} value={p.id}>{p.name}{p.private ? " (private)" : ""}</option>
      ))}
    </select>
  );
}
