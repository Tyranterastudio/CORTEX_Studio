import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId } from "react";
import { Link } from "react-router";
import { call, errorMessage, http, type Review } from "@/api/client";
import { reviewsQuery } from "@/api/queries";
import { EmptyState, ErrorState, Loading } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";

const ABOUT: Record<Review["policy_stage"], [string, string]> = {
  input: ["this request", "Request"],
  context: ["this added context", "Added context"],
  tool: ["this tool call", "Tool call"],
  output: ["this response", "Response"],
};

export function ReviewsPage() {
  const { workspace, can } = useWorkspace();
  const allowed = can("run:review");
  const query = useQuery({ ...reviewsQuery(workspace.id), enabled: allowed });
  return (
    <main className="page" id="main">
      <title>Reviews · Cortex Studio</title>
      <div className="page-head">
        <div>
          <h1>Reviews</h1>
          <p>Runs that a guardrail stopped for someone to check. A run waits 10 minutes, then it stops.</p>
        </div>
      </div>
      {!allowed ? (
        <EmptyState title="Your role cannot review runs">Owners, admins and operators can. Ask one of them, or have your role changed.</EmptyState>
      ) : query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.length === 0 ? (
        <EmptyState title="Nothing is waiting">
          New runs show up here by themselves. To send some, choose “Escalate to a reviewer” for a policy under Guardrails. You do not see runs you started, because someone else has to check those.
        </EmptyState>
      ) : (
        <ul className="reviews">
          {query.data.map((review) => <li key={review.id}><ReviewCard review={review} /></li>)}
        </ul>
      )}
    </main>
  );
}

function ReviewCard({ review }: { review: Review }) {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  const toast = useToast();
  const id = useId();
  const path = { params: { path: { workspace_id: workspace.id, review_id: review.id } } };
  const content = useQuery({
    queryKey: ["reviews", workspace.id, review.id],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/reviews/{review_id}", path)),
    staleTime: Infinity,
    // The server forgets this text once it is answered, and so does the page.
    gcTime: 0,
  });
  const answer = useMutation({
    mutationFn: (approved: boolean) => call(http.POST("/v1/workspaces/{workspace_id}/reviews/{review_id}", { ...path, body: { approved } })),
    onSuccess: (_, approved) => toast(approved ? "Let through. The run goes on." : "Stopped the run."),
    onError: (error) => toast(errorMessage(error)),
    onSettled: () => client.invalidateQueries({ queryKey: reviewsQuery(workspace.id).queryKey }),
  });
  const [what, label] = ABOUT[review.policy_stage];
  return (
    <article className="review" aria-labelledby={id}>
      <header>
        <h2 id={id}>Let {what} through?</h2>
        <span className={review.seconds_left < 120 ? "time-left soon" : "time-left"}>{timeLeft(review.seconds_left)}</span>
      </header>
      <p><code>{review.policy}</code> stopped here. {review.detail}</p>
      {content.data?.reason && <p className="judge-reason">The judge’s reason: {content.data.reason}</p>}
      {content.data ? (
        <pre tabIndex={0} aria-label={label}>{content.data.text}</pre>
      ) : content.isError ? (
        <p className="error" role="alert">{errorMessage(content.error)}</p>
      ) : (
        <Loading rows={2} />
      )}
      <p className="hint">
        <Link to={`/w/${workspace.id}/h/${review.harness_id}/build`}>{review.harness_name}</Link>, revision {review.revision}
        {review.release_stage && ` in ${review.release_stage}`}. {review.by_application ? `Called with the access key “${review.started_by}”.` : `Started by ${review.started_by}.`}
      </p>
      <div className="review-actions">
        {/* Nobody can let through what they have not been shown. */}
        <button type="button" className="button primary" disabled={!content.data || answer.isPending} onClick={() => answer.mutate(true)}>Let it through</button>
        <button type="button" className="button" disabled={answer.isPending} onClick={() => answer.mutate(false)}>Stop the run</button>
      </div>
    </article>
  );
}

function timeLeft(seconds: number): string {
  if (seconds < 60) return "Under a minute left";
  const minutes = Math.floor(seconds / 60);
  return minutes === 1 ? "1 minute left" : `${minutes} minutes left`;
}
