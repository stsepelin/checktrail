import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { URL } from "node:url";
import { parse } from "yaml";

type Step = {
  name?: string;
  uses?: string;
  if?: string;
  run?: string;
  "timeout-minutes"?: number;
};
type Job = {
  if?: string;
  "runs-on": string;
  "timeout-minutes": number;
  steps: Step[];
};

const root = new URL("../../", import.meta.url);
test(
  "Rust macOS release notice joins accept original members and refuse altered inputs",
  {
    skip:
      process.platform === "win32" && "The retained Rust carrier uses POSIX",
  },
  () => {
    const result = spawnSync(
      "python3",
      ["-ISB", "test/rust-macos-release-joins-cases.py"],
      {
        cwd: root,
        encoding: "utf8",
        timeout: 60_000,
      },
    );
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stderr, /Ran 9 tests in [^\n]+\n\nOK\s*$/u);
  },
);
const text = await readFile(
  new URL(".github/workflows/native-rust198-producer.yml", root),
  "utf8",
);
const workflow = parse(text) as {
  on: Record<string, unknown>;
  permissions: Record<string, string>;
  jobs: Record<string, Job>;
};
const profile = JSON.parse(
  await readFile(new URL(".github/native-rust198/profile.json", root), "utf8"),
) as {
  budget: {
    jobSeconds: number;
    setupAllowanceSeconds: number;
    finalizationReserveSeconds: number;
    stopMarginSeconds: number;
    preparationLimitSeconds: number;
    finalizationStepMinutes: Record<string, number>;
  };
  bounds: { nativeSeconds: number; wholeSeconds: number };
};
const producer = workflow.jobs.producer!;
const budget = profile.budget;
const buildName =
  "Run the original configure, prepare and dist inside the budget window";

test("the Rust producer runs only on a manual dispatch with read-only contents", () => {
  assert.deepEqual(Object.keys(workflow.on), ["workflow_dispatch"]);
  assert.deepEqual(workflow.permissions, { contents: "read" });
  assert.deepEqual(Object.keys(workflow.jobs).sort(), [
    "producer",
    "xcode-notices",
  ]);
  for (const job of Object.values(workflow.jobs)) {
    assert.equal(job["runs-on"], "macos-15");
    assert.equal(
      job.if,
      "github.ref == 'refs/heads/main' && github.run_attempt == '1'",
    );
    for (const step of job.steps) {
      if (step.uses) assert.match(step.uses, /^[a-z-]+\/[a-z-]+@[0-9a-f]{40}$/);
      assert.equal(typeof step["timeout-minutes"], "number");
    }
  }
});

test("the producer job is the section 2a five-hour single job", () => {
  assert.equal(budget.jobSeconds, 5 * 3600);
  assert.equal(producer["timeout-minutes"] * 60, budget.jobSeconds);
  assert.equal(producer.steps[0]!.name, "Record the job's first-step clock");
});

test("the declared reserve is exactly the post-build step limits, all of which always run", () => {
  const names = producer.steps.map((step) => step.name ?? step.uses);
  const after = producer.steps.slice(names.indexOf(buildName) + 1);
  assert.deepEqual(
    after.map((step) => [step.name, step["timeout-minutes"]]),
    Object.entries(budget.finalizationStepMinutes),
  );
  for (const step of after) assert.equal(step.if, "always()");
  const minutes = after.reduce(
    (sum, step) => sum + step["timeout-minutes"]!,
    0,
  );
  assert.equal(minutes * 60, budget.finalizationReserveSeconds);
  assert.equal(
    profile.bounds.nativeSeconds,
    budget.jobSeconds -
      budget.setupAllowanceSeconds -
      budget.finalizationReserveSeconds -
      budget.stopMarginSeconds,
  );
});

test("preparation steps fit their declared limit and the build step outlasts the window", () => {
  const names = producer.steps.map((step) => step.name ?? step.uses);
  const before = producer.steps.slice(0, names.indexOf(buildName));
  const minutes = before.reduce(
    (sum, step) => sum + step["timeout-minutes"]!,
    0,
  );
  assert.ok(minutes * 60 <= budget.preparationLimitSeconds, String(minutes));
  const build = producer.steps[names.indexOf(buildName)]!;
  assert.ok(
    build["timeout-minutes"]! * 60 >=
      profile.bounds.nativeSeconds + budget.stopMarginSeconds,
  );
  assert.match(build.run!, /carrier\.py" build --job-clock/);
});

test("each installed controller cohort is pinned by its exact digest", async () => {
  for (const folder of ["native-rust198", "native-rust198-notices"]) {
    const body = await readFile(
      new URL(".github/" + folder + "/PUBLIC-COHORT.json", root),
    );
    const digest = createHash("sha256").update(body).digest("hex");
    assert.ok(text.includes("hexdigest()=='" + digest + "'"), folder);
  }
});

test("the notice job seals to the committed public recipient", async () => {
  const body = await readFile(
    new URL(".github/native-rust198-notices/recipient-public.json", root),
  );
  const digest = createHash("sha256").update(body).digest("hex");
  const pins = [...text.matchAll(/--recipient-sha256 ([0-9a-f]{64})/gu)].map(
    (match) => match[1],
  );
  assert.deepEqual(pins, [digest]);
});

test("the dist upload publishes hidden catalogue members too", () => {
  const upload = producer.steps.find(
    (step) => step.name === "Upload the original dist outputs",
  ) as Step & { with?: Record<string, unknown> };
  assert.equal(upload.with?.["include-hidden-files"], true);
});
