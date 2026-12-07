import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const directory = path.join(root, "scripts/producer-qualification");
const record = path.join(
  root,
  "docs/measurements/fantomas-default-pipeline-2026-12-07.json",
);

test(
  "Committed Fantomas default-pipeline record is a source build bound to the carrier that ran it",
  { skip: process.platform === "win32" },
  () => {
    const result = spawnSync(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(directory, "fantomas-default-pipeline-evidence.py"),
        "check-record",
        record,
        "--repository",
        root,
      ],
      { cwd: root, encoding: "utf8", timeout: 60_000 },
    );
    assert.equal(result.status, 0, result.stderr);
    const summary = JSON.parse(result.stdout) as Record<string, unknown>;
    assert.equal(summary.classification, "source-built");
    assert.equal(summary.allStagesCompleted, true);
    assert.equal(summary.testsPassed, 4198);
    assert.equal(summary.testsFailed, 0);
    assert.equal(summary.initDownloadsReplayed, 91);
    assert.deepEqual(summary.generatedDocumentsMatched, [
      "Fantomas.Core",
      "Fantomas.FCS",
    ]);
    assert.equal(summary.a10Closed, false);
    assert.deepEqual(summary.repositoryCrossCheck, { carrierBound: true });
  },
);

test(
  "Fantomas default-pipeline record checks refuse overclaims and disagreeing outcomes",
  { skip: process.platform === "win32" },
  () => {
    const result = spawnSync(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/fantomas-default-pipeline-evidence-cases.py"),
        directory,
        record,
        root,
        "-v",
      ],
      { cwd: root, encoding: "utf8", timeout: 60_000 },
    );
    const tail = result.stderr.slice(-4000);
    assert.equal(result.status, 0, tail);
    const ran = /\nRan ([0-9]+) tests? in /u.exec(result.stderr);
    assert.ok(ran && Number(ran[1]) >= 19, tail);
    assert.match(result.stderr, /\nOK\n?$/u);
    assert.doesNotMatch(result.stderr, /skipped|expected failures/u);
  },
);
