import assert from "node:assert/strict";
import { readdir } from "node:fs/promises";
import {
  testFileWorkerLimit,
  fullSuiteBatches,
} from "./required-test-evidence.mjs";
import process from "node:process";
import { fileURLToPath, URL } from "node:url";
import { runIsolatedBatches } from "./suite-temporary-guard.mjs";
const repository = fileURLToPath(new URL("../", import.meta.url));
const files = (await readdir(new URL("../dist/test/", import.meta.url)))
  .filter((name) => name.endsWith(".test.js"))
  .sort()
  .map((name) => "dist/test/" + name);
assert.ok(files.length > 0, "Compiled full suite is empty");
// Keep native process-tree controls responsive when many test files spawn their own tools.
const workers = testFileWorkerLimit();
// Every batch shares one private TMPDIR. A checktrail-* entry left there fails
// the run; the directory itself is removed even when the run is interrupted.
// CHECKTRAIL_KEEP_TEST_TMPDIR=1 keeps it and prints its path for inspection.
const { exitCode } = await runIsolatedBatches(
  fullSuiteBatches(files).map((batch) => ({
    label: batch.exclusive ? "exclusive batch" : "shared batch",
    args: [
      "--test",
      "--test-concurrency=" + (batch.exclusive ? 1 : workers),
      ...batch.files,
    ],
  })),
  { cwd: repository },
);
process.exitCode = exitCode;
