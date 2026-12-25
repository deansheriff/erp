/** The JSON API (`/api/v1`, ADR 0036). Every call carries the device session token; a
 * 401 means the session was revoked or expired, and the app signs out. */

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
    this.name = 'ApiError';
  }

  /** The message for one field, or the general message. */
  field(name: string): string | undefined {
    return this.fields[name];
  }
}

/** No answer from the server at all: no signal, or the server is down. */
export class OfflineError extends Error {
  constructor() {
    super("You're offline. Check your connection and try again.");
    this.name = 'OfflineError';
  }
}

export type Body =
  | { json: unknown }
  | { form: FormData }
  | undefined;

export type Client = {
  server: string;
  token: string | null;
  onUnauthorised?: () => void;
};

const TIMEOUT_MS = 20_000;

export async function request<T>(
  client: Client,
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  path: string,
  body?: Body,
  timeoutMs = TIMEOUT_MS,
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (client.token) headers.Authorization = `Bearer ${client.token}`;
  let payload: BodyInit | undefined;
  if (body && 'json' in body) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body.json);
  } else if (body && 'form' in body) {
    payload = body.form as unknown as BodyInit;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response: Response;
  try {
    response = await fetch(`${client.server}/api/v1${path}`, {
      method,
      headers,
      body: payload,
      signal: controller.signal,
    });
  } catch {
    throw new OfflineError();
  } finally {
    clearTimeout(timer);
  }
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = (data as { error?: { code?: string; message?: string; fields?: Record<string, string> } })
      ?.error;
    if (response.status === 401 && client.token) client.onUnauthorised?.();
    throw new ApiError(
      response.status,
      error?.code ?? 'http_error',
      error?.message ?? 'Something went wrong. Please try again.',
      error?.fields ?? {},
    );
  }
  return data as T;
}

/** A message to show for any error from `request`. */
export function messageOf(error: unknown): string {
  if (error instanceof ApiError || error instanceof OfflineError) return error.message;
  return 'Something went wrong. Please try again.';
}
