import "server-only";

import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

// Opaque, signed visitor id for same-browser continuity (R2). The browser holds only
// `v-<random>.<hmac>` in an HttpOnly cookie; the API receives the verified id from this
// server together with the internal token, never from the browser directly.
export const VISITOR_COOKIE = "mira_visitor";
const MAX_AGE_SECONDS = 60 * 60 * 24 * 180;
const VISITOR_ID = /^v-[A-Za-z0-9_-]{20,64}$/;

function secret(): string {
  const value = process.env.MIRA_SESSION_SECRET;
  if (!value || value.length < 16) {
    throw new Error("MIRA_SESSION_SECRET is not configured");
  }
  return value;
}

function mac(id: string): string {
  return createHmac("sha256", secret()).update(id).digest("base64url");
}

export function verifyVisitorCookie(value: string | undefined): string | null {
  if (!value) return null;
  const dot = value.lastIndexOf(".");
  if (dot < 0) return null;
  const id = value.slice(0, dot);
  const given = Buffer.from(value.slice(dot + 1));
  const expected = Buffer.from(mac(id));
  if (!VISITOR_ID.test(id) || given.length !== expected.length) return null;
  return timingSafeEqual(given, expected) ? id : null;
}

export function newVisitor(): { id: string; cookie: string } {
  const id = `v-${randomBytes(24).toString("base64url")}`;
  return { id, cookie: `${id}.${mac(id)}` };
}

export function readCookie(header: string | null, name: string): string | undefined {
  if (!header) return undefined;
  for (const part of header.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return undefined;
}

export function visitorCookieHeader(cookie: string): string {
  const secure = process.env.MIRA_COOKIE_SECURE === "true" ? "; Secure" : "";
  return `${VISITOR_COOKIE}=${cookie}; Path=/; Max-Age=${MAX_AGE_SECONDS}; HttpOnly; SameSite=Lax${secure}`;
}

/** The verified visitor for this request, minting one when the cookie is missing or invalid. */
export function resolveVisitor(request: Request): { id: string; setCookie?: string } {
  const existing = verifyVisitorCookie(readCookie(request.headers.get("cookie"), VISITOR_COOKIE));
  if (existing) return { id: existing };
  const fresh = newVisitor();
  return { id: fresh.id, setCookie: visitorCookieHeader(fresh.cookie) };
}
