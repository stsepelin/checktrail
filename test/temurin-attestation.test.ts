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
const verifier = path.join(
  root,
  "scripts/producer-qualification/temurin-attestation.py",
);
const record = path.join(
  root,
  "scripts/producer-qualification/temurin-publisher-attestation.v1.json",
);

test(
  "Temurin consumed-binary join refuses overclaims, other keys, tampered pins and early joins on synthetic data",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/temurin-attestation-cases.py"),
        path.join(root, "scripts/producer-qualification"),
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 76 tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);

test(
  "Committed Temurin record keeps the source-built classification and is bound to the records it reuses",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        verifier,
        "check-record",
        record,
        "--repository",
        root,
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    const summary = JSON.parse(result.stdout) as Record<string, unknown>;
    assert.equal(summary.repositoryCrossCheck, true);
    assert.equal(summary.archivesSigned, 3);
    assert.equal(summary.consumedBinaryEdgesJoined, true);
    assert.equal(summary.unresolved, 0);
    const value = JSON.parse(await readFile(record, "utf8")) as Record<
      string,
      unknown
    >;
    assert.equal(value.classification, "source-built");
    assert.equal(value.consumedBinaryJoin, "publisher-signature");
    assert.equal(value.publisherAttestedClassificationClaimed, false);
    assert.equal(value.newSourceBuildClaimed, false);
    assert.equal(value.gateAComplete, false);
  },
);

test(
  "Temurin attestation operator steps refuse to run without explicit operator trust",
  { skip: process.platform === "win32" },
  async () => {
    await assert.rejects(
      exec(
        "python3",
        ["-I", "-S", "-B", verifier, "acquire", "--output", "/nonexistent"],
        { cwd: root, timeout: 10000 },
      ),
      (error: { code?: number; stderr?: string }) =>
        error.code === 2 &&
        /need --operator-trust-execution/u.test(error.stderr ?? ""),
    );
  },
);
