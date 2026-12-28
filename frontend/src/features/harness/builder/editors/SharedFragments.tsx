import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { errorMessage, type Fragment, type HarnessConfig } from "@/api/client";
import { fragmentsQuery } from "@/api/queries";
import { LineDiff } from "@/components/LineDiff";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../draft";
import { ListItem, replaceAt, useModule } from "./list";

type Copy = HarnessConfig["instructions"]["fragments"][number];

const copyOf = ({ name, revision, text }: Fragment): Copy => ({ name, revision, text });

/** The fragments this harness has copies of. A copy changes only when someone updates it here. */
export function SharedFragments() {
  const { workspace } = useWorkspace();
  const { canEdit } = useDraft();
  const { value, patch } = useModule("instructions");
  const [chosen, setChosen] = useState("");
  const shared = useQuery(fragmentsQuery(workspace.id));
  const copies = value.fragments;
  const free = (shared.data ?? []).filter((f) => !f.archived_at && !copies.some((c) => c.name === f.name));
  const adding = free.find((f) => f.name === chosen) ?? free[0];
  const page = `/w/${workspace.id}/fragments`;
  return (
    <section className="block">
      <h3>Shared fragments</h3>
      <p className="hint">
        Text that several harnesses use. This one keeps the revision it has until you update it.{" "}
        <Link to={page}>Write and edit fragments</Link>
      </p>
      <ul className="items">
        {copies.map((copy, index) => (
          <ListItem
            key={index}
            title={copy.name}
            path={`instructions.fragments[${index}]`}
            index={index}
            count={copies.length}
            onRemove={() => patch({ fragments: copies.filter((_, i) => i !== index) })}
          >
            <FragmentCopy
              copy={copy}
              latest={shared.data?.find((f) => f.name === copy.name)}
              onUpdate={(next) => patch({ fragments: replaceAt(copies, index, next) })}
            />
          </ListItem>
        ))}
      </ul>
      {shared.error && <p className="form-error" role="alert">{errorMessage(shared.error)}</p>}
      {canEdit && adding && (
        <div className="fragment-add">
          <select aria-label="Fragment to add" value={adding.name} onChange={(e) => setChosen(e.target.value)}>
            {free.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
          </select>
          <button type="button" className="button" onClick={() => patch({ fragments: [...copies, copyOf(adding)] })}>Add fragment</button>
        </div>
      )}
    </section>
  );
}

function FragmentCopy({ copy, latest, onUpdate }: { copy: Copy; latest: Fragment | undefined; onUpdate: (next: Copy) => void }) {
  const { canEdit } = useDraft();
  const [comparing, setComparing] = useState(false);
  const behind = latest && latest.revision > copy.revision ? latest : null;
  return (
    <>
      <p className="hint fragment-use">
        Revision {copy.revision}. Write <code>{`{{> ${copy.name}}}`}</code> in a prompt to put it there.
      </p>
      {behind && (
        <div className="notice">
          <p>Revision {behind.revision} is out, by {behind.author_name}.</p>
          <button type="button" className="button quiet" aria-expanded={comparing} onClick={() => setComparing(!comparing)}>
            {comparing ? "Hide changes" : "See changes"}
          </button>
          {canEdit && (
            <button type="button" className="button" onClick={() => { setComparing(false); onUpdate(copyOf(behind)); }}>
              Use revision {behind.revision}
            </button>
          )}
          {comparing && <LineDiff before={copy.text} after={behind.text} />}
        </div>
      )}
      <pre className="fragment-text" tabIndex={0} aria-label={`Text of ${copy.name}`}>{copy.text}</pre>
    </>
  );
}
