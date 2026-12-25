/* The only place that talks to our server. Same origin, JSON, and one kind of error. */

import { connection } from "./connection";

/** Every failed request. `status` 0 means that no answer arrived at all. */
export class ApiFailure extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    /** Seconds, when the server says when to come back. */
    readonly retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiFailure";
  }

  get offline(): boolean {
    return this.status === 0;
  }

  /** The screen was out of date, or somebody else was faster. Nothing happened. */
  get conflict(): boolean {
    return this.status === 409;
  }

  /** Asking again can help. */
  get passing(): boolean {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

type Value = string | number | boolean | null | undefined;
export type Params = Record<string, Value>;

const READ_MS = 30_000;
// A yes answers only when the courier's record is read or the time for it is over, and a
// sleeping free host needs about a minute.
const SEND_MS = 90_000;

let csrf = "";
let renew: (() => Promise<string>) | null = null;

/** Set by the session, which also knows how to read the token again. `again` refuses when
    somebody else uses this browser now, because the click was not meant for their parcels. */
export function setCsrf(token: string, again?: () => Promise<string>): void {
  csrf = token;
  if (again !== undefined) renew = again;
}

function address(path: string, params?: Params): string {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params ?? {})) {
    if (value !== null && value !== undefined && value !== "" && value !== false) {
      query.set(name, String(value));
    }
  }
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

async function failure(reply: Response): Promise<ApiFailure> {
  let code = "error";
  let message = "The request failed.";
  try {
    const body = (await reply.json()) as { error?: { code?: string; message?: string } };
    code = body.error?.code ?? code;
    message = body.error?.message ?? message;
  } catch {
    // A proxy in between may answer with HTML. The status still says enough.
  }
  const wait = Number(reply.headers.get("Retry-After"));
  return new ApiFailure(reply.status, code, message, wait > 0 ? wait : null);
}

async function call<T>(
  method: string,
  path: string,
  { params, body, signal }: { params?: Params; body?: unknown; signal?: AbortSignal },
): Promise<T> {
  const limit = AbortSignal.timeout(method === "GET" ? READ_MS : SEND_MS);
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    headers["X-CSRF-Token"] = csrf;
    headers["Content-Type"] = "application/json";
  }
  let reply: Response;
  try {
    reply = await fetch(address(path, params), {
      method,
      headers,
      credentials: "same-origin",
      referrerPolicy: "no-referrer",
      signal: signal === undefined ? limit : AbortSignal.any([signal, limit]),
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    connection.lost();
    throw new ApiFailure(0, "offline", "No connection.");
  }
  if (!reply.ok) {
    const failed = await failure(reply);
    // A 503 to a change can mean that the courier is slow. Only a read tells how we are.
    if (failed.status < 500) connection.works();
    else if (method === "GET") connection.lost();
    throw failed;
  }
  try {
    const answer = reply.status === 204 ? undefined : await reply.json();
    connection.works();
    return answer as T;
  } catch (error) {
    if (signal?.aborted) throw error;
    connection.lost(); // cut off on the way, so we know as little as without an answer
    throw new ApiFailure(0, "offline", "The answer did not arrive completely.");
  }
}

export const get = <T>(path: string, params?: Params, signal?: AbortSignal): Promise<T> =>
  call<T>("GET", path, { params, signal });

async function change<T>(method: string, path: string, body?: unknown): Promise<T> {
  try {
    return await call<T>(method, path, { body });
  } catch (error) {
    // Another tab signed in again, so our token belongs to the session before. Nothing happened yet.
    if (!(error instanceof ApiFailure && error.code === "csrf") || renew === null) throw error;
    csrf = await renew();
    return call<T>(method, path, { body });
  }
}

export const post = <T>(path: string, body?: unknown): Promise<T> => change<T>("POST", path, body);
export const patch = <T>(path: string, body: unknown): Promise<T> =>
  change<T>("PATCH", path, body);

/** Marks one message or offer. The same mark again is the same message, never a second one. */
export const newId = (): string => crypto.randomUUID();
