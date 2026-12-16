import { HttpAgent } from "@ag-ui/client";
import { CopilotRuntime, createCopilotRuntimeHandler } from "@copilotkit/runtime/v2";

import { API_URL, internalHeaders } from "@/server/api";
import { VISITOR_COOKIE, resolveVisitor, verifiedVisitor, visitorRef } from "@/server/visitor";

// Server-side only: the browser never talks to the agent service directly. Each request
// gets its own agent carrying the internal token and the verified visitor id.
const runtime = new CopilotRuntime({
  agents: ({ request }) => {
    const visitor = resolveVisitor(request);
    return {
      mira: new HttpAgent({ url: `${API_URL}/agent`, headers: internalHeaders(visitor.id, request) }),
    };
  },
  // Every thread belongs to the visitor whose request created it: another browser (or a
  // tampered cookie) can neither list, read, continue nor stop it. `withVisitor` below
  // guarantees a verified cookie on every request that reaches the runtime.
  identifyUser: (request) => {
    const id = verifiedVisitor(request);
    if (!id) throw new Error("request reached the runtime without a verified visitor");
    return { id: visitorRef(id), name: "Visitor" };
  },
  // The A2UI middleware paints surfaces from Mira's tool results. The model is NOT
  // given a render tool: every surface is built and validated by backend code.
  a2ui: { injectA2UITool: false },
});

const handler = createCopilotRuntimeHandler({ runtime, basePath: "/api/copilotkit" });

/** The request's cookie header with any visitor cookie replaced by `visitorCookie`. */
function withCookie(header: string | null, visitorCookie: string): string {
  const others = (header ?? "")
    .split(";")
    .map((part) => part.trim())
    .filter((part) => part && part.split("=")[0] !== VISITOR_COOKIE);
  return [...others, visitorCookie].join("; ");
}

async function withVisitor(request: Request): Promise<Response> {
  const visitor = resolveVisitor(request);
  if (!visitor.setCookie) return handler(request);
  // No valid cookie yet (or a tampered one): attach the new one to this request and to
  // the response, so this request already runs as the fresh visitor.
  const headers = new Headers(request.headers);
  headers.set("cookie", withCookie(request.headers.get("cookie"), visitor.setCookie.split(";")[0]));
  const response = await handler(new Request(request, { headers }));
  const out = new Response(response.body, response);
  out.headers.append("set-cookie", visitor.setCookie);
  return out;
}

export const GET = withVisitor;
export const POST = withVisitor;
export const PATCH = withVisitor;
export const DELETE = withVisitor;
