import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { parse } from "yaml";
import { scala2Artifacts } from "../src/scala2-artifacts.js";

const repository = fileURLToPath(new URL("../../", import.meta.url));
const folder = path.join(repository, ".github/jvm-a09-producer");
const workflowPath = path.join(
  repository,
  ".github/workflows/upstream-jvm-a09.yml",
);
const identities = path.join(
  repository,
  "docs/measurements/artifact-identities-2026-10-21",
);
const read = (file: string) => readFileSync(file);
const json = <T>(file: string) => JSON.parse(read(file).toString("utf8")) as T;
const sha256 = (bytes: Buffer) =>
  createHash("sha256").update(bytes).digest("hex");

type Output = {
  path: string;
  target?: string;
  publishedBytes?: number;
  publishedSha256: string;
  required: boolean;
};
type Producer = {
  source: { commit: string; tree: string };
  outputs: Output[];
  stages: {
    name: string;
    copy: string;
    cwd: string;
    argv: string[];
    required: boolean;
  }[];
  captureGlobs: string[];
  headers?: { path: string; bytes: number; sha256: string }[];
  images?: { variable: string; reference: string; targets: string[] }[];
};
type Profiles = {
  budget: {
    jobTimeoutMinutes: number;
    observeStepTimeoutMinutes: number;
    finalizationReserveJustification: Record<string, number>;
  };
  publisherKey: { file: string; primaryFingerprint: string };
  producers: Record<string, Producer>;
};
type Step = {
  name?: string;
  uses?: string;
  run?: string;
  if?: string;
  "timeout-minutes"?: number;
};
type Workflow = {
  on: Record<string, { inputs?: Record<string, { options?: string[] }> }>;
  permissions: Record<string, string>;
  jobs: Record<
    string,
    { "runs-on": string; "timeout-minutes": number; steps: Step[] }
  >;
};

const profiles = json<Profiles>(path.join(folder, "profiles.json"));
const workflowText = read(workflowPath).toString("utf8");
const workflow = parse(workflowText) as Workflow;

test("A09 JVM carrier installs only its hash-pinned first-party cohort", () => {
  const manifest = read(path.join(folder, "COHORT.json"));
  const rows = JSON.parse(manifest.toString("utf8")) as {
    file: string;
    bytes: number;
    sha256: string;
  }[];
  const files = readdirSync(folder, { recursive: true, withFileTypes: true })
    .filter((entry) => !entry.isDirectory())
    .map((entry) =>
      path
        .relative(folder, path.join(entry.parentPath, entry.name))
        .split(path.sep)
        .join("/"),
    )
    .sort();
  assert.deepEqual(
    files,
    [...rows.map((row) => row.file), "COHORT.json"].sort(),
  );
  for (const row of rows) {
    const bytes = read(path.join(folder, row.file));
    assert.equal(bytes.length, row.bytes, row.file);
    assert.equal(sha256(bytes), row.sha256, row.file);
  }
  const pins = [
    ...workflowText.matchAll(/EXPECTED_COHORT_SHA256 = '([0-9a-f]{64})'/gu),
  ];
  assert.equal(pins.length, 1);
  assert.equal(pins[0]![1], sha256(manifest));
  const check = spawnSync(
    "python3",
    [
      "-I",
      path.join(repository, "scripts/producer-qualification/jvm-a09-cohort.py"),
      repository,
      "--check",
    ],
    { encoding: "utf8", timeout: 60_000 },
  );
  assert.equal(check.status, 0, check.stdout + check.stderr);
});

test("A09 JVM carrier reuses the owned-lifecycle primitives byte for byte", () => {
  assert.deepEqual(
    read(path.join(folder, "reused/common.py")),
    read(
      path.join(
        repository,
        ".github/treesitter027-producer/reused-sdk-crypto/common.py",
      ),
    ),
  );
  const record = json<{ key: { file: { sha256: string } } }>(
    path.join(
      repository,
      "scripts/producer-qualification/temurin-publisher-attestation.v1.json",
    ),
  );
  assert.equal(
    sha256(read(path.join(folder, profiles.publisherKey.file))),
    record.key.file.sha256,
  );
});

test("A09 JVM carrier pins agree with the retained artifact and source records", () => {
  const inventory = json<{
    sourceCommits: Record<string, string>;
    jline: {
      nativeMembers: { member: string; bytes: number; sha256: string }[];
    };
  }>(path.join(identities, "scala-component-inventory.json"));
  const bindings = json<{
    jlineSource: { sourceCommit: string; gitTree: string };
    declaredJniHeaders: {
      headers: { sourcePath: string; bytes: number; sha256: string }[];
    };
    declaredContainerDigestVariables: { name: string; sha256: string }[];
  }>(path.join(identities, "jline-native-source-bindings.json"));
  const native = profiles.producers["jline-native"]!;
  assert.deepEqual(
    native.outputs
      .map((row) => [
        row.path.replace("native/src/main/resources/", ""),
        row.publishedBytes,
        row.publishedSha256,
      ])
      .sort(),
    inventory.jline.nativeMembers
      .map((row) => [row.member, row.bytes, row.sha256])
      .sort(),
  );
  assert.deepEqual(
    native.headers!.map((row) => [row.bytes, row.sha256]),
    bindings.declaredJniHeaders.headers.map((row) => [row.bytes, row.sha256]),
  );
  assert.deepEqual(
    native
      .images!.map((row) => [row.variable, row.reference.split("@sha256:")[1]])
      .sort(),
    bindings.declaredContainerDigestVariables
      .map((row) => [row.name, row.sha256])
      .sort(),
  );
  for (const name of ["jline", "jline-native"]) {
    assert.equal(
      profiles.producers[name]!.source.commit,
      bindings.jlineSource.sourceCommit,
    );
    assert.equal(
      profiles.producers[name]!.source.tree,
      bindings.jlineSource.gitTree,
    );
  }
  assert.equal(
    profiles.producers.scala!.source.commit,
    inventory.sourceCommits.scala,
  );
  const scala2 = read(
    path.join(repository, "src/scala2-artifacts.ts"),
  ).toString("utf8");
  for (const row of [
    ...profiles.producers.scala!.outputs,
    profiles.producers.jline!.outputs[0]!,
  ]) {
    assert.ok(
      scala2.includes(`"${row.publishedSha256}"`) &&
        scala2.includes(`bytes: ${row.publishedBytes},`),
      row.path,
    );
  }
  const asm = read(path.join(identities, "scala-component-inventory.json"));
  for (const row of profiles.producers["scala-asm"]!.outputs)
    assert.ok(asm.includes(row.publishedSha256), row.path);
});

test("Scala distribution runs exactly the original ZIP packaging task", () => {
  const dist = profiles.producers["scala-dist"]!;
  assert.deepEqual(dist.stages, [
    {
      name: "original-universal-package",
      copy: "fresh",
      cwd: ".",
      argv: ["sbt", "-batch", "Universal / packageBin"],
      required: true,
    },
  ]);
  const [output] = dist.outputs;
  assert.equal(dist.outputs.length, 1);
  assert.equal(output!.path, "target/universal/scala-2.13.18.zip");
  assert.equal(output!.publishedBytes, scala2Artifacts.archiveBytes);
  assert.equal(output!.publishedSha256, scala2Artifacts.archiveSha256);
  assert.equal(output!.required, true);
  assert.deepEqual(dist.captureGlobs, []);
});

test("A09 JVM workflow is a manual budget-aligned single job", () => {
  assert.deepEqual(Object.keys(workflow.on), ["workflow_dispatch"]);
  assert.deepEqual(
    workflow.on.workflow_dispatch!.inputs!.producer!.options,
    Object.keys(profiles.producers),
  );
  assert.deepEqual(workflow.permissions, { contents: "read" });
  const job = workflow.jobs.producer!;
  assert.equal(job["runs-on"], "ubuntu-24.04");
  assert.equal(job["timeout-minutes"], profiles.budget.jobTimeoutMinutes);
  const named = (prefix: string) =>
    job.steps.find((step) => step.name?.startsWith(prefix))!;
  assert.equal(
    named("Observe the original recipe")["timeout-minutes"],
    profiles.budget.observeStepTimeoutMinutes,
  );
  const reserve = profiles.budget.finalizationReserveJustification;
  assert.equal(
    named("Index outputs")["timeout-minutes"]! * 60,
    reserve.finalizeStepSeconds,
  );
  assert.equal(
    named("Remove the build user")["timeout-minutes"]! * 60,
    reserve.cleanupStepSeconds,
  );
  const upload = job.steps.find((step) =>
    step.uses?.startsWith("actions/upload-artifact@"),
  )!;
  assert.equal(upload["timeout-minutes"]! * 60, reserve.uploadStepSeconds);
  const order = job.steps.map((step) => step.name ?? step.uses);
  assert.ok(
    order.indexOf(named("Remove the build user").name) <
      order.indexOf(upload.uses),
    "cleanup writes its receipt into the capture before upload",
  );
  for (const step of [
    named("Index outputs"),
    named("Remove the build user"),
    upload,
  ])
    assert.equal(step.if, "always()");
  assert.equal(job.steps[0]!.name, "Record the budget start");
});

test(
  "A09 JVM carrier synthetic controls run without upstream code",
  { skip: process.platform === "win32" ? "POSIX process groups" : false },
  () => {
    const result = spawnSync(
      "python3",
      ["-I", "-S", "-B", path.join(folder, "test_controller.py")],
      { encoding: "utf8", timeout: 180_000, maxBuffer: 4 * 1024 * 1024 },
    );
    const output = result.stdout + result.stderr;
    assert.equal(result.status, 0, output);
    assert.match(output, /\nRan 105 tests in /u);
    assert.match(output, /\nOK\s*$/u);
  },
);
