import { forward } from "@/server/api";

// Staff API proxy. Authentication, roles and CSRF are enforced by the API; this route
// only allowlists the path shape so it can never be pointed elsewhere.
const SEGMENT = /^[A-Za-z0-9-]{1,40}$/;

type Context = { params: Promise<{ path: string[] }> };

async function handle(request: Request, context: Context): Promise<Response> {
  const { path } = await context.params;
  if (!path.length || path.length > 4 || !path.every((s) => SEGMENT.test(s))) {
    return Response.json({ error: "not found" }, { status: 404 });
  }
  const query = new URL(request.url).search;
  const safeQuery = /^(\?[A-Za-z0-9=&_-]{0,100})?$/.test(query) ? query : "";
  return forward(request, `/staff/${path.join("/")}${safeQuery}`);
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
