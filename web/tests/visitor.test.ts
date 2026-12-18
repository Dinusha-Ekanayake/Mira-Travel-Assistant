import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";

import {
  newVisitor,
  readCookie,
  resolveVisitor,
  verifiedVisitor,
  verifyVisitorCookie,
  VISITOR_COOKIE,
  visitorCookieHeader,
  visitorRef,
} from "../src/server/visitor.ts";

const SECRET = "test-session-secret-0123456789";
const saved = { ...process.env };

beforeEach(() => {
  process.env.MIRA_SESSION_SECRET = SECRET;
  delete process.env.MIRA_COOKIE_SECURE;
});

afterEach(() => {
  process.env = { ...saved };
});

function replaceAt(value: string, index: number, char: string): string {
  return value.slice(0, index) + char + value.slice(index + 1);
}

describe("visitor cookie signing", () => {
  test("a freshly minted cookie verifies to its id", () => {
    const { id, cookie } = newVisitor();
    assert.match(id, /^v-[A-Za-z0-9_-]{32}$/);
    assert.equal(verifyVisitorCookie(cookie), id);
  });

  test("a tampered signature is rejected", () => {
    const { cookie } = newVisitor();
    const last = cookie.at(-1) === "A" ? "B" : "A";
    assert.equal(verifyVisitorCookie(replaceAt(cookie, cookie.length - 1, last)), null);
  });

  test("a tampered id is rejected", () => {
    const { cookie } = newVisitor();
    const swapped = cookie[2] === "A" ? "B" : "A";
    assert.equal(verifyVisitorCookie(replaceAt(cookie, 2, swapped)), null);
  });

  test("a cookie signed with another secret is rejected", () => {
    const { cookie } = newVisitor();
    process.env.MIRA_SESSION_SECRET = "a-different-secret-9876543210";
    assert.equal(verifyVisitorCookie(cookie), null);
  });

  test("missing, malformed and non-ASCII values are rejected without throwing", () => {
    const { id, cookie } = newVisitor();
    const mac = cookie.slice(cookie.lastIndexOf(".") + 1);
    const garbage = [
      undefined,
      "",
      ".",
      "no-dot-here",
      id,
      `${id}.`,
      `.${mac}`,
      `v-short.${mac}`,
      `${id}é.${mac}`,
      `${id}.${replaceAt(mac, 0, "é")}`,
      `${id}.${mac.slice(0, -2)}ü`,
      `${id}.${"\u{1F600}".repeat(mac.length)}`,
      `${id}.${mac}.${mac}`,
      `x-${id.slice(2)}.${mac}`,
    ];
    for (const value of garbage) {
      assert.equal(verifyVisitorCookie(value), null, String(value));
    }
  });

  test("a short or missing secret is a configuration error", () => {
    const { cookie } = newVisitor();
    process.env.MIRA_SESSION_SECRET = "too-short";
    assert.throws(() => verifyVisitorCookie(cookie), /MIRA_SESSION_SECRET/);
    delete process.env.MIRA_SESSION_SECRET;
    assert.throws(() => newVisitor(), /MIRA_SESSION_SECRET/);
  });
});

describe("visitor cookie plumbing", () => {
  test("readCookie finds, decodes and tolerates bad escapes", () => {
    assert.equal(readCookie("a=1; mira_visitor=v-x%2Ey; b=2", VISITOR_COOKIE), "v-x.y");
    assert.equal(readCookie("a=1", VISITOR_COOKIE), undefined);
    assert.equal(readCookie(null, VISITOR_COOKIE), undefined);
    assert.equal(readCookie("mira_visitor=%E0%A4%A", VISITOR_COOKIE), undefined);
    assert.equal(readCookie("mira_visitor=a=b", VISITOR_COOKIE), "a=b");
  });

  test("the Set-Cookie header is HttpOnly and Secure only when configured", () => {
    process.env.MIRA_COOKIE_SECURE = "false";
    const plain = visitorCookieHeader("v-abc.def");
    assert.match(plain, /^mira_visitor=v-abc\.def; Path=\/; Max-Age=\d+; HttpOnly; SameSite=Lax$/);
    process.env.MIRA_COOKIE_SECURE = "true";
    assert.match(visitorCookieHeader("v-abc.def"), /; Secure$/);
  });

  test("resolveVisitor keeps a valid cookie and replaces an invalid one", () => {
    const { id, cookie } = newVisitor();
    const withCookie = new Request("http://web.test/", {
      headers: { cookie: `${VISITOR_COOKIE}=${cookie}` },
    });
    assert.equal(verifiedVisitor(withCookie), id);
    assert.deepEqual(resolveVisitor(withCookie), { id });

    const forged = new Request("http://web.test/", {
      headers: { cookie: `${VISITOR_COOKIE}=${id}.forged` },
    });
    const fresh = resolveVisitor(forged);
    assert.notEqual(fresh.id, id);
    assert.ok(fresh.setCookie?.startsWith(`${VISITOR_COOKIE}=${fresh.id}.`));
  });

  test("visitorRef is a stable one-way reference", () => {
    const ref = visitorRef("v-example");
    assert.match(ref, /^o-[0-9a-f]{32}$/);
    assert.equal(visitorRef("v-example"), ref);
    assert.notEqual(visitorRef("v-other"), ref);
  });
});
