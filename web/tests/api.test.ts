import assert from "node:assert/strict";
import { afterEach, describe, test } from "node:test";

import { apiTimeoutMs, clientIp, forward, internalHeaders, MAX_BODY_BYTES } from "../src/server/api.ts";

// No test reaches the network: `fetch` is replaced wherever `forward` could call it.
const realFetch = globalThis.fetch;
const savedEnv = { ...process.env };

afterEach(() => {
  globalThis.fetch = realFetch;
  process.env = { ...savedEnv };
});

function refuseFetch(): void {
  globalThis.fetch = (() => {
    throw new Error("fetch must not be called");
  }) as typeof fetch;
}

function streamOf(size: number, chunk = 8 * 1024): ReadableStream<Uint8Array> {
  let sent = 0;
  return new ReadableStream({
    pull(controller) {
      if (sent >= size) return controller.close();
      const length = Math.min(chunk, size - sent);
      sent += length;
      controller.enqueue(new Uint8Array(length));
    },
  });
}

describe("settings", () => {
  test("apiTimeoutMs uses a positive integer setting or the default", () => {
    delete process.env.MIRA_API_TIMEOUT_MS;
    assert.equal(apiTimeoutMs(), 15_000);
    process.env.MIRA_API_TIMEOUT_MS = "2500";
    assert.equal(apiTimeoutMs(), 2500);
    for (const bad of ["0", "-5", "1.5", "soon"]) {
      process.env.MIRA_API_TIMEOUT_MS = bad;
      assert.equal(apiTimeoutMs(), 15_000, bad);
    }
  });

  test("clientIp trusts only the right-most forwarded address, and only when told to", () => {
    const request = new Request("http://web.test/", {
      headers: { "x-forwarded-for": "203.0.113.9, 198.51.100.4" },
    });
    delete process.env.MIRA_TRUST_PROXY;
    assert.equal(clientIp(request), undefined);
    process.env.MIRA_TRUST_PROXY = "true";
    assert.equal(clientIp(request), "198.51.100.4");
    const spoofed = new Request("http://web.test/", {
      headers: { "x-forwarded-for": "198.51.100.4, <script>" },
    });
    assert.equal(clientIp(spoofed), undefined);
  });

  test("internalHeaders carries only the token, visitor and trusted address", () => {
    process.env.MIRA_INTERNAL_TOKEN = "internal-token";
    delete process.env.MIRA_TRUST_PROXY;
    assert.deepEqual(internalHeaders("v-abc"), {
      "X-Mira-Internal": "internal-token",
      "X-Mira-Visitor": "v-abc",
    });
    delete process.env.MIRA_INTERNAL_TOKEN;
    assert.deepEqual(internalHeaders(), {});
  });
});

describe("forward body cap", () => {
  test("a declared length over the cap is refused before anything is read", async () => {
    refuseFetch();
    const request = new Request("http://web.test/api/checkout", {
      method: "POST",
      headers: { "content-length": String(MAX_BODY_BYTES + 1) },
      body: "{}",
    });
    const response = await forward(request, "/checkout");
    assert.equal(response.status, 413);
    assert.equal(response.headers.get("cache-control"), "no-store");
    assert.deepEqual(await response.json(), { detail: "That request is too large." });
  });

  test("a streamed body that grows past the cap is refused", async () => {
    refuseFetch();
    const request = new Request("http://web.test/api/checkout", {
      method: "POST",
      body: streamOf(MAX_BODY_BYTES + 1),
      duplex: "half",
    } as RequestInit);
    const response = await forward(request, "/checkout");
    assert.equal(response.status, 413);
  });

  test("a body at the cap is passed on with only allowlisted headers", async () => {
    process.env.MIRA_INTERNAL_TOKEN = "internal-token";
    let seen: { url: string; init: RequestInit } | undefined;
    globalThis.fetch = (async (url: string, init: RequestInit) => {
      seen = { url, init };
      return new Response('{"ok":true}', {
        status: 201,
        headers: { "content-type": "application/json", "x-powered-by": "api", "set-cookie": "a=1" },
      });
    }) as typeof fetch;

    const request = new Request("http://web.test/api/checkout", {
      method: "POST",
      headers: { "content-type": "application/json", authorization: "Bearer x", "x-mira-csrf": "t" },
      body: streamOf(MAX_BODY_BYTES),
      duplex: "half",
    } as RequestInit);
    const response = await forward(request, "/checkout", "v-abc");

    assert.ok(seen);
    assert.match(seen.url, /\/checkout$/);
    assert.equal((seen.init.body as Uint8Array).byteLength, MAX_BODY_BYTES);
    const sent = seen.init.headers as Headers;
    assert.equal(sent.get("x-mira-internal"), "internal-token");
    assert.equal(sent.get("x-mira-visitor"), "v-abc");
    assert.equal(sent.get("x-mira-csrf"), "t");
    assert.equal(sent.get("authorization"), null);

    assert.equal(response.status, 201);
    assert.equal(response.headers.get("x-powered-by"), null);
    assert.deepEqual(response.headers.getSetCookie(), ["a=1"]);
    assert.deepEqual(await response.json(), { ok: true });
  });

  test("an unreachable API becomes a friendly 503", async () => {
    globalThis.fetch = (async () => {
      throw new TypeError("fetch failed");
    }) as typeof fetch;
    const response = await forward(new Request("http://web.test/api/tours"), "/tours");
    assert.equal(response.status, 503);
  });
});
