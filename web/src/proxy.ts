import { NextResponse, type NextRequest } from "next/server";

import { VISITOR_COOKIE, newVisitor, verifyVisitorCookie, visitorCookieHeader } from "./server/visitor";

// Issue the signed visitor cookie on page loads, so the chat's first API call already has it.
export function proxy(request: NextRequest) {
  const response = NextResponse.next();
  if (!verifyVisitorCookie(request.cookies.get(VISITOR_COOKIE)?.value)) {
    response.headers.append("set-cookie", visitorCookieHeader(newVisitor().cookie));
    // The page itself is static and publicly cacheable; a response carrying a fresh
    // visitor cookie must never be stored by a shared cache and replayed to others.
    response.headers.set("cache-control", "private, no-store");
  }
  return response;
}

export const config = {
  matcher: ["/"],
};
