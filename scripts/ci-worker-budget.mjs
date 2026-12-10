import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { parse } from "yaml";
import { workflowJobNames } from "./ci-impact.mjs";

const ordinaryRun =
  "!(github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository && startsWith(github.head_ref, 'agent/ct-gate-a-') || github.event_name == 'push' && github.ref == 'refs/heads/main')";

// actionlint 1.7.12 cannot validate concurrency.queue. Verify its one supported
// use here before the matrix expands, including the group used by every row.
export function validateWorkerBudget(workflow) {
  assert.deepEqual(
    workflow.concurrency,
    {
      group:
        "${{ " +
        ordinaryRun +
        " && format('{0}-{1}-{2}', github.workflow, github.event_name, github.event.pull_request.number || github.ref) || 'checktrail-gate-a-verify-admission' }}",
      "cancel-in-progress":
        "${{ " +
        ordinaryRun +
        " && (github.event_name == 'pull_request' || github.ref_type == 'branch') }}",
      queue: "${{ " + ordinaryRun + " && 'single' || 'max' }}",
    },
    "Unexpected Verify run admission",
  );
  assert.equal(
    workflow.jobs["ci-plan"].outputs.ordinary,
    "${{ " + ordinaryRun + " && 'yes' || 'no' }}",
    "Verify worker budget routing changed",
  );
  const groupSizes = new Map();
  const groups = new Set(),
    macGroups = new Set();
  for (const [id, job] of Object.entries(workflow.jobs)) {
    const queue = job.concurrency;
    assert.ok(
      queue && queue.queue === "max",
      id + " must keep pending workers",
    );
    assert.deepEqual(
      Object.keys(queue).sort(),
      ["group", "queue"],
      id + " unexpected concurrency key",
    );
    const needs = Array.isArray(job.needs) ? job.needs : [job.needs];
    if (id !== "ci-plan")
      assert.ok(
        needs.includes("ci-plan"),
        id + " must depend on the worker budget output",
      );
    const axes = job.strategy?.matrix;
    if (axes) {
      assert.ok(
        !Object.hasOwn(axes, "exclude"),
        id + " matrix exclusion needs an explicit scheduling model",
      );
      if (Object.hasOwn(axes, "include"))
        assert.deepEqual(
          Object.keys(axes),
          ["include"],
          id + " mixed matrix cannot use include-only worker assignments",
        );
    }
    const count = workflowJobNames({ jobs: { [id]: job } }).length;
    assert.ok(count > 0, id + " matrix is empty");
    const dynamicHost = job["runs-on"] === "${{ matrix.os }}";
    const runners = dynamicHost
      ? job.strategy.matrix.include.map((row) => row.os)
      : Array(count).fill(job["runs-on"]);
    assert.equal(runners.length, count, id + " runner matrix is incomplete");
    const matrix = count > 1;
    const ordinary =
      id === "ci-plan" || id === "ci-complete"
        ? ordinaryRun
        : "needs.ci-plan.outputs.ordinary == 'yes'";
    const unique =
      "format('ordinary-{0}-{1}-" +
      id +
      (matrix ? "-{2}" : "") +
      "', github.run_id, github.run_attempt" +
      (matrix ? ", strategy.job-index" : "") +
      ")";
    const start = "${{ " + ordinary + " && " + unique + " || ";
    assert.ok(
      queue.group.startsWith(start) && queue.group.endsWith(" }}"),
      id + " ordinary job identity or Gate A routing changed",
    );
    const selection = queue.group.slice(start.length, -3);
    const match = matrix
      ? /^format\('checktrail-gate-a-verify-\{0\}', fromJSON\('(\[[0-9,]+\])'\)\[strategy\.job-index\]\)$/u.exec(
          selection,
        )
      : /^'checktrail-gate-a-verify-([1-9][0-9]*)'$/u.exec(selection);
    assert.ok(match, id + " unknown Gate A worker group");
    const slots = matrix ? JSON.parse(match[1]) : [Number(match[1])];
    assert.equal(slots.length, count, id + " incomplete scheduling matrix");
    for (const [index, runner] of runners.entries()) {
      const slot = slots[index];
      assert.ok(
        Number.isInteger(slot) && slot >= 1 && slot <= 12,
        id + " exceeds the verification worker limit",
      );
      groups.add(slot);
      groupSizes.set(slot, (groupSizes.get(slot) ?? 0) + 1);
      assert.ok(
        groupSizes.get(slot) <= 100,
        id + " exceeds the pending capacity of a GitHub worker group",
      );

      assert.ok(
        typeof runner === "string" &&
          /^(?:ubuntu|macos|windows)-[\w.-]+$/u.test(runner),
        id + " unknown hosted runner",
      );
      if (runner.startsWith("macos-")) {
        assert.ok(
          slot >= 10,
          id + " macOS worker is outside the three shared macOS slots",
        );
        macGroups.add(slot);
      }
    }
  }
  assert.ok(
    groups.size <= 12 && macGroups.size <= 3,
    "Gate A macOS or overall verification worker limit exceeded",
  );
  return { groups: groups.size, macGroups: macGroups.size };
}

if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  const workflow = parse(await readFile(".github/workflows/ci.yml", "utf8"));
  process.stdout.write(JSON.stringify(validateWorkerBudget(workflow)) + "\n");
}
