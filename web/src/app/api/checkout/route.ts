import { forward } from "@/server/api";
import { resolveVisitor } from "@/server/visitor";

// The booking form posts here directly: contact details never pass through the chat,
// the model, conversation state or traces.
export async function POST(request: Request): Promise<Response> {
  const visitor = resolveVisitor(request);
  if (visitor.setCookie) {
    return Response.json(
      { status: "not_found", message: "Your session has expired. Please ask me for a new quote." },
      { status: 200, headers: { "set-cookie": visitor.setCookie } },
    );
  }
  return forward(request, "/checkout", visitor.id);
}
