import { HttpAgent } from "@ag-ui/client";
import { CopilotRuntime, createCopilotRuntimeHandler } from "@copilotkit/runtime/v2";

import { API_URL, internalHeaders } from "@/server/api";
import { VISITOR_COOKIE, readCookie, resolveVisitor } from "@/server/visitor";

// Server-side only: the browser never talks to the agent service directly. Each request
// gets its own agent carrying the internal token and the verified visitor id.
const runtime = new CopilotRuntime({
  agents: ({ request }) => {
    const visitor = resolveVisitor(request);
    return {
      mira: new HttpAgent({ url: `${API_URL}/agent`, headers: internalHeaders(visitor.id) }),
    };
  },
  // The A2UI middleware paints surfaces from Mira's tool results. The model is NOT
  // given a render tool: every surface is built and validated by backend code.
  a2ui: { injectA2UITool: false },
});

const handler = createCopilotRuntimeHandler({ runtime, basePath: "/api/copilotkit" });

async function withVisitor(request: Request): Promise<Response> {
  const visitor = resolveVisitor(request);
  if (!visitor.setCookie) return handler(request);
  // No valid cookie yet: attach the new one to this request and to the response.
  const headers = new Headers(request.headers);
  const existing = request.headers.get("cookie");
  const value = visitor.setCookie.split(";")[0];
  headers.set("cookie", existing && !readCookie(existing, VISITOR_COOKIE) ? `${existing}; ${value}` : value);
  const response = await handler(new Request(request, { headers }));
  const out = new Response(response.body, response);
  out.headers.append("set-cookie", visitor.setCookie);
  return out;
}

export const GET = withVisitor;
export const POST = withVisitor;
export const PATCH = withVisitor;
export const DELETE = withVisitor;
