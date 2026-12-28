export function Tags({ tags }: { tags: readonly string[] }) {
  if (!tags.length) return null;
  return <ul className="tags" aria-label="Tags">{tags.map((t) => <li key={t}>{t}</li>)}</ul>;
}

/** Narrows a list to one tag. A tag that is gone counts as all. */
export function TagFilter({ tags, value, onChange }: { tags: readonly string[]; value: string; onChange: (tag: string) => void }) {
  return (
    <select className="tag-filter" aria-label="Tag" value={tags.includes(value) ? value : ""} onChange={(e) => onChange(e.target.value)}>
      <option value="">All tags</option>
      {tags.map((t) => <option key={t} value={t}>{t}</option>)}
    </select>
  );
}
