import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath, URL } from "node:url";
import { promisify } from "node:util";
import { parse } from "yaml";

const exec = promisify(execFile);
const root = fileURLToPath(new URL("../../", import.meta.url));
const folder = path.join(root, ".github/fantomas-producer");
const selection = path.join(
  root,
  "scripts/producer-qualification/fantomas-sdk11-selection.py",
);
const record = path.join(
  root,
  "scripts/producer-qualification/fantomas-sdk11-selection.v1.json",
);

type Step = {
  name?: string;
  uses?: string;
  run?: string;
  if?: string;
  shell?: string;
  with?: Record<string, unknown>;
  "timeout-minutes": number;
};
type Profile = {
  runner: string;
  fantomas: { repository: string; commit: string };
  sdk: { version: string };
  budget: {
    jobTimeoutMinutes: number;
    preparationStepMinutes: Record<string, number>;
    runStepMinutes: number;
    finalizationStepMinutes: Record<string, number>;
    jobOverheadMinutes: number;
  };
  phases: { name: string; kind: string; argv: string[] }[];
};

async function carrier() {
  const workflow = parse(
    await readFile(
      path.join(root, ".github/workflows/fantomas-default-pipeline.yml"),
      "utf8",
    ),
  ) as {
    on: Record<string, unknown>;
    permissions: Record<string, string>;
    jobs: Record<
      string,
      { "runs-on": string; "timeout-minutes": number; steps: Step[] }
    >;
  };
  const profile = JSON.parse(
    await readFile(path.join(folder, "profile.json"), "utf8"),
  ) as Profile;
  return { workflow, profile };
}

function stepMinutes(steps: Step[]) {
  const named = (fragment: string) => {
    const found = steps.filter(
      (step) =>
        (step.run ?? "").includes(fragment) ||
        (step.uses ?? "").includes(fragment),
    );
    assert.equal(found.length, 1, fragment);
    return found[0]!;
  };
  return {
    checkout: steps[0]!["timeout-minutes"],
    sourceCheckout: steps[1]!["timeout-minutes"],
    controls: named("test_controller.py")["timeout-minutes"],
    prepare: named("controller.py prepare")["timeout-minutes"],
    run: named("controller.py run")["timeout-minutes"],
    capture: named("controller.py capture")["timeout-minutes"],
    upload: named("actions/upload-artifact@")["timeout-minutes"],
    cleanup: named("controller.py cleanup")["timeout-minutes"],
  };
}

test("Fantomas carrier is a manual Windows release-runner job inside the five-hour budget its profile declares", async () => {
  const { workflow, profile } = await carrier();
  assert.deepEqual(Object.keys(workflow.on), ["workflow_dispatch"]);
  assert.deepEqual(workflow.permissions, { contents: "read" });
  assert.deepEqual(Object.keys(workflow.jobs), ["producer"]);
  const job = workflow.jobs.producer!;
  assert.equal(job["runs-on"], "windows-2025");
  assert.equal(job["runs-on"], profile.runner);
  assert.equal(job["timeout-minutes"], profile.budget.jobTimeoutMinutes);
  assert.ok(job["timeout-minutes"] <= 300);
  const minutes = stepMinutes(job.steps);
  assert.deepEqual(
    {
      checkout: minutes.checkout,
      sourceCheckout: minutes.sourceCheckout,
      controls: minutes.controls,
      prepare: minutes.prepare,
    },
    profile.budget.preparationStepMinutes,
  );
  assert.equal(minutes.run, profile.budget.runStepMinutes);
  assert.deepEqual(
    {
      capture: minutes.capture,
      upload: minutes.upload,
      cleanup: minutes.cleanup,
    },
    profile.budget.finalizationStepMinutes,
  );
  const total =
    Object.values(minutes).reduce((sum, value) => sum + value, 0) +
    profile.budget.jobOverheadMinutes;
  assert.ok(total <= job["timeout-minutes"], String(total));
  assert.equal(job.steps.length, 8);
  for (const step of job.steps.slice(5))
    assert.equal(step.if, "always()", step.name ?? step.uses);
  for (const step of job.steps.slice(0, 5))
    assert.equal(step.if, undefined, step.name ?? step.uses);
});

test("Fantomas carrier checks out the pinned release commit without credentials and grants execution only in its own steps", async () => {
  const { workflow, profile } = await carrier();
  const steps = workflow.jobs.producer!.steps;
  assert.deepEqual(steps[1]!.with, {
    repository: profile.fantomas.repository,
    ref: profile.fantomas.commit,
    path: "fantomas",
    "persist-credentials": false,
    "fetch-depth": 1,
  });
  assert.equal(steps[0]!.with?.["persist-credentials"], false);
  // The generated documents are dot-files; upload-artifact drops them unless told otherwise.
  const upload = steps.find((step) =>
    (step.uses ?? "").startsWith("actions/upload-artifact@"),
  )!;
  assert.equal(upload.with?.["include-hidden-files"], true);
  assert.equal(upload.with?.["if-no-files-found"], "error");
  for (const step of steps.filter((row) => row.uses))
    assert.match(step.uses!, /@[0-9a-f]{40}$/u);
  const trusted = steps.filter((step) =>
    (step.run ?? "").includes("--operator-trust-execution"),
  );
  assert.deepEqual(
    trusted.map((step) => step.run!.split(" ")[5]),
    ["prepare", "run"],
  );
  for (const step of steps.filter((row) => row.run))
    assert.match(step.run!, /^python -I -S -B checktrail\/\.github\//u);
  const text = JSON.stringify(workflow);
  assert.doesNotMatch(text, /secrets\.|NUGET_KEY|id-token|setup-dotnet/u);
  assert.deepEqual(
    profile.phases.map((phase) => [phase.name, phase.kind]),
    [
      ["init", "original"],
      ["default-pipeline", "original"],
      ["separate-pack", "separate-facet"],
      ["package-signatures", "observation"],
    ],
  );
  assert.deepEqual(profile.phases[1]!.argv, ["{dotnet}", "fsi", "build.fsx"]);
  for (const phase of profile.phases) {
    assert.doesNotMatch(phase.argv.join(" "), /-p Release\b/u);
    for (const token of phase.argv)
      assert.ok(!["push", "publish"].includes(token), token);
  }
});

test("Fantomas carrier binds exactly its controller files", async () => {
  const names = (await readdir(folder)).sort();
  assert.deepEqual(names, [
    "controller.py",
    "profile.json",
    "test_controller.py",
    "winjob.py",
  ]);
  const source = await readFile(path.join(folder, "controller.py"), "utf8");
  assert.match(
    source,
    /CONTROLLER_FILES = \('controller\.py', 'winjob\.py', 'profile\.json', 'test_controller\.py'\)/u,
  );
});

test(
  "Fantomas carrier controls keep failures, lingering processes and window exhaustion as distinct outcomes",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      ["-I", "-S", "-B", path.join(folder, "test_controller.py")],
      { cwd: root, timeout: 120000, maxBuffer: 1 << 20 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 64 tests/u);
    // The four Windows job controls and the junction cleanup control run on the carrier runner;
    // here they are skipped, never passed.
    assert.match(result.stderr, /\nOK \(skipped=5\)\s*$/u);
    assert.equal(
      result.stderr.match(/skipped 'Windows job objects exist only/gu)?.length,
      4,
    );
    assert.equal(
      result.stderr.match(
        /skipped 'directory junctions exist only on Windows'/gu,
      )?.length,
      1,
    );
  },
);

test(
  "Committed SDK 11 selection record verifies the publisher archive through CMS and binds the carrier",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        selection,
        "check-record",
        record,
        "--repository",
        root,
      ],
      { cwd: root, timeout: 60000, maxBuffer: 1 << 20 },
    );
    const summary = JSON.parse(result.stdout) as Record<string, unknown>;
    assert.equal(summary.a10Closed, false);
    assert.equal(summary.publisherArchiveCmsVerified, true);
    assert.deepEqual(summary.cmsVerifiedListings, [
      "releases.json",
      "release.json",
    ]);
    assert.equal(
      summary.sourceReleaseSignedCommit,
      "3551975be08744f0418857c5bed8ab1545c5dd47",
    );
    assert.deepEqual(summary.repositoryCrossCheck, {
      carrierProfileBound: true,
      bundledFSharpCoreIsPackageMember: true,
      retainedNoticesUnchanged: true,
      sourceBuildIsSignedCommit: true,
    });
  },
);

test(
  "SDK 11 selection checks refuse overclaims, drifted pins and unverified routes",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/fantomas-sdk11-selection-cases.py"),
        path.join(root, "scripts/producer-qualification"),
        record,
        root,
      ],
      { cwd: root, timeout: 60000, maxBuffer: 1 << 20 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran \d+ tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);
