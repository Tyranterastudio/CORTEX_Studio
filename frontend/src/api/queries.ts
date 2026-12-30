import {
  infiniteQueryOptions,
  QueryClient,
  queryOptions,
  useMutation,
  useQueryClient,
  useSuspenseQuery,
} from "@tanstack/react-query";
import { ApiError, call, http, type Harness, type Me, type Release } from "./client";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      // Retrying a refusal cannot help; retry only network and server failures.
      retry: (count, error) =>
        count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
    },
  },
});

export const meQuery = queryOptions({
  queryKey: ["me"],
  queryFn: async (): Promise<Me | null> => {
    try {
      return await call(http.GET("/v1/me"));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return null;
      throw error;
    }
  },
  staleTime: 60_000,
});

export function useMe(): Me {
  const { data } = useSuspenseQuery(meQuery);
  if (!data) throw new Error("useMe needs a signed-in user");
  return data;
}

/** Facts that ship with the server, so they only change when it does. */
export const modelsQuery = queryOptions({
  queryKey: ["models"],
  queryFn: () => call(http.GET("/v1/models")),
  staleTime: Infinity,
});

/** What is installed in the Ollama the server talks to. It changes outside the app. */
export const localModelsQuery = queryOptions({
  queryKey: ["models", "local"],
  queryFn: () => call(http.GET("/v1/models/local")),
  staleTime: 5_000,
});

/** Names and servers of stored API keys. The server never hands out the keys. */
export const credentialsQuery = (workspaceId: string) =>
  queryOptions({
    queryKey: ["credentials", workspaceId],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/credentials", { params: { path: { workspace_id: workspaceId } } })),
    // Saving any harness can change what uses a key.
    staleTime: 0,
  });

/** Runs waiting for this person to review them. They wait for minutes, so this keeps looking. */
export const reviewsQuery = (workspaceId: string) =>
  queryOptions({
    queryKey: ["reviews", workspaceId, "list"],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/reviews", { params: { path: { workspace_id: workspaceId } } })),
    staleTime: 0,
    refetchInterval: 5_000,
  });

/** Where reviewers are told outside the Studio, and what came of the last message. */
export const reviewWebhookQuery = (workspaceId: string) =>
  queryOptions({
    queryKey: ["review-webhook", workspaceId],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/review-webhook", { params: { path: { workspace_id: workspaceId } } })),
    // A run can send one at any time.
    staleTime: 0,
  });

/** Prompt text the workspace's harnesses share, each at its latest revision. */
export const fragmentsQuery = (workspaceId: string) =>
  queryOptions({
    queryKey: ["fragments", workspaceId, "list"],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/fragments", { params: { path: { workspace_id: workspaceId } } })),
    // Saving any harness can change what uses a fragment.
    staleTime: 0,
  });

/** The projects this person may see, with their role in each. */
export const projectsQuery = (workspaceId: string) =>
  queryOptions({
    queryKey: ["projects", workspaceId, "list"],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/projects", { params: { path: { workspace_id: workspaceId } } })),
  });

export const projectMembersQuery = (workspaceId: string, projectId: string) =>
  queryOptions({
    queryKey: ["projects", workspaceId, projectId, "members"],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/projects/{project_id}/members", { params: { path: { workspace_id: workspaceId, project_id: projectId } } })),
    staleTime: 0,
  });

/** After a change of who may see or do what. */
export async function refreshAccess(client: QueryClient, workspaceId: string): Promise<void> {
  await Promise.all(
    ["projects", "harnesses", "harness", "audit"].map((key) => client.invalidateQueries({ queryKey: [key, workspaceId] })),
  );
}

/** What the workspace's harnesses did lately, or those of one project. */
export const overviewQuery = (workspaceId: string, days: number, projectId: string) =>
  queryOptions({
    queryKey: ["overview", workspaceId, days, projectId],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/overview", {
          params: { path: { workspace_id: workspaceId }, query: { days, ...(projectId && { project_id: projectId }) } },
        }),
      ),
    // Every run changes it, whoever asked for it.
    staleTime: 0,
  });

export const harnessKeys = {
  list: (workspaceId: string) => ["harnesses", workspaceId] as const,
  one: (workspaceId: string, id: string) => ["harness", workspaceId, id] as const,
  revisions: (workspaceId: string, id: string) => ["harness", workspaceId, id, "revisions"] as const,
  runs: (workspaceId: string, id: string) => ["harness", workspaceId, id, "runs"] as const,
  cases: (workspaceId: string, id: string) => ["harness", workspaceId, id, "cases"] as const,
  evaluations: (workspaceId: string, id: string) => ["harness", workspaceId, id, "evaluations"] as const,
  releases: (workspaceId: string, id: string) => ["harness", workspaceId, id, "releases"] as const,
  accessKeys: (workspaceId: string, id: string) => ["harness", workspaceId, id, "access-keys"] as const,
};

export const harnessQuery = (workspaceId: string, id: string) =>
  queryOptions({
    queryKey: harnessKeys.one(workspaceId, id),
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}", {
          params: { path: { workspace_id: workspaceId, harness_id: id } },
        }),
      ),
  });

export const revisionsQuery = (workspaceId: string, id: string) =>
  infiniteQueryOptions({
    queryKey: harnessKeys.revisions(workspaceId, id),
    queryFn: ({ pageParam }) =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/revisions", {
          params: { path: { workspace_id: workspaceId, harness_id: id }, query: pageParam ? { before: pageParam } : {} },
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: (page) => page.next_before,
  });

export const revisionQuery = (workspaceId: string, id: string, number: number) =>
  queryOptions({
    queryKey: ["revision", workspaceId, id, number],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/revisions/{number}", {
          params: { path: { workspace_id: workspaceId, harness_id: id, number } },
        }),
      ),
    // A revision never changes.
    staleTime: Infinity,
  });

export const runsQuery = (workspaceId: string, id: string) =>
  queryOptions({
    queryKey: harnessKeys.runs(workspaceId, id),
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/runs", {
          params: { path: { workspace_id: workspaceId, harness_id: id } },
        }),
      ),
  });

export interface RunFilter {
  outcome?: "completed" | "unsuccessful";
  model?: string;
}

/** Pages of runs, for looking back. `runsQuery` holds only the latest few. */
export const runPagesQuery = (workspaceId: string, id: string, filter: RunFilter) =>
  infiniteQueryOptions({
    queryKey: [...harnessKeys.runs(workspaceId, id), "pages", filter],
    queryFn: ({ pageParam }) =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/runs", {
          params: {
            path: { workspace_id: workspaceId, harness_id: id },
            query: { ...filter, limit: 50, ...(pageParam ? { cursor: pageParam } : {}) },
          },
        }),
      ),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
  });

export const traceQuery = (workspaceId: string, id: string, runId: string) =>
  queryOptions({
    queryKey: [...harnessKeys.runs(workspaceId, id), runId],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/runs/{run_id}", {
          params: { path: { workspace_id: workspaceId, harness_id: id, run_id: runId } },
        }),
      ),
    // A finished run does not change.
    staleTime: Infinity,
  });

export const usageQuery = (workspaceId: string, id: string, days: number) =>
  queryOptions({
    queryKey: [...harnessKeys.runs(workspaceId, id), "usage", days],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/usage", {
          params: { path: { workspace_id: workspaceId, harness_id: id }, query: { days } },
        }),
      ),
  });

// Kept under the cases, because adding or removing one changes how many a set has.
export const caseSetsQuery = (workspaceId: string, id: string) =>
  queryOptions({
    queryKey: [...harnessKeys.cases(workspaceId, id), "sets"],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/test-sets", {
          params: { path: { workspace_id: workspaceId, harness_id: id } },
        }),
      ),
  });

export const casesQuery = (workspaceId: string, id: string, setId: string | null) =>
  queryOptions({
    queryKey: [...harnessKeys.cases(workspaceId, id), "in", setId],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/cases", {
          params: { path: { workspace_id: workspaceId, harness_id: id }, query: setId ? { set_id: setId } : {} },
        }),
      ),
  });

/** An evaluation runs on the server, so its page asks again until it ends. */
const WHILE_RUNNING_MS = 1_500;

export const evaluationsQuery = (workspaceId: string, id: string) =>
  queryOptions({
    queryKey: harnessKeys.evaluations(workspaceId, id),
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/evaluations", {
          params: { path: { workspace_id: workspaceId, harness_id: id } },
        }),
      ),
    refetchInterval: ({ state }) => (state.data?.some((e) => e.status === "running") ? WHILE_RUNNING_MS : false),
  });

export const releasesQuery = (workspaceId: string, id: string) =>
  queryOptions({
    queryKey: [...harnessKeys.releases(workspaceId, id), "list"],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/releases", {
          params: { path: { workspace_id: workspaceId, harness_id: id } },
        }),
      ),
    // Someone else can release while this page is open.
    staleTime: 0,
  });

/** Access keys of a harness, with revoked ones. The server never returns the keys themselves. */
export const accessKeysQuery = (workspaceId: string, id: string) =>
  queryOptions({
    queryKey: harnessKeys.accessKeys(workspaceId, id),
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/access-keys", {
          params: { path: { workspace_id: workspaceId, harness_id: id } },
        }),
      ),
    staleTime: 0,
  });

export const readinessQuery = (workspaceId: string, id: string, stage: Release["stage"], revision: number) =>
  queryOptions({
    queryKey: [...harnessKeys.releases(workspaceId, id), "readiness", stage, revision],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/releases/readiness", {
          params: { path: { workspace_id: workspaceId, harness_id: id }, query: { stage, revision } },
        }),
      ),
    // An evaluation or a removed key changes the answer.
    staleTime: 0,
  });

export const evaluationQuery = (workspaceId: string, id: string, evaluationId: string, baseline: string | null) =>
  queryOptions({
    queryKey: [...harnessKeys.evaluations(workspaceId, id), evaluationId, baseline],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/evaluations/{evaluation_id}", {
          params: {
            path: { workspace_id: workspaceId, harness_id: id, evaluation_id: evaluationId },
            query: baseline ? { baseline } : {},
          },
        }),
      ),
    // Its test set can change at any time, which the page shows.
    staleTime: 0,
    refetchInterval: ({ state }) => (state.data?.status === "running" ? WHILE_RUNNING_MS : false),
  });

/** A mutation that returns the harness, and refreshes everything that shows it. */
export function useHarnessMutation<V>(workspaceId: string, run: (variables: V) => Promise<Harness>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: (harness) => {
      client.setQueryData(harnessKeys.one(workspaceId, harness.id), harness);
      void client.invalidateQueries({ queryKey: harnessKeys.list(workspaceId) });
      void client.invalidateQueries({ queryKey: harnessKeys.revisions(workspaceId, harness.id) });
    },
  });
}
