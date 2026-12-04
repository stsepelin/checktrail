import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const verifier = path.join(
  root,
  "scripts/producer-qualification/wasi-sdk34-evidence.py",
);
const inputsPath = path.join(root, ".github/wasi-sdk34-producer/inputs.json");
const inputs = JSON.parse(readFileSync(inputsPath, "utf8"));
const posix = {
  skip: process.platform === "win32" ? "Producer evidence is POSIX" : false,
};
const head = "f4a147b54dfd78977106246c7f8fd5fd2dae9538";
const sha = (body: string) => createHash("sha256").update(body).digest("hex");

type Json = Record<string, unknown>;

// A cutoff artifact shaped as the controller writes it, with distinctive values.
function artifact(): Record<string, Json | Json[] | string> {
  const log = "ninja: [4127/9311] Building CXX object lib/Sema.o\n";
  const start = 1_796_300_137;
  const window = {
    jobStartEpoch: start,
    setupAllowanceSeconds: 180,
    jobDeadlineEpoch: start - 180 + 18000,
    finalizationReserveSeconds: 1500,
    reserveSeconds: inputs.budget.reserveSeconds,
    preparationSeconds: 917,
    windowStartEpoch: start + 917,
    windowEndEpoch: start - 180 + 18000 - 1500,
    windowSeconds: 18000 - 180 - 1500 - 917,
  };
  const summary = {
    outcome: "deadline-reached-while-running",
    exitCode: null,
    startedEpoch: start + 917,
    endedEpoch: window.windowEndEpoch + 4,
    elapsedSeconds: 15403.5,
    deadlineEpoch: window.windowEndEpoch,
    leaderStateAtDeadline: "running",
    cleanupComplete: true,
  };
  const measurement = {
    counts: true,
    kind: "budget-exhaustion",
    windowSeconds: window.windowSeconds,
    preparationSeconds: 917,
    finalizationReserveSeconds: 1500,
    reason: null,
    provisionalUntil: "CLEANUP.json withinCleanupReserve",
  };
  const notices = inputs.notices.retained.map((n: Json) =>
    n.owner === "A08"
      ? {
          file: n.file,
          retainedSHA256: n.sha256,
          owner: "A08",
          observedInThisBuild: true,
          matchesRetained: true,
        }
      : {
          file: n.file,
          retainedSHA256: n.sha256,
          owner: n.owner,
          observedInThisBuild: false,
        },
  );
  return {
    "original-build.log": log,
    "original-build.json": {
      outcome: summary.outcome,
      exitCode: null,
      ownedProcessCleanup: { complete: true },
      logBytesObserved: log.length,
      sessionSurvivors: [],
      log: {
        path: "/private/tmp/w/capture/original-build.log",
        bytes: log.length,
        sha256: sha(log),
      },
    },
    "RESULT.json": {
      selection: inputs.selection,
      run: "47220774377",
      attempt: "1",
      head,
      outcome: "window-exhausted",
      failure: null,
      phases: { "original-build": summary },
      window,
      measurement,
      sourceBuildClaimed: false,
      historicalPublisherByteEqualityClaimed: false,
    },
    "WINDOW.json": window,
    "CLEANUP.json": { withinCleanupReserve: true, workTreeRemoved: true },
    "CARGO-RESOLUTION.json": {
      matchesReconstruction: true,
      observedLockSHA256: inputs.cargo.lockSHA256,
    },
    "NOTICES.json": { retained: notices, discovered: [] },
  };
}

function verify(files: Record<string, Json | Json[] | string>) {
  const folder = mkdtempSync(
    path.join(tmpdir(), "checktrail-wasi34-evidence-"),
  );
  try {
    for (const [name, value] of Object.entries(files))
      writeFileSync(
        path.join(folder, name),
        typeof value === "string" ? value : JSON.stringify(value),
      );
    const result = spawnSync(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        verifier,
        folder,
        "--inputs",
        inputsPath,
        "--run",
        "47220774377",
        "--attempt",
        "1",
        "--head",
        head,
      ],
      { encoding: "utf8", timeout: 30000 },
    );
    return result;
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
}

test(
  "a clean budget-aligned cutoff verifies and counts after cleanup",
  posix,
  () => {
    const result = verify(artifact());
    assert.equal(result.status, 0, result.stderr);
    const record = JSON.parse(result.stdout);
    assert.equal(record.outcome, "window-exhausted");
    assert.equal(record.countsAfterCleanup, true);
    assert.equal(record.window.windowSeconds, 15403);
    assert.equal(record.phases["original-build"].log.bytes, 50);
    assert.deepEqual(record.checks.notices, {
      retained: 11,
      observedEqual: 7,
      discovered: 0,
    });
  },
);

test(
  "a cutoff whose cleanup overran its reserve verifies but does not count",
  posix,
  () => {
    const files = artifact();
    files["CLEANUP.json"] = {
      withinCleanupReserve: false,
      workTreeRemoved: true,
    };
    const result = verify(files);
    assert.equal(result.status, 0, result.stderr);
    assert.equal(JSON.parse(result.stdout).countsAfterCleanup, false);
  },
);

for (const [label, change, message] of [
  [
    "a changed retained log",
    (f: Record<string, Json | Json[] | string>) => {
      f["original-build.log"] = String(f["original-build.log"]) + "x";
    },
    /Receipt file differs/,
  ],
  [
    "another run's result",
    (f: Record<string, Json | Json[] | string>) => {
      (f["RESULT.json"] as Json).run = "47220774378";
    },
    /Run identity differs/,
  ],
  [
    "a window that skips the reserve",
    (f: Record<string, Json | Json[] | string>) => {
      const window = f["WINDOW.json"] as Json;
      window.windowEndEpoch = window.jobDeadlineEpoch;
    },
    /Window arithmetic/,
  ],
  [
    "a resolution that did not reproduce the lock",
    (f: Record<string, Json | Json[] | string>) => {
      (f["CARGO-RESOLUTION.json"] as Json).matchesReconstruction = false;
    },
    /Cargo resolution differs/,
  ],
  [
    "a WASI notice that differs from its input",
    (f: Record<string, Json | Json[] | string>) => {
      ((f["NOTICES.json"] as Json).retained as Json[])[0]!.matchesRetained =
        false;
    },
    /WASI notice bodies differ/,
  ],
  [
    "a phase summary that disagrees with its receipt",
    (f: Record<string, Json | Json[] | string>) => {
      (f["original-build.json"] as Json).outcome = "exited-zero";
    },
    /Phase summary differs/,
  ],
] as const) {
  test(`the evidence verifier refuses ${label}`, posix, () => {
    const files = artifact();
    change(files);
    const result = verify(files);
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, message);
  });
}
