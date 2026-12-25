import { ArrowDown, ArrowUp, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import type { HarnessConfig, Module } from "@/api/client";
import { useDraft } from "../draft";
import { PathIssues } from "../fields";

/** Read and patch one module of the draft. */
export function useModule<M extends Module>(module: M) {
  const { config, setModule } = useDraft();
  const value = config[module];
  return {
    value,
    patch: (changes: Partial<HarnessConfig[M]>) => setModule(module, { ...value, ...changes }),
  };
}

export function replaceAt<T>(items: T[], index: number, changes: Partial<T>): T[] {
  return items.map((item, i) => (i === index ? { ...item, ...changes } : item));
}

export function moveItem<T>(items: T[], from: number, to: number): T[] {
  const next = [...items];
  const [moved] = next.splice(from, 1);
  if (moved !== undefined) next.splice(to, 0, moved);
  return next;
}

/** `prefix_1`, `prefix_2`, … skipping names already taken. */
export function freshName(prefix: string, taken: string[]): string {
  let n = 1;
  while (taken.includes(`${prefix}_${n}`)) n++;
  return `${prefix}_${n}`;
}

interface ItemProps {
  title: string;
  path: string;
  index: number;
  count: number;
  /** Omit when order carries no meaning. */
  onMove?: (to: number) => void;
  onRemove?: () => void;
  children: ReactNode;
}

export function ListItem({ title, path, index, count, onMove, onRemove, children }: ItemProps) {
  const { canEdit } = useDraft();
  return (
    <li className="item">
      <header className="item-head">
        <h4>{title}</h4>
        {canEdit && onMove && (
          <>
            <button type="button" className="icon-button" disabled={index === 0} onClick={() => onMove(index - 1)} aria-label={`Move ${title} up`}>
              <ArrowUp size={16} />
            </button>
            <button type="button" className="icon-button" disabled={index === count - 1} onClick={() => onMove(index + 1)} aria-label={`Move ${title} down`}>
              <ArrowDown size={16} />
            </button>
          </>
        )}
        {canEdit && onRemove && (
          <button type="button" className="icon-button" onClick={onRemove} aria-label={`Remove ${title}`}>
            <Trash2 size={16} />
          </button>
        )}
      </header>
      <PathIssues path={path} />
      {children}
    </li>
  );
}

export function AddButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  const { canEdit } = useDraft();
  if (!canEdit) return null;
  return (
    <button type="button" className="button add" onClick={onClick}>
      {children}
    </button>
  );
}
