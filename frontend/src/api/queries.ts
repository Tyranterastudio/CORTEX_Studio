import {
  QueryClient,
  queryOptions,
  useMutation,
  useQueryClient,
  useSuspenseQuery,
} from "@tanstack/react-query";
import { ApiError, call, http, type Harness, type Me } from "./client";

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

export const harnessKeys = {
  list: (workspaceId: string) => ["harnesses", workspaceId] as const,
  one: (workspaceId: string, id: string) => ["harness", workspaceId, id] as const,
  revisions: (workspaceId: string, id: string) => ["harness", workspaceId, id, "revisions"] as const,
  runs: (workspaceId: string, id: string) => ["harness", workspaceId, id, "runs"] as const,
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
