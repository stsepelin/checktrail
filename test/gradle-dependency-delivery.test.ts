import assert from "node:assert/strict";
import { test } from "node:test";
const { fetchPinnedArtifact, retryAfterMs } = await import(
  new URL("../../scripts/prepare-gradle-dependencies.mjs", import.meta.url).href
);
const url =
  "https://repo.maven.apache.org/maven2/org/example/synthetic/1.37/synthetic-1.37.pom";
const respond = (status: number, headers: Record<string, string> = {}) =>
  new Response(status === 200 ? "synthetic-pom-1375" : "throttled", {
    status,
    headers,
  });
// A fake clock: each delay advances it instead of sleeping.
function harness(responses: Response[]) {
  let now = 1000;
  const requests: string[] = [],
    waits: number[] = [],
    retries: unknown[] = [];
  return {
    requests,
    waits,
    retries,
    options: {
      fetchImpl: async (target: string, options: { redirect: string }) => {
        assert.equal(options.redirect, "error");
        requests.push(target);
        const next = responses.shift();
        assert.ok(next, "Unexpected extra request");
        return next;
      },
      delayImpl: async (ms: number) => {
        waits.push(ms);
        now += ms;
      },
      nowImpl: () => now,
      onRetry: async (event: unknown) => {
        retries.push(event);
      },
    },
  };
}
test("Maven artifact delivery retries throttling with the advised wait and returns the exact later body", async () => {
  const h = harness([
    respond(429, { "Retry-After": "7" }),
    respond(503),
    respond(200),
  ]);
  const response = await fetchPinnedArtifact(url, h.options);
  assert.equal(response.status, 200);
  assert.equal(await response.text(), "synthetic-pom-1375");
  assert.deepEqual(h.requests, [url, url, url]);
  // The advised seven seconds first, then the default schedule's second step.
  assert.deepEqual(h.waits, [7000, 5000]);
  assert.deepEqual(h.retries, [
    { attempt: 1, status: 429, waitMs: 7000 },
    { attempt: 2, status: 503, waitMs: 5000 },
  ]);
});
test("Maven artifact delivery stays bounded and final for permanent answers and oversized waits", async () => {
  // Five throttled answers exhaust the schedule and report the last status.
  const exhausted = harness(Array.from({ length: 5 }, () => respond(429)));
  await assert.rejects(fetchPinnedArtifact(url, exhausted.options), {
    actual: 429,
    expected: 200,
  });
  assert.equal(exhausted.requests.length, 5);
  assert.deepEqual(exhausted.waits, [2000, 5000, 15000, 30000]);
  // Permanent answers are never repeated.
  for (const status of [403, 404, 410, 500]) {
    const permanent = harness([respond(status)]);
    await assert.rejects(fetchPinnedArtifact(url, permanent.options), {
      actual: status,
    });
    assert.equal(permanent.requests.length, 1, String(status));
    assert.deepEqual(permanent.waits, []);
  }
  // A wait beyond one minute or beyond the remaining budget is refused.
  for (const [advice, budgetMs] of [
    ["61", 180000],
    ["30", 25000],
  ] as const) {
    const long = harness([respond(429, { "Retry-After": advice })]);
    await assert.rejects(
      fetchPinnedArtifact(url, { ...long.options, budgetMs }),
      /beyond the delivery budget: 429/u,
    );
    assert.equal(long.requests.length, 1);
    assert.deepEqual(long.waits, []);
  }
});
test("Retry-After accepts delta seconds and HTTP dates and ignores malformed values", () => {
  const now = Date.parse("2137-01-01T00:00:00Z");
  assert.equal(retryAfterMs("13", now), 13000);
  assert.equal(retryAfterMs(" 0 ", now), 0);
  assert.equal(retryAfterMs("Thu, 01 Jan 2137 00:00:42 GMT", now), 42000);
  assert.equal(retryAfterMs("Thu, 31 Dec 2136 23:59:00 GMT", now), 0);
  for (const value of ["-5", "1.5", "soon", "", "1234567", undefined, null])
    assert.equal(retryAfterMs(value, now), null, String(value));
});
