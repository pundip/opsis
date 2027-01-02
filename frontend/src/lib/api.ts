// Thin fetch wrapper. Every API error has the shape { error: { code, message, details } }.
// Paths are app-relative ("/api/config"); the base path is added here.
import { readCookie, url } from "./runtime";

export interface ErrorDetail {
  path?: string;
  message: string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: ErrorDetail[] = [],
  ) {
    super(message);
  }
}

/** Identifies this browser tab. Sent with every write and echoed in live events,
 * so a tab can tell its own changes from someone else's. Not a secret. */
export const CLIENT_ID =
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `tab-${Math.random().toString(36).slice(2)}`;

/** The headers every write sends: the CSRF token and this tab's id. */
export function writeHeaders(): Record<string, string> {
  return { "X-CSRF-Token": readCookie("opsis_csrf"), "X-Opsis-Client": CLIENT_ID };
}

/** The ApiError for a failed response, from its { error: ... } body when it has one. */
export async function errorOf(response: Response): Promise<ApiError> {
  let code = "http_error";
  let message = `Request failed (${response.status})`;
  let details: ErrorDetail[] = [];
  try {
    const parsed = (await response.json()) as {
      error?: { code?: string; message?: string; details?: ErrorDetail[] };
    };
    code = parsed.error?.code ?? code;
    message = parsed.error?.message ?? message;
    details = parsed.error?.details ?? [];
  } catch {
    // Not JSON: keep the generic message.
  }
  return new ApiError(response.status, code, message, details);
}

async function send(method: string, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") Object.assign(headers, writeHeaders());
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const response = await fetch(url(path), {
    method,
    headers,
    body: payload,
    credentials: "same-origin",
  });
  if (!response.ok) throw await errorOf(response);
  return response;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await send(method, path, body);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** The name a server gives to a file, with letters of every language where it has any. */
export function fileNameIn(disposition: string | null): string | null {
  const any = /filename\*=UTF-8''([^;]+)/i.exec(disposition ?? "");
  if (any) return decodeURIComponent(any[1]!);
  return /filename="([^"]+)"/i.exec(disposition ?? "")?.[1] ?? null;
}

/** An answer that is a file. */
export async function apiDownload(path: string, body?: unknown): Promise<{ name: string | null; content: Blob }> {
  const response = await send("POST", path, body);
  return { name: fileNameIn(response.headers.get("Content-Disposition")), content: await response.blob() };
}

export const apiGet = <T>(path: string) => request<T>("GET", path);
export const apiPost = <T>(path: string, body?: unknown) => request<T>("POST", path, body);
export const apiPut = <T>(path: string, body?: unknown) => request<T>("PUT", path, body);
export const apiPatch = <T>(path: string, body?: unknown) => request<T>("PATCH", path, body);
export const apiDelete = <T = void>(path: string) => request<T>("DELETE", path);

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    const details = error.details.map((d) => (d.path ? `${d.path}: ${d.message}` : d.message));
    return [error.message, ...details].join(" ");
  }
  return error instanceof Error ? error.message : String(error);
}
