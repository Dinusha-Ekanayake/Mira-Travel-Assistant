import "server-only";

// Server-to-server calls to the Mira API. Only allowlisted headers are forwarded.
export const API_URL = process.env.MIRA_API_URL ?? "http://127.0.0.1:8123";

/** Largest request body the web tier passes on to the API. */
export const MAX_BODY_BYTES = 64 * 1024;

const DEFAULT_TIMEOUT_MS = 15_000;

/** Upstream timeout in milliseconds (`MIRA_API_TIMEOUT_MS`, default 15 s). */
export function apiTimeoutMs(): number {
  const value = Number(process.env.MIRA_API_TIMEOUT_MS);
  return Number.isInteger(value) && value > 0 ? value : DEFAULT_TIMEOUT_MS;
}

const IP_ADDRESS = /^[0-9A-Fa-f.:]{2,45}$/;

/**
 * The browser's address as our own reverse proxy saw it, or undefined.
 *
 * The browser's `X-Forwarded-For` is never passed on: anyone can send one. Only with
 * `MIRA_TRUST_PROXY=true` (a trusted proxy sits in front of this server and appends the
 * address it saw) is the right-most entry used, because that is the one our proxy wrote;
 * everything to its left came from the client.
 */
export function clientIp(request: Request): string | undefined {
  if (process.env.MIRA_TRUST_PROXY !== "true") return undefined;
  const header = request.headers.get("x-forwarded-for");
  if (!header) return undefined;
  const last = header.split(",").at(-1)?.trim() ?? "";
  return IP_ADDRESS.test(last) ? last : undefined;
}

export function internalHeaders(visitorId?: string, request?: Request): Record<string, string> {
  const headers: Record<string, string> = {};
  const token = process.env.MIRA_INTERNAL_TOKEN;
  if (token) headers["X-Mira-Internal"] = token;
  if (visitorId) headers["X-Mira-Visitor"] = visitorId;
  const ip = request ? clientIp(request) : undefined;
  if (ip) headers["X-Mira-Client-Ip"] = ip;
  return headers;
}

const FORWARDED_REQUEST_HEADERS = ["content-type", "cookie", "x-mira-csrf"];
const FORWARDED_RESPONSE_HEADERS = ["content-type", "set-cookie", "cache-control", "retry-after"];

const TOO_LARGE = "That request is too large.";
const UNREADABLE = "That request could not be read.";
const UNREACHABLE = "Our booking service is not reachable right now. Please try again shortly.";
const TIMED_OUT = "Our booking service took too long to answer. Please try again shortly.";

/** A JSON error in the API's own shape (`{"detail": ...}`). */
export function errorJson(status: number, detail: string): Response {
  return Response.json({ detail }, { status, headers: { "cache-control": "no-store" } });
}

class BodyTooLarge extends Error {}

/** Read at most `MAX_BODY_BYTES` of the body; throws `BodyTooLarge` past that. */
async function readCapped(request: Request): Promise<Uint8Array<ArrayBuffer>> {
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_BODY_BYTES) throw new BodyTooLarge();
  const chunks: Uint8Array[] = [];
  let size = 0;
  if (request.body) {
    const reader = request.body.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BODY_BYTES) {
        await reader.cancel().catch(() => undefined);
        throw new BodyTooLarge();
      }
      chunks.push(value);
    }
  }
  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return body;
}

function isTimeout(err: unknown): boolean {
  return err instanceof Error && (err.name === "TimeoutError" || err.cause instanceof Error && err.cause.name === "TimeoutError");
}

/** Forward a browser request to the API with the internal token and verified visitor. */
export async function forward(
  request: Request,
  apiPath: string,
  visitorId?: string,
): Promise<Response> {
  const headers = new Headers(internalHeaders(visitorId, request));
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  const init: RequestInit = {
    method: request.method,
    headers,
    cache: "no-store",
    signal: AbortSignal.timeout(apiTimeoutMs()),
  };
  if (request.method !== "GET" && request.method !== "HEAD") {
    try {
      init.body = await readCapped(request);
    } catch (err) {
      return err instanceof BodyTooLarge ? errorJson(413, TOO_LARGE) : errorJson(400, UNREADABLE);
    }
  }

  let upstream: Response;
  let body: ArrayBuffer;
  try {
    upstream = await fetch(`${API_URL}${apiPath}`, init);
    // These responses are small JSON documents; reading them here keeps the timeout in
    // force for the whole exchange.
    body = await upstream.arrayBuffer();
  } catch (err) {
    return isTimeout(err) ? errorJson(504, TIMED_OUT) : errorJson(503, UNREACHABLE);
  }

  const out = new Headers();
  for (const name of FORWARDED_RESPONSE_HEADERS) {
    if (name === "set-cookie") {
      for (const cookie of upstream.headers.getSetCookie()) out.append("set-cookie", cookie);
    } else {
      const value = upstream.headers.get(name);
      if (value) out.set(name, value);
    }
  }
  const empty = upstream.status === 204 || upstream.status === 304;
  return new Response(empty ? null : body, { status: upstream.status, headers: out });
}
