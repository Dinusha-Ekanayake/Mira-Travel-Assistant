import { forward } from "@/server/api";
import { VISITOR_COOKIE, readCookie, resolveVisitor, verifyVisitorCookie } from "@/server/visitor";

// Browsing-consent switch. The visitor id comes from the signed cookie, never the body.
const NO_STORE = { "cache-control": "private, no-store" };

// Reading the setting never creates an identifier: a browser without a visitor cookie has
// simply not opted in, and no cookie is set until it does something.
export async function GET(request: Request): Promise<Response> {
  const existing = verifyVisitorCookie(readCookie(request.headers.get("cookie"), VISITOR_COOKIE));
  if (!existing) return Response.json({ consent: false }, { headers: NO_STORE });
  const response = await forward(request, "/visitor/consent", existing);
  response.headers.set("cache-control", NO_STORE["cache-control"]);
  return response;
}

export async function POST(request: Request): Promise<Response> {
  const visitor = resolveVisitor(request);
  const response = await forward(request, "/visitor/consent", visitor.id);
  if (visitor.setCookie) response.headers.append("set-cookie", visitor.setCookie);
  response.headers.set("cache-control", NO_STORE["cache-control"]);
  return response;
}
