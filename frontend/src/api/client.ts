import createClient from "openapi-fetch";
import type { components, paths } from "./schema.gen";

type Schemas = components["schemas"];
export type HarnessConfig = Schemas["HarnessConfig-Output"];
export type Harness = Schemas["HarnessOut"];
export type HarnessSummary = Schemas["HarnessSummary"];
export type Module = Schemas["Module"];
export type ModuleStatus = Schemas["ModuleStatus"];
export type Issue = Schemas["Issue"];
export type ConfigReport = Schemas["ConfigReport"];
export type Budget = Schemas["Budget"];
export type Preview = Schemas["PreviewOut"];
export type AssembledContext = Schemas["AssembledContext"];
export type ModelSpec = Schemas["ModelSpec"];
export type Stage = Schemas["Stage"];
export type Change = Schemas["Change"];
export type Me = Schemas["MeOut"];
export type Workspace = Schemas["WorkspaceOut"];
export type Permission = Schemas["Permission"];
export type Role = Schemas["Role"];
export type Member = Schemas["MemberOut"];
export type LocalModels = Schemas["LocalModels"];
export type Run = Schemas["RunOut"];
export type Trace = Schemas["TraceOut"];
export type Usage = Schemas["Usage"];
export type Overview = Schemas["Overview"];
export type RunInput = Schemas["RunIn"];
export type RunEvent = Schemas["RunEventLine"];
export type CaseSet = Schemas["CaseSetOut"];
export type TestCase = Schemas["CaseOut"];
export type CaseContent = Schemas["CaseContent"];
export type Evaluation = Schemas["EvaluationOut"];
export type EvaluationSummary = Schemas["EvaluationSummary"];
export type AccessKey = Schemas["AccessKeyOut"];
export type Releases = Schemas["ReleasesOut"];
export type Release = Schemas["ReleaseOut"];
export type Credential = Schemas["CredentialOut"];
export type Review = Schemas["ReviewOut"];
export type ReviewWebhook = Schemas["ReviewWebhookOut"];
export type Fragment = Schemas["FragmentOut"];
export type Project = Schemas["ProjectSummary"];
export type ProjectMember = Schemas["ProjectMemberOut"];
export type ProjectRole = Schemas["ProjectMemberIn"]["role"];
export type AuditEvent = Schemas["AuditEventOut"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: unknown,
  ) {
    super(message);
  }
}

const NETWORK_MESSAGE = "The server did not respond. Check your connection and try again.";

export const http = createClient<paths>({
  baseUrl: typeof window === "undefined" ? "" : window.location.origin,
  fetch: async (request) => {
    try {
      return await fetch(request);
    } catch {
      throw new ApiError(0, "network", NETWORK_MESSAGE, null);
    }
  },
});

/** Unwrap an openapi-fetch result, turning the API's error body into an ApiError. */
export async function call<T>(
  pending: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await pending;
  if (response.ok) return data as T;
  throw apiError(response, error);
}

function apiError(response: Response, error: unknown): ApiError {
  const body = (error as { error?: { code?: string; message?: string; details?: unknown } } | undefined)
    ?.error;
  return new ApiError(
    response.status,
    body?.code ?? "http_error",
    body?.message ?? `The server answered with status ${response.status}.`,
    body?.details ?? null,
  );
}

/** Starts a run and hands over its events as they arrive. Aborting stops the model. */
export async function streamRun(
  path: { workspace_id: string; harness_id: string },
  body: RunInput,
  signal: AbortSignal,
  onEvents: (events: RunEvent[]) => void,
): Promise<void> {
  const { data, error, response } = await http.POST(
    "/v1/workspaces/{workspace_id}/harnesses/{harness_id}/runs",
    { params: { path }, body, signal, parseAs: "stream" },
  );
  if (!response.ok || !data) throw apiError(response, error);
  const reader = (data as ReadableStream<Uint8Array>).getReader();
  // Safari leaves a read waiting when its request is aborted. Cancelling ends it everywhere.
  const stop = () => void reader.cancel().catch(() => undefined);
  signal.addEventListener("abort", stop);
  try {
    const decoder = new TextDecoder();
    let rest = "";
    for (;;) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) return;
      const lines = (rest + decoder.decode(value, { stream: true })).split("\n");
      rest = lines.pop() ?? "";
      if (lines.length) onEvents(lines.map((line) => JSON.parse(line) as RunEvent));
    }
  } finally {
    signal.removeEventListener("abort", stop);
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
