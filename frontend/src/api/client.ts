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
  const body = (error as { error?: { code?: string; message?: string; details?: unknown } } | undefined)
    ?.error;
  throw new ApiError(
    response.status,
    body?.code ?? "http_error",
    body?.message ?? `The server answered with status ${response.status}.`,
    body?.details ?? null,
  );
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
