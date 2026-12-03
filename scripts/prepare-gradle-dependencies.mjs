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
import { fileURLToPath, pathToFileURL, URL } from "node:url";
import { mavenRepositorySchema, verifyMavenTree } from "../dist/src/maven.js";

// Throttling and temporary gateway answers carry no artifact bytes, so asking
// again cannot change what is accepted: every delivered body is still checked
// against its pinned size and SHA-256 below, and a mismatch is never retried.
const retryableStatuses = new Set([429, 502, 503, 504]);
const defaultWaitsMs = [2000, 5000, 15000, 30000];
const longestWaitMs = 60000;
/** Seconds or an HTTP date, as Retry-After allows; anything else is ignored. */
export function retryAfterMs(value, nowMs = Date.now()) {
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (/^[0-9]{1,6}$/u.test(text)) return Number(text) * 1000;
  if (!/[A-Za-z]/u.test(text)) return null;
  const date = Date.parse(text);
  return Number.isFinite(date) ? Math.max(0, date - nowMs) : null;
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
    onRetry = (event) =>
      process.stderr.write(
        JSON.stringify({ mavenArtifactRetry: event }) + "\n",
      ),
  } = {},
) {
  const deadline = nowImpl() + budgetMs;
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
      const response = await fetchPinnedArtifact(
        "https://repo.maven.apache.org/maven2/" + pin.path,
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
      assert.equal(
        createHash("sha256").update(bytes).digest("hex"),
        pin.sha256,
      );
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
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  await main();
