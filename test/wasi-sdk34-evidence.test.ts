import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const controls = path.join(
  root,
  "scripts/producer-qualification/wasi-sdk34-evidence-controls.py",
);

test(
  "WASI SDK 34 evidence verifier derives outcomes from receipts and refuses broken artifacts",
  { skip: process.platform === "win32" ? "POSIX symlinks required" : false },
  () => {
    const result = spawnSync("python3", ["-I", "-S", "-B", controls, "-v"], {
      cwd: root,
      encoding: "utf8",
      timeout: 120_000,
      maxBuffer: 8 * 1024 ** 2,
    });
    const tail = result.stderr.slice(-4000);
    assert.equal(result.error, undefined, tail);
    assert.equal(result.status, 0, tail);
    const ran = /\nRan ([0-9]+) tests? in /u.exec(result.stderr);
    assert.ok(ran && Number(ran[1]) >= 40, tail);
    assert.match(result.stderr, /\nOK\n?$/u);
    assert.doesNotMatch(result.stderr, /skipped|expected failures/u);
  },
);
