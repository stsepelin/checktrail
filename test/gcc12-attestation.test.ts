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
  "scripts/producer-qualification/gcc12-attestation.py",
);
const record = path.join(
  root,
  "scripts/producer-qualification/gcc12-publisher-attestation.v1.json",
);

test(
  "GCC 12 attestation refuses broken signatures, stanzas, keyrings, tarballs and replaced files on synthetic data",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/gcc12-attestation-cases.py"),
        path.join(root, "scripts/producer-qualification"),
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 159 tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);

test(
  "Committed GCC 12 attestation record is internally consistent and bound to the records it reuses",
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
    assert.equal(summary.a04Closed, false);
    assert.equal(summary.repositoryCrossCheck, true);
    assert.ok((summary.unresolved as number) > 0);
    const value = JSON.parse(await readFile(record, "utf8")) as Record<
      string,
      unknown
    >;
    assert.equal(value.classification, "publisher-attested");
    assert.equal(value.sourceBuildClaimed, false);
    assert.equal(value.gateAComplete, false);
    assert.deepEqual(value.publisherAttestations, []);
    const traces = value.consumerTraces as { consumer: string }[];
    const hasU14 = traces.some(
      ({ consumer }) => consumer === "glibc-2.36-9+deb12u14-debian-build",
    );
    assert.equal(
      summary.u14OriginalReceiptCheck,
      hasU14 ? "unavailable" : "not-applicable",
    );
    const receipt = "nonexistent-u14-receipt-137";
    for (const [options, reason] of [
      [[], /requires --repository/u],
      [
        ["--repository", root],
        hasU14 ? /No such file/u : /requires a u14 trace/u,
      ],
    ] as const) {
      await assert.rejects(
        exec(
          "python3",
          [
            "-I",
            "-S",
            "-B",
            verifier,
            "check-record",
            record,
            "--u14-original-receipt",
            receipt,
            ...options,
          ],
          { cwd: root, timeout: 10000 },
        ),
        (error: { code?: number; stderr?: string }) =>
          error.code === 2 && reason.test(error.stderr ?? ""),
      );
    }
  },
);

test(
  "GCC 12 attestation operator steps refuse to run without explicit operator trust",
  { skip: process.platform === "win32" },
  async () => {
    await assert.rejects(
      exec(
        "python3",
        [
          "-I",
          "-S",
          "-B",
          verifier,
          "acquire",
          "--image-archive",
          "/nonexistent",
          "--output",
          "/nonexistent",
        ],
        { cwd: root, timeout: 10000 },
      ),
      (error: { code?: number; stderr?: string }) =>
        error.code === 2 &&
        /need --operator-trust-execution/u.test(error.stderr ?? ""),
    );
  },
);
