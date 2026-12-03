import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
const { fetchPinnedArtifact, readPinnedArtifact, retryAfterMs } = await import(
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
test("Maven artifact retries share one deadline, so waits that each fit can still exhaust it", async () => {
  const h = harness([
    respond(429, { "Retry-After": "6" }),
    respond(429, { "Retry-After": "6" }),
  ]);
  await assert.rejects(
    fetchPinnedArtifact(url, { ...h.options, budgetMs: 10000 }),
    /beyond the delivery budget: 429/u,
  );
  // The second six-second wait fits a fresh budget but not the four seconds left.
  assert.equal(h.requests.length, 2);
  assert.deepEqual(h.waits, [6000]);
});
test("a pinned artifact delivered after throttling must still match its size and digest", async () => {
  const body = "synthetic-jar-1375";
  const pin = {
    path: "org/example/synthetic/1.37/synthetic-1.37.jar",
    bytes: body.length,
    sha256: createHash("sha256").update(body).digest("hex"),
  };
  const deliver = (text: string) =>
    harness([respond(429, { "Retry-After": "1" }), new Response(text)]);
  const good = deliver(body);
  assert.equal((await readPinnedArtifact(pin, good.options)).toString(), body);
  // Same length, different bytes: only the digest refuses it.
  const wrong = deliver(body.replace("1375", "1376"));
  await assert.rejects(readPinnedArtifact(pin, wrong.options), {
    expected: pin.sha256,
  });
  // Correct digest of a shorter body than pinned: only the length refuses it.
  const short = "synthetic";
  const shortPin = {
    ...pin,
    bytes: 1375,
    sha256: createHash("sha256").update(short).digest("hex"),
  };
  const truncated = deliver(short);
  await assert.rejects(readPinnedArtifact(shortPin, truncated.options), {
    actual: short.length,
    expected: 1375,
  });
  // An endless body stops at the pinned ceiling instead of being buffered.
  let pulls = 0;
  const endless = harness([
    respond(429),
    new Response(
      new ReadableStream({
        pull(controller) {
          // Bounded so a missing ceiling fails instead of hanging.
          if (++pulls > 64) controller.close();
          else controller.enqueue(new TextEncoder().encode("x".repeat(8)));
        },
      }),
    ),
  ]);
  await assert.rejects(readPinnedArtifact(pin, endless.options), {
    code: "ERR_ASSERTION",
    actual: false,
  });
  assert.ok(pulls <= 4, String(pulls));
  // Corrupt bytes end the delivery; they are never requested again.
  for (const h of [wrong, truncated, endless])
    assert.equal(h.requests.length, 2);
});
test("a pinned artifact body that finishes after the delivery budget is refused", async () => {
  const body = "synthetic-jar-1375";
  const pin = {
    path: "org/example/synthetic/1.37/synthetic-1.37.jar",
    bytes: body.length,
    sha256: createHash("sha256").update(body).digest("hex"),
  };
  let now = 1000;
  await assert.rejects(
    readPinnedArtifact(pin, {
      budgetMs: 1000,
      nowImpl: () => now,
      fetchImpl: async () =>
        new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(new TextEncoder().encode(body));
              // The body completes 1.5 s into a one-second budget.
              now += 1500;
              controller.close();
            },
          }),
        ),
      delayImpl: async () => {},
      onRetry: async () => {},
    }),
    /budget exhausted/u,
  );
});
test("Retry-After accepts delta seconds and HTTP dates and ignores malformed values", () => {
  const now = Date.parse("2137-01-01T00:00:00Z");
  assert.equal(retryAfterMs("13", now), 13000);
  assert.equal(retryAfterMs(" 0 ", now), 0);
  assert.equal(retryAfterMs("Tue, 01 Jan 2137 00:00:42 GMT", now), 42000);
  assert.equal(retryAfterMs("Mon, 31 Dec 2136 23:59:00 GMT", now), 0);
  // An oversized delay is still a delay; the one-minute cap refuses it.
  assert.equal(retryAfterMs("1234567", now), 1234567000);
  for (const value of [
    "-5",
    "1.5",
    "soon",
    "",
    "Jul 1",
    // Impossible or mislabelled dates that Date.parse would still accept.
    "Wed, 31 Feb 2137 00:00:00 GMT",
    "Thu, 01 Jan 2137 00:00:42 GMT",
    "2137-01-01T00:00:42Z",
    "Thursday, 01-Jan-37 00:00:42 GMT",
    undefined,
    null,
  ])
    assert.equal(retryAfterMs(value, now), null, String(value));
});
