import assert from "node:assert/strict";
import test from "node:test";
import { call, send, ApiError } from "./browser-api";

test("caller abort prevents requests and propagates its reason through both API routes", async () => {
  const original = globalThis.fetch;
  const controller = new AbortController();
  const reason = new DOMException("dialog closed", "AbortError");
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    throw new Error("unexpected fetch");
  };
  try {
    controller.abort(reason);
    await assert.rejects(
      call({ action: "datasets" }, controller.signal),
      (e) => e === reason,
    );
    assert.equal(calls, 0);
    for (const action of ["datasets", "features"]) {
      const pending = new AbortController();
      globalThis.fetch = (_url, init) =>
        new Promise((_resolve, reject) => {
          assert(init?.signal);
          init.signal.addEventListener(
            "abort",
            () => reject(init.signal?.reason),
            { once: true },
          );
        });
      const result = call(
        { action, project: "p", dataset: "d" },
        pending.signal,
      );
      pending.abort(reason);
      await assert.rejects(result, (e) => e === reason);
    }
  } finally {
    globalThis.fetch = original;
  }
});

test("timeout remains an uncertain transport failure and is combined with caller cancellation", async () => {
  const original = globalThis.fetch;
  const originalTimeout = AbortSignal.timeout;
  const deadline = new AbortController();
  AbortSignal.timeout = (ms) => {
    assert.equal(ms, 45_000);
    return deadline.signal;
  };
  globalThis.fetch = (_url, init) =>
    new Promise((_resolve, reject) => {
      assert(init?.signal);
      init.signal.addEventListener("abort", () => reject(init.signal?.reason), {
        once: true,
      });
    });
  try {
    const caller = new AbortController();
    const request = send("/api/console", "POST", {}, false, caller.signal);
    deadline.abort(new DOMException("timeout", "TimeoutError"));
    caller.abort(); // The first abort wins, even when the caller aborts before catch runs.
    await assert.rejects(
      request,
      (e) => e instanceof ApiError && e.status === 0 && e.uncertain,
    );
  } finally {
    globalThis.fetch = original;
    AbortSignal.timeout = originalTimeout;
  }
});

test("invalid successful responses retain HTTP status and a response error code", async (context) => {
  const cases = [
    { action: "datasets", body: "", status: 204 },
    { action: "datasets", body: "<html>unexpected</html>", status: 200 },
    { action: "features", body: "{", status: 200 },
    { action: "features", body: "null", status: 200 },
    {
      action: "features",
      body: '{"type":"FeatureCollection","features":null}',
      status: 200,
    },
  ];
  for (const { action, body, status } of cases) {
    const fetch = context.mock.method(
      globalThis,
      "fetch",
      async () => new Response(status === 204 ? null : body, { status }),
    );
    await assert.rejects(call({ action, project: "p", dataset: "d" }), {
      status,
      code: "invalid_response",
      uncertain: true,
    });
    fetch.mock.restore();
  }
});

test("fetch rejection and interrupted success bodies remain transport failures", async (context) => {
  const failure = new TypeError("connection reset");
  const fetch = context.mock.method(globalThis, "fetch", async () => {
    throw failure;
  });
  await assert.rejects(call({ action: "datasets" }), {
    status: 0,
    uncertain: true,
    code: undefined,
  });
  fetch.mock.mockImplementation(
    async () =>
      new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(new TextEncoder().encode("{"));
            controller.error(failure);
          },
        }),
      ),
  );
  await assert.rejects(call({ action: "datasets" }), {
    status: 0,
    uncertain: true,
    code: undefined,
  });
});

test("source-rejection details preserve the definite current-attempt contract", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          error: {
            code: "publication_attempt_rejected",
            message: "source rejected",
            requestId: "correlation",
            uncertain: false,
          },
        }),
        { status: 400 },
      );
    await assert.rejects(send("/api/console", "POST", {}), (error) => {
      assert(error instanceof ApiError);
      assert.equal(error.code, "publication_attempt_rejected");
      assert.equal(error.requestId, "correlation");
      assert.equal(error.status, 400);
      assert.equal(error.uncertain, false);
      return true;
    });
  } finally {
    globalThis.fetch = original;
  }
});

test("browser uses GET FeatureCollection while keeping original integer values for editors", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async (url, init) => {
      assert.match(String(url), /^\/api\/projects\/p\/collections\/d\/items/);
      assert.equal(init?.method, "GET");
      return new Response(
        '{"type":"FeatureCollection","features":[{"type":"Feature","id":"one","properties":{"exact":18446744073709551615,"__proto__":{"n":7}},"geometry":null}],"revision":"8","links":[],"numberReturned":1}',
        { headers: { "content-type": "application/geo+json" } },
      );
    };
    const result = await call<{ features: { geojson: string }[] }>({
      action: "features",
      project: "p",
      dataset: "d",
    });
    assert.match(result.features[0].geojson, /18446744073709551615/);
    assert.match(result.features[0].geojson, /"__proto__":/);
  } finally {
    globalThis.fetch = original;
  }
});

test("bare or invalid 409 details cannot claim a permanent workspace rejection", async () => {
  const original = globalThis.fetch;
  try {
    for (const raw of [
      "",
      "proxy conflict",
      "null",
      '{"code":"workspace_version_conflict","message":"old shape"}',
      '{"error":"old shape"}',
      '{"error":{"code":"workspace_version_conflict","message":"missing certainty"}}',
      '{"error":{"code":"workspace_version_conflict","message":"wrong certainty","uncertain":"false"}}',
      '{"error":{"code":"","message":"missing code","uncertain":false}}',
      '{"error":{"code":" \\t","message":"blank code","uncertain":false}}',
    ]) {
      globalThis.fetch = async () => new Response(raw, { status: 409 });
      await assert.rejects(send("/api/console", "POST", {}), (error) => {
        assert(error instanceof ApiError);
        assert.equal(error.status, 409);
        assert.equal(error.uncertain, true);
        assert.equal(error.code, undefined);
        return true;
      });
    }
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          error: {
            code: "workspace_version_conflict",
            message: "workspace version changed",
            requestId: "request",
            uncertain: false,
          },
        }),
        { status: 409 },
      );
    await assert.rejects(send("/api/console", "POST", {}), (error) => {
      assert(error instanceof ApiError);
      assert.equal(error.code, "workspace_version_conflict");
      assert.equal(error.uncertain, false);
      return true;
    });
  } finally {
    globalThis.fetch = original;
  }
});
