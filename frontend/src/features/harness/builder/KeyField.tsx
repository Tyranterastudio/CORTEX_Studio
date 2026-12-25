import { useQuery } from "@tanstack/react-query";
import { credentialsQuery } from "@/api/queries";
import { useWorkspace } from "@/features/shell/workspace";
import { SelectField } from "./fields";

interface Props {
  path: string;
  value: string | null;
  /** The server the key would be sent to, if that is known. */
  origin: string | null;
  /** Shown while nothing is wrong. */
  hint: string;
  onChange: (name: string | null) => void;
}

/** Chooses one of the workspace's stored API keys by name. */
export function KeyField({ path, value, origin, hint, onChange }: Props) {
  const { workspace } = useWorkspace();
  const { data } = useQuery(credentialsQuery(workspace.id));
  const name = value ?? "";
  const stored = data?.items ?? [];
  const chosen = stored.find((c) => c.name === name);
  const missing = Boolean(name && data && !chosen);
  let note = hint;
  if (missing) note = `This workspace has no key called “${name}”, so nothing can be called with it. Store it in Settings.`;
  else if (chosen && !chosen.readable) note = "The server can no longer read this key. Replace it in Settings.";
  else if (chosen && origin !== chosen.origin) note = `This key is only sent to ${chosen.origin}, which is not where this goes.`;
  return (
    <SelectField
      path={path}
      label="API key"
      hint={note}
      value={name}
      options={[
        ["", "None"],
        ...stored.map((c) => [c.name, `${c.name}, for ${c.origin}`] as const),
        ...(name && !chosen ? [[name, missing ? `${name}, not stored` : name] as const] : []),
      ]}
      onChange={(next) => onChange(next || null)}
    />
  );
}
