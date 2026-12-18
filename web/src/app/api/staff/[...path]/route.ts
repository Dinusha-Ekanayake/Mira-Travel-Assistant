import { errorJson, forward } from "@/server/api";

// Staff API proxy. Authentication, roles and CSRF are enforced by the API; this route
// only allowlists the path shape so it can never be pointed elsewhere.
const SEGMENT = /^[A-Za-z0-9-]{1,40}$/;

type Context = { params: Promise<{ path: string[] }> };

async function handle(request: Request, context: Context): Promise<Response> {
  const { path } = await context.params;
  if (!path.length || path.length > 4 || !path.every((s) => SEGMENT.test(s))) {
    // Segments arrive decoded, so an encoded "..", "/" or "\\" fails the allowlist here.
    return errorJson(404, "Not found.");
  }
  const query = new URL(request.url).search;
  const safeQuery = /^(\?[A-Za-z0-9=&_-]{0,100})?$/.test(query) ? query : "";
  const response = await forward(request, `/staff/${path.join("/")}${safeQuery}`);
  // Staff data is per-user: never cached, whatever the API said.
  response.headers.set("cache-control", "no-store");
  return response;
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
