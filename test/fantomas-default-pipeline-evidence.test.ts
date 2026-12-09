import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const directory = path.join(root, "scripts/producer-qualification");
const script = path.join(directory, "fantomas-default-pipeline-evidence.py");
const cases = path.join(
  root,
  "test/fantomas-default-pipeline-evidence-cases.py",
);
const record = path.join(
  root,
  "docs/measurements/fantomas-default-pipeline-2026-12-07.json",
);
const head = (JSON.parse(readFileSync(record, "utf8")) as { head: string })
  .head;
// Shallow CI clones lack the run's head, so the carrier cannot be bound there.
// A complete clone must hold it: there a missing head is a failure, not a skip.
const headPresent =
  spawnSync("git", ["-C", root, "cat-file", "-e", head + "^{commit}"], {
    stdio: "ignore",
  }).status === 0;
const shallow =
  spawnSync("git", ["-C", root, "rev-parse", "--is-shallow-repository"], {
    encoding: "utf8",
  }).stdout.trim() === "true";
const posix = process.platform !== "win32";

function python(args: string[]) {
  return spawnSync("python3", ["-I", "-S", "-B", ...args], {
    cwd: root,
    encoding: "utf8",
    timeout: 120_000,
  });
}

function unittestPassed(
  result: ReturnType<typeof python>,
  minimum: number,
): void {
  const tail = result.stderr.slice(-4000);
  assert.equal(result.status, 0, tail);
  const ran = /\nRan ([0-9]+) tests? in /u.exec(result.stderr);
  assert.ok(ran && Number(ran[1]) >= minimum, tail);
  // unittest appends counts to OK for skips and expected failures. Test names are free text.
  assert.match(result.stderr, /\nOK\n?$/u);
}

test(
  "Committed Fantomas default-pipeline record is a source build whose outcomes agree with each other",
  { skip: !posix },
  () => {
    const result = python([script, "check-record", record]);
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
  },
);

test(
  "Fantomas default-pipeline record is bound to the carrier committed at its run head",
  {
    skip: !posix
      ? true
      : shallow && !headPresent
        ? "the run's head commit is not in this shallow clone"
        : false,
  },
  () => {
    const result = python([
      script,
      "check-record",
      record,
      "--repository",
      root,
    ]);
    assert.equal(result.status, 0, result.stderr);
    const summary = JSON.parse(result.stdout) as Record<string, unknown>;
    assert.deepEqual(summary.repositoryCrossCheck, { carrierBound: true });
    unittestPassed(
      python([cases, directory, record, root, "-v", "RepositoryHead"]),
      3,
    );
  },
);

test(
  "Fantomas default-pipeline evidence refuses overclaims, disagreeing outcomes and unattributed packages",
  { skip: !posix },
  () => {
    unittestPassed(
      python([
        cases,
        directory,
        record,
        root,
        "-v",
        "Record",
        "Readers",
        "Classification",
        "Derive",
        "RepositoryLicense",
      ]),
      27,
    );
  },
);
