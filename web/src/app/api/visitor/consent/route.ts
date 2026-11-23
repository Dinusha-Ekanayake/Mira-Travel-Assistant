import { forward } from "@/server/api";
import { resolveVisitor } from "@/server/visitor";

// Browsing-consent switch. The visitor id comes from the signed cookie, never the body.
async function handle(request: Request): Promise<Response> {
  const visitor = resolveVisitor(request);
  const response = await forward(request, "/visitor/consent", visitor.id);
  if (visitor.setCookie) response.headers.append("set-cookie", visitor.setCookie);
  return response;
}

export const GET = handle;
export const POST = handle;
