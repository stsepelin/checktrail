// Explicit operator development utility. Discovery, CLI review and MCP never call it.
import assert from "node:assert/strict";
import { spawn, execFile } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { constants } from "node:fs";
import {
  copyFile,
  link,
  lstat,
  mkdir,
  open,
  readFile,
  readdir,
  rename,
  unlink,
  writeFile,
} from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { fileURLToPath, URL } from "node:url";
import { setInterval, clearInterval } from "node:timers";
import { setTimeout as sleep } from "node:timers/promises";
import { promisify } from "node:util";
import {
  loadAcquisitionPlan,
  pinnedSnapshot,
  bytePin,
  safeRelative,
} from "./producer-qualification/binutils-acquisition-plan.mjs";
import {
  atomicReceipt,
  identifyFile,
  observeForeground,
  physicalPath,
  validateInputs,
} from "./qualify-binutils-producer.mjs";

import { validateObservedImage } from "./producer-qualification/binutils-image-identity.mjs";
const exec = promisify(execFile);
const sourceDirectory = fileURLToPath(
  new URL("producer-qualification/", import.meta.url),
);
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const absent = async (file) =>
  assert.rejects(
    lstat(file),
    (error) => error.code === "ENOENT",
    "Destination already exists",
  );

/**
 * A local filesystem failure while keeping downloaded bytes. Its cause can
 * carry a socket-like code (ETIMEDOUT on a network mount), so it is marked
 * here, where it happens, and never classified as interrupted transport.
 */
export class StorageFailure extends Error {
  constructor(cause) {
    super("Download storage failed", { cause });
    this.name = "StorageFailure";
  }
}
const stored = (operation) =>
  operation.catch((error) => {
    throw new StorageFailure(error);
  });

// A cancellation reason can be shared by every worker in the batch.
class ResponseFailure extends Error {
  constructor(cause, httpStatus) {
    super(cause.message, { cause });
    this.name = cause.name;
    this.httpStatus = httpStatus;
  }
}

const rangeBytes = 256 * 1024;

function checkBody(response, size) {
  assert.ok(
    response.body && !response.redirected,
    "Missing or redirected download body",
  );
  const encoding = response.headers.get("content-encoding");
  assert.ok(
    encoding === null || encoding === "identity",
    "Encoded response refused",
  );
  const length = response.headers.get("content-length");
  if (length !== null)
    assert.equal(
      length,
      String(size),
      "Content-Length differs from frozen pin",
    );
}

/** Retain a complete response only at its original physical byte identity. */
export async function retainDownload(response, target, pin, signal) {
  assert.equal(response.status, 200, "Expected original HTTP200 response");
  checkBody(response, pin.bytes);
  return retainChunks(response.body, target, pin, signal);
}

async function retainChunks(chunks, target, pin, signal) {
  bytePin(pin);
  assert.ok(pin.bytes > 0);
  await physicalPath(path.dirname(target), true);
  await absent(target);
  const partial = target + ".part";
  const file = await stored(
    open(
      partial,
      constants.O_WRONLY |
        constants.O_CREAT |
        constants.O_EXCL |
        constants.O_NOFOLLOW,
      0o600,
    ),
  );
  const digest = createHash("sha256");
  let bytes = 0;
  try {
    for await (const chunk of chunks) {
      signal.throwIfAborted();
      bytes += chunk.length;
      assert.ok(bytes <= pin.bytes, "Download exceeds frozen byte limit");
      digest.update(chunk);
      let offset = 0;
      while (offset < chunk.length) {
        const written = await stored(
          file.write(chunk, offset, chunk.length - offset),
        );
        assert.ok(
          written.bytesWritten > 0,
          "Download storage made no progress",
        );
        offset += written.bytesWritten;
      }
    }
    signal.throwIfAborted();
    assert.equal(bytes, pin.bytes, "Download ended before frozen byte count");
    assert.equal(
      digest.digest("hex"),
      pin.sha256,
      "Download SHA256 differs from frozen pin",
    );
    await stored(file.sync());
  } finally {
    await stored(file.close());
  }
  assert.deepEqual(await identifyFile(partial, pin.bytes), {
    bytes: pin.bytes,
    sha256: pin.sha256,
  });
  // link is exclusive, unlike a rename which can overwrite an intervening file.
  signal.throwIfAborted();
  await stored(link(partial, target));
  await stored(unlink(partial));
  return { bytes, sha256: pin.sha256 };
}

/**
 * Interrupted transport is retried per file; a refusal of the bytes is not.
 * Every attempt keeps the same pinned address, size and SHA-256.
 */
export const downloadRetryPolicy = Object.freeze({
  attempts: 4,
  baseDelayMs: 2000,
  multiplier: 3,
  maximumDelayMs: 30000,
  maximumRetryAfterMs: 60000,
});

const transientTransportCodes = new Set([
  "ECONNRESET",
  "ECONNABORTED",
  "EPIPE",
  "ETIMEDOUT",
  "EAI_AGAIN",
  "UND_ERR_SOCKET",
  "UND_ERR_CONNECT_TIMEOUT",
  "UND_ERR_HEADERS_TIMEOUT",
  "UND_ERR_BODY_TIMEOUT",
]);

/** An HTTP 429 or 5xx answer: the server declined this attempt, not these bytes. */
export class TransientHttpStatus extends Error {
  constructor(status, retryAfterMs) {
    super(`Transient HTTP ${status} response`);
    this.name = "TransientHttpStatus";
    this.status = status;
    this.retryAfterMs = retryAfterMs;
  }
}

/**
 * Retry-After as milliseconds: delta-seconds or an IMF-fixdate; null when
 * absent or in any other form, which Date.parse alone would accept too widely.
 */
export function retryAfterMs(value, now = Date.now()) {
  if (value === null || value === undefined) return null;
  const text = value.trim();
  // Any length of digits: an over-long value becomes Infinity and exceeds the bound.
  if (/^\d+$/u.test(text)) return Number(text) * 1000;
  if (
    !/^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT$/u.test(
      text,
    )
  )
    return null;
  const date = Date.parse(text);
  return Number.isNaN(date) ? null : Math.max(0, date - now);
}

/**
 * True only for a reset, cut or timed-out connection and for HTTP 429/5xx.
 * Undici wraps every failed body stream as "TypeError: terminated", a failed
 * decoder too, so only the socket-level code in its cause chain counts.
 * Assertion failures (status, encoding, length, size, SHA-256), aborts,
 * deadlines and filesystem errors are terminal.
 */
export function transientDownloadFailure(error) {
  let cause = error instanceof ResponseFailure ? error.cause : error;
  for (let depth = 0; depth < 4 && cause instanceof Error; depth++) {
    if (
      cause instanceof assert.AssertionError ||
      cause instanceof StorageFailure
    )
      return false;
    if (cause instanceof TransientHttpStatus) return true;
    if (transientTransportCodes.has(cause.code)) return true;
    cause = cause.cause;
  }
  return false;
}

// The cause chain is recorded because "TypeError: terminated" alone does not
// say whether the socket closed or something else failed.
function describeFailure(error) {
  const parts = [];
  let cause = error instanceof ResponseFailure ? error.cause : error;
  for (let depth = 0; depth < 4 && cause !== undefined; depth++) {
    const code = cause?.code === undefined ? "" : ` [${cause.code}]`;
    parts.push(String(cause) + code);
    cause = cause instanceof Error ? cause.cause : undefined;
  }
  return parts.join(" <- ").slice(0, 2048);
}

/** The wait before the next attempt, or null when the failure is final. */
export function retryDelay(error, attempt, policy) {
  if (error instanceof ResponseFailure) error = error.cause;
  if (!transientDownloadFailure(error) || attempt >= policy.attempts)
    return null;
  const backoff = Math.min(
    policy.maximumDelayMs,
    policy.baseDelayMs * policy.multiplier ** (attempt - 1),
  );
  const requested =
    error instanceof TransientHttpStatus ? error.retryAfterMs : null;
  if (requested === null) return backoff;
  if (requested > policy.maximumRetryAfterMs) return null;
  return Math.max(backoff, requested);
}

function retryPolicy(policy) {
  const bounded = (value, low, high) =>
    Number.isSafeInteger(value) && value >= low && value <= high;
  assert.ok(
    bounded(policy.attempts, 1, 6) &&
      bounded(policy.baseDelayMs, 0, 60000) &&
      bounded(policy.multiplier, 1, 4) &&
      bounded(policy.maximumDelayMs, policy.baseDelayMs, 120000) &&
      bounded(policy.maximumRetryAfterMs, 0, 120000),
    "Unsafe download retry policy",
  );
  return { ...policy };
}

async function fetchPinned(address, signal, range, observed) {
  observed.status = undefined;
  const response = await globalThis.fetch(address, {
    redirect: "manual",
    signal,
    headers: {
      "accept-encoding": "identity",
      "user-agent": "Checktrail-frozen-producer-inputs",
      ...(range ? { range } : {}),
    },
  });
  observed.status = response.status;
  try {
    assert.equal(response.url, address, "Response origin changed");
    if (
      response.status === 429 ||
      (response.status >= 500 && response.status <= 599)
    )
      throw new TransientHttpStatus(
        response.status,
        retryAfterMs(response.headers.get("retry-after")),
      );
    return response;
  } catch (error) {
    await response.body?.cancel().catch(() => {});
    throw error;
  }
}

// Start at zero in a fresh partial, even if an earlier response left bytes behind.
async function* rangeChunks(address, total, signal, first, observed) {
  for (let start = 0; start < total; start += rangeBytes) {
    const end = Math.min(start + rangeBytes, total) - 1;
    const response =
      start === 0
        ? first
        : await fetchPinned(address, signal, `bytes=${start}-${end}`, observed);
    try {
      assert.equal(
        response.status,
        206,
        "Expected a partial response to each range",
      );
      assert.equal(
        response.headers.get("content-range"),
        `bytes ${start}-${end}/${total}`,
        "Original byte range differs",
      );
      const size = end - start + 1;
      checkBody(response, size);
      let received = 0;
      for await (const chunk of response.body) {
        received += chunk.length;
        assert.ok(received <= size, "Response exceeds requested range");
        yield chunk;
      }
      assert.equal(received, size, "Response ended before requested range");
    } finally {
      if (!response.bodyUsed) await response.body?.cancel().catch(() => {});
    }
  }
}

/** Every fragment uses the admitted address, byte pin and common per-attempt deadline. */
export async function requestPinned(
  address,
  row,
  target,
  signal,
  useRanges = false,
) {
  const range =
    useRanges && row.bytes > rangeBytes ? `bytes=0-${rangeBytes - 1}` : null;
  const observed = { status: undefined };
  let response;
  try {
    response = await fetchPinned(address, signal, range, observed);
    // A server can ignore the initial Range request and return the full 200 body.
    if (!range || response.status !== 206)
      return await retainDownload(response, target, row, signal);
    return await retainChunks(
      rangeChunks(address, row.bytes, signal, response, observed),
      target,
      row,
      signal,
    );
  } catch (error) {
    // Errors after the first range belong to the response that actually failed.
    if (error instanceof Error && observed.status !== undefined)
      throw new ResponseFailure(error, observed.status);
    throw error;
  } finally {
    if (response && !response.bodyUsed)
      await response.body?.cancel().catch(() => {});
  }
}

export async function downloadOriginal(row, target, signal, useRanges = false) {
  return requestPinned(pinnedSnapshot(row.url), row, target, signal, useRanges);
}

// A failed attempt's private partial stays as diagnostic evidence under an
// attempt-numbered name; link is exclusive, so an existing name is never replaced.
async function setAsideAttempt(target, attempt) {
  const partial = target + ".part";
  try {
    await link(partial, `${target}.attempt-${attempt}.part`);
  } catch (error) {
    if (error.code === "ENOENT") return false;
    throw error;
  }
  await unlink(partial);
  return true;
}

export async function parallelDownloads(
  rows,
  root,
  { workers, perFileMs, retry = downloadRetryPolicy },
  signal,
  request = downloadOriginal,
) {
  assert.ok(Number.isSafeInteger(workers) && workers >= 1 && workers <= 4);
  assert.ok(
    Number.isSafeInteger(perFileMs) && perFileMs > 0 && perFileMs <= 180000,
  );
  const policy = retryPolicy(retry);
  assert.ok(rows.length > 0 && rows.length <= 348);
  const names = new Set();
  for (const row of rows) {
    safeRelative(row.id);
    pinnedSnapshot(row.url);
    bytePin(row);
    // Final, partial and set-aside names share one namespace in the batch.
    for (const name of [
      row.id,
      row.id + ".part",
      ...Array.from(
        { length: policy.attempts - 1 },
        (_, index) => `${row.id}.attempt-${index + 1}.part`,
      ),
    ]) {
      assert.ok(!names.has(name), "Duplicate download target");
      names.add(name);
    }
  }
  // Admit every target before starting any request.
  await physicalPath(root, true);
  for (const row of rows) {
    const target = path.join(root, row.id);
    await mkdir(path.dirname(target), { recursive: true, mode: 0o700 });
    await physicalPath(path.dirname(target), true);
    await absent(target);
    await absent(target + ".part");
    for (let attempt = 1; attempt < policy.attempts; attempt++)
      await absent(`${target}.attempt-${attempt}.part`);
  }
  // Only a final failure stops the batch. A file waiting to retry holds its
  // worker, and its siblings keep transferring.
  const stop = new globalThis.AbortController();
  const joined = globalThis.AbortSignal.any([signal, stop.signal]);
  let next = 0;
  const results = new Array(rows.length);
  let failed = false;
  const now = () => new Date().toISOString();
  await Promise.all(
    Array.from({ length: Math.min(workers, rows.length) }, async () => {
      while (!joined.aborted) {
        const index = next++;
        if (index >= rows.length) return;
        const row = rows[index],
          target = path.join(root, row.id),
          startedAt = now(),
          attempts = [];
        const finish = (fields) => {
          results[index] = {
            id: row.id,
            ...fields,
            startedAt,
            finishedAt: now(),
            attempts,
          };
        };
        for (let attempt = 1; ; attempt++) {
          const attemptStartedAt = now(),
            timeout = globalThis.AbortSignal.timeout(perFileMs);
          // Two interrupted whole responses at this object justify smaller transfers.
          // Keep the existing per-file attempt, time and digest limits.
          const useRanges =
            row.bytes > rangeBytes &&
            attempts.filter(
              (prior) => prior.httpStatus === 200 && prior.partial,
            ).length >= 2;
          const transport = useRanges ? { requestedByteRanges: true } : {};
          try {
            const result = await request(
              row,
              target,
              globalThis.AbortSignal.any([joined, timeout]),
              useRanges,
            );
            assert.deepEqual(
              result,
              { bytes: row.bytes, sha256: row.sha256 },
              "Downloader result differs from frozen pin",
            );
            attempts.push({
              attempt,
              startedAt: attemptStartedAt,
              finishedAt: now(),
              ...transport,
              outcome: "matched",
            });
            finish({ state: "matched", ...result });
            break;
          } catch (error) {
            const observed = {
              attempt,
              ...transport,
              startedAt: attemptStartedAt,
              finishedAt: now(),
              error: describeFailure(error),
              ...(Number.isSafeInteger(error?.httpStatus)
                ? { httpStatus: error.httpStatus }
                : {}),
            };
            // A refusal of this file's bytes or its own deadline is its own
            // failure even when a sibling stopped the batch meanwhile.
            const own =
              (error instanceof ResponseFailure
                ? error.cause
                : error) instanceof assert.AssertionError || timeout.aborted;
            if (joined.aborted && !own) {
              attempts.push({ ...observed, outcome: "cancelled" });
              finish({
                state: "cancelled",
                reason: String(joined.reason).slice(0, 256),
              });
              break;
            }
            const delay = own ? null : retryDelay(error, attempt, policy);
            if (delay === null) {
              const reason = !transientDownloadFailure(error)
                ? ""
                : timeout.aborted
                  ? "Attempt deadline expired: "
                  : attempt >= policy.attempts
                    ? `Transient failure persisted after ${attempt} attempts: `
                    : "Retry-After exceeds the retry bound: ";
              attempts.push({ ...observed, outcome: "failed" });
              finish({
                state: "failed",
                error: reason + describeFailure(error),
              });
              failed = true;
              stop.abort("download-failed");
              break;
            }
            attempts.push({
              ...observed,
              outcome: "retrying",
              retryDelayMs: delay,
            });
            try {
              if (await setAsideAttempt(target, attempt))
                attempts.at(-1).partial = `${row.id}.attempt-${attempt}.part`;
              await sleep(delay, undefined, { signal: joined });
            } catch (interruption) {
              if (!joined.aborted) {
                attempts.at(-1).outcome = "failed";
                finish({
                  state: "failed",
                  error: describeFailure(interruption),
                });
                failed = true;
                stop.abort("download-failed");
              } else
                finish({
                  state: "cancelled",
                  reason: String(joined.reason).slice(0, 256),
                });
              break;
            }
          }
        }
      }
    }),
  );
  for (let index = 0; index < rows.length; index++)
    results[index] ??= { id: rows[index].id, state: "unrun" };
  return {
    complete:
      !failed &&
      !signal.aborted &&
      results.every((row) => row.state === "matched"),
    retryPolicy: policy,
    retriedFiles: results.filter((row) => row.attempts?.length > 1).length,
    results,
  };
}

async function docker(args) {
  return exec("docker", args, { timeout: 10000, maxBuffer: 1048576 });
}
async function imageObservation(plan) {
  const result = await docker(["image", "inspect", plan.transform.image]);
  const images = JSON.parse(result.stdout);
  assert.equal(images.length, 1);
  const image = images[0];
  return validateObservedImage(image, plan.transform.registryIdentity);
}
async function cleanup(name, attempt) {
  const ids = (
    await docker(["ps", "--all", "--quiet", "--filter", "name=^/" + name + "$"])
  ).stdout.trim();
  if (ids) {
    assert.match(ids, /^[a-f0-9]{12,64}$/);
    const [found] = JSON.parse((await docker(["inspect", ids])).stdout);
    assert.equal(found.Name, "/" + name);
    assert.equal(
      found.Config.Labels["checktrail.acquisition-attempt"],
      attempt,
    );
    await docker(["rm", "--force", ids]);
  }
  assert.equal(
    (
      await docker([
        "ps",
        "--all",
        "--quiet",
        "--filter",
        "name=^/" + name + "$",
      ])
    ).stdout.trim(),
    "",
  );
  return { state: "absent", ownershipCheckedBeforeRemoval: Boolean(ids) };
}
async function checkedJson(file, limit) {
  const before = await identifyFile(file, limit);
  const raw = await readFile(file);
  assert.deepEqual({ bytes: raw.length, sha256: sha(raw) }, before);
  return JSON.parse(raw.toString("utf8"));
}
export async function retainedTreeBytes(root, maximum) {
  let total = 0,
    entries = 0;
  async function walk(directory) {
    for (const name of await readdir(directory)) {
      assert.ok(++entries <= 10000, "Retention inventory exceeded bound");
      const file = path.join(directory, name),
        info = await lstat(file).catch((error) => {
          if (error.code === "ENOENT") return null;
          throw error;
        });
      if (info === null) continue;
      assert.ok(!info.isSymbolicLink(), "Retention contains a linked path");
      if (info.isDirectory()) await walk(file);
      else {
        assert.ok(info.isFile(), "Retention contains a special file");
        total += info.size;
        assert.ok(
          Number.isSafeInteger(total) && total <= maximum,
          "Retained inputs exceeded bound",
        );
      }
    }
  }
  await walk(root);
  return total;
}

export async function verifyExactBundle(root, rows) {
  await validateInputs(root, rows);
  const actualFiles = [],
    actualDirectories = [];
  let entries = 0;
  async function walk(directory) {
    for (const name of await readdir(directory)) {
      assert.ok(++entries <= 10000, "Bundle inventory exceeded bound");
      const file = path.join(directory, name),
        info = await lstat(file);
      const relative = path.relative(root, file).split(path.sep).join("/");
      assert.ok(!info.isSymbolicLink(), "Linked bundle entry refused");
      if (info.isDirectory()) {
        actualDirectories.push(relative);
        await walk(file);
      } else {
        assert.ok(info.isFile(), "Special bundle entry refused");
        actualFiles.push(relative);
      }
    }
  }
  await walk(root);
  const expectedDirectories = new Set();
  for (const row of rows) {
    let parent = path.posix.dirname(row.file);
    while (parent !== ".") {
      expectedDirectories.add(parent);
      parent = path.posix.dirname(parent);
    }
  }
  assert.deepEqual(
    actualFiles.sort(),
    rows.map((row) => row.file).sort(),
    "Physical bundle files differ from frozen inventory",
  );
  assert.deepEqual(
    actualDirectories.sort(),
    [...expectedDirectories].sort(),
    "Physical bundle directories differ from frozen inventory",
  );
  return {
    files: actualFiles.length,
    bytes: rows.reduce((sum, row) => sum + row.bytes, 0),
  };
}

async function acquire(output) {
  assert.ok(
    typeof process.getuid === "function" &&
      typeof process.getgid === "function",
    "POSIX host identity required for the original metadata container",
  );
  const plan = await loadAcquisitionPlan();
  const outputRoot = path.resolve(output);
  assert.ok(!/[\0\r\n,]/u.test(outputRoot), "Mount path is ambiguous");
  await physicalPath(path.dirname(outputRoot), true);
  await absent(outputRoot);
  const before = await imageObservation(plan); // Admission must not start an implicit pull.
  await mkdir(outputRoot, { mode: 0o700 });
  const attempt = randomUUID(),
    name = "checktrail-acquire-binutils-" + attempt;
  const state = {
    schemaVersion: 1,
    state: "acquiring",
    attempt,
    startedAt: new Date().toISOString(),
    planSha256: sha(JSON.stringify(plan)),
    image: before,
    compilationExecuted: false,
    originalPackageBuildExecuted: false,
    completeInputBundleReacquisitionVerified: false,
    fullCompilerSdkBootstrapClosureVerified: false,
    gateAComplete: false,
    inferenceInvoked: false,
    fieldEvaluationExecuted: false,
  };
  const controller = new globalThis.AbortController();
  const abort = () => controller.abort("interrupted");
  process.on("SIGTERM", abort);
  process.on("SIGINT", abort);
  const signal = globalThis.AbortSignal.any([
    controller.signal,
    globalThis.AbortSignal.timeout(30 * 60 * 1000),
  ]);
  let retentionPending;
  const timer = setInterval(() => {
    if (retentionPending) return;
    retentionPending = retainedTreeBytes(outputRoot, plan.limits.retainedBytes)
      .catch((error) => {
        state.retentionError = String(error).slice(0, 2048);
        controller.abort("retention-observer-failed");
      })
      .finally(() => {
        retentionPending = undefined;
      });
  }, 1000);
  const downloadRoot = path.join(outputRoot, "downloads"),
    controls = path.join(outputRoot, "controls"),
    staging = path.join(outputRoot, "bundle-staging"),
    data = path.join(outputRoot, "transform");
  try {
    await atomicReceipt(outputRoot, state);
    for (const folder of [downloadRoot, controls, staging, data])
      await mkdir(folder, { mode: 0o700 });
    const helper = path.join(sourceDirectory, "binutils-prepare-inputs.py");
    const helperIdentity = await identifyFile(helper, 1048576);
    await copyFile(
      helper,
      path.join(controls, "prepare.py"),
      constants.COPYFILE_EXCL,
    );
    await writeFile(path.join(controls, "plan.json"), JSON.stringify(plan), {
      mode: 0o600,
      flag: "wx",
    });
    state.downloads = await parallelDownloads(
      plan.downloads,
      downloadRoot,
      plan.limits,
      signal,
    );
    await atomicReceipt(outputRoot, state);
    assert.equal(
      state.downloads.complete,
      true,
      "Input download batch is incomplete",
    );
    signal.throwIfAborted();
    for (const row of plan.operations) {
      const target = path.join(staging, row.file);
      await mkdir(path.dirname(target), { recursive: true, mode: 0o700 });
      if (row.kind === "copy-original-download")
        await link(path.join(downloadRoot, row.input), target);
      else if (row.kind === "generate-empty-lock")
        await writeFile(target, "", { mode: 0o600, flag: "wx" });
    }
    const args = [
      "run",
      "--rm",
      "--init",
      "--pull=never",
      "--name",
      name,
      "--label",
      "checktrail.acquisition-attempt=" + attempt,
      "--platform",
      plan.transform.platform,
      "--network",
      "none",
      "--cpus",
      "1",
      "--memory",
      "512m",
      "--memory-swap",
      "512m",
      "--pids-limit",
      "64",
      "--read-only",
      "--cap-drop",
      "ALL",
      "--security-opt",
      "no-new-privileges",
      "--user",
      `${process.getuid()}:${process.getgid()}`,
      "--tmpfs",
      "/tmp:rw,nosuid,nodev,size=128m",
    ];
    for (const [source, target, readonly] of [
      [downloadRoot, "/inputs", true],
      [controls, "/controller", true],
      [staging, "/bundle", false],
      [data, "/output", false],
    ])
      args.push(
        "--mount",
        `type=bind,src=${source},target=${target}${readonly ? ",readonly" : ""}`,
      );
    args.push(
      "--entrypoint",
      "/usr/bin/env",
      before.id,
      "-i",
      "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
      "LANG=C.UTF-8",
      "LC_ALL=C.UTF-8",
      "python3",
      "/controller/prepare.py",
    );
    state.transform = await observeForeground(
      () => spawn("docker", args, { stdio: ["ignore", "pipe", "pipe"] }),
      path.join(outputRoot, "transform.log"),
      {
        timeoutMs: plan.limits.transformMs,
        maxBytes: 8 * 1024 ** 2,
        signal,
        stop: () => cleanup(name, attempt),
      },
    );
    assert.deepEqual(
      [
        state.transform.exitCode,
        state.transform.signal,
        state.transform.error,
        state.transform.reason,
        state.transform.stopError,
      ],
      [0, null, null, null, null],
      "Original data transformation was incomplete",
    );
    state.preparation = await checkedJson(
      path.join(data, "preparation.json"),
      1048576,
    );
    assert.equal(state.preparation.complete, true);
    assert.equal(state.preparation.releaseSignatures.length, 3);
    assert.equal(state.preparation.sourceSignatureVerified, true);
    for (const key of [
      "sourceSignatureFaultControl",
      "releaseSignatureFaultControl",
    ]) {
      assert.ok(
        Number.isInteger(state.preparation[key]?.changedExitCode) &&
          state.preparation[key].changedExitCode !== 0,
      );
      assert.equal(state.preparation[key]?.restoredExitCode, 0);
    }
    assert.equal(
      state.preparation.allSourceArchivesBoundBySignedDescriptor,
      true,
    );
    const recipe = JSON.parse(
      await readFile(path.join(sourceDirectory, "binutils.v1.json"), "utf8"),
    );
    const bundleInventory = await verifyExactBundle(staging, recipe.files);
    for (const row of plan.downloads)
      assert.deepEqual(
        await identifyFile(path.join(downloadRoot, row.id), row.bytes),
        { bytes: row.bytes, sha256: row.sha256 },
      );
    assert.deepEqual(await identifyFile(helper, 1048576), helperIdentity);
    assert.deepEqual(
      await identifyFile(path.join(controls, "prepare.py"), 1048576),
      helperIdentity,
    );
    assert.deepEqual(
      await loadAcquisitionPlan(),
      plan,
      "Planning inputs changed during acquisition",
    );
    assert.deepEqual(
      await imageObservation(plan),
      before,
      "Selected image changed during acquisition",
    );
    signal.throwIfAborted();
    await cleanup(name, attempt);
    state.retainedBytesBeforePublication = await retainedTreeBytes(
      outputRoot,
      plan.limits.retainedBytes,
    );
    assert.ok(!state.retentionError);
    await rename(staging, path.join(outputRoot, "bundle"));
    state.state = "complete-original-input-bundle";
    state.completeInputBundleReacquisitionVerified = true;
    state.physicalPinnedInputs = bundleInventory.files;
    state.physicalInputBytes = bundleInventory.bytes;
  } catch (error) {
    state.state = "failed";
    state.error = String(error).slice(0, 2048);
  } finally {
    clearInterval(timer);
    await retentionPending;
    try {
      state.cleanup = await cleanup(name, attempt);
    } catch (error) {
      state.state = "failed";
      state.completeInputBundleReacquisitionVerified = false;
      state.cleanup = {
        state: "unavailable",
        error: String(error).slice(0, 2048),
      };
    }
    if (state.retentionError) {
      state.state = "failed";
      state.completeInputBundleReacquisitionVerified = false;
    }
    state.finishedAt = new Date().toISOString();
    await atomicReceipt(outputRoot, state);
    process.off("SIGTERM", abort);
    process.off("SIGINT", abort);
  }
  process.stdout.write(
    JSON.stringify({
      state: state.state,
      bundle: path.join(outputRoot, "bundle"),
      gateAComplete: false,
    }) + "\n",
  );
  if (!state.completeInputBundleReacquisitionVerified) process.exitCode = 2;
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  try {
    const args = process.argv.slice(2);
    assert.equal(args.length, 3);
    assert.equal(args[0], "--output");
    assert.equal(args[2], "--operator-trust-execution");
    await acquire(args[1]);
  } catch (error) {
    process.stderr.write(String(error) + "\n");
    process.exitCode = 2;
  }
}
