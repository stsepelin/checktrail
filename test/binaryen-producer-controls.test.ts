import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parse } from "yaml";

const repository = fileURLToPath(new URL("../../", import.meta.url));
const folder = path.join(repository, ".github/binaryen-producer");
const workflowPath = path.join(
  repository,
  ".github/workflows/native-binaryen132-producer.yml",
);
const modules = [
  "test_attempt_record.py",
  "test_controller.py",
  "test_lifecycle.py",
  "test_lifecycle_regression.py",
  "test_notice_record.py",
  "test_remote_intake.py",
];

const digest = (text: string) =>
  createHash("sha256").update(text).digest("hex");

type Step = {
  env?: Record<string, string>;
  id?: string;
  name?: string;
  uses?: string;
  run?: string;
  if?: string;
  "timeout-minutes"?: number;
};
type Workflow = {
  on: Record<string, unknown>;
  permissions: Record<string, string>;
  jobs: Record<
    string,
    { "runs-on": string; "timeout-minutes": number; steps: Step[] }
  >;
};

function budget(source: string) {
  const match = /^BUDGET=\{([^}]*)\}/mu.exec(source);
  assert.ok(match, "controller declares BUDGET");
  const entries = [...match[1]!.matchAll(/'([A-Za-z]+)':([0-9]+)/gu)].map(
    ([, key, value]) => [key!, Number(value)] as const,
  );
  assert.equal(entries.length, 6, "every BUDGET entry is a literal");
  return Object.fromEntries(entries);
}

function verifyBudget(workflow: Workflow, declared: Record<string, number>) {
  assert.deepEqual(Object.keys(workflow.on), ["workflow_dispatch"]);
  assert.deepEqual(Object.keys(workflow.jobs), ["producer"]);
  const job = workflow.jobs.producer!;
  assert.equal(job["timeout-minutes"] * 60, declared.jobSeconds);
  const steps = job.steps;
  for (const step of steps)
    assert.ok(
      Number.isInteger(step["timeout-minutes"]) && step["timeout-minutes"]! > 0,
      `${step.name ?? step.uses} declares its own limit`,
    );
  const observe = steps.findIndex(
    (step) => step.run?.includes("'observe'") ?? false,
  );
  assert.ok(observe > 0, "one observation step");
  const minutes = (rows: Step[]) =>
    rows.reduce((sum, step) => sum + step["timeout-minutes"]!, 0);
  const preparation = steps.slice(0, observe);
  const finalization = steps.slice(observe + 1);
  assert.ok(preparation.every((step) => step.if === undefined));
  // Finalization runs after a build failure, but a root finalizer runs only
  // once the helper cohort it imports was bound to the dispatched commit.
  const trusted = "always() && steps.bind.outcome == 'success'";
  assert.equal(steps.filter((step) => step.id === "bind").length, 1);
  assert.ok(steps.findIndex((step) => step.id === "bind") < observe);
  for (const step of finalization)
    assert.equal(
      step.if,
      step.run?.includes("sudo") ? trusted : "always()",
      step.name ?? step.uses,
    );
  assert.equal(minutes(preparation) * 60, declared.preparationStepSeconds);
  assert.equal(
    steps[observe]!["timeout-minutes"]! * 60,
    declared.observeStepSeconds,
  );
  assert.equal(minutes(finalization) * 60, declared.finalizationReserveSeconds);
  assert.ok(minutes(steps) * 60 <= declared.jobSeconds!);
}

const controller = readFileSync(path.join(folder, "controller.py"), "utf8");
const workflowText = readFileSync(workflowPath, "utf8");
const workflow = parse(workflowText) as Workflow;

test("Binaryen producer is manual, read-only and on its selected runner", () => {
  assert.deepEqual(workflow.permissions, { contents: "read" });
  assert.equal(workflow.jobs.producer!["runs-on"], "macos-15");
  assert.ok(!/\bpull_request|\bpush\b|\bschedule\b/u.test(workflowText));
});

test("Binaryen producer step limits equal the controller's five-hour budget", () => {
  const declared = budget(controller);
  verifyBudget(workflow, declared);
  assert.equal(declared.jobSeconds, 5 * 3600);
  assert.ok(declared.controllerWindowSeconds! < declared.observeStepSeconds!);
  for (const [label, change] of [
    [
      "longer job",
      (w: Workflow) => (w.jobs.producer!["timeout-minutes"] = 355),
    ],
    [
      "longer observation",
      (w: Workflow) =>
        (w.jobs.producer!.steps.find((s) => s.run?.includes("'observe'"))![
          "timeout-minutes"
        ] = 285),
    ],
    [
      "unbounded step",
      (w: Workflow) => delete w.jobs.producer!.steps[1]!["timeout-minutes"],
    ],
    [
      "conditional finalization",
      (w: Workflow) => delete w.jobs.producer!.steps.at(-2)!.if,
    ],
    [
      "root finalizer after a failed binding",
      (w: Workflow) => (w.jobs.producer!.steps.at(-1)!.if = "always()"),
    ],
    [
      "unbound trust step",
      (w: Workflow) => delete w.jobs.producer!.steps[1]!.id,
    ],
    [
      "automatic trigger",
      (w: Workflow) => (w.on = { ...w.on, push: { branches: ["main"] } }),
    ],
  ] as const) {
    const changed = structuredClone(workflow);
    change(changed);
    assert.throws(() => verifyBudget(changed, declared), Error, label);
  }
  assert.throws(
    () => verifyBudget(workflow, { ...declared, observeStepSeconds: 14880 }),
    Error,
    "a controller declaration the workflow does not match",
  );
});

test("Binaryen privileged steps import only the root-owned copy of the bound helpers", () => {
  const steps = workflow.jobs.producer!.steps;
  const bind = steps.find((step) => step.id === "bind")!;
  assert.ok(bind.run!.includes("checktrail-binaryen-controller-"));
  assert.ok(
    bind.run!.includes("hashlib.sha256(body).hexdigest()==expected[name]"),
  );
  const privileged = steps.filter(
    (step) =>
      step !== bind &&
      step.run?.includes("sudo") &&
      step.run.includes("controller.py"),
  );
  assert.equal(privileged.length, 3);
  for (const step of privileged) {
    assert.ok(
      step.run!.includes(
        "root=pathlib.Path('/private/tmp/checktrail-binaryen-controller-'",
      ),
      step.name,
    );
    assert.ok(
      !step.run!.includes("pathlib.Path(os.environ['GITHUB_WORKSPACE'])"),
      step.name,
    );
  }
});

test("Binaryen job token reaches the source intake step alone", () => {
  const steps = workflow.jobs.producer!.steps;
  const carrying = steps.filter((step) =>
    JSON.stringify(step).includes("github.token"),
  );
  assert.equal(carrying.length, 1);
  assert.equal(
    carrying[0]!.name,
    "Acquire exact official source inputs as inert data",
  );
  assert.deepEqual(carrying[0]!.env, {
    CHECKTRAIL_GITHUB_API_TOKEN: "${{ github.token }}",
  });
  assert.ok(!workflowText.includes("secrets."));
  assert.deepEqual(workflow.permissions, { contents: "read" });
});

test("Binaryen producer uploads a native capture only after staging accepted it", () => {
  const steps = workflow.jobs.producer!.steps;
  const exporting = steps.filter((step) =>
    step.run?.includes("BINARYEN_CAPTURE_DIR="),
  );
  assert.equal(exporting.length, 1);
  assert.ok(exporting[0]!.run!.includes("'stage-capture'"));
  assert.match(exporting[0]!.run!, /if code==0 and os\.path\.isdir\(/u);
  const upload = steps.findIndex((step) =>
    step.uses?.startsWith("actions/upload-artifact@"),
  );
  assert.ok(steps.indexOf(exporting[0]!) < upload);
});

test("Binaryen producer binds exactly its first-party cohort and runs every control", () => {
  const files = readdirSync(folder, { withFileTypes: true })
    .filter((entry) => !entry.isDirectory())
    .map((entry) => entry.name)
    .sort();
  const required = /required=\{([^}]*)\}/u.exec(workflowText);
  assert.ok(required);
  assert.deepEqual(
    [...required[1]!.matchAll(/'([^']+)'/gu)].map(([, name]) => name).sort(),
    files,
  );
  assert.deepEqual(
    files.filter((name) => name.startsWith("test_")),
    modules,
  );
  const loop = /for module in ([a-z_. ]+); do\n/u.exec(workflowText);
  assert.ok(loop, "the controls step iterates its modules");
  assert.deepEqual(loop[1]!.split(" "), modules);
  assert.ok(
    workflowText.includes(
      '/usr/bin/python3 -I -S -B "$SCRIPT_ROOT/$module" 2>&1',
    ),
  );
  assert.ok(workflowText.includes("ran no tests or skipped some"));
});

test("Binaryen and Tree-sitter controllers keep one process-lifecycle implementation", () => {
  const sibling = readFileSync(
    path.join(
      repository,
      ".github/treesitter027-producer/reused-native-v5/controller.py",
    ),
    "utf8",
  );
  const block = (source: string, from: string, to: string) => {
    const start = source.indexOf(from);
    const end = source.indexOf(to, start);
    assert.ok(start >= 0 && end > start, `${from} .. ${to}`);
    return source.slice(start, end);
  };
  for (const [from, to] of [
    ["def owned_group_frame(", "def capture_control_query("],
    ["def capture_control_query(", "def deny_only_sudo_policy("],
    ["def deny_only_sudo_policy(", "def quick("],
    ["class Native:", "def build_environment("],
  ] as const)
    assert.equal(
      digest(block(controller, from, to)),
      digest(block(sibling, from, to)),
      from,
    );
});

test(
  "Binaryen selected macOS producer controls pass without upstream execution",
  {
    skip:
      process.platform !== "darwin"
        ? "Selected native producer is macOS-only"
        : false,
  },
  () => {
    for (const module of modules) {
      const result = spawnSync(
        "/usr/bin/python3",
        ["-I", "-S", "-B", path.join(folder, module)],
        {
          cwd: repository,
          encoding: "utf8",
          timeout: 180_000,
          maxBuffer: 4 * 1024 * 1024,
        },
      );
      const output = result.stdout + result.stderr;
      assert.equal(
        result.error,
        undefined,
        `${module}: ${String(result.error)}`,
      );
      assert.equal(result.signal, null, `${module}: ${output}`);
      assert.equal(result.status, 0, `${module}: ${output}`);
      assert.match(output, /\nRan [1-9][0-9]* tests? in /u, module);
      assert.match(
        output,
        /\nOK\s*$/u,
        `${module}: failures or skips\n${output}`,
      );
    }
  },
);
