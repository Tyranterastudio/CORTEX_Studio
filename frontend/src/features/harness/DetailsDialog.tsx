import { useState } from "react";
import { call, errorMessage, http, type Harness } from "@/api/client";
import { useHarnessMutation } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";

export function DetailsDialog({ harness, onClose }: { harness: Harness; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const toast = useToast();
  const [name, setName] = useState(harness.name);
  const [description, setDescription] = useState(harness.description);
  const update = useHarnessMutation(workspace.id, () =>
    call(
      http.PATCH("/v1/workspaces/{workspace_id}/harnesses/{harness_id}", {
        params: { path: { workspace_id: workspace.id, harness_id: harness.id } },
        body: { name, description },
      }),
    ),
  );
  return (
    <Dialog title="Name and description" onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          update.mutate(undefined, {
            onSuccess: () => {
              toast("Details saved");
              onClose();
            },
          });
        }}
      >
        <div className="field">
          <label htmlFor="details-name">Name</label>
          <input id="details-name" value={name} maxLength={80} required onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="details-description">Description</label>
          <textarea id="details-description" rows={3} value={description} maxLength={2000} onChange={(e) => setDescription(e.target.value)} />
        </div>
        {update.error && <p className="form-error" role="alert">{errorMessage(update.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="button primary" disabled={update.isPending || !name.trim()}>
            Save details
          </button>
        </div>
      </form>
    </Dialog>
  );
}
