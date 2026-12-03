import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath, URL } from "node:url";
import { promisify } from "node:util";
const exec = promisify(execFile);
const root = fileURLToPath(new URL("../../", import.meta.url));
const checker = path.join(
  root,
  "scripts/producer-qualification/scala-font-attribution.py",
);
const record = path.join(
  root,
  "docs/measurements/scala-font-attribution-2026-12-03.json",
);

test(
  "Scala font attribution refuses broken containers and LZCOMP streams, unbound claims, overclaimed closure and changed notices on synthetic data",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/scala-font-attribution-cases.py"),
        path.join(root, "scripts/producer-qualification"),
      ],
      { cwd: root, timeout: 120000, maxBuffer: 65536 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 82 tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);

test(
  "Committed Scala font attribution record classifies all 27 members and binds the MTX EOT members only by their verbatim tables",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      ["-I", "-S", "-B", checker, "check-record", record, "--repository", root],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    const summary = JSON.parse(result.stdout) as {
      members: number;
      unbound: number;
      completeFontAttributionVerified: boolean;
      earlierRemainingCounts: Record<string, number>;
    };
    const value = JSON.parse(await readFile(record, "utf8")) as {
      partition: { mtxBlock1PartialBindings: string[] };
      completeNoticeClosureVerified: boolean;
      fontGenerationReproduced: boolean;
      gateAComplete: boolean;
    };
    assert.equal(summary.members, 27);
    assert.equal(summary.unbound, 0);
    assert.equal(summary.completeFontAttributionVerified, true);
    assert.deepEqual(summary.earlierRemainingCounts, {
      "attributed-embedded-notice": 6,
      "bound-derived-container": 7,
      "bound-exact-source": 3,
      "bound-primary-payload": 3,
      unbound: 0,
    });
    assert.equal(value.partition.mtxBlock1PartialBindings.length, 4);
    assert.equal(value.completeNoticeClosureVerified, false);
    assert.equal(value.fontGenerationReproduced, false);
    assert.equal(value.gateAComplete, false);
  },
);
