import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmod } from "node:fs/promises";
import path from "node:path";
import { test } from "node:test";
import { validate } from "../src/engine.js";
import { fixture } from "./helpers.js";
import {
  rustWorkspaceAvailable as available,
  rustWorkspaceFiles as files,
  rustWorkspaceValidation,
} from "./rust-workspace-fixture.js";

// This case deliberately spends over 30 seconds in sleeps, so it has a file of
// its own: required native profiles bound each test file as a whole.
test(
  "native Rust workspace validation budget keeps four cold profiles passing on a host where every Cargo call is slowed",
  {
    skip:
      available && process.platform !== "win32"
        ? false
        : "Pinned native Rust workspace toolchain on a POSIX host unavailable",
    timeout: 180000,
  },
  async (t) => {
    const cargo = spawnSync("sh", ["-c", "command -v cargo"], {
      encoding: "utf8",
    }).stdout.trim();
    assert.ok(path.isAbsolute(cargo), cargo);
    // Each Cargo call waits 1.5 s before running the real Cargo. The four
    // profiles make about two dozen calls, which models a loaded host on which
    // the profiles together need well over 30 seconds.
    const shim = await fixture(t, {
      cargo: `#!/bin/sh\nsleep 1.5\nexec '${cargo.replaceAll("'", "'\\''")}' "$@"\n`,
    });
    await chmod(path.join(shim, "cargo"), 0o755);
    const root = await fixture(t, files());
    const searchPath = process.env.PATH;
    process.env.PATH = shim + path.delimiter + (searchPath ?? "");
    const started = performance.now();
    let report;
    try {
      report = await validate(root, rustWorkspaceValidation);
    } finally {
      process.env.PATH = searchPath;
    }
    const elapsed = performance.now() - started;
    assert.ok(elapsed > 30_000, `slowed validation took ${elapsed} ms`);
    assert.deepEqual(
      report.checks.map((c) => [c.id, c.rustBuild?.profile, c.status]),
      [
        ["rust.cargo-check", "lean", "passed"],
        ["rust.cargo-check", "extra", "passed"],
        ["rust.cargo-test", "lean", "passed"],
        ["rust.cargo-test", "extra", "passed"],
      ],
      JSON.stringify(report.checks.map((c) => c.reason)),
    );
    assert.equal(report.outcome, "passed");
    assert.deepEqual(
      report.checks.filter((c) => c.tests).map((c) => c.tests),
      [
        { total: 4, passed: 4, failed: 0, skipped: 0 },
        { total: 5, passed: 5, failed: 0, skipped: 0 },
      ],
    );
  },
);
