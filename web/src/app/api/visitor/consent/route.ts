import { forward } from "@/server/api";
import { resolveVisitor } from "@/server/visitor";

export async function POST(request: Request): Promise<Response> {
  const visitor = resolveVisitor(request);
  const response = await forward(request, "/visitor/consent", visitor.id);
  if (visitor.setCookie) response.headers.append("set-cookie", visitor.setCookie);
  return response;
}
