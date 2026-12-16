import "server-only";

import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

// Opaque, signed visitor id for same-browser continuity (R2). The browser holds only
// `v-<random>.<hmac>` in an HttpOnly cookie; the API receives the verified id from this
// server together with the internal token, never from the browser directly.
export const VISITOR_COOKIE = "mira_visitor";
const MAX_AGE_SECONDS = 60 * 60 * 24 * 180;
const VISITOR_ID = /^v-[A-Za-z0-9_-]{20,64}$/;
// The session secret is shared with other uses; the visitor MAC gets its own derived key.
const KEY_PURPOSE = "visitor-v1";

let cachedKey: { secret: string; key: Buffer } | null = null;

function key(): Buffer {
  const value = process.env.MIRA_SESSION_SECRET;
  if (!value || value.length < 16) {
    throw new Error("MIRA_SESSION_SECRET is not configured");
  }
  if (cachedKey?.secret !== value) {
    cachedKey = { secret: value, key: createHmac("sha256", value).update(KEY_PURPOSE).digest() };
  }
  return cachedKey.key;
}

function mac(id: string): string {
  return createHmac("sha256", key()).update(id).digest("base64url");
}

export function verifyVisitorCookie(value: string | undefined): string | null {
  if (!value) return null;
  const dot = value.lastIndexOf(".");
  if (dot < 0) return null;
  const id = value.slice(0, dot);
  if (!VISITOR_ID.test(id)) return null;
  const given = Buffer.from(value.slice(dot + 1));
  const expected = Buffer.from(mac(id));
  if (given.length !== expected.length) return null;
  return timingSafeEqual(given, expected) ? id : null;
}

export function newVisitor(): { id: string; cookie: string } {
  const id = `v-${randomBytes(24).toString("base64url")}`;
  return { id, cookie: `${id}.${mac(id)}` };
}

/** A one-way reference for a visitor id, safe to use as an owner key in logs and stores. */
export function visitorRef(id: string): string {
  return `o-${createHash("sha256").update(id).digest("hex").slice(0, 32)}`;
}

export function readCookie(header: string | null, name: string): string | undefined {
  if (!header) return undefined;
  for (const part of header.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key !== name) continue;
    try {
      return decodeURIComponent(rest.join("="));
    } catch {
      return undefined; // a malformed %-sequence: treat as no cookie
    }
  }
  return undefined;
}

/** Cookies are `Secure` in production unless explicitly turned off (`MIRA_COOKIE_SECURE=false`). */
function cookieSecure(): boolean {
  const setting = process.env.MIRA_COOKIE_SECURE;
  if (setting === "true") return true;
  if (setting === "false") return false;
  return process.env.NODE_ENV === "production";
}

export function visitorCookieHeader(cookie: string): string {
  const secure = cookieSecure() ? "; Secure" : "";
  return `${VISITOR_COOKIE}=${cookie}; Path=/; Max-Age=${MAX_AGE_SECONDS}; HttpOnly; SameSite=Lax${secure}`;
}

/** The verified visitor for this request, or null when the cookie is missing or invalid. */
export function verifiedVisitor(request: Request): string | null {
  return verifyVisitorCookie(readCookie(request.headers.get("cookie"), VISITOR_COOKIE));
}

/** The verified visitor for this request, minting one when the cookie is missing or invalid. */
export function resolveVisitor(request: Request): { id: string; setCookie?: string } {
  const existing = verifiedVisitor(request);
  if (existing) return { id: existing };
  const fresh = newVisitor();
  return { id: fresh.id, setCookie: visitorCookieHeader(fresh.cookie) };
}
