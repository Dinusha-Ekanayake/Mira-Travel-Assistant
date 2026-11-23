import "server-only";

// Server-to-server calls to the Mira API. Only allowlisted headers are forwarded.
export const API_URL = process.env.MIRA_API_URL ?? "http://127.0.0.1:8123";

export function internalHeaders(visitorId?: string): Record<string, string> {
  const headers: Record<string, string> = {};
  const token = process.env.MIRA_INTERNAL_TOKEN;
  if (token) headers["X-Mira-Internal"] = token;
  if (visitorId) headers["X-Mira-Visitor"] = visitorId;
  return headers;
}

const FORWARDED_REQUEST_HEADERS = ["content-type", "cookie", "x-mira-csrf"];
const FORWARDED_RESPONSE_HEADERS = ["content-type", "set-cookie", "cache-control"];

/** Forward a browser request to the API with the internal token and verified visitor. */
export async function forward(
  request: Request,
  apiPath: string,
  visitorId?: string,
): Promise<Response> {
  const headers = new Headers(internalHeaders(visitorId));
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers.set("x-forwarded-for", forwardedFor);

  const init: RequestInit = { method: request.method, headers, cache: "no-store" };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = await request.text();
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${API_URL}${apiPath}`, init);
  } catch {
    return Response.json(
      { error: "Our booking service is not reachable right now. Please try again shortly." },
      { status: 503 },
    );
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
  return new Response(upstream.body, { status: upstream.status, headers: out });
}
