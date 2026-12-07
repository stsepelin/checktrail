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
  "scripts/producer-qualification/dotnet-sdk10-attestation.py",
);
const record = path.join(
  root,
  "scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json",
);

test(
  ".NET SDK 10 attestation refuses overclaimed signatures, changed keys, tampered pins and early closure on synthetic data",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/dotnet-sdk10-attestation-cases.py"),
        path.join(root, "scripts/producer-qualification"),
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 395 tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);

test(
  "Committed .NET SDK 10 attestation record closes A05 under the ledger's A02 state and is bound to the records it reuses",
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
    assert.equal(summary.a05Closed, true);
    assert.equal(summary.binaryStatus, "verified");
    assert.equal(summary.repositoryCrossCheck, true);
    assert.equal(summary.unresolved, 0);
    const value = JSON.parse(await readFile(record, "utf8")) as Record<
      string,
      unknown
    >;
    assert.equal(value.classification, "publisher-attested");
    assert.equal(value.classificationAttained, true);
    assert.deepEqual(value.unresolvedInputs, []);
    assert.deepEqual(
      (value.requirements as Record<string, unknown>).a02DependencyClosed,
      {
        state: "verified",
        evidence: {
          document: "docs/GATE-A-CLOSURE-PLAN.md",
          ledgerRow: "A02",
          state: "Closed",
          reconciliation: {
            document: "docs/GATE-A-A02-RECONCILIATION.md",
            row: "N8",
            producer: "SDK 10.0.401",
            cites:
              "scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json",
          },
        },
      },
    );
    assert.equal(value.sourceBuildClaimed, false);
    assert.equal(value.gateAComplete, false);
    assert.deepEqual(value.publisherAttestations, []);
  },
);

test(
  ".NET SDK 10 attestation operator steps refuse to run without explicit operator trust",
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
