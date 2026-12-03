import { Buffer } from "node:buffer";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  lstat,
  mkdir,
  mkdtemp,
  readFile,
  realpath,
  rename,
  rm,
  writeFile,
} from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { performance } from "node:perf_hooks";
import { setTimeout } from "node:timers/promises";
import { realpathSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";
import { mavenRepositorySchema, verifyMavenTree } from "../dist/src/maven.js";

// Throttling and temporary gateway answers carry no artifact bytes, so asking
// again cannot change what is accepted: every delivered body is still checked
// against its pinned size and SHA-256 below, and a mismatch is never retried.
const retryableStatuses = new Set([429, 502, 503, 504]);
const defaultWaitsMs = [2000, 5000, 15000, 30000];
const longestWaitMs = 60000;
/**
 * Delay seconds or an IMF-fixdate, as Retry-After allows; anything else is
 * ignored. An oversized delay stays a delay, so the caller's cap refuses it.
 */
export function retryAfterMs(value, nowMs = Date.now()) {
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (/^[0-9]+$/u.test(text)) return Number(text) * 1000;
  if (
    !/^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), [0-9]{2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} GMT$/u.test(
      text,
    )
  )
    return null;
  // Date.parse rolls impossible dates forward; only an exact round trip counts.
  const date = Date.parse(text);
  return Number.isFinite(date) && new Date(date).toUTCString() === text
    ? Math.max(0, date - nowMs)
    : null;
}
/**
 * Fetch one pinned artifact, retrying only throttling and temporary gateway
 * statuses. At most five requests share one wall budget; a Retry-After longer
 * than a minute or than what is left of the budget ends the attempt.
 */
export async function fetchPinnedArtifact(
  url,
  {
    fetchImpl = (target, options) => globalThis.fetch(target, options),
    delayImpl = (ms) => setTimeout(ms),
    nowImpl = () => performance.now(),
    budgetMs = 180000,
    deadline = nowImpl() + budgetMs,
    onRetry = (event) =>
      process.stderr.write(
        JSON.stringify({ mavenArtifactRetry: event }) + "\n",
      ),
  } = {},
) {
  for (let attempt = 1; ; attempt++) {
    const remaining = Math.floor(deadline - nowImpl());
    assert.ok(remaining > 0, "Maven artifact delivery budget exhausted");
    const response = await fetchImpl(url, {
      redirect: "error",
      signal: globalThis.AbortSignal.timeout(Math.min(30000, remaining)),
    });
    if (
      !retryableStatuses.has(response.status) ||
      attempt > defaultWaitsMs.length
    ) {
      assert.equal(response.status, 200);
      return response;
    }
    await response.body?.cancel();
    const advised = retryAfterMs(response.headers.get("retry-after"));
    const waitMs = advised ?? defaultWaitsMs[attempt - 1];
    assert.ok(
      waitMs <= longestWaitMs && waitMs < deadline - nowImpl(),
      "Maven repository asked for a wait beyond the delivery budget: " +
        response.status,
    );
    await onRetry({ attempt, status: response.status, waitMs });
    await delayImpl(waitMs);
  }
}

/** Download one pin and return its bytes only when size and SHA-256 match. */
export async function readPinnedArtifact(pin, options = {}) {
  const nowImpl = options.nowImpl ?? (() => performance.now()),
    deadline = nowImpl() + (options.budgetMs ?? 180000);
  const response = await fetchPinnedArtifact(
    "https://repo.maven.apache.org/maven2/" + pin.path,
    { ...options, nowImpl, deadline },
  );
  assert.ok(response.body);
  let total = 0;
  const chunks = [];
  for await (const chunk of response.body) {
    total += chunk.length;
    assert.ok(total <= pin.bytes);
    chunks.push(chunk);
  }
  const bytes = Buffer.concat(chunks);
  assert.equal(bytes.length, pin.bytes);
  assert.equal(createHash("sha256").update(bytes).digest("hex"), pin.sha256);
  // The body is part of the delivery: a late timer cannot stretch the budget.
  assert.ok(nowImpl() <= deadline, "Maven artifact delivery budget exhausted");
  return bytes;
}

async function main() {
  const repository = fileURLToPath(new URL("../", import.meta.url)),
    cache = path.join(repository, ".checktrail"),
    destination = path.join(cache, "gradle-dependencies");
  await mkdir(cache, { recursive: true });
  assert.equal(await realpath(cache), cache);
  await assert.rejects(lstat(destination), { code: "ENOENT" });
  const pins = mavenRepositorySchema.parse(
      JSON.parse(
        await readFile(
          new URL("./gradle-fixture-dependencies.json", import.meta.url),
          "utf8",
        ),
      ),
    ),
    temporary = await mkdtemp(path.join(cache, ".gradle-dependencies-"));
  try {
    const artifacts = path.join(temporary, "artifacts");
    await mkdir(artifacts);
    for (const pin of pins.files) {
      const bytes = await readPinnedArtifact(pin);
      const target = path.join(artifacts, pin.path);
      await mkdir(path.dirname(target), { recursive: true });
      await writeFile(target, bytes, { flag: "wx", mode: 0o600 });
    }
    await verifyMavenTree(artifacts, pins.files);
    const data = JSON.stringify(pins, null, 2) + "\n";
    await writeFile(path.join(temporary, "repository.json"), data, {
      flag: "wx",
      mode: 0o600,
    });
    await rename(temporary, destination);
    process.stdout.write(
      JSON.stringify({
        schemaVersion: 1,
        repositorySha256: createHash("sha256").update(data).digest("hex"),
        files: pins.files.length,
        bytes: pins.files.reduce((sum, pin) => sum + pin.bytes, 0),
        preparationNetworkAllowed: true,
        projectCodeExecuted: false,
        publisherSignaturesVerified: false,
      }) + "\n",
    );
  } finally {
    await rm(temporary, { recursive: true, force: true });
  }
}
// Node resolves a symlinked entry point for import.meta.url but not argv[1].
const entryPoint = () => {
  try {
    return realpathSync(process.argv[1]);
  } catch {
    return null;
  }
};
if (process.argv[1] && fileURLToPath(import.meta.url) === entryPoint())
  await main();
