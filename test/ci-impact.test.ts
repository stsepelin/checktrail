import assert from "node:assert/strict";
import {
  readFile,
  writeFile,
  rm,
  mkdir,
  chmod,
  symlink,
} from "node:fs/promises";
import { execFileSync, spawnSync } from "node:child_process";
import { test } from "node:test";
import { parse } from "yaml";
import ts from "typescript";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { fixture } from "./helpers.js";
const {
  buildNativeInputs,
  cProducerSharedBoundary,
  producerInventoryFingerprint,
  acceptFullBaseline,
  requestFullBaselineJobs,
  requestFullBaselineChecks,
  acceptFullBaselineChecks,
  workflowJobNames,
  nativeJobIds,
  planNativeJobs,
  admitAddedMeasurementRecords,
  requireCiCompletion,
  validateInputContract,
} = await import(new URL("../../scripts/ci-impact.mjs", import.meta.url).href);
const { addedMeasurementRecordAdmission } = await import(
  new URL("../../scripts/plan-ci-impact.mjs", import.meta.url).href
);
const root = new URL("../../", import.meta.url);
// A planner child run against this repository rebuilds the whole native input
// contract before it routes anything, so its run time is CPU-bound work that
// grows with host load (about 2 s idle, and up to about 30 s per child on a
// loaded macOS runner). This bound only stops a hung child; it is not part of
// any routing property under test.
const repositoryPlannerChildMs = 120000;
// A child stopped by that bound has a null status; report how it ended.
const childEnd = (result: ReturnType<typeof spawnSync>) =>
  JSON.stringify({ signal: result.signal, error: result.error?.message }) +
  "\n" +
  String(result.stderr);
const workflow = parse(
  await readFile(new URL(".github/workflows/ci.yml", root), "utf8"),
);
const inputs = JSON.parse(
  await readFile(new URL("scripts/ci-native-inputs.json", root), "utf8"),
);
const jobs = nativeJobIds(workflow);
const baseline = {
  complete: true,
  commit: "a".repeat(40),
  run: "https://github.com/example/project/actions/runs/1",
  jobs: 81,
};
const checkoutProducerInventory = execFileSync("git", ["ls-files", "-z"], {
  cwd: root,
  encoding: "utf8",
})
  .split("\0")
  .filter(Boolean);
// Unit routing policies have a fixed inventory independent of unrelated checkout
// additions. The production-default and entrypoint tests below retain the real pin.
const producerInventory = [
  "scripts/synthetic-ci-inventory.mjs",
  ...cProducerSharedBoundary.files,
  ...cProducerSharedBoundary.workflowFiles,
];
const unitProducerBoundary = Object.freeze({
  ...cProducerSharedBoundary,
  inventorySha256: producerInventoryFingerprint(producerInventory),
});
const plan = (changed: string[], options: Record<string, unknown> = {}) =>
  planNativeJobs({
    jobs,
    inputs,
    changed,
    baseline,
    eventName: "pull_request",
    contractCurrent: true,
    producerInventory,
    producerBoundary: unitProducerBoundary,
    ...options,
  });
const selected = (result: ReturnType<typeof plan>) =>
  Object.keys(result.selected).filter((id) => result.selected[id]);
test("CI declared native inputs match every workflow controller profile matrix and imported fixture", async () => {
  // Git inventory plus new unignored files makes this check work before commit.
  const files = execFileSync(
    "git",
    ["ls-files", "--cached", "--others", "--exclude-standard", "-z"],
    { cwd: root, encoding: "utf8" },
  )
    .split("\0")
    .filter(Boolean);
  const actual = await buildNativeInputs({
    workflow,
    requirements: JSON.parse(
      await readFile(
        new URL("scripts/required-native-tests.json", root),
        "utf8",
      ),
    ),
    files,
    readText: (file: string) => readFile(new URL(file, root), "utf8"),
  });
  assert.deepEqual(actual, inputs);
  validateInputContract(inputs, jobs);
  assert.deepEqual(selected(plan(["test/gate-scala-extensions.test.ts"])), [
    "scala-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/scala-extensions-fixture.ts"])), [
    "scala-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/gate-context-csharp.test.ts"])), [
    "csharp-context-arm64",
  ]);
  // Runtime provenance and resource package guards retain the product-program
  // artifact audit dependencies, while Go retains shared artifact regressions.
  // These conservative owners do not imply those jobs execute the F# native profile.
  assert.deepEqual(selected(plan(["scripts/fsharp-format-tools.Dockerfile"])), [
    "dotnet-format-extensions-arm64",
    "dotnet-generator-extensions-arm64",
    "fsharp-format-arm64",
    "go-workspaces-arm64",
    "resource-release",
    "resource-release-arm64",
    "tasks-runtime",
    "tasks-runtime-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/gate-ruby-extensions.test.ts"])), [
    "ruby-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/ruby-extensions-fixture.ts"])), [
    "ruby-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["scripts/ruby-tools.Dockerfile"])), [
    "ruby-extensions-arm64",
    "ruby-tools",
  ]);
  assert.deepEqual(selected(plan(["test/gate-swift-extensions.test.ts"])), [
    "swift-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/swift-extensions-fixture.ts"])), [
    "swift-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/gate-cpp-extensions.test.ts"])), [
    "cpp-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/cpp-extensions-fixture.ts"])), [
    "cpp-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/gate-terraform-extensions.test.ts"])), [
    "terraform-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/terraform-extensions-fixture.ts"])), [
    "terraform-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/gate-helm-extensions.test.ts"])), [
    "helm-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/helm-extensions-fixture.ts"])), [
    "helm-extensions-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/gate-mutation-runners.test.ts"])), [
    "mutation-native-arm64",
  ]);
  assert.deepEqual(selected(plan(["test/mutation-native-fixture.ts"])), [
    "mutation-native-arm64",
    "mutation-passive-guards",
  ]);
  for (const file of [
    "test/mutation-native-evidence.test.ts",
    "test/mutation-native-copy.test.ts",
    "test/mutation-native-guards.test.ts",
    "test/mutation-native-selection.test.ts",
  ])
    assert.deepEqual(selected(plan([file])), ["mutation-passive-guards"]);
  assert.ok(inputs["test/dotnet-build.test.ts"].includes("dotnet"));
  for (const entry of workflow.jobs.dotnet.strategy.matrix.include)
    assert.ok(inputs["scripts/" + entry.script].includes("dotnet"));
  for (const member of workflow.jobs["ruby-tools"].strategy.matrix.profile) {
    const requirements = JSON.parse(
      await readFile(
        new URL("scripts/required-native-tests.json", root),
        "utf8",
      ),
    );
    for (const item of requirements[member])
      assert.ok(
        inputs[item.file.slice(5).replace(/\.js$/, ".ts")].includes(
          "ruby-tools",
        ),
      );
  }
});
test("CI Tasks runtime jobs participate in selection and the final completion inventory", () => {
  for (const id of ["tasks-runtime", "tasks-runtime-arm64"]) {
    assert.deepEqual(workflow.jobs[id].needs, ["ci-plan", "actionlint"]);
    assert.equal(
      workflow.jobs[id].if,
      "${{ always() && !cancelled() && needs.ci-plan.result == 'success' && fromJSON(needs.ci-plan.outputs.plan).selected['" +
        id +
        "'] }}",
    );
    assert.ok(workflow.jobs["ci-complete"].needs.includes(id));
    assert.equal(plan(["test/gate-tasks-matrix.test.ts"]).selected[id], true);
  }
});

test("CI image delivery addresses do not expand native callback owners while explicit controller profiles still do", async () => {
  const families = ["python", "rust", "swift"];
  const actual = await buildNativeInputs({
    workflow: {
      jobs: {
        delivery: {
          steps: [
            {
              run:
                "node scripts/pull-pinned-image.mjs docker.io/library/python@sha256:" +
                "a".repeat(64),
            },
          ],
        },
        validation: {
          steps: [{ run: "node scripts/native-controller.mjs" }],
        },
        adjacent: {
          steps: [
            {
              run:
                "docker run public.ecr.aws/docker/library/rust@sha256:" +
                "b".repeat(64) +
                " node scripts/verify-required-native-tests.mjs swift",
            },
          ],
        },
      },
    },
    requirements: Object.fromEntries(
      families.map((name) => [
        name,
        [{ file: "dist/test/" + name + "-native.test.js" }],
      ]),
    ),
    files: [
      "scripts/pull-pinned-image.mjs",
      "scripts/native-controller.mjs",
      ...families.map((name) => "test/" + name + "-native.test.ts"),
    ],
    readText: (file: string) =>
      file === "scripts/pull-pinned-image.mjs"
        ? readFile(new URL(file, root), "utf8")
        : Promise.resolve(
            "node scripts/verify-required-native-tests.mjs python",
          ),
  });
  assert.deepEqual(actual["scripts/pull-pinned-image.mjs"], ["delivery"]);
  assert.deepEqual(actual["test/python-native.test.ts"], ["validation"]);
  assert.deepEqual(actual["test/swift-native.test.ts"], ["adjacent"]);
  assert.equal(Object.hasOwn(actual, "test/rust-native.test.ts"), false);
});

test("CI selection unions exact native owners and keeps unclassified near misses global", () => {
  assert.deepEqual(
    selected(
      plan([
        "test/gate-context-csharp.test.ts",
        "test/gate-scala-extensions.test.ts",
      ]),
    ),
    ["csharp-context-arm64", "scala-extensions-arm64"],
  );
  for (const file of [
    "test/gate-context-csharp.test.ts.backup",
    "test/new-language.test.ts",
    "src/review-csharp-resolution.ts",
    "schemas/report.schema.json",
    "package-lock.json",
    ".github/workflows/ci.yml",
    "scripts/required-native-tests.json",
    "docs/required-inventory.json",
    "docs/gate-a-profiles.v1.json",
    "test/deleted-old-fixture.ts",
  ]) {
    const result = plan([file]);
    assert.equal(result.mode, "full", file);
    assert.deepEqual(selected(result), jobs);
  }
  assert.equal(plan(["README.md", "docs/NATIVE-CI.md"]).mode, "affected");
  assert.deepEqual(selected(plan(["README.md", "docs/NATIVE-CI.md"])), []);
});
test("CI generated ownership data narrows only after explicit current-contract verification and cannot bypass global inputs", () => {
  const mapFile = "scripts/ci-native-inputs.json";
  const current = plan([mapFile, "scripts/prepare-swift-tools-runtime.mjs"]);
  assert.equal(current.mode, "affected");
  assert.deepEqual(selected(current), ["swift-tools"]);
  assert.deepEqual(selected(plan([mapFile])), []);
  for (const contractCurrent of [undefined, false, null, 1, "current", {}]) {
    const result = planNativeJobs({
      jobs,
      inputs,
      changed: [mapFile],
      eventName: "pull_request",
      contractCurrent,
    });
    assert.equal(result.mode, "full");
    assert.deepEqual(selected(result), jobs);
  }
  for (const file of [
    "scripts/ci-native-inputs.json.backup",
    "scripts/ci-native-inputs-extra.json",
    "adjacent/scripts/ci-native-inputs.json",
    "scripts/ci-impact.mjs",
    "scripts/plan-ci-impact.mjs",
    "scripts/ci-source-boundaries.json",
    "scripts/required-native-tests.json",
    ".github/workflows/ci.yml",
    "src/runner.ts",
    "package-lock.json",
    "test/swift-preparation-extra.test.ts",
  ]) {
    const result = plan([mapFile, file]);
    assert.equal(result.mode, "full", file);
    assert.deepEqual(selected(result), jobs, file);
  }
  for (const owners of [[], ["unknown-job"], ["swift-tools", "swift-tools"]])
    assert.throws(() =>
      plan([mapFile], {
        inputs: {
          ...inputs,
          "scripts/prepare-swift-tools-runtime.mjs": owners,
        },
      }),
    );
});

test("CI preparation regression ownership derives exact present-file consumers and preserves existing owners without loading controls", async () => {
  const preparationTest = "test/swift-preparation.test.ts";
  const tools = "scripts/prepare-swift-tools-runtime.mjs",
    extensions = "scripts/prepare-swift-extensions-runtime.mjs";
  const workflow = {
    jobs: {
      "swift-tools": { steps: [{ run: `node ${tools}` }] },
      "swift-extensions-arm64": { steps: [{ run: `node ${extensions}` }] },
      "unrelated-native": { steps: [{ run: "node scripts/unrelated.mjs" }] },
    },
  };
  const sources: Record<string, string> = {
    [tools]: "// Original synthetic preparation controller",
    [extensions]: "// Original synthetic second preparation controller",
    "scripts/unrelated.mjs": "// Original unrelated controller",
    [preparationTest]:
      "throw new Error('planning must never load this control');",
  };
  const collect = (files = Object.keys(sources), text = sources) =>
    buildNativeInputs({
      workflow,
      requirements: {},
      files,
      readText: async (file: string) => text[file],
    });
  const actual = await collect();
  assert.deepEqual(actual[preparationTest], [
    "swift-extensions-arm64",
    "swift-tools",
  ]);
  for (const file of [tools, extensions, preparationTest]) {
    const planned = planNativeJobs({
      jobs: Object.keys(workflow.jobs).sort(),
      inputs: actual,
      changed: [file],
      eventName: "pull_request",
      contractCurrent: true,
      sourceBoundaries: [],
    });
    assert.equal(planned.mode, "affected");
    assert.ok(
      planned.sharedTestFiles.includes("dist/test/swift-preparation.test.js"),
      file,
    );
    assert.equal(planned.selected["unrelated-native"], false);
  }
  const absent = await collect(
    Object.keys(sources).filter((file) => file !== preparationTest),
  );
  assert.equal(Object.hasOwn(absent, preparationTest), false);
  for (const adjacent of [
    preparationTest + ".backup",
    "test/swift-preparation-extra.test.ts",
  ]) {
    const near = await collect(
      [
        ...Object.keys(sources).filter((file) => file !== preparationTest),
        adjacent,
      ],
      { ...sources, [adjacent]: sources[preparationTest]! },
    );
    assert.equal(Object.hasOwn(near, adjacent), false);
    assert.equal(Object.hasOwn(near, preparationTest), false);
  }
  for (const missing of [tools, extensions])
    await assert.rejects(
      collect(Object.keys(sources).filter((file) => file !== missing)),
      /requires its declared native input/,
    );
  const shared = await collect(undefined, {
    ...sources,
    "scripts/unrelated.mjs": `readFile("${preparationTest}")`,
  });
  assert.deepEqual(shared[preparationTest], [
    "swift-extensions-arm64",
    "swift-tools",
    "unrelated-native",
  ]);
});

test("CI Swift preparation import and new regression changes select both actual Swift consumers plus complete shared controls", async () => {
  const tools = "scripts/prepare-swift-tools-runtime.mjs",
    extensions = "scripts/prepare-swift-extensions-runtime.mjs",
    preparationTest = "test/swift-preparation.test.ts";
  const files = execFileSync(
    "git",
    ["ls-files", "--cached", "--others", "--exclude-standard", "-z"],
    { cwd: root, encoding: "utf8" },
  )
    .split("\0")
    .filter(Boolean);
  const current = await buildNativeInputs({
    workflow,
    requirements: JSON.parse(
      await readFile(
        new URL("scripts/required-native-tests.json", root),
        "utf8",
      ),
    ),
    files: [...new Set([...files, preparationTest])],
    readText: async (file: string) => {
      if (file === preparationTest)
        return "// Original synthetic Node-only preparation controls";
      const text = await readFile(new URL(file, root), "utf8");
      return [tools, extensions].includes(file)
        ? `import './request-pinned-artifact.mjs';\n${text}`
        : text;
    },
  });
  const downloader = "scripts/request-pinned-artifact.mjs";
  assert.deepEqual(
    current[downloader],
    [
      ...new Set([
        ...inputs[downloader],
        "swift-extensions-arm64",
        "swift-tools",
      ]),
    ].sort(),
  );
  assert.deepEqual(current[preparationTest], [
    "swift-extensions-arm64",
    "swift-tools",
  ]);
  for (const file of Object.keys(inputs))
    if (file !== downloader)
      assert.deepEqual(current[file], inputs[file], file);
  assert.deepEqual(
    Object.keys(current).filter((file) => !Object.hasOwn(inputs, file)),
    Object.hasOwn(inputs, preparationTest) ? [] : [preparationTest],
  );
  const changed = [
    "scripts/ci-native-inputs.json",
    extensions,
    tools,
    preparationTest,
  ];
  const result = plan(changed, {
    inputs: current,
    contractCurrent: true,
    baseline: null,
  });
  assert.equal(result.mode, "affected");
  assert.deepEqual(selected(result), ["swift-extensions-arm64", "swift-tools"]);
  for (const file of [
    "dist/test/swift-preparation.test.js",
    "dist/test/swift-tools.test.js",
    ...plan(["README.md"]).sharedTestFiles,
  ])
    assert.ok(result.sharedTestFiles.includes(file), file);
  const needs = Object.fromEntries(
    ["ci-plan", "checks", "full-suite-shards", "host-validation", ...jobs].map(
      (id) => [
        id,
        {
          result:
            ["ci-plan", "checks"].includes(id) || result.selected[id]
              ? "success"
              : "skipped",
        },
      ],
    ),
  );
  const receipt = requireCiCompletion(result, needs);
  assert.equal(receipt.fullRevisionVerification, false);
  assert.equal(receipt.omittedJobsQualified, false);
});

const cProducerBoundaryInputs = [
  "scripts/acquire-binutils-inputs.mjs",
  "scripts/acquire-c-producer-inputs.mjs",
  "scripts/observe-c-producer-carrier.mjs",
  "scripts/qualify-binutils-producer.mjs",
  "scripts/qualify-c-producer.mjs",
  "scripts/qualify-go-bootstrap-producer.mjs",
  "scripts/qualify-node-original-producer.mjs",
  "scripts/verify-binutils-build-observation.mjs",
  "scripts/verify-binutils-retention-observer.mjs",
  "scripts/verify-c-producer-observation.mjs",
  "scripts/producer-qualification/binutils-acquisition-plan.mjs",
  "scripts/producer-qualification/binutils-apt-index-preparation.v1.json",
  "scripts/producer-qualification/binutils-build.sh",
  "scripts/producer-qualification/binutils-expectations.v1.json",
  "scripts/producer-qualification/binutils-export-evidence.py",
  "scripts/producer-qualification/binutils-image-identity.mjs",
  "scripts/producer-qualification/binutils-image-identity.v1.json",
  "scripts/producer-qualification/binutils-input-reacquisition.v1.json",
  "scripts/producer-qualification/binutils-prepare-inputs.py",
  "scripts/producer-qualification/binutils-retention-observer.mjs",
  "scripts/producer-qualification/binutils-retention-observer.py",
  "scripts/producer-qualification/binutils-test-reports.py",
  "scripts/producer-qualification/binutils.v1.json",
  "scripts/producer-qualification/c-carrier-observation.mjs",
  "scripts/producer-qualification/c-producer-build.sh",
  "scripts/producer-qualification/c-producer-export-evidence.py",
  "scripts/producer-qualification/c-producer-profile.mjs",
  "scripts/producer-qualification/c-producer-profiles.v1.json",
  "scripts/producer-qualification/c-producer-quiescent-sample.mjs",
  "scripts/producer-qualification/c-producer-replay-evidence.py",
  "scripts/producer-qualification/c-producer-report-codec.mjs",
  "scripts/producer-qualification/c-producer-report-codec.py",
  "scripts/producer-qualification/c-producer-test-reports.py",
  "scripts/producer-qualification/c-report-encoding.v1.json",
  "scripts/producer-qualification/gcc-github-job-clock.mjs",
  "scripts/producer-qualification/gcc-job-envelope.mjs",
  "scripts/producer-qualification/gcc-local-12h-policy.v1.json",
  "scripts/producer-qualification/gcc-local-wall-policy.v1.json",
  "scripts/producer-qualification/glibc-seccomp-probe.py",
  "scripts/producer-qualification/glibc-seccomp.mjs",
  "scripts/producer-qualification/glibc-seccomp.v1.json",
  "test/fixtures/c-controller-history/LICENSE-schema1.txt",
  "test/fixtures/c-controller-history/LICENSE-schema2.txt",
  "test/fixtures/c-controller-history/provenance.json",
  "test/fixtures/c-controller-history/report-collector-provenance.json",
  "test/fixtures/c-controller-history/schema1-controller.mjs.txt",
  "test/fixtures/c-controller-history/schema2-controller.mjs.txt",
  "test/fixtures/c-controller-history/schema2-report-collector.py.txt",
  "test/fixtures/c-producer-epoch-routing.mjs",
  "test/fixtures/c-producer-interruption.py",
  "test/fixtures/c-producer-local-clock.mjs",
  "test/fixtures/c-retention-controls.py",
  "test/fixtures/c-retention-quiescent-rename.py",
  "test/binutils-acquisition.test.ts",
  "test/binutils-build-observation.test.ts",
  "test/binutils-controller-inputs.test.ts",
  "test/binutils-download.test.ts",
  "test/binutils-image-identity.test.ts",
  "test/binutils-input-preparation.test.ts",
  "test/binutils-retention-observer.test.ts",
  "test/c-producer-evidence.test.ts",
  "test/c-producer-failed-diagnostics.test.ts",
  "test/c-producer-gcc-evidence.test.ts",
  "test/c-producer-local12h.test.ts",
  "test/c-producer-qualification.test.ts",
  "test/c-producer-quiescence.test.ts",
  "test/c-producer-replay-batch.test.ts",
  "test/c-producer-report-capture.test.ts",
  "test/c-producer-report-codec.test.ts",
  "test/c-producer-report-transport.test.ts",
  "test/c-producer-source-epoch.test.ts",
  "test/c-producer-u13.test.ts",
  "test/gcc-job-envelope.test.ts",
  "test/glibc-seccomp.test.ts",
  "test/go-bootstrap-producer.test.ts",
  "test/go-bootstrap-transport.test.ts",
  "test/node-original-acquisition.test.ts",
  "test/node-original-materializer.test.ts",
  "test/node-original-producer.test.ts",
  "test/node-original-retention.test.ts",
  "test/node-original-transport-posix.test.ts",
  "test/producer-container-cleanup.test.ts",
  "test/producer-qualification.test.ts",
  "test/web-runtime-producer.test.ts",
];
const cProducerWorkflowInputs = [
  ".github/workflows/upstream-binutils.yml",
  ".github/workflows/upstream-gcc.yml",
  ".github/workflows/upstream-glibc.yml",
  ".github/workflows/upstream-glibc-u13.yml",
];
const cProducerRegressionFiles = [
  "test/binutils-acquisition.test.ts",
  "test/binutils-build-observation.test.ts",
  "test/binutils-controller-inputs.test.ts",
  "test/binutils-download.test.ts",
  "test/binutils-image-identity.test.ts",
  "test/binutils-input-preparation.test.ts",
  "test/binutils-retention-observer.test.ts",
  "test/c-producer-evidence.test.ts",
  "test/c-producer-failed-diagnostics.test.ts",
  "test/c-producer-gcc-evidence.test.ts",
  "test/c-producer-local12h.test.ts",
  "test/c-producer-qualification.test.ts",
  "test/c-producer-quiescence.test.ts",
  "test/c-producer-replay-batch.test.ts",
  "test/c-producer-report-capture.test.ts",
  "test/c-producer-report-codec.test.ts",
  "test/c-producer-report-transport.test.ts",
  "test/c-producer-source-epoch.test.ts",
  "test/c-producer-u13.test.ts",
  "test/gcc-job-envelope.test.ts",
  "test/glibc-seccomp.test.ts",
  "test/go-bootstrap-producer.test.ts",
  "test/go-bootstrap-transport.test.ts",
  "test/node-original-acquisition.test.ts",
  "test/node-original-materializer.test.ts",
  "test/node-original-producer.test.ts",
  "test/node-original-retention.test.ts",
  "test/node-original-transport-posix.test.ts",
  "test/producer-container-cleanup.test.ts",
  "test/producer-qualification.test.ts",
  "test/web-runtime-producer.test.ts",
];
test("CI exact C producer inputs select every complete C Go and Node caller regression without qualifying omitted jobs", () => {
  assert.deepEqual(cProducerSharedBoundary.files, cProducerBoundaryInputs);
  assert.deepEqual(cProducerSharedBoundary.testFiles, cProducerRegressionFiles);
  assert.deepEqual(
    cProducerSharedBoundary.workflowFiles,
    cProducerWorkflowInputs,
  );
  const mandatory = plan(["README.md"]).sharedTestFiles;
  const expected = [
    ...mandatory,
    ...cProducerRegressionFiles.map(
      (file) => "dist/" + file.replace(/\.ts$/, ".js"),
    ),
  ].sort();
  for (const file of cProducerBoundaryInputs) {
    const actual = plan([file], { baseline: null });
    assert.equal(actual.mode, "affected", file);
    assert.deepEqual(selected(actual), inputs[file] ?? [], file);
    assert.deepEqual(actual.sharedTestFiles, expected, file);
    const needs = Object.fromEntries(
      [
        "ci-plan",
        "checks",
        "full-suite-shards",
        "host-validation",
        ...jobs,
      ].map((id) => [
        id,
        {
          result:
            ["ci-plan", "checks"].includes(id) || actual.selected[id]
              ? "success"
              : "skipped",
        },
      ]),
    );
    const receipt = requireCiCompletion(actual, needs);
    assert.equal(receipt.fullRevisionVerification, false);
    assert.equal(receipt.omittedJobsQualified, false);
  }
});
test("CI exact original-producer workflows retain actionlint and complete producer contracts without unrelated native jobs", () => {
  for (const file of cProducerWorkflowInputs) {
    const actual = plan([file], { baseline: null });
    assert.equal(actual.mode, "affected", file);
    assert.deepEqual(
      selected(actual),
      [...new Set(["actionlint", ...(inputs[file] ?? [])])].sort(),
      file,
    );
    for (const regression of cProducerRegressionFiles)
      assert.ok(
        actual.sharedTestFiles.includes(
          "dist/" + regression.replace(/\.ts$/, ".js"),
        ),
        file + " omitted " + regression,
      );
    assert.ok(actual.sharedTestFiles.includes("dist/test/actionlint.test.js"));
    const needs = Object.fromEntries(
      [
        "ci-plan",
        "checks",
        "full-suite-shards",
        "host-validation",
        ...jobs,
      ].map((id) => [
        id,
        {
          result:
            ["ci-plan", "checks"].includes(id) || actual.selected[id]
              ? "success"
              : "skipped",
        },
      ]),
    );
    assert.equal(
      requireCiCompletion(actual, needs).fullRevisionVerification,
      false,
    );
    assert.throws(() =>
      requireCiCompletion(actual, {
        ...needs,
        actionlint: { result: "skipped" },
      }),
    );
  }
  const workflow = cProducerWorkflowInputs[0]!;
  const actual = plan([workflow], {
    inputs: { ...inputs, [workflow]: ["csharp-context-arm64"] },
  });
  assert.deepEqual(selected(actual), ["actionlint", "csharp-context-arm64"]);
  assert.ok(
    actual.sharedTestFiles.includes("dist/test/gate-context-csharp.test.js"),
  );
  const noLintInputs = Object.fromEntries(
    Object.entries(inputs)
      .map(
        ([file, owners]) =>
          [
            file,
            (owners as string[]).filter((id) => id !== "actionlint"),
          ] as const,
      )
      .filter(([, owners]) => owners.length > 0),
  );
  const noLint = plan([workflow], {
    jobs: jobs.filter((id: string) => id !== "actionlint"),
    inputs: noLintInputs,
  });
  assert.equal(noLint.mode, "full");
  assert.match(noLint.reason, /requires the declared actionlint job/);
});

test("CI producer fast mode requires a complete reviewed name inventory and rejects newly introduced contracts or helpers", () => {
  assert.equal(
    producerInventoryFingerprint(producerInventory),
    unitProducerBoundary.inventorySha256,
  );
  assert.equal(
    producerInventoryFingerprint([...producerInventory].reverse()),
    unitProducerBoundary.inventorySha256,
  );
  assert.equal(producerInventoryFingerprint(Array(1)), null);
  const file = cProducerWorkflowInputs[1]!;
  assert.equal(plan([file]).mode, "affected");
  const sparseChanged = plan(Array(1));
  assert.equal(sparseChanged.mode, "full");
  assert.match(
    sparseChanged.reason,
    /Missing, empty or invalid changed-file inventory/,
  );
  assert.equal(plan([cProducerRegressionFiles[0]!]).mode, "affected");
  for (const inventory of [
    null,
    undefined,
    [],
    ["../test/unsafe.test.ts"],
    [...producerInventory, producerInventory[0]!],
    producerInventory.filter(
      (item) => item !== "test/c-producer-gcc-evidence.test.ts",
    ),
    ...[
      "test/binutils-controller-inputs-new.test.ts",
      "test/c-producer-report-codec-new.test.ts",
      "test/unrelated-new-contract.test.ts",
      "scripts/producer-qualification/c-producer-new.mjs",
      "scripts/new-indirect-producer-helper.mjs",
      ".github/workflows/new-producer.yml",
    ].map((member) => [...producerInventory, member]),
  ]) {
    const actual = plan([file], { producerInventory: inventory });
    assert.equal(actual.mode, "full", JSON.stringify(inventory));
    assert.match(actual.reason, /review new test\/helper\/workflow names/);
    assert.equal(selected(actual).length, jobs.length);
  }
  // New source members outside this development-only namespace do not silently
  // become a producer test: changing any such file still takes the shared fallback.
  for (const changed of [
    ...cProducerWorkflowInputs.flatMap((member) => [
      [member + ".backup"],
      [member.replace(/\.yml$/, ".yaml")],
      ["adjacent/" + member],
    ]),
    [".github/workflows/upstream-gcc-extra.yml"],
    [".github/workflows/upstream-web-runtime.yml"],
    [".github/actions/producer/action.yml"],
    [file, ".github/workflows/ci.yml"],
    [file, "src/adapters.ts"],
    [file, "package-lock.json"],
    [file, "packs/default.yaml"],
    [file, "scripts/producer-qualification/emsdk-metadata-values.mjs"],
    [file, "scripts/new-indirect-producer-helper.mjs"],
    [file, "test/c-producer-new.test.ts"],
  ])
    assert.equal(plan(changed).mode, "full", JSON.stringify(changed));
});

test("CI production producer policy falls back for new checkout names without failing the routing suite", () => {
  const actualPlan = (inventory: unknown) =>
    planNativeJobs({
      jobs,
      inputs,
      changed: ["scripts/qualify-c-producer.mjs"],
      eventName: "pull_request",
      contractCurrent: true,
      producerInventory: inventory,
    });
  const current = actualPlan(checkoutProducerInventory);
  const reviewed =
    producerInventoryFingerprint(checkoutProducerInventory) ===
    cProducerSharedBoundary.inventorySha256;
  assert.equal(current.mode, reviewed ? "affected" : "full");
  if (!reviewed) {
    assert.match(current.reason, /review new test\/helper\/workflow names/);
    assert.equal(selected(current).length, jobs.length);
  }
  const next = "test/synthetic-unreviewed-new-producer.test.ts";
  assert.ok(!checkoutProducerInventory.includes(next));
  for (const inventory of [null, [...checkoutProducerInventory, next]]) {
    const actual = actualPlan(inventory);
    assert.equal(actual.mode, "full");
    assert.match(actual.reason, /review new test\/helper\/workflow names/);
    assert.equal(selected(actual).length, jobs.length);
  }
});

test("CI producer policies reject missing invalid and incomplete identities before inventory comparison", () => {
  const file = "scripts/qualify-c-producer.mjs";
  for (const producerBoundary of [
    null,
    {},
    ...[
      null,
      undefined,
      "",
      "a".repeat(63),
      "A".repeat(64),
      new String("a".repeat(64)),
    ].map((inventorySha256) => ({ ...unitProducerBoundary, inventorySha256 })),
    ...["files", "workflowFiles", "testFiles"].flatMap((key) => [
      { ...unitProducerBoundary, [key]: null },
      { ...unitProducerBoundary, [key]: [] },
      { ...unitProducerBoundary, [key]: Array(1) },
      { ...unitProducerBoundary, [key]: ["../escape"] },
      {
        ...unitProducerBoundary,
        [key]: ["scripts/duplicate.mjs", "scripts/duplicate.mjs"],
      },
      {
        ...unitProducerBoundary,
        [key]: Array.from(
          { length: 10001 },
          (_, i) => "scripts/synthetic-" + i + ".mjs",
        ),
      },
    ]),
    { ...unitProducerBoundary, workflowFiles: [unitProducerBoundary.files[0]] },
    {
      ...unitProducerBoundary,
      testFiles: ["test/absent-synthetic-producer.test.ts"],
    },
  ]) {
    const actual = plan([file], { producerBoundary, producerInventory: null });
    assert.equal(actual.mode, "full");
    assert.match(actual.reason, /Invalid reviewed producer boundary policy/);
    assert.equal(selected(actual).length, jobs.length);
  }
});

test("CI producer policy injection binds file workflow and regression sets to one fixed unit inventory", () => {
  const file = "scripts/synthetic-producer.mjs";
  const testFile = "test/synthetic-producer.test.ts";
  const workflowFile = ".github/workflows/synthetic-producer.yml";
  const inventory = [file, testFile, workflowFile];
  const producerBoundary = {
    files: [file, testFile],
    workflowFiles: [workflowFile],
    testFiles: [testFile],
    inventorySha256: producerInventoryFingerprint(inventory),
  };
  for (const changed of [[file], [workflowFile]]) {
    const actual = plan(changed, {
      producerBoundary,
      producerInventory: inventory,
    });
    assert.equal(actual.mode, "affected");
    assert.deepEqual(
      selected(actual),
      changed[0] === workflowFile ? ["actionlint"] : [],
    );
    assert.ok(
      actual.sharedTestFiles.includes("dist/test/synthetic-producer.test.js"),
    );
    assert.ok(
      !actual.sharedTestFiles.includes(
        "dist/test/c-producer-gcc-evidence.test.js",
      ),
    );
  }
  const expanded = plan([file], {
    producerBoundary,
    producerInventory: [...inventory, "scripts/synthetic-unreviewed.mjs"],
  });
  assert.equal(expanded.mode, "full");
  assert.match(expanded.reason, /review new test\/helper\/workflow names/);
  const adjacent = plan([file + ".extra"], {
    producerBoundary,
    producerInventory: inventory,
  });
  assert.equal(adjacent.mode, "full");
  assert.match(adjacent.reason, /Unclassified input/);
});

test("CI production planner entrypoint cannot override the reviewed producer policy", async () => {
  const source = ts.createSourceFile(
    "plan-ci-impact.mjs",
    await readFile(new URL("scripts/plan-ci-impact.mjs", root), "utf8"),
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.JS,
  );
  const calls: ts.CallExpression[] = [];
  const visit = (node: ts.Node) => {
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      node.expression.text === "planNativeJobs"
    )
      calls.push(node);
    ts.forEachChild(node, visit);
  };
  visit(source);
  assert.equal(calls.length, 1);
  const args = calls[0]!.arguments;
  assert.equal(args.length, 1);
  assert.ok(ts.isObjectLiteralExpression(args[0]!));
  const properties = args[0].properties.map((member) => {
    assert.ok(
      ts.isPropertyAssignment(member) ||
        ts.isShorthandPropertyAssignment(member),
    );
    assert.ok(ts.isIdentifier(member.name));
    return member.name.text;
  });
  assert.equal(new Set(properties).size, properties.length);
  assert.ok(!properties.includes("producerBoundary"));
  assert.ok(!properties.includes("__proto__"));
  for (const required of [
    "changed",
    "contractCurrent",
    "eventName",
    "inputs",
    "jobs",
    "producerInventory",
  ])
    assert.ok(properties.includes(required), required);
});

test("CI C producer boundary preserves native owner unions and validates contracts before any allowance", () => {
  const file = cProducerBoundaryInputs[0]!;
  const actual = plan([file, "test/gate-scala-extensions.test.ts"], {
    inputs: { ...inputs, [file]: ["csharp-context-arm64"] },
  });
  assert.deepEqual(selected(actual), [
    "csharp-context-arm64",
    "scala-extensions-arm64",
  ]);
  for (const source of [
    ...cProducerRegressionFiles,
    "test/gate-context-csharp.test.ts",
    "test/gate-scala-extensions.test.ts",
  ])
    assert.ok(
      actual.sharedTestFiles.includes("dist/" + source.replace(/\.ts$/, ".js")),
      source,
    );
  for (const owners of [
    ["unknown-job"],
    [],
    ["csharp-context-arm64", "csharp-context-arm64"],
  ])
    assert.throws(() =>
      plan([file], { inputs: { ...inputs, [file]: owners } }),
    );
  for (const changed of [
    ...cProducerBoundaryInputs.flatMap((file) => [
      [file + ".backup"],
      ["adjacent/" + file],
    ]),
    ["scripts/verify-binutils-retention-observer-extra.mjs"],
    ["scripts/producer-qualification/c-producer-new.py"],
    ["scripts/producer-qualification/c-producer-profile-extra.mjs"],
    ["test/c-producer-new.test.ts"],
    [file, "scripts/ci-impact.mjs"],
    [file, "package.json"],
    [file, "schemas/report.schema.json"],
    [file, ".gitattributes"],
  ])
    assert.equal(plan(changed).mode, "full", JSON.stringify(changed));
  for (const options of [
    { contractCurrent: false },
    { eventName: "push" },
    { eventName: "workflow_dispatch" },
    { eventName: "schedule" },
  ])
    assert.equal(plan([file], options).mode, "full");
});
test("CI C producer shared regressions bind the actual Go Node identity source inventories and package boundary", async () => {
  const identities = [
    "scripts/qualify-c-producer.mjs",
    "scripts/producer-qualification/c-producer-profile.mjs",
    "scripts/producer-qualification/c-producer-profiles.v1.json",
    "scripts/producer-qualification/c-producer-report-codec.mjs",
    "scripts/producer-qualification/c-report-encoding.v1.json",
  ];
  for (const [controller, field, regressionFiles] of [
    [
      "scripts/qualify-go-bootstrap-producer.mjs",
      "goBootstrapSourceFiles",
      [
        "test/go-bootstrap-producer.test.ts",
        "test/go-bootstrap-transport.test.ts",
      ],
    ],
    [
      "scripts/qualify-node-original-producer.mjs",
      "nodeOriginalSourceFiles",
      [
        "test/node-original-producer.test.ts",
        "test/node-original-transport-posix.test.ts",
      ],
    ],
  ] as const) {
    const text = await readFile(new URL(controller, root), "utf8");
    assert.match(
      text,
      /import\s*\{\s*captureCProducerCallerIdentity\s*\}\s*from\s*"\.\/qualify-c-producer\.mjs"/,
    );
    const api = await import(new URL(controller, root).href);
    for (const file of identities)
      assert.ok(api[field].includes(file), controller + ": " + file);
    for (const file of regressionFiles) {
      assert.ok(cProducerSharedBoundary.testFiles.includes(file));
      // These complete regression files import the actual controller; matching
      // a family label alone would not establish the reverse consumer edge.
      assert.ok(
        (await readFile(new URL(file, root), "utf8")).includes(
          controller.slice("scripts/".length),
        ),
        file,
      );
    }
  }
  for (const file of cProducerRegressionFiles)
    assert.ok((await readFile(new URL(file, root), "utf8")).length > 0, file);
  const manifest = JSON.parse(
    await readFile(new URL("package.json", root), "utf8"),
  );
  assert.ok(
    manifest.files.includes("docs"),
    "Markdown documentation is packaged",
  );
  for (const file of cProducerBoundaryInputs)
    assert.ok(
      !manifest.files.some(
        (member: string) => file === member || file.startsWith(member + "/"),
      ),
      file,
    );
});

test("CI native input traversal retains exact documentation data consumers", async () => {
  const file =
    "docs/measurements/artifact-identities-2026-10-21/native-input.json";
  const actual = await buildNativeInputs({
    workflow: {
      jobs: {
        native: { steps: [{ run: "node scripts/native-controller.mjs" }] },
      },
    },
    requirements: {},
    files: [
      "scripts/native-controller.mjs",
      file,
      "docs/gate-a-profiles.v1.json",
    ],
    readText: () =>
      Promise.resolve(
        `readFile("${file}"); readFile("docs/gate-a-profiles.v1.json")`,
      ),
  });
  assert.deepEqual(actual[file], ["native"]);
  assert.equal(Object.hasOwn(actual, "docs/gate-a-profiles.v1.json"), false);
  const result = planNativeJobs({
    jobs: ["native"],
    inputs: actual,
    changed: [file],
    eventName: "pull_request",
    contractCurrent: true,
    sourceBoundaries: [],
  });
  assert.deepEqual(result.selected, { native: true });
  assert.ok(
    result.sharedTestFiles.includes("dist/test/artifact-evidence.test.js"),
  );
});
test("CI operational release signature inputs select their exact native consumer and the complete artifact audit", () => {
  const directory = "docs/measurements/artifact-identities-2026-10-21/";
  const families = [
    {
      job: "scala-extensions-arm64",
      record: "scala2.json",
      files: [
        "scala-public-key.asc",
        "scala-compiler-2.13.18.jar.asc",
        "scala-library-2.13.18.jar.asc",
        "scala-reflect-2.13.18.jar.asc",
      ],
    },
    {
      job: "terraform-extensions-arm64",
      record: "random-provider.json",
      files: [
        "provider-public-key.asc",
        "provider-SHA256SUMS.txt",
        "provider-SHA256SUMS.sig",
      ],
    },
    {
      job: "fsharp-format-arm64",
      record: "fantomas.json",
      files: ["nuget-verification.config"],
    },
  ];
  let checked = 0;
  for (const family of families) {
    for (const name of family.files) {
      const file = directory + name;
      assert.deepEqual(inputs[file], [family.job], file);
      const result = plan([
        file,
        directory + family.record,
        directory + "artifact-evidence-index.v1.json",
      ]);
      assert.equal(result.mode, "affected", file);
      assert.deepEqual(selected(result), [family.job], file);
      assert.ok(
        result.sharedTestFiles.includes("dist/test/artifact-evidence.test.js"),
        file,
      );
      checked++;
    }
  }
  assert.equal(checked, 8);
});
test("CI retained artifact data requires whole shared audits without unrelated native stacks and preserves native consumers", () => {
  const directory = "docs/measurements/artifact-identities-2026-10-21/";
  const artifactFile = "dist/test/artifact-evidence.test.js";
  for (const file of [
    "README.md",
    "artifact-evidence-index.v1.json",
    "provider-fiat-wrapper-source-rebuilds.json",
    "provider-compiler-inputs/fiat-producer-chain-original-notices.txt",
    "new-record.json",
  ]) {
    const result = plan([directory + file]);
    assert.equal(result.mode, "affected", file);
    assert.deepEqual(selected(result), [], file);
    assert.ok(result.sharedTestFiles.includes(artifactFile), file);
  }
  assert.ok(plan(["README.md"]).sharedTestFiles.includes(artifactFile));
  for (const file of [
    directory.slice(0, -1) + "0/record.json",
    directory.slice(0, -1),
    directory + "../record.json",
    "docs/measurements/other/record.json",
    "scripts/ci-impact.mjs",
    "scripts/verify-ci-affected-tests.mjs",
  ]) {
    assert.equal(plan([file]).mode, "full", file);
  }
  const data = directory + "README.md";
  const combined = plan([data, "test/gate-scala-extensions.test.ts"], {
    inputs: { ...inputs, [data]: ["csharp-context-arm64"] },
  });
  assert.deepEqual(selected(combined), [
    "csharp-context-arm64",
    "scala-extensions-arm64",
  ]);
  assert.ok(combined.sharedTestFiles.includes(artifactFile));
});
const documentaryMeasurements = [
  "docs/measurements/sdk4-fork-original-notice-preservation-2026-11-17.json",
] as const;
// Records that first-party code reads, so they route to full verification.
const readMeasurements: Record<string, string> = {
  // The GCC 12 attestation verifier.
  "docs/measurements/glibc-u13-original-producer-2026-11-17.json":
    "scripts/producer-qualification/gcc12-attestation.py",
  // The Temurin publisher-signature verifier binds the J8 source-build record.
  "docs/measurements/temurin25-original-producer-2026-11-17.json":
    "scripts/producer-qualification/temurin-attestation.py",
};
test("CI reviewed documentary measurements retain complete shared controls and exact native consumers", () => {
  for (const file of documentaryMeasurements) {
    const result = plan([file]);
    assert.equal(result.mode, "affected", file);
    assert.equal(result.hostValidation, "not-selected", file);
    assert.deepEqual(selected(result), [], file);
    assert.deepEqual(
      result.sharedTestFiles,
      plan(["README.md"]).sharedTestFiles,
    );
    const combined = plan([file, "test/gate-scala-extensions.test.ts"], {
      inputs: { ...inputs, [file]: ["csharp-context-arm64"] },
    });
    assert.deepEqual(selected(combined), [
      "csharp-context-arm64",
      "scala-extensions-arm64",
    ]);
  }
});
test("CI native input traversal follows each reviewed documentary measurement without admitting other docs inventories", async () => {
  for (const file of documentaryMeasurements) {
    const other = "docs/measurements/unreviewed-execution-inventory.json";
    const controller = "scripts/native-controller.mjs";
    const actual = await buildNativeInputs({
      workflow: {
        jobs: {
          native: { steps: [{ run: "node " + controller }] },
        },
      },
      requirements: {},
      files: [controller, file, other],
      readText: (name: string) =>
        Promise.resolve(
          name === controller
            ? `readFile("${file}"); readFile("${other}")`
            : "{}",
        ),
    });
    assert.deepEqual(actual[file], ["native"], file);
    assert.equal(Object.hasOwn(actual, other), false);
    const result = planNativeJobs({
      jobs: ["native"],
      inputs: actual,
      changed: [file],
      eventName: "pull_request",
      contractCurrent: true,
      sourceBoundaries: [],
    });
    assert.equal(result.mode, "affected", file);
    assert.deepEqual(result.selected, { native: true });
  }
});
test("CI documentary boundary keeps adjacent JSON and stale or unsupported events on full fallback", () => {
  for (const file of documentaryMeasurements) {
    for (const adjacent of [
      file + ".bak",
      file + "/record.json",
      file.replace("/measurements/", "/measurements0/"),
      file.replace(".json", "0.json"),
      file.replace("/measurements/", "/measurements/../"),
      "/" + file,
    ]) {
      assert.equal(plan([adjacent]).mode, "full", adjacent);
    }
    assert.equal(plan([file], { contractCurrent: false }).mode, "full");
    assert.equal(plan([file], { eventName: "workflow_dispatch" }).mode, "full");
  }
  assert.equal(
    plan([documentaryMeasurements[0], "docs/measurements/new-record.json"])
      .mode,
    "full",
  );
  assert.equal(plan(["docs/gate-a-profiles.v1.json"]).mode, "full");
});
test("CI documentary measurements are named by no first-party code outside the routing policy", () => {
  // A record that code reads needs its readers' complete tests, which the
  // documentary route does not select.
  // The routing policy and the reviewed path inventory list names without reading them.
  const routing = new Set([
    "scripts/ci-impact.mjs",
    "test/ci-impact.test.ts",
    "scripts/ci-development-inventory.json",
  ]);
  for (const file of [
    ...documentaryMeasurements,
    ...Object.keys(readMeasurements),
  ]) {
    const holders = execFileSync(
      "git",
      ["grep", "-l", "-z", "-F", "-e", path.posix.basename(file), "--"],
      { cwd: root, encoding: "utf8" },
    )
      .split("\0")
      .filter(Boolean)
      .filter((holder) => !holder.endsWith(".md") && !routing.has(holder));
    const reader = readMeasurements[file];
    if (reader) {
      assert.ok(holders.includes(reader), file);
      assert.equal(plan([file]).mode, "full", file);
    } else assert.deepEqual(holders, [], file);
  }
});
const addedRecord = "docs/measurements/ci-wall-time-2137-12-01.json";
const addedDirectory = "docs/measurements/go-c-root-hosted-2137-10-31/";
// Present at the start of the change and still tracked afterwards.
const startForAdmission = [
  "README.md",
  "docs/PLAN.md",
  "docs/measurements/existing-record-2137.json",
  "docs/measurements/artifact-identities-2026-10-21/older.json",
  "docs/measurements/occupied-2137/older.json",
  "docs/measurements/vacated-2137/README.md",
  "docs/measurements/impact-darwin-2137.json",
  "scripts/reader.mjs",
];
const addedForAdmission = [
  addedRecord,
  addedDirectory + "observation.json",
  addedDirectory + "notes.json",
  "docs/measurements/artifact-identities-2026-10-21/new-record.json",
  "docs/measurements/occupied-2137/new.json",
  "docs/measurements/vacated-2137/record.json",
  "docs/measurements/a/b/deep.json",
  "docs/measurements/record.jsonl",
  "docs/measurements/executable-2137.json",
  "docs/measurements/IMPACT-darwin-2137.json",
  "docs/measurements/Occupied-2137/cased.json",
  "docs/measurements/NUL.json",
  "docs/measurements/com1/record.json",
  "docs/measurements/nullable-2137.json",
  "docs/measurements/survey-2137.json",
  "docs/measurements/SURVEY-2137.json",
  "docs/measurements/Batch-2137/first.json",
  "docs/measurements/batch-2137/second.json",
  "docs/measurements/round./data.json",
  "docs/measurements/round.1/data.json",
];
// The vacated directory's README is deleted by the change.
const checkoutForAdmission = [
  ...startForAdmission.filter((file) => !file.includes("vacated")),
  ...addedForAdmission,
].map((file) => ({
  path: file,
  type: "blob",
  mode: file.includes("executable") ? "100755" : "100644",
}));
const admit = (
  added: string[],
  references: Record<string, string[]> = {},
  searched: string[] = [],
) =>
  admitAddedMeasurementRecords({
    added,
    startFiles: startForAdmission,
    checkout: checkoutForAdmission,
    referencedBy: (name: string) => {
      searched.push(name);
      return references[name] ?? [];
    },
  });
test("CI admits only added regular measurement records that no tracked code names and no earlier directory held", () => {
  const candidates = [
    addedRecord,
    addedDirectory + "observation.json",
    addedDirectory + "notes.json",
  ];
  const searched: string[] = [];
  assert.deepEqual(admit(candidates, {}, searched), candidates.toSorted());
  // One search per distinct name: both nested records share their directory.
  assert.deepEqual(searched.toSorted(), [
    "ci-wall-time-2137-12-01.json",
    "go-c-root-hosted-2137-10-31",
  ]);
  // Markdown and the record's own new directory may name it.
  assert.deepEqual(
    admit(candidates, {
      [path.posix.basename(addedRecord)]: ["docs/PLAN.md", addedRecord],
      "go-c-root-hosted-2137-10-31": [
        "README.md",
        addedDirectory + "notes.json",
      ],
    }),
    candidates.toSorted(),
  );
  // Any other tracked file naming it, including another record, may read it.
  for (const holder of [
    "scripts/reader.mjs",
    "docs/measurements/existing-record-2137.json",
    "docs/PLAN.md.json",
  ]) {
    assert.deepEqual(
      admit([addedRecord], {
        [path.posix.basename(addedRecord)]: [holder],
      }),
      [],
      holder,
    );
    assert.deepEqual(
      admit([addedDirectory + "observation.json"], {
        "go-c-root-hosted-2137-10-31": [holder],
      }),
      [],
      holder,
    );
  }
  for (const file of [
    // A directory that held a file at the start, even one deleted since.
    "docs/measurements/occupied-2137/new.json",
    "docs/measurements/vacated-2137/record.json",
    "docs/measurements/artifact-identities-2026-10-21/new-record.json",
    "docs/measurements/a/b/deep.json",
    "docs/measurements/record.jsonl",
    // Not a regular data file in the checkout.
    "docs/measurements/executable-2137.json",
    // Not present in the checkout, or present at the start.
    "docs/measurements/absent-2137.json",
    "docs/measurements/existing-record-2137.json",
    // The same file or directory as an existing one on a case-insensitive checkout.
    "docs/measurements/IMPACT-darwin-2137.json",
    "docs/measurements/Occupied-2137/cased.json",
    // Names Windows cannot check out.
    "docs/measurements/NUL.json",
    "docs/measurements/com1/record.json",
    "docs/measurements/round./data.json",
    "docs/measurements/round /data.json",
  ])
    assert.deepEqual(admit([file]), [], file);
  // Two spellings added together are one file or directory when case folds.
  for (const pair of [
    [
      "docs/measurements/survey-2137.json",
      "docs/measurements/SURVEY-2137.json",
    ],
    [
      "docs/measurements/Batch-2137/first.json",
      "docs/measurements/batch-2137/second.json",
    ],
  ])
    assert.deepEqual(admit(pair), [], pair.join(" "));
  // Near misses: an internal dot, and siblings in one exactly spelled new
  // directory, are ordinary.
  assert.deepEqual(admit(["docs/measurements/round.1/data.json"]), [
    "docs/measurements/round.1/data.json",
  ]);
  // A reserved name only as a prefix is an ordinary name.
  assert.deepEqual(admit(["docs/measurements/nullable-2137.json"]), [
    "docs/measurements/nullable-2137.json",
  ]);
  // Any tracked link, including a linked record, could reach a record
  // without naming it.
  for (const link of [
    "scripts/current-observation",
    "docs/measurements/linked-2137.json",
  ])
    assert.deepEqual(
      admitAddedMeasurementRecords({
        added: [addedRecord, link],
        startFiles: startForAdmission,
        checkout: [
          ...checkoutForAdmission,
          { path: link, type: "blob", mode: "120000" },
        ],
        referencedBy: () => [],
      }),
      [],
      link,
    );
  // A bulk import is left to full verification without any search.
  const bulk = Array.from(
    { length: 257 },
    (_, index) => `docs/measurements/bulk-${index}-2137.json`,
  );
  const bulkSearches: string[] = [];
  assert.deepEqual(
    admitAddedMeasurementRecords({
      added: bulk,
      startFiles: startForAdmission,
      checkout: bulk.map((file) => ({
        path: file,
        type: "blob",
        mode: "100644",
      })),
      referencedBy: (name: string) => {
        bulkSearches.push(name);
        return [];
      },
    }),
    [],
  );
  assert.deepEqual(bulkSearches, []);
  assert.throws(
    () => admit(["docs/measurements/../escape.json"]),
    /Invalid added-record inventory/u,
  );
  assert.throws(
    () =>
      admitAddedMeasurementRecords({
        added: [addedRecord],
        startFiles: startForAdmission,
        checkout: checkoutForAdmission,
        referencedBy: () => "scripts/reader.mjs",
      }),
    /Invalid reference search result/u,
  );
});
test("CI docs plus admitted added records keep only the Markdown controls, and unadmitted records stay full", () => {
  const markdown = plan(["README.md"]);
  // The shapes of two docs-only Gate A PRs: Markdown plus one new record.
  for (const changed of [
    ["docs/GATE-A-PLAN-2137.md", "docs/PERFORMANCE.md", addedRecord],
    ["docs/GATE-A-PLAN-2137.md", addedDirectory + "observation.json"],
  ]) {
    const record = changed.at(-1)!;
    const admitted = plan(changed, { addedMeasurementRecords: [record] });
    assert.equal(admitted.mode, "affected", record);
    assert.equal(admitted.hostValidation, "not-selected");
    assert.deepEqual(selected(admitted), []);
    assert.deepEqual(admitted.sharedTestFiles, markdown.sharedTestFiles);
    const refused = plan(changed);
    assert.equal(refused.mode, "full", record);
    assert.match(refused.reason, /Unclassified input changed/u);
  }
  // A declared native consumer is still selected.
  const owned = plan([addedRecord], {
    addedMeasurementRecords: [addedRecord],
    inputs: { ...inputs, [addedRecord]: ["csharp-context-arm64"] },
  });
  assert.deepEqual(selected(owned), ["csharp-context-arm64"]);
  // Admission covers only the named record, not its neighbours.
  assert.equal(
    plan([addedRecord, "docs/measurements/other-2137.json"], {
      addedMeasurementRecords: [addedRecord],
    }).mode,
    "full",
  );
  for (const invalid of [
    ["docs/measurements/artifact-identities-2026-10-21/new-record.json"],
    ["docs/measurements/a/b/deep.json"],
    ["scripts/reader.mjs"],
    "docs/measurements/x.json",
  ])
    assert.match(
      plan([addedRecord], { addedMeasurementRecords: invalid }).reason,
      /Invalid added measurement record admission/u,
    );
  for (const options of [
    { contractCurrent: false },
    { eventName: "workflow_dispatch" },
  ])
    assert.equal(
      plan([addedRecord], {
        addedMeasurementRecords: [addedRecord],
        ...options,
      }).mode,
      "full",
    );
});
test("CI added-record admission reads the Git range and committed names of a real checkout", async (t) => {
  const directory = await fixture(t, {
    "docs/measurements/existing-2137.json": "{}\n",
    "docs/measurements/occupied-2137/older.json": "{}\n",
    "docs/measurements/vacated-2137/README.md": "Vacated\n",
    "scripts/reader.mjs": 'readFile("docs/measurements/named-2137.json")\n',
    "scripts/hidden-reader.mjs":
      'readFile("docs/measurements/hidden-2137.json")\n',
    // On a case-insensitive checkout this opens cased-2137.json.
    "scripts/cased-reader.mjs":
      'readFile("docs/measurements/CASED-2137.JSON")\n',
  });
  const git = (...args: string[]) =>
    execFileSync("git", ["-c", "commit.gpgsign=false", ...args], {
      cwd: directory,
      encoding: "utf8",
    }).trim();
  git("init", "--initial-branch=main");
  git("config", "user.email", "ci@example.invalid");
  git("config", "user.name", "Synthetic CI");
  git("add", ".");
  git("commit", "-m", "base");
  const base = git("rev-parse", "HEAD");
  // A side commit that the merge-base form must not treat as the start.
  git("switch", "-c", "side");
  // Added on both lines of history: new since the merge base, but already
  // present at the side tip.
  for (const file of ["side-2137.json", "both-2137.json"])
    await writeFile(path.join(directory, "docs/measurements", file), "{}\n");
  git("add", ".");
  git("commit", "-m", "side");
  const side = git("rev-parse", "HEAD");
  git("switch", "main");
  const head = {
    "docs/PLAN.md": "Records: free-2137.json and run-2137/\n",
    "docs/measurements/existing-2137.json": '{"changed":137}\n',
    "docs/measurements/free-2137.json": "{}\n",
    "docs/measurements/both-2137.json": "{}\n",
    "docs/measurements/named-2137.json": "{}\n",
    "docs/measurements/hidden-2137.json": "{}\n",
    "docs/measurements/cased-2137.json": "{}\n",
    "docs/measurements/occupied-2137/new.json": "{}\n",
    "docs/measurements/vacated-2137/record.json": "{}\n",
    "docs/measurements/run-2137/observation.json":
      '{"self":"docs/measurements/run-2137/observation.json"}\n',
  };
  for (const [file, text] of Object.entries(head)) {
    await mkdir(path.dirname(path.join(directory, file)), { recursive: true });
    await writeFile(path.join(directory, file), text);
  }
  await rm(path.join(directory, "docs/measurements/vacated-2137/README.md"));
  git("add", "-A");
  git("commit", "-m", "head");
  const end = git("rev-parse", "HEAD");
  // An unreadable working file still names its record in the commit.
  if (process.platform !== "win32")
    await chmod(path.join(directory, "scripts/hidden-reader.mjs"), 0o000);
  try {
    const expected = [
      "docs/measurements/both-2137.json",
      "docs/measurements/free-2137.json",
      "docs/measurements/run-2137/observation.json",
    ];
    assert.deepEqual(
      addedMeasurementRecordAdmission({
        start: base,
        end,
        repository: directory,
      }),
      expected,
    );
    assert.deepEqual(
      addedMeasurementRecordAdmission({
        start: side,
        end,
        mergeBase: true,
        repository: directory,
      }),
      expected,
    );
    // Measured from the side tip itself, the shared record is not new.
    assert.deepEqual(
      addedMeasurementRecordAdmission({
        start: side,
        end,
        repository: directory,
      }),
      expected.filter((file) => !file.includes("both-2137")),
    );
    // An unreadable range or an exhausted search budget admits nothing.
    for (const options of [
      { start: "f".repeat(40), end },
      { start: base, end, budgetMs: 0 },
    ])
      assert.deepEqual(
        addedMeasurementRecordAdmission({ ...options, repository: directory }),
        [],
      );
    // A committed link anywhere in the checkout refuses every record.
    if (process.platform !== "win32") {
      await symlink(
        "../docs/measurements/later-2137.json",
        path.join(directory, "scripts/current-observation"),
      );
      git("add", "scripts/current-observation");
      git("commit", "-m", "link");
      assert.deepEqual(
        addedMeasurementRecordAdmission({
          start: base,
          end: git("rev-parse", "HEAD"),
          repository: directory,
        }),
        [],
      );
    }
  } finally {
    if (process.platform !== "win32")
      await chmod(path.join(directory, "scripts/hidden-reader.mjs"), 0o644);
  }
});
// Sites that compose a path under docs/measurements, or reach docs/ as a
// whole, rather than naming one record.
const dynamicMeasurementReader =
  /["'`/]measurements(?:\/(?![A-Za-z0-9._-])|(?![A-Za-z0-9._/-]))|measurements\/[A-Za-z0-9._/-]*(?:["'`]\s*\+|\$\{|\*)|(?:readdir|opendir|glob|walk|listdir|scandir|iterdir)[^\n]*["'`/]docs(?![A-Za-z0-9._-])|["'`/]docs\/["'`]|["'`/]docs\/?["'`][^\n]*(?:readdir|opendir|glob|walk|listdir|scandir|iterdir)/gu;
test("CI dynamic measurement reader pattern finds composed and globbed paths but not named records", () => {
  for (const site of [
    "readFile('docs/measurements/' + name)",
    "readFile(`docs/measurements/${name}`)",
    "ls docs/measurements/*.json",
    'path.join(root, "docs", "measurements", name)',
    "readdirSync('docs/measurements')",
    "new URL('../docs/' + name, base)",
    "readdirSync('docs', { recursive: true })",
    "readFile('docs/measurements/run-' + id + '.json')",
    "readFile(`docs/measurements/run-${id}.json`)",
    '"verify": "node check.mjs docs/measurements/run-*.json"',
    "glob('docs/**/*.json')",
  ])
    assert.notEqual(site.match(dynamicMeasurementReader), null, site);
  for (const site of [
    "readFile('docs/measurements/evaluation-2137.json')",
    "readFile(`docs/measurements/run-2137/observation.json`)",
    'issues.add("unknown-measurements")',
    "arm.measurements.slotElapsedMs",
    "// documentation measurements are data",
    "docs/PLAN.md",
    "cp -r docs/ out/",
  ])
    assert.equal(site.match(dynamicMeasurementReader), null, site);
});
/**
 * Index blobs by path, read from Git rather than the filesystem: a tracked
 * symlink yields its link text, never the file it points to, and a dangling
 * or directory link cannot make the scan fail.
 */
function trackedBlobs(cwd: string | URL) {
  const entries = execFileSync("git", ["ls-files", "-s", "-z"], {
    cwd,
    encoding: "utf8",
  })
    .split("\0")
    .filter(Boolean)
    .map((row) => {
      const [meta, file] = row.split("\t") as [string, string];
      const [mode, object] = meta.split(" ") as [string, string];
      return { file, mode, object };
    });
  const output = execFileSync("git", ["cat-file", "--batch"], {
    cwd,
    input: entries.map((entry) => entry.object).join("\n") + "\n",
    maxBuffer: 1024 * 1048576,
  });
  const blobs = new Map<string, { mode: string; bytes: Buffer }>();
  let offset = 0;
  for (const entry of entries) {
    const end = output.indexOf(10, offset);
    const [object, type, size] = output
      .subarray(offset, end)
      .toString("utf8")
      .split(" ");
    assert.equal(object, entry.object);
    assert.equal(type, "blob");
    const bytes = output.subarray(end + 1, end + 1 + Number(size));
    blobs.set(entry.file, { mode: entry.mode, bytes });
    offset = end + 1 + Number(size) + 1;
  }
  return blobs;
}
test("CI reader scan reads tracked symlinks as their link text", async (t) => {
  const directory = await fixture(t, {
    "scripts/reader.mjs": "readdirSync('docs', { recursive: true })\n",
  });
  const git = (...args: string[]) =>
    execFileSync("git", ["-c", "commit.gpgsign=false", ...args], {
      cwd: directory,
      encoding: "utf8",
    });
  git("init", "--initial-branch=main");
  if (process.platform !== "win32") {
    await symlink("reader.mjs", path.join(directory, "scripts/linked.mjs"));
    await symlink("absent.mjs", path.join(directory, "scripts/dangling.mjs"));
    await symlink("..", path.join(directory, "scripts/parent"));
  }
  git("add", ".");
  const blobs = trackedBlobs(directory);
  const count = (file: string) =>
    blobs.get(file)!.bytes.toString("utf8").match(dynamicMeasurementReader)
      ?.length ?? 0;
  // The regular reader is counted once; links contribute their own text.
  assert.equal(count("scripts/reader.mjs"), 1);
  if (process.platform !== "win32") {
    assert.equal(blobs.get("scripts/linked.mjs")!.mode, "120000");
    assert.equal(
      blobs.get("scripts/linked.mjs")!.bytes.toString(),
      "reader.mjs",
    );
    assert.equal(count("scripts/linked.mjs"), 0);
    assert.equal(
      blobs.get("scripts/dangling.mjs")!.bytes.toString(),
      "absent.mjs",
    );
    assert.equal(blobs.get("scripts/parent")!.bytes.toString(), "..");
  }
});
test("CI code that builds names under docs/measurements at run time is a reviewed finite set", async () => {
  // Added-record admission searches for the record's name. Code that composes
  // names under the measurements directory, or reaches docs/ as a whole, could
  // read a new record without naming it, so each site is reviewed here.
  const reviewed: Record<string, number> = {
    // Patterns, prefixes and comments that name a path shape rather than read one.
    "scripts/audit-context-grammars.mjs": 1,
    "scripts/ci-impact.mjs": 3,
    "test/context-runtime-proof-ci.test.ts": 3,
    "test/ci-impact.test.ts": 22,
    // Attributes for existing directories; a new record joins none of them.
    ".gitattributes": 8,
    // Formatter exclusions, one a glob for future consumer-trace directories.
    // They skip formatting a matching record and read none.
    ".prettierignore": 2,
    // Node producer bundle archives under the bundle's own docs/ directory.
    "scripts/acquire-node-original-inputs.mjs": 1,
    "scripts/producer-qualification/node-original-profile.mjs": 3,
    "test/node-original-transport-posix.test.ts": 1,
    // Readers below loop over literal record names, or follow a name stored in
    // an existing record (agent-pilot-v1.json), so a new record is never read.
    "test/agent-evaluation.test.ts": 1,
    "test/evaluation.test.ts": 1,
    "test/external-evaluation.test.ts": 1,
    "test/external-ruff.test.ts": 1,
    "test/impact.test.ts": 1,
    // These check that a path stored in a record lies under docs/measurements/:
    // the Binaryen notice record's bodies and the A04 record's consumer traces.
    // Naming a new record there is a non-Markdown holder, so it is not admitted.
    ".github/binaryen-producer/notice_record.py": 1,
    "scripts/producer-qualification/gcc12-attestation.py": 2,
    // The Fantomas replay names both records and inventories one existing notice directory.
    "scripts/producer-qualification/fantomas-bundled-assembly-notices.py": 1,
  };
  // That reason holds for the reviewed bytes only: any edit to one of these
  // readers needs a fresh review of which names it can reach.
  const reviewedReaders: Record<string, string> = {
    "test/agent-evaluation.test.ts": "d80dc2305e6d48d40ebded782755618151f6b8b6",
    "test/evaluation.test.ts": "985d415548555aab36fdfcd15dc476e936b39348",
    "test/external-evaluation.test.ts":
      "a93b13fdf6409c745aa804e7af5f979fad884f97",
    "test/external-ruff.test.ts": "90ad1694b001ce8b43ef48b323f7077f4aacdeeb",
    "test/impact.test.ts": "7c90cf66238d20f985bd71e84e76f5f667cd1661",
    ".github/binaryen-producer/notice_record.py":
      "1bdffe9c21fcad9434efa576341ca737d30f360e",
    "scripts/producer-qualification/gcc12-attestation.py":
      "91e76fb5534ff0c58dc3592b8b858443f03ebc68",
    "scripts/producer-qualification/fantomas-bundled-assembly-notices.py":
      "33c79e8b3fbbe5f209d0810b25f8e952b37d090d",
  };
  // Prose, retained data, locks and generated path inventories are not read
  // as code; every other tracked file is, including root configuration.
  const notCode = new Set([
    "package-lock.json",
    "scripts/ci-development-inventory.json",
    "scripts/ci-native-inputs.json",
  ]);
  const checkout = fileURLToPath(root);
  const actual: Record<string, number> = {};
  const blobs = trackedBlobs(root);
  for (const [file, { bytes }] of blobs) {
    if (
      file.startsWith("docs/") ||
      /\.(?:md|lock)$/u.test(file) ||
      notCode.has(file)
    )
      continue;
    if (bytes.includes(0)) continue;
    const count =
      bytes.toString("utf8").match(dynamicMeasurementReader)?.length ?? 0;
    if (count) actual[file] = count;
  }
  assert.deepEqual(actual, reviewed);
  for (const [file, blob] of Object.entries(reviewedReaders)) {
    assert.equal(blobs.get(file)?.mode, "100644", file);
    assert.equal(
      execFileSync(
        "git",
        ["hash-object", "--path", file, path.join(checkout, file)],
        { encoding: "utf8", cwd: root },
      ).trim(),
      blob,
      file,
    );
  }
});
test("CI admitted records keep the A02 identity guard, which reads docs/ directories its map names", async () => {
  // The scan above finds names written in code. The A02 guard instead
  // enumerates the directories its map lists, docs/ ones included, so it can
  // reach a record that no file names. It stays covered only because its test
  // is a shared control of every affected plan, which admission keeps.
  const a02 = await import(
    new URL("scripts/gate-a-a02-identities.mjs", root).href
  );
  const map = JSON.parse(await readFile(new URL(a02.MAP_PATH, root), "utf8"));
  assert.ok(
    map.sources.some((source: { directory: string }) =>
      source.directory.startsWith("docs/"),
    ),
  );
  for (const record of [addedRecord, addedDirectory + "observation.json"]) {
    const admitted = plan([record], { addedMeasurementRecords: [record] });
    assert.equal(admitted.mode, "affected", record);
    assert.ok(
      admitted.sharedTestFiles.includes(
        "dist/test/gate-a-a02-identities.test.js",
      ),
      record,
    );
  }
});
test("CI stale contracts and non-PR events select the complete inventory while missing history does not broaden known PR inputs", () => {
  for (const baseline of [null, { complete: false }]) {
    const result = plan(["test/gate-scala-extensions.test.ts"], { baseline });
    assert.deepEqual(selected(result), ["scala-extensions-arm64"]);
    assert.equal(result.baseline, null);
    assert.ok(
      result.sharedTestFiles.includes(
        "dist/test/gate-scala-extensions.test.js",
      ),
    );
    assert.ok(
      !result.sharedTestFiles.includes("dist/test/gate-context-csharp.test.js"),
    );
  }
  for (const options of [
    { contractCurrent: false },
    { eventName: "push" },
    { eventName: "schedule" },
    { eventName: "workflow_dispatch" },
  ])
    assert.deepEqual(
      selected(plan(["test/gate-scala-extensions.test.ts"], options)),
      jobs,
    );
  for (const changed of [
    [],
    ["../outside"],
    ["/absolute"],
    Array(10001).fill("README.md"),
  ])
    assert.deepEqual(selected(plan(changed)), jobs);
  const unknown = structuredClone(inputs);
  unknown["test/gate-scala-extensions.test.ts"] = ["unknown-job"];
  assert.throws(
    () => validateInputContract(unknown, jobs),
    /Unknown CI input owner/,
  );
});
test("CI completion requires selected jobs to pass and reports omitted jobs as unselected", () => {
  const result = plan(["test/gate-scala-extensions.test.ts"]);
  const needs = Object.fromEntries(
    ["ci-plan", "checks", "full-suite-shards", "host-validation", ...jobs].map(
      (id) => [
        id,
        {
          result:
            id === "scala-extensions-arm64" ||
            ["ci-plan", "checks"].includes(id)
              ? "success"
              : "skipped",
        },
      ],
    ),
  );
  const receipt = requireCiCompletion(result, needs);
  assert.equal(receipt.complete, true);
  assert.deepEqual(receipt.selectedNativeJobs, ["scala-extensions-arm64"]);
  assert.ok(receipt.notSelectedNativeJobs.includes("jvm-wrappers-arm64"));
  for (const id of ["ci-plan", "checks", "scala-extensions-arm64"])
    for (const status of ["failure", "cancelled", "skipped"]) {
      const broken = structuredClone(needs);
      broken[id].result = status;
      assert.throws(
        () => requireCiCompletion(result, broken),
        /outcome disagrees/,
      );
    }
  const missing = structuredClone(needs);
  delete missing["scala-extensions-arm64"];
  assert.throws(
    () => requireCiCompletion(result, missing),
    /inventory differs/,
  );
  const falseBaseline = { ...result, baseline: null };
  const withoutBaseline = requireCiCompletion(falseBaseline, needs);
  assert.equal(withoutBaseline.fullRevisionVerification, false);
  assert.equal(withoutBaseline.omittedJobsQualified, false);
  const unnecessaryHost = structuredClone(needs);
  unnecessaryHost["host-validation"].result = "success";
  assert.throws(
    () => requireCiCompletion(result, unnecessaryHost),
    /outcome disagrees/,
  );
  assert.throws(
    () =>
      requireCiCompletion(
        { ...result, mode: "full", hostValidation: "required" },
        needs,
      ),
    /cannot omit/,
  );
  const unexpected = structuredClone(needs);
  unexpected["jvm-wrappers-arm64"].result = "success";
  assert.throws(
    () => requireCiCompletion(result, unexpected),
    /outcome disagrees/,
  );
});
test("CI completion YAML policy admits failed dependencies and skips a canceled workflow", () => {
  // A closed model of the documented GitHub status functions, applied to the
  // actual YAML scalar. This does not execute GitHub's hosted scheduler.
  const condition =
    /^\$\{\{\s*(!?)(always|cancelled|success|failure)\(\)\s*\}\}$/u.exec(
      workflow.jobs["ci-complete"].if,
    );
  assert.ok(
    condition,
    "Completion requires an explicit supported status condition",
  );
  const eligible = (workflowCanceled: boolean, dependencies: string[]) => {
    const status: Record<string, boolean> = {
      always: true,
      cancelled: workflowCanceled,
      success:
        !workflowCanceled && dependencies.every((value) => value === "success"),
      failure: dependencies.includes("failure"),
    };
    const value = status[condition[2]!];
    assert.equal(typeof value, "boolean");
    return condition[1] === "!" ? !value : value;
  };
  for (const result of ["success", "failure", "skipped"]) {
    assert.equal(
      eligible(false, ["success", result]),
      true,
      `Aggregate stays eligible after dependency ${result}`,
    );
    assert.equal(
      eligible(true, ["success", result]),
      false,
      `A canceled workflow does not retain aggregate work after ${result}`,
    );
  }
  const selected = plan(["test/gate-scala-extensions.test.ts"]);
  const needs: Record<string, { result: string }> = Object.fromEntries(
    ["ci-plan", "checks", "full-suite-shards", "host-validation", ...jobs].map(
      (id) => [
        id,
        {
          result:
            id === "scala-extensions-arm64"
              ? "failure"
              : ["ci-plan", "checks"].includes(id)
                ? "success"
                : "skipped",
        },
      ],
    ),
  );
  assert.equal(
    eligible(
      false,
      Object.values(needs).map((row) => row.result),
    ),
    true,
  );
  assert.throws(
    () => requireCiCompletion(selected, needs),
    /outcome disagrees/,
    "Reaching the aggregate after a dependency failure still refuses completion",
  );
});
test("CI managed pull-request branches avoid duplicate push workflows while tags retain verification", () => {
  assert.deepEqual(workflow.on.push["branches-ignore"], [
    "pr/**",
    "agent/**",
    "dependabot/**",
    "fix/**",
    "feat/scoped-release-signatures",
  ]);
  assert.deepEqual(workflow.on.push.tags, ["**"]);
  assert.ok(Object.hasOwn(workflow.on, "pull_request"));
  assert.ok(Object.hasOwn(workflow.on, "workflow_dispatch"));
  assert.ok(
    Array.isArray(workflow.on.schedule) && workflow.on.schedule.length > 0,
  );
});

test("CI initial wave stays within the free runner ceiling and native fanout requires successful planning", () => {
  const variants = (job: {
    strategy?: { matrix?: Record<string, unknown[]> };
  }) => {
    const matrix = job.strategy?.matrix;
    return !matrix
      ? 1
      : matrix.include
        ? matrix.include.length
        : Object.values(matrix).reduce((n, values) => n * values.length, 1);
  };
  const initial = Object.entries(workflow.jobs).filter(
    ([id, job]) =>
      id !== "ci-complete" &&
      !(job as { needs?: string[] }).needs?.includes("actionlint"),
  );
  const initialJobs = initial.reduce(
    (n, [, job]) => n + variants(job as Parameters<typeof variants>[0]),
    0,
  );
  assert.ok(
    initialJobs > 0 && initialJobs <= 20,
    "Initial CI wave exceeds the free runner ceiling",
  );
  assert.deepEqual(workflow.jobs["jvm-wrappers-arm64"].needs, [
    "ci-plan",
    "actionlint",
  ]);
  for (const id of jobs) {
    const job = workflow.jobs[id];
    assert.ok(job.needs.includes("ci-plan"));
    assert.ok(job.if.includes("always() && !cancelled()"));
    assert.ok(job.if.includes("needs.ci-plan.result == 'success'"));
    assert.equal(job.if.includes("needs.actionlint.result"), false);
    assert.ok(job.if.includes("selected['" + id + "']"));
  }
  assert.deepEqual(
    workflow.jobs["ci-complete"].needs.toSorted(),
    [
      "ci-plan",
      "checks",
      "full-suite-shards",
      "host-validation",
      ...jobs,
    ].sort(),
  );
  assert.deepEqual(workflow.jobs["dotnet-generator-extensions-arm64"].needs, [
    "ci-plan",
    "actionlint",
  ]);
  assert.deepEqual(workflow.jobs["fsharp-format-arm64"].needs, [
    "ci-plan",
    "actionlint",
  ]);
  assert.equal(workflow.jobs["ci-complete"].if, "${{ !cancelled() }}");
  assert.ok(workflow.on.schedule.length > 0);
  assert.ok(Object.hasOwn(workflow.on, "workflow_dispatch"));
});

test("CI exact-base evidence rejects incomplete failed skipped duplicate wrong-commit and wrong-job runs", () => {
  const expectedNames = workflowJobNames(workflow);
  const run = {
    id: 1,
    head_sha: baseline.commit,
    head_branch: "main",
    event: "push",
    status: "completed",
    conclusion: "success",
    html_url: baseline.run,
  };
  const result = {
    total_count: expectedNames.length,
    jobs: expectedNames.map((name: string, i: number) => ({
      id: i + 1,
      run_id: 1,
      name,
      status: "completed",
      conclusion: "success",
    })),
  };
  assert.deepEqual(
    acceptFullBaseline(run, result, { base: baseline.commit, expectedNames }),
    { ...baseline, jobs: expectedNames.length },
  );
  for (const patch of [
    { head_sha: "b".repeat(40) },
    { head_branch: "other" },
    { event: "pull_request" },
    { status: "in_progress" },
    { conclusion: "failure" },
  ])
    assert.equal(
      acceptFullBaseline({ ...run, ...patch }, result, {
        base: baseline.commit,
        expectedNames,
      }),
      null,
    );
  for (const patch of [
    { run_id: 2 },
    { name: "different-job" },
    { status: "in_progress" },
    { conclusion: "skipped" },
    { conclusion: "failure" },
    { conclusion: "cancelled" },
  ]) {
    const wrong = structuredClone(result);
    Object.assign(wrong.jobs[0]!, patch);
    assert.equal(
      acceptFullBaseline(run, wrong, { base: baseline.commit, expectedNames }),
      null,
    );
  }
  const short = structuredClone(result);
  short.jobs.pop();
  assert.equal(
    acceptFullBaseline(run, short, { base: baseline.commit, expectedNames }),
    null,
  );
  const duplicate = structuredClone(result);
  duplicate.jobs[1] = duplicate.jobs[0]!;
  assert.equal(
    acceptFullBaseline(run, duplicate, {
      base: baseline.commit,
      expectedNames,
    }),
    null,
  );
  assert.equal(
    acceptFullBaseline(
      run,
      { total_count: 0, jobs: [] },
      { base: baseline.commit, expectedNames },
    ),
    null,
  );
});

test("CI a successful pre-split JVM baseline cannot qualify the expanded phase inventory", () => {
  const previous = structuredClone(workflow);
  delete previous.jobs["jvm-wrappers-arm64"].strategy;
  const priorNames = workflowJobNames(previous);
  const expectedNames = workflowJobNames(workflow);
  assert.equal(expectedNames.length, priorNames.length + 2);
  assert.ok(priorNames.includes("jvm-wrappers-arm64"));
  for (const phase of ["baseline", "acceptance", "guards-regressions"])
    assert.ok(expectedNames.includes("jvm-wrappers-arm64 (" + phase + ")"));
  const run = {
    id: 1,
    head_sha: baseline.commit,
    head_branch: "main",
    event: "push",
    status: "completed",
    conclusion: "success",
    html_url: baseline.run,
  };
  const result = {
    total_count: priorNames.length,
    jobs: priorNames.map((name: string, index: number) => ({
      id: index + 1,
      run_id: 1,
      name,
      status: "completed",
      conclusion: "success",
    })),
  };
  assert.equal(
    acceptFullBaseline(run, result, { base: baseline.commit, expectedNames }),
    null,
  );
  assert.deepEqual(selected(plan(["test/jvm-wrapper-phases.test.ts"])), [
    "jvm-wrappers-arm64",
  ]);
  assert.deepEqual(
    selected(plan(["scripts/jvm-wrapper-phase-evidence.mjs"])),
    jobs,
  );
});

test("CI full-suite shard runners retain their package cache before Linux installed-container acceptance", () => {
  const steps = workflow.jobs["full-suite-shards"].steps;
  const cache = steps.findIndex(
    (step: { run?: string }) =>
      step.run === "node scripts/prepare-package-cache.mjs",
  );
  assert.ok(cache >= 0);
  assert.equal(
    steps[cache].if,
    "env.CHECKTRAIL_CI_MODE == 'full' && (matrix.os == 'ubuntu-26.04' && matrix.node == '22')",
  );
  for (const script of [
    "verify-review-container.mjs",
    "verify-task-store-container.mjs",
  ])
    assert.ok(
      steps.findIndex(
        (step: { run?: string }) => step.run === "node scripts/" + script,
      ) > cache,
    );
  assert.equal(
    workflow.jobs["host-validation"].steps.filter(
      (step: { run?: string }) =>
        step.run === "node scripts/prepare-package-cache.mjs",
    ).length,
    1,
  );
});

test("CI full baseline pagination admits every declared job across page boundaries in one run attempt", async () => {
  for (const count of [1, 100, 101, 205]) {
    const expectedNames = Array.from(
      { length: count },
      (_, i) => "job-" + String(i).padStart(3, "0"),
    );
    const run = {
      id: 1,
      head_sha: baseline.commit,
      head_branch: "main",
      event: "push",
      status: "completed",
      conclusion: "success",
      html_url: baseline.run,
    };
    const jobs = expectedNames.map((name, i) => ({
      id: i + 1,
      run_id: 1,
      name,
      status: "completed",
      conclusion: "success",
    }));
    const endpoint =
      "https://api.github.com/repos/example/project/actions/runs/1/attempts/2/jobs";
    const requests: string[] = [];
    const receipt = await requestFullBaselineJobs(
      async (url: string) => {
        requests.push(url);
        const page = requests.length;
        return {
          total_count: count,
          jobs: jobs.slice((page - 1) * 100, page * 100),
        };
      },
      endpoint,
      count,
    );
    assert.deepEqual(
      requests,
      Array.from(
        { length: Math.ceil(count / 100) },
        (_, i) => endpoint + "?per_page=100&page=" + (i + 1),
      ),
    );
    assert.deepEqual(
      acceptFullBaseline(run, receipt, {
        base: baseline.commit,
        expectedNames,
      }),
      { ...baseline, jobs: count },
    );
    if (count > 100)
      assert.equal(
        acceptFullBaseline(
          run,
          { total_count: count, jobs: jobs.slice(0, 100) },
          { base: baseline.commit, expectedNames },
        ),
        null,
      );
  }
});

test("CI full baseline pagination rejects missing changing duplicate and malformed continuation pages", async () => {
  const jobs = Array.from({ length: 101 }, (_, i) => ({ id: i + 1 }));
  for (const bad of [
    { total_count: 101, jobs: [] },
    { total_count: 102, jobs: jobs.slice(100) },
    { total_count: 101, jobs: jobs.slice(0, 1) },
    { total_count: 101, jobs: null },
  ]) {
    const requests: string[] = [];
    await assert.rejects(
      requestFullBaselineJobs(
        async (url: string) => {
          requests.push(url);
          return requests.length === 1
            ? { total_count: 101, jobs: jobs.slice(0, 100) }
            : bad;
        },
        "attempt-jobs",
        101,
      ),
      /Baseline job|Duplicate baseline/,
    );
    assert.equal(requests.length, 2);
  }
  for (const count of [0, 1.5, 1001]) {
    let requested = false;
    await assert.rejects(
      requestFullBaselineJobs(
        async () => {
          requested = true;
        },
        "attempt-jobs",
        count,
      ),
      /bounded pagination/,
    );
    assert.equal(requested, false);
  }
});

test("CI passive mutation guard receipt labels do not select native cohorts while explicit invocations still do", async () => {
  const actual = await buildNativeInputs({
    workflow: {
      jobs: {
        passive: {
          steps: [{ run: "node scripts/verify-mutation-guards.mjs passive" }],
        },
        native: {
          steps: [
            {
              run: "node scripts/verify-required-native-tests.mjs mutation-vitest",
            },
          ],
        },
      },
    },
    requirements: {
      "mutation-runners": [{ file: "dist/test/native-cohort.test.js" }],
      "mutation-vitest": [{ file: "dist/test/native-cohort.test.js" }],
    },
    files: [
      "scripts/verify-mutation-guards.mjs",
      "scripts/verify-required-native-tests.mjs",
      "test/native-cohort.test.ts",
      "test/passive-cohort.test.ts",
    ],
    readText: (file: string) =>
      Promise.resolve(
        file === "scripts/verify-mutation-guards.mjs"
          ? 'import "../test/passive-cohort.test.js"; const receipt = {profile: "mutation-runners"};'
          : "",
      ),
  });
  assert.deepEqual(actual["test/passive-cohort.test.ts"], ["passive"]);
  assert.deepEqual(actual["test/native-cohort.test.ts"], ["native"]);
});

test("CI planner accepts reordered ownership objects and still rejects changed ownership", async (t) => {
  const reversed = Object.fromEntries(Object.entries(inputs).reverse());
  assert.deepEqual(reversed, inputs);
  assert.notEqual(JSON.stringify(reversed), JSON.stringify(inputs));
  const altered = structuredClone(inputs) as Record<string, string[]>;
  const changed = Object.keys(altered).find(
    (file) => altered[file]!.length < jobs.length,
  )!;
  const extra = jobs.find((id: string) => !altered[changed]!.includes(id))!;
  altered[changed] = [...altered[changed]!, extra].sort();
  const base = "a".repeat(40);
  const run = {
    id: 17,
    run_attempt: 1,
    head_sha: base,
    head_branch: "main",
    event: "push",
    status: "completed",
    conclusion: "success",
    html_url: "https://github.com/example/project/actions/runs/17",
  };
  const names = workflowJobNames(workflow);
  const baselineJobs = names.map((name: string, index: number) => ({
    id: index + 1,
    run_id: run.id,
    name,
    status: "completed",
    conclusion: "success",
  }));
  const directory = await fixture(t, {
    "event.json": JSON.stringify({
      pull_request: { base: { sha: base }, head: { sha: "b".repeat(40) } },
    }),
    output: "",
    summary: "",
  });
  for (const [variant, contract, expectedMode, changedFiles] of [
    ["reordered", reversed, "affected", ["docs/README.md"]],
    ["generated-map", inputs, "affected", ["scripts/ci-native-inputs.json"]],
    ["changed", altered, "full", ["scripts/ci-native-inputs.json"]],
  ] as const) {
    const loader = path.join(directory, variant + ".mjs");
    const marker = path.join(directory, variant + ".json");
    await writeFile(
      loader,
      `
import assert from "node:assert/strict";
import fs from "node:fs";
import child from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
const contract = ${JSON.stringify(contract)};
const run = ${JSON.stringify(run)};
const jobs = ${JSON.stringify(baselineJobs)};
const counts = {contractReads:0,diffCalls:0,apiCalls:0};
const originalRead = fs.promises.readFile;
fs.promises.readFile = async (...args) => {
  if(args[0] === "scripts/ci-native-inputs.json") { counts.contractReads++;return JSON.stringify(contract); }
  return originalRead(...args);
};
const originalExec = child.execFileSync;
child.execFileSync = (executable,args,...options) => {
  if(executable === "git" && args[0] === "diff") { counts.diffCalls++;return ${JSON.stringify(changedFiles.join("\0") + "\0")}; }
  return originalExec(executable,args,...options);
};
syncBuiltinESMExports();
globalThis.fetch = async (address, options) => {
  counts.apiCalls++;
  assert.equal(options.headers.Authorization,"Bearer synthetic-token");
  const url = new URL(address);
  assert.equal(url.origin,"https://api.github.com");
  let body;
  if(url.pathname === "/repos/example/project/actions/workflows/ci.yml/runs") {
    assert.equal(url.searchParams.get("head_sha"),run.head_sha);
    body={workflow_runs:[run]};
  } else {
    assert.equal(url.pathname,"/repos/example/project/actions/runs/17/attempts/1/jobs");
    assert.equal(url.searchParams.get("per_page"),"100");
    const page=Number(url.searchParams.get("page"));assert.ok(page>=1 && page<=Math.ceil(jobs.length/100));
    body={total_count:jobs.length,jobs:jobs.slice((page-1)*100,page*100)};
  }
  return new Response(JSON.stringify(body),{status:200});
};
process.on("exit",()=>fs.writeFileSync(${JSON.stringify(marker)},JSON.stringify(counts)));
`,
    );
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      GITHUB_EVENT_NAME: "pull_request",
      GITHUB_REPOSITORY: "example/project",
      GITHUB_TOKEN: "synthetic-token",
      GITHUB_EVENT_PATH: path.join(directory, "event.json"),
      GITHUB_OUTPUT: path.join(directory, "output"),
      GITHUB_STEP_SUMMARY: path.join(directory, "summary"),
    };
    delete env.NODE_TEST_CONTEXT;
    env.CHECKTRAIL_CI_OBSERVE_BASELINE = "1";
    const result = spawnSync(
      process.execPath,
      [
        "--import",
        pathToFileURL(loader).href,
        fileURLToPath(new URL("scripts/plan-ci-impact.mjs", root)),
      ],
      {
        cwd: root,
        env,
        encoding: "utf8",
        timeout: repositoryPlannerChildMs,
        maxBuffer: 1024 * 1024,
      },
    );
    assert.equal(result.status, 0, childEnd(result));
    const actual = JSON.parse(result.stdout);
    assert.equal(actual.mode, expectedMode, variant + ": " + actual.reason);
    const observed = JSON.parse(await readFile(marker, "utf8"));
    assert.equal(observed.contractReads, 1);
    if (variant !== "changed") {
      assert.deepEqual(selected(actual), []);
      assert.equal(actual.baseline.commit, base);
      assert.equal(observed.diffCalls, 1);
      assert.equal(observed.apiCalls, 1 + Math.ceil(names.length / 100));
    } else {
      assert.deepEqual(selected(actual), jobs);
      assert.match(actual.reason, /contract changed or is stale/);
      assert.equal(observed.diffCalls, 0);
      assert.equal(observed.apiCalls, 0);
    }
  }
});

test("CI Checks fallback requires the complete exact Actions suite and an unchanged successful run", () => {
  const expectedNames = workflowJobNames(workflow);
  const run = {
    id: 17,
    run_attempt: 2,
    check_suite_id: 27,
    head_sha: baseline.commit,
    head_branch: "main",
    event: "push",
    status: "completed",
    conclusion: "success",
    html_url: "https://github.com/example/project/actions/runs/17",
  };
  const checks = expectedNames.map((name: string, index: number) => ({
    id: index + 1,
    head_sha: baseline.commit,
    check_suite: { id: 27 },
    app: { id: 15368, slug: "github-actions" },
    details_url: run.html_url + "/job/" + (index + 1001),
    name,
    status: "completed",
    conclusion: "success",
  }));
  const result = { total_count: checks.length, check_runs: checks };
  const options = {
    base: baseline.commit,
    expectedNames,
    repository: "example/project",
    observedRun: { ...run },
  };
  assert.deepEqual(acceptFullBaselineChecks(run, result, options), {
    ...baseline,
    run: run.html_url,
    jobs: checks.length,
  });
  for (const patch of [
    { head_sha: "b".repeat(40) },
    { head_branch: "elsewhere" },
    { event: "pull_request" },
    { status: "in_progress" },
    { conclusion: "failure" },
    { run_attempt: 3 },
    { check_suite_id: 28 },
    { html_url: "https://github.com/foreign/project/actions/runs/17" },
  ]) {
    assert.equal(
      acceptFullBaselineChecks(run, result, {
        ...options,
        observedRun: { ...run, ...patch },
      }),
      null,
    );
    assert.equal(
      acceptFullBaselineChecks({ ...run, ...patch }, result, options),
      null,
    );
  }
  for (const patch of [
    { head_sha: "b".repeat(40) },
    { check_suite: { id: 28 } },
    { app: { id: 1, slug: "github-actions" } },
    { app: { id: 15368, slug: "foreign-app" } },
    { details_url: run.html_url + "/job/0" },
    { details_url: run.html_url + "/job/01" },
    { details_url: run.html_url + "/job/9007199254740992" },
    { details_url: run.html_url + "/job/123?other=1" },
    { details_url: run.html_url + "/job/123/extra" },
    {
      details_url: "https://github.com/foreign/project/actions/runs/17/job/123",
    },
    { details_url: run.html_url.replace("/17", "/18") + "/job/123" },
    { id: 0 },
    { id: 1.5 },
    { name: expectedNames[1] },
    { status: "in_progress" },
    { conclusion: "skipped" },
    { conclusion: "cancelled" },
    { conclusion: "failure" },
  ]) {
    const changed = structuredClone(result);
    Object.assign(changed.check_runs[0]!, patch);
    assert.equal(
      acceptFullBaselineChecks(run, changed, options),
      null,
      JSON.stringify(patch),
    );
  }
  const duplicateJob = structuredClone(result);
  duplicateJob.check_runs[1]!.details_url =
    duplicateJob.check_runs[0]!.details_url;
  assert.equal(acceptFullBaselineChecks(run, duplicateJob, options), null);
  const duplicateCheck = structuredClone(result);
  duplicateCheck.check_runs[1]!.id = duplicateCheck.check_runs[0]!.id;
  assert.equal(acceptFullBaselineChecks(run, duplicateCheck, options), null);
  assert.equal(
    acceptFullBaselineChecks(
      run,
      { ...result, check_runs: checks.slice(1) },
      options,
    ),
    null,
  );
  assert.equal(
    acceptFullBaselineChecks(
      run,
      { ...result, total_count: checks.length + 1 },
      options,
    ),
    null,
  );
  assert.equal(
    acceptFullBaselineChecks(run, { total_count: 0, check_runs: [] }, options),
    null,
  );
  assert.equal(
    acceptFullBaselineChecks(run, result, {
      ...options,
      observedRun: undefined,
    }),
    null,
  );
});

test("CI Checks pagination keeps every page bounded and rejects missing changed or duplicate inventories", async () => {
  for (const count of [1, 100, 101, 205]) {
    const all = Array.from({ length: count }, (_, i) => ({ id: i + 1 }));
    const calls: string[] = [];
    const result = await requestFullBaselineChecks(
      async (url: string) => {
        calls.push(url);
        return {
          total_count: count,
          check_runs: all.slice((calls.length - 1) * 100, calls.length * 100),
        };
      },
      "suite-checks",
      count,
    );
    assert.deepEqual(result, { total_count: count, check_runs: all });
    assert.deepEqual(
      calls,
      Array.from(
        { length: Math.ceil(count / 100) },
        (_, i) => "suite-checks?filter=latest&per_page=100&page=" + (i + 1),
      ),
    );
  }
  const all = Array.from({ length: 101 }, (_, i) => ({ id: i + 1 }));
  for (const bad of [
    { total_count: 101, check_runs: [] },
    { total_count: 102, check_runs: all.slice(100) },
    { total_count: 101, check_runs: all.slice(0, 1) },
    { total_count: 101, check_runs: null },
  ]) {
    let calls = 0;
    await assert.rejects(
      requestFullBaselineChecks(
        async () =>
          ++calls === 1
            ? { total_count: 101, check_runs: all.slice(0, 100) }
            : bad,
        "suite-checks",
        101,
      ),
      /Baseline check|Duplicate baseline/,
    );
    assert.equal(calls, 2);
  }
  for (const count of [0, 1.5, 1001]) {
    let calls = 0;
    await assert.rejects(
      requestFullBaselineChecks(
        async () => {
          calls++;
        },
        "suite-checks",
        count,
      ),
      /bounded pagination/,
    );
    assert.equal(calls, 0);
  }
});

test("CI optional baseline observation uses Checks only for unavailable jobs and never qualifies observed failures or concurrent retries", async (t) => {
  const base = "a".repeat(40),
    names = workflowJobNames(workflow);
  const run = {
    id: 17,
    run_attempt: 2,
    check_suite_id: 27,
    head_sha: base,
    head_branch: "main",
    event: "push",
    status: "completed",
    conclusion: "success",
    html_url: "https://github.com/example/project/actions/runs/17",
  };
  const baselineJobs = names.map((name: string, index: number) => ({
    id: index + 1,
    run_id: 17,
    name,
    status: "completed",
    conclusion: "success",
  }));
  const checks = names.map((name: string, index: number) => ({
    id: index + 1,
    check_suite: { id: 27 },
    head_sha: base,
    app: { id: 15368, slug: "github-actions" },
    details_url: run.html_url + "/job/" + (index + 1001),
    name,
    status: "completed",
    conclusion: "success",
  }));
  const directory = await fixture(t, {
    "event.json": JSON.stringify({
      pull_request: { base: { sha: base }, head: { sha: "b".repeat(40) } },
    }),
    output: "",
    summary: "",
  });
  for (const [variant, expectedMode] of [
    ["unavailable", "affected"],
    ["later-unavailable", "affected"],
    ["observed-failure", "full"],
    ["denied", "full"],
    ["malformed", "full"],
    ["foreign-check", "full"],
    ["changed-run", "full"],
  ] as const) {
    const loader = path.join(directory, variant + ".mjs"),
      marker = path.join(directory, variant + ".json");
    await writeFile(
      loader,
      `
import assert from "node:assert/strict";
import fs from "node:fs";
import child from "node:child_process";
import {syncBuiltinESMExports} from "node:module";
const variant=${JSON.stringify(variant)},run=${JSON.stringify(run)},jobs=${JSON.stringify(baselineJobs)},checks=${JSON.stringify(checks)};
const counts={jobs:0,checks:0,runReads:0};
const originalExec=child.execFileSync;
child.execFileSync=(executable,args,...options)=>executable==="git"&&args[0]==="diff"?"docs/README.md"+String.fromCharCode(0):originalExec(executable,args,...options);
syncBuiltinESMExports();
globalThis.fetch=async(address,options)=>{
 assert.equal(options.headers.Authorization,"Bearer synthetic-token");
 const url=new URL(address);assert.equal(url.origin,"https://api.github.com");let body;
 if(url.pathname==="/repos/example/project/actions/workflows/ci.yml/runs") body={workflow_runs:[run]};
 else if(url.pathname==="/repos/example/project/actions/runs/17/attempts/2/jobs") {
  counts.jobs++;
  if(variant==="denied")return new Response("{}",{status:403});
  if(variant==="malformed")return new Response(JSON.stringify({total_count:jobs.length,jobs:null}));
  if((variant==="later-unavailable"||variant==="observed-failure")&&counts.jobs===1){
   body={total_count:jobs.length,jobs:jobs.slice(0,100)};
   if(variant==="observed-failure")body.jobs[0]={...body.jobs[0],conclusion:"failure"};
  }else return new Response("{}",{status:502});
 }else if(url.pathname==="/repos/example/project/check-suites/27/check-runs"){
  counts.checks++;assert.equal(url.searchParams.get("filter"),"latest");assert.equal(url.searchParams.get("per_page"),"100");
  const page=Number(url.searchParams.get("page"));assert.ok(page>=1&&page<=Math.ceil(checks.length/100));
  body={total_count:checks.length,check_runs:checks.slice((page-1)*100,page*100)};
  if(variant==="foreign-check"&&page===1)body.check_runs[0]={...body.check_runs[0],check_suite:{id:28}};
 }else if(url.pathname==="/repos/example/project/actions/runs/17"){
  counts.runReads++;body=variant==="changed-run"?{...run,run_attempt:3}:run;
 }else throw new Error("Unexpected request path "+url.pathname);
 return new Response(JSON.stringify(body),{status:200});
};
process.on("exit",()=>fs.writeFileSync(${JSON.stringify(marker)},JSON.stringify(counts)));
`,
    );
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      GITHUB_EVENT_NAME: "pull_request",
      GITHUB_REPOSITORY: "example/project",
      GITHUB_TOKEN: "synthetic-token",
      GITHUB_EVENT_PATH: path.join(directory, "event.json"),
      GITHUB_OUTPUT: path.join(directory, "output"),
      GITHUB_STEP_SUMMARY: path.join(directory, "summary"),
    };
    delete env.NODE_TEST_CONTEXT;
    env.CHECKTRAIL_CI_OBSERVE_BASELINE = "1";
    const result = spawnSync(
      process.execPath,
      [
        "--import",
        pathToFileURL(loader).href,
        fileURLToPath(new URL("scripts/plan-ci-impact.mjs", root)),
      ],
      {
        cwd: root,
        env,
        encoding: "utf8",
        timeout: repositoryPlannerChildMs,
        maxBuffer: 1048576,
      },
    );
    assert.equal(result.status, 0, childEnd(result));
    const actual = JSON.parse(result.stdout);
    assert.equal(actual.mode, "affected", variant + ": " + actual.reason);
    assert.equal(actual.baseline !== null, expectedMode === "affected");
    const counts = JSON.parse(await readFile(marker, "utf8"));
    if (["observed-failure", "denied", "malformed"].includes(variant))
      assert.deepEqual(counts, { jobs: 1, checks: 0, runReads: 0 });
    else {
      assert.equal(counts.jobs, variant === "later-unavailable" ? 2 : 1);
      assert.equal(counts.checks, Math.ceil(names.length / 100));
      assert.equal(counts.runReads, 1);
    }
    assert.deepEqual(selected(actual), []);
  }
  assert.equal(workflow.jobs["ci-plan"].permissions.checks, "read");
});

test("CI shared matrices retain every full command and use selected complete files only for affected pull requests", () => {
  const checks = workflow.jobs.checks;
  assert.deepEqual(checks.needs, ["ci-plan"]);
  assert.match(checks.if, /always\(\).*!cancelled\(\)/);
  assert.match(
    checks.env.CHECKTRAIL_CI_MODE,
    /needs.ci-plan.result == 'success'.*mode \|\| 'full'/,
  );
  assert.deepEqual(checks.strategy.matrix.include, [
    { os: "ubuntu-26.04", node: "22" },
    { os: "ubuntu-26.04", node: "24" },
    { os: "ubuntu-26.04", node: "26" },
    { os: "macos-latest", node: "24" },
  ]);
  const fast = checks.steps.filter(
    (step: { run?: string }) =>
      step.run === "node scripts/verify-ci-affected-tests.mjs",
  );
  assert.equal(fast.length, 1);
  assert.equal(fast[0].if, "env.CHECKTRAIL_CI_MODE == 'affected'");
  const full = checks.steps.find((step: { run?: string }) =>
    step.run?.startsWith(
      "node scripts/verify-ci-full-suite-shard.mjs --shard0\n",
    ),
  );
  assert.ok(full);
  assert.equal(full.if, "env.CHECKTRAIL_CI_MODE == 'full'");
  assert.deepEqual(full.run.trim().split("\n"), [
    "node scripts/verify-ci-full-suite-shard.mjs --shard0",
    "node scripts/verify-required-native-tests.mjs tasks-runtime-manifest tasks-runtime-cli native-harness-cleanup tasks-runtime-startup go-installed-harness",
    "CHECKTRAIL_TEST_TASKS=1 node --test dist/test/mcp.test.js",
  ]);
  for (const command of [
    "npm ci --ignore-scripts",
    "npm run typecheck",
    "npm run lint",
    "npm run build",
    "npm run format:check",
    "node scripts/audit-dependencies.mjs",
    "node scripts/audit-context-grammars.mjs",
  ])
    assert.equal(
      checks.steps.find((step: { run?: string }) => step.run === command)?.if,
      undefined,
      command,
    );
  assert.deepEqual(workflow.jobs["host-validation"].needs, [
    "ci-plan",
    "actionlint",
  ]);
  assert.match(workflow.jobs["host-validation"].if, /mode == 'full'/);
  const docs = plan(["docs/NATIVE-CI.md"], { baseline: null });
  assert.deepEqual(selected(docs), []);
  assert.deepEqual(docs.sharedTestFiles, [
    "dist/test/artifact-evidence.test.js",
    "dist/test/ci-affected-tests.test.js",
    "dist/test/ci-development-dependencies.test.js",
    "dist/test/ci-duration-workflow.test.js",
    "dist/test/ci-full-suite-shards.test.js",
    "dist/test/ci-impact.test.js",
    "dist/test/ci-source-boundaries.test.js",
    "dist/test/ci-validation-shards.test.js",
    "dist/test/gate-a-a02-identities.test.js",
    "dist/test/gate-inventory.test.js",
    "dist/test/jvm-wrapper-phases.test.js",
  ]);
  // A pull request that changes only the A02 record is Markdown, which skips
  // every native job, yet it must still rerun the identity guard reading it.
  const recordOnly = plan(["docs/GATE-A-A02-RECONCILIATION.md"], {
    baseline: null,
  });
  assert.equal(recordOnly.mode, "affected");
  assert.ok(
    recordOnly.sharedTestFiles.includes(
      "dist/test/gate-a-a02-identities.test.js",
    ),
  );
});

test("CI reruns the A02 identity guard for a change to any selection source it reads", async () => {
  // A new selected identity fails the guard, so a change to any file it reads
  // must rerun it: a full plan runs every test, an affected plan must list it.
  const a02 = await import(
    new URL("scripts/gate-a-a02-identities.mjs", root).href
  );
  const map = JSON.parse(await readFile(new URL(a02.MAP_PATH, root), "utf8"));
  const sources: string[] = a02.selectionSourceFiles(
    fileURLToPath(root),
    map.sources,
  );
  assert.ok(sources.includes(".github/wasi-sdk34-producer/inputs.json"));
  assert.ok(sources.length >= 148, "selection sources: " + sources.length);
  let affected = 0;
  for (const file of sources) {
    const routed = plan([file], { baseline: null });
    if (routed.mode !== "full") affected += 1;
    assert.ok(
      routed.mode === "full" ||
        routed.sharedTestFiles.includes(
          "dist/test/gate-a-a02-identities.test.js",
        ),
      file,
    );
  }
  // Both routes are exercised, so neither branch of the check is vacuous.
  assert.ok(affected > 0 && affected < sources.length);
});

test("CI resource readiness jobs retain every dynamic native harness input and the frozen host matrix", async () => {
  const { resourceReleaseHarnessFiles } = await import(
    new URL("scripts/resource-release-evidence.mjs", root).href
  );
  const owners = ["resource-release", "resource-release-arm64"];
  for (const file of [
    "test/gate-resource-release-readiness.test.ts",
    "test/resource-release-fixture.ts",
    "scripts/prepare-resource-cache-subset.mjs",
    "scripts/native-resource-workload-worker.mjs",
    "scripts/native-child-resource.c",
    "scripts/release-readiness-tools/baseline.json",
  ]) {
    for (const id of owners)
      assert.equal(plan([file]).selected[id], true, file + " omitted " + id);
  }
  assert.deepEqual(
    selected(plan(["test/resource-release-fixture.ts"])),
    owners,
  );
  for (const declared of resourceReleaseHarnessFiles) {
    const file = declared.startsWith("dist/")
      ? declared.slice(5).replace(/\.js$/, ".ts")
      : declared;
    if (
      file.startsWith("scripts/") &&
      !file.startsWith("scripts/required-") &&
      !file.startsWith("scripts/install-") &&
      !file.startsWith("scripts/lifecycle-") &&
      !file.startsWith("scripts/review-") &&
      !file.startsWith("scripts/compiled-")
    )
      for (const id of owners)
        assert.ok(
          inputs[file]?.includes(id),
          file + " lacks " + id + " ownership",
        );
  }
  const resourceMatrix =
    workflow.jobs["resource-release"].strategy.matrix.include;
  const taskMatrix = workflow.jobs["tasks-runtime"].strategy.matrix.include;
  assert.deepEqual(
    [...new Set(taskMatrix.map((entry: { slot: string }) => entry.slot))],
    resourceMatrix.map((entry: { slot: string }) => entry.slot),
  );
  for (const entry of taskMatrix) {
    const pinned = resourceMatrix.find(
      (row: { slot: string }) => row.slot === entry.slot,
    );
    assert.ok(pinned);
    assert.deepEqual(
      { slot: entry.slot, os: entry.os, node: entry.node },
      pinned,
    );
  }
  for (const id of owners) {
    assert.deepEqual(workflow.jobs[id].needs, ["ci-plan", "actionlint"]);
    assert.ok(workflow.jobs["ci-complete"].needs.includes(id));
  }
});

test("CI Windows lanes preserve frozen runtime pins and partition every required runtime cohort behind the completion gate", () => {
  const job = workflow.jobs["tasks-runtime"];
  const entries = job.strategy.matrix.include;
  const windows = entries.filter(
    (entry: { slot: string }) => entry.slot === "windows-node22",
  );
  const pinned = workflow.jobs["resource-release"].strategy.matrix.include.find(
    (entry: { slot: string }) => entry.slot === "windows-node22",
  );
  assert.ok(pinned);
  assert.deepEqual(windows, [
    { ...pinned, lane: "windows-node22", core: true, consumer: false },
    { ...pinned, lane: "windows-consumer-node22", core: false, consumer: true },
  ]);
  for (const entry of entries.filter(
    (row: { slot: string }) => row.slot !== "windows-node22",
  )) {
    assert.equal(entry.lane, entry.slot);
    assert.equal(entry.core, true);
    assert.equal(entry.consumer, true);
  }
  assert.equal(job.name, "tasks-runtime (${{ matrix.lane }})");
  assert.equal(job.strategy["fail-fast"], false);
  assert.equal(
    new Set(entries.map((entry: { lane: string }) => entry.lane)).size,
    entries.length,
  );
  const steps = job.steps as Array<{ run?: string; if?: string }>;
  const commands = (condition: string) =>
    steps
      .filter((step) => step.if === condition && step.run !== undefined)
      .flatMap((step) => step.run!.trim().split("\n"));
  assert.deepEqual(commands("matrix.core"), [
    "node scripts/verify-native-provenance-runtime.mjs ${{ matrix.slot }}",
    "node scripts/verify-tasks-runtime.mjs ${{ matrix.slot }}",
    "node scripts/verify-required-native-tests.mjs review-runtime-bindings probe-workspace-privacy",
    "node scripts/verify-review-runtime.mjs ${{ matrix.slot }}",
    "node scripts/verify-required-native-tests.mjs lifecycle-runtime-bindings &&",
    "node scripts/verify-lifecycle-platforms.mjs ${{ matrix.slot }}",
    "node scripts/verify-review-runtime.mjs ${{ matrix.slot }} confidence-provenance",
    "node scripts/verify-evaluation-runtime.mjs ${{ matrix.slot }}",
  ]);
  assert.deepEqual(commands("matrix.consumer"), [
    "node scripts/consumer-native-job-claims.mjs start ${{ matrix.slot }}",
    "node scripts/verify-required-native-tests.mjs consumer-runtime-bindings consumer-foundation-bindings &&",
    "node scripts/verify-consumer-native-acceptance.mjs consumer-impact ${{ matrix.slot }}",
    "node scripts/check-consumer-native-ci.mjs --publish ${{ matrix.slot }}",
  ]);
  const names = workflowJobNames(workflow);
  for (const entry of windows)
    assert.equal(
      names.filter((name: string) => name === `tasks-runtime (${entry.lane})`)
        .length,
      1,
    );
  assert.ok(workflow.jobs["ci-complete"].needs.includes("tasks-runtime"));
});

test("CI shared consumer observers retain imports and exact selected context profiles without expanding family labels", async () => {
  const observers = [
    "verify-consumer-witness-profile",
    "consumer-witness-controller",
    "consumer-witness-evidence",
    "consumer-witness-attempts",
    "consumer-witness-jvm",
    "consumer-witness-managed",
    "consumer-witness-data",
    "consumer-witness-swift",
    "consumer-witness-project",
    "consumer-witness-project-controller",
    "consumer-witness-collection",
    "consumer-runtime-selection",
  ];
  const actual = await buildNativeInputs({
    workflow: {
      jobs: {
        ...Object.fromEntries(
          observers.map((name) => [
            name,
            { steps: [{ run: "node scripts/" + name + ".mjs context-go" }] },
          ]),
        ),
        "actual-native": { steps: [{ run: "node scripts/actual-native.mjs" }] },
      },
    },
    requirements: {
      "context-go": [{ file: "dist/test/selected-context.test.js" }],
      go: [{ file: "dist/test/unrelated-go.test.js" }],
      rust: [{ file: "dist/test/unrelated-rust.test.js" }],
      python: [{ file: "dist/test/unrelated-python.test.js" }],
    },
    files: [
      ...observers.map((name) => "scripts/" + name + ".mjs"),
      "scripts/actual-native.mjs",
      "test/selected-context.test.ts",
      "test/observer-helper.ts",
      "test/unrelated-go.test.ts",
      "test/unrelated-rust.test.ts",
      "test/unrelated-python.test.ts",
    ],
    readText: (file: string) =>
      Promise.resolve(
        file === "scripts/actual-native.mjs"
          ? 'const profile = "rust"; runRequiredTests(requirements[profile]);'
          : file.startsWith("scripts/")
            ? 'import "../test/observer-helper.js"; const families = ["go", "rust", "python"];'
            : "",
      ),
  });
  assert.deepEqual(
    actual["test/selected-context.test.ts"],
    [...observers].sort(),
  );
  assert.deepEqual(actual["test/observer-helper.ts"], [...observers].sort());
  assert.deepEqual(actual["test/unrelated-rust.test.ts"], ["actual-native"]);
  for (const family of ["go", "python"])
    assert.equal(
      Object.hasOwn(actual, "test/unrelated-" + family + ".test.ts"),
      false,
    );
  for (const observer of observers)
    assert.deepEqual(actual["scripts/" + observer + ".mjs"], [observer]);
});

test("CI consumer profile aliases in the shared read-only fixture observer preserve imports without selecting unrelated native profile executions", async () => {
  const inputs = await buildNativeInputs({
    workflow: {
      jobs: {
        selected: { steps: [{ run: "node scripts/observer.mjs context-go" }] },
      },
    },
    requirements: {
      "context-go": [{ file: "dist/test/selected.test.js" }],
      "consumer-impact": [{ file: "dist/test/unrelated-consumer.test.js" }],
      "javascript-extensions": [
        { file: "dist/test/unrelated-typescript.test.js" },
      ],
    },
    files: [
      "scripts/observer.mjs",
      "test/consumer-witness-fixture.ts",
      "scripts/consumer-witness-project.mjs",
      "test/selected.test.ts",
      "test/unrelated-consumer.test.ts",
      "test/unrelated-typescript.test.ts",
    ],
    readText: async (file: string) =>
      file === "scripts/observer.mjs"
        ? 'import "../dist/test/consumer-witness-fixture.js";'
        : file === "test/consumer-witness-fixture.ts"
          ? 'const selected=["consumer-impact","javascript-extensions"];import "../scripts/consumer-witness-project.mjs";'
          : "",
  });
  assert.deepEqual(inputs["test/consumer-witness-fixture.ts"], ["selected"]);
  assert.deepEqual(inputs["scripts/consumer-witness-project.mjs"], [
    "selected",
  ]);
  assert.deepEqual(inputs["test/selected.test.ts"], ["selected"]);
  assert.equal(Object.hasOwn(inputs, "test/unrelated-consumer.test.ts"), false);
  assert.equal(
    Object.hasOwn(inputs, "test/unrelated-typescript.test.ts"),
    false,
  );
});

test("CI fixed consumer entrypoints resolve exact selected controller paths and keep unknown calls and actual execution conservative", async () => {
  const files = [
      "scripts/verify-consumer-native-acceptance.mjs",
      "scripts/consumer-native-acceptance-scope.mjs",
      "scripts/verify-consumer-witness-profile.mjs",
      "scripts/verify-rust-context-container.mjs",
      "scripts/verify-cpp-extensions-container.mjs",
      "test/selected-go.test.ts",
      "test/selected-rust.test.ts",
      "test/selected-cpp.test.ts",
      "test/extra-execution.test.ts",
    ],
    requirements = {
      "context-go": [{ file: "dist/test/selected-go.test.js" }],
      "context-rust": [{ file: "dist/test/selected-rust.test.js" }],
      "cpp-extensions": [{ file: "dist/test/selected-cpp.test.js" }],
      rust: [{ file: "dist/test/extra-execution.test.js" }],
    };
  const base = {
    requirements,
    files,
    readText: (file: string) =>
      Promise.resolve(
        file === "scripts/verify-consumer-native-acceptance.mjs"
          ? 'import "./consumer-native-acceptance-scope.mjs";'
          : file === "scripts/consumer-native-acceptance-scope.mjs"
            ? 'const alternatives=["scripts/verify-cpp-extensions-container.mjs"];'
            : file === "scripts/verify-consumer-witness-profile.mjs"
              ? 'const family="go";'
              : file === "scripts/verify-rust-context-container.mjs"
                ? 'const profile="context-rust";'
                : "",
      ),
  };
  const actual = await buildNativeInputs({
    ...base,
    workflow: {
      jobs: {
        go: {
          steps: [
            {
              run: "node scripts/verify-consumer-native-acceptance.mjs context-go native-linux-arm64-node22",
            },
          ],
        },
        rust: {
          steps: [
            {
              run: "node scripts/verify-consumer-native-acceptance.mjs context-rust native-linux-arm64-node22",
            },
          ],
        },
        unknown: {
          steps: [
            {
              run: "node scripts/verify-consumer-native-acceptance.mjs dynamic-profile dynamic-slot",
            },
          ],
        },
      },
    },
  });
  assert.deepEqual(actual["scripts/verify-rust-context-container.mjs"], [
    "rust",
  ]);
  assert.deepEqual(actual["scripts/verify-consumer-witness-profile.mjs"], [
    "go",
  ]);
  assert.equal(
    actual["scripts/verify-cpp-extensions-container.mjs"],
    undefined,
  );
  assert.deepEqual(actual["test/selected-go.test.ts"], ["go", "unknown"]);
  assert.deepEqual(actual["test/selected-rust.test.ts"], ["rust", "unknown"]);
  assert.deepEqual(actual["test/selected-cpp.test.ts"], ["unknown"]);
  assert.deepEqual(actual["test/extra-execution.test.ts"], ["unknown"]);
  const executor = await buildNativeInputs({
    ...base,
    workflow: {
      jobs: {
        actual: {
          steps: [
            {
              run: "node scripts/verify-consumer-native-acceptance.mjs context-go native-linux-arm64-node22",
            },
          ],
        },
      },
    },
    readText: (file: string) =>
      file === "scripts/verify-consumer-native-acceptance.mjs"
        ? Promise.resolve(
            'const selected="rust";runRequiredTests(requirements[selected]);',
          )
        : base.readText(file),
  });
  assert.deepEqual(executor["test/extra-execution.test.ts"], ["actual"]);
});

test("native capsule CI preserves every frozen controller scope and finalizes only sanitized current-attempt artifacts after original job completion", async () => {
  const { consumerNativeAcceptanceScopes } = await import(
      new URL(
        "../../scripts/consumer-native-acceptance-scope.mjs",
        import.meta.url,
      ).href
    ),
    { consumerNativeScopeJob } = await import(
      new URL(
        "../../scripts/consumer-native-acceptance-capsule.mjs",
        import.meta.url,
      ).href
    );
  const data = async (file: string) =>
      JSON.parse(await readFile(new URL(file, root), "utf8")),
    scopes = consumerNativeAcceptanceScopes(
      await data("docs/gate-a-consumer-witnesses.v1.json"),
      await data("docs/gate-a-profiles.v1.json"),
      await data("scripts/required-native-tests.json"),
    );
  for (const scope of scopes) {
    const job = consumerNativeScopeJob(scope),
      steps = workflow.jobs[job].steps,
      run = steps.find((step: { run?: string }) =>
        step.run?.includes(
          "scripts/verify-consumer-native-acceptance.mjs " +
            scope.acceptanceProfile +
            " ",
        ),
      );
    assert.ok(run, "Missing actual native capsule controller " + scope.id);
    assert.equal(
      run.env.CHECKTRAIL_NATIVE_CAPSULE_DIRECTORY,
      "${{ runner.temp }}/checktrail-native-capsules",
    );
    const upload = steps.at(-2);
    assert.equal(
      upload.uses,
      "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
    );
    assert.equal(
      upload.with.path,
      "${{ runner.temp }}/checktrail-native-capsules/*.json",
    );
    assert.equal(upload.with["if-no-files-found"], "error");
    assert.equal(upload.with["include-hidden-files"], false);
    assert.ok(upload.with.name.endsWith("-${{ github.run_attempt }}"));
  }
  const cpp = workflow.jobs["cpp-extensions-arm64"].steps;
  assert.ok(
    cpp.some(
      (step: { if?: string; run?: string }) =>
        step.if === "matrix.phase != 'acceptance'" &&
        step.run ===
          "node scripts/verify-cpp-extensions-container.mjs ${{ matrix.phase }}",
    ),
  );
  const complete = workflow.jobs["ci-complete"].steps,
    download = complete.find((step: { uses?: string }) =>
      step.uses?.startsWith("actions/download-artifact@"),
    );
  assert.equal(
    download.uses,
    "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333",
  );
  assert.equal(
    download.with["artifact-ids"],
    "${{ steps.native-capsules.outputs.artifact_ids }}",
  );
  assert.equal(download.with["merge-multiple"], false);
  assert.equal(download.with["digest-mismatch"], "error");
  assert.equal(
    complete.at(-1).run,
    "node scripts/check-consumer-native-ci.mjs",
  );
  assert.ok(
    complete.findIndex(
      (step: { run?: string }) =>
        step.run === "node scripts/check-ci-completion.mjs",
    ) <
      complete.length - 1,
  );
});

test("actual Windows consumer lane requires both Windows-only ACL controls and all host-custody controls through a strict non-skipping inventory", async () => {
  const requirements = JSON.parse(
      await readFile(
        new URL("scripts/required-native-tests.json", root),
        "utf8",
      ),
    ),
    rows = requirements["consumer-native-windows-capture"],
    registry = await readFile(
      new URL("test/consumer-native-capture-registry.test.ts", root),
      "utf8",
    ),
    host = await readFile(
      new URL("test/consumer-native-host-storage.test.ts", root),
      "utf8",
    ),
    windows = [...registry.matchAll(/test\(\s*"(native Windows [^"]+)"/g)].map(
      (row) => row[1],
    ),
    custody = [...host.matchAll(/test\(\s*"([^"]+)"/g)].map((row) => row[1]);
  assert.equal(windows.length, 2);
  assert.equal(custody.length, 4);
  assert.deepEqual(rows, [
    ...windows.map((name) => ({
      file: "dist/test/consumer-native-capture-registry.test.js",
      name,
    })),
    ...custody.map((name) => ({
      file: "dist/test/consumer-native-host-storage.test.js",
      name,
    })),
  ]);
  const step = workflow.jobs["tasks-runtime"].steps.find(
    (step: { run?: string }) =>
      step.run ===
      "node scripts/verify-required-native-tests.mjs consumer-native-windows-capture",
  );
  assert.equal(step.if, "matrix.consumer && matrix.slot == 'windows-node22'");
  const runner = await readFile(
    new URL("scripts/verify-required-native-tests.mjs", root),
    "utf8",
  );
  assert.match(
    runner,
    /const isolatedCaseWorkers\s*=.*?"consumer-native-windows-capture"/s,
  );
});

test("read-only native byte observers retain real imports without selecting hashed native test bodies while a new execution path restores full fallback", async () => {
  const files = [
      "scripts/verify-consumer-native-acceptance.mjs",
      "scripts/consumer-native-acceptance-capsule.mjs",
      "scripts/selected-clang-consumer-witness.mjs",
      "scripts/verify-cpp-extensions-container.mjs",
      "scripts/actual-observer.mjs",
      "test/selected-cpp.test.ts",
      "test/other.test.ts",
    ],
    requirements = {
      "cpp-extensions": [{ file: "dist/test/selected-cpp.test.js" }],
      other: [{ file: "dist/test/other.test.js" }],
    },
    workflow = {
      jobs: {
        observe: {
          steps: [
            {
              run: "node scripts/verify-consumer-native-acceptance.mjs context-go native-linux-arm64-node22",
            },
          ],
        },
      },
    };
  const reader = (executing: boolean) => (file: string) =>
    Promise.resolve(
      file === "scripts/verify-consumer-native-acceptance.mjs"
        ? 'import "./consumer-native-acceptance-capsule.mjs";'
        : file === "scripts/consumer-native-acceptance-capsule.mjs"
          ? 'import "./selected-clang-consumer-witness.mjs"; const definition="scripts/verify-cpp-extensions-container.mjs";'
          : file === "scripts/selected-clang-consumer-witness.mjs"
            ? 'import "./actual-observer.mjs"; const hashed="dist/test/selected-cpp.test.js";' +
              (executing ? "runProcess(target);" : "")
            : "",
    );
  const observed = await buildNativeInputs({
    workflow,
    requirements,
    files,
    readText: reader(false),
  });
  assert.deepEqual(observed["scripts/actual-observer.mjs"], ["observe"]);
  assert.equal(
    observed["scripts/verify-cpp-extensions-container.mjs"],
    undefined,
  );
  assert.equal(observed["test/selected-cpp.test.ts"], undefined);
  const executing = await buildNativeInputs({
    workflow,
    requirements,
    files,
    readText: reader(true),
  });
  assert.deepEqual(executing["test/selected-cpp.test.ts"], ["observe"]);
  assert.deepEqual(executing["test/other.test.ts"], ["observe"]);
});

test("CI attempt archive lanes retain every frozen runtime, prerequisite and completion dependency", () => {
  const hosted = workflow.jobs["attempt-runtime"];
  assert.deepEqual(
    hosted.strategy.matrix.include,
    workflow.jobs["resource-release"].strategy.matrix.include,
  );
  assert.equal(hosted.name, "attempt-runtime (${{ matrix.slot }})");
  assert.equal(hosted.strategy["fail-fast"], false);
  for (const [id, command] of [
    [
      "attempt-runtime",
      "node scripts/verify-attempt-runtime.mjs ${{ matrix.slot }}",
    ],
    ["attempt-runtime-arm64", "node scripts/verify-attempt-runtime-arm64.mjs"],
  ] as const) {
    const job = workflow.jobs[id];
    const go = job.steps.filter((step: { uses?: string }) =>
      step.uses?.startsWith("actions/setup-go@"),
    );
    assert.equal(go.length, 1);
    assert.equal(
      go[0].uses,
      "actions/setup-go@b7ad1dad31e06c5925ef5d2fc7ad053ef454303e",
    );
    assert.deepEqual(go[0].with, { "go-version": "1.27.1", cache: false });

    assert.deepEqual(job.needs, ["ci-plan", "actionlint"]);
    assert.equal(
      job.if,
      "${{ always() && !cancelled() && needs.ci-plan.result == 'success' && fromJSON(needs.ci-plan.outputs.plan).selected['" +
        id +
        "'] }}",
    );
    assert.ok(workflow.jobs["ci-complete"].needs.includes(id));
    const gate = job.steps.find((step: { run?: string }) =>
      step.run?.includes(command),
    );
    assert.ok(gate);
    assert.equal(
      gate.run.trim(),
      "node scripts/verify-required-native-tests.mjs attempt-runtime-bindings attempt-foundation-bindings &&\n" +
        command,
    );
    assert.equal(gate.if, undefined);
    assert.equal(gate["continue-on-error"], undefined);
    assert.equal(
      plan(["test/gate-attempt-archives.test.ts"]).selected[id],
      true,
    );
  }
  assert.equal(
    workflow.jobs["attempt-runtime-arm64"]["runs-on"],
    "ubuntu-26.04-arm",
  );
  for (const id of ["tasks-runtime", "tasks-runtime-arm64"])
    assert.equal(
      workflow.jobs[id].steps.some((step: { run?: string }) =>
        step.run?.includes("verify-attempt-runtime"),
      ),
      false,
    );
});

test("native retry outputs use unique static closed-lane keys with pinned-Node START before producers and FINISH after upload", async () => {
  const { consumerNativeAcceptanceScopes } = await import(
      new URL(
        "../../scripts/consumer-native-acceptance-scope.mjs",
        import.meta.url,
      ).href
    ),
    { consumerNativeScopeJob, consumerNativeScopeLane } = await import(
      new URL(
        "../../scripts/consumer-native-acceptance-capsule.mjs",
        import.meta.url,
      ).href
    ),
    { consumerNativeJobOutputKeys } = await import(
      new URL("../../scripts/consumer-native-job-claims.mjs", import.meta.url)
        .href
    ),
    read = async (file: string) =>
      JSON.parse(await readFile(new URL(file, root), "utf8")),
    scopes = consumerNativeAcceptanceScopes(
      await read("docs/gate-a-consumer-witnesses.v1.json"),
      await read("docs/gate-a-profiles.v1.json"),
      await read("scripts/required-native-tests.json"),
    );
  const visited = new Set();
  for (const scope of scopes) {
    const job = consumerNativeScopeJob(scope),
      lane = consumerNativeScopeLane(scope),
      key = job + ":" + lane;
    if (visited.has(key)) continue;
    visited.add(key);
    const selected = workflow.jobs[job],
      steps = selected.steps,
      start = steps.findIndex(
        (step: { id?: string }) => step.id === "native-start",
      ),
      node = steps.findIndex((step: { uses?: string }) =>
        step.uses?.startsWith("actions/setup-node@"),
      ),
      upload = steps.findIndex(
        (step: { id?: string }) => step.id === "native-upload",
      ),
      finish = steps.findIndex(
        (step: { id?: string }) => step.id === "native-finish",
      );
    assert.equal(start, node + 1);
    assert.equal(finish, upload + 1);
    assert.equal(finish, steps.length - 1);
    for (const index of [start, upload, finish])
      assert.equal(steps[index]["continue-on-error"], undefined);
    assert.equal(
      steps[finish].env.CHECKTRAIL_NATIVE_ARTIFACT_DIGEST,
      "${{ steps.native-upload.outputs.artifact-digest }}",
    );
    const names = consumerNativeJobOutputKeys(job, lane);
    assert.equal(
      selected.outputs[names.start],
      "${{ steps.native-start.outputs." + names.start + " }}",
    );
    assert.equal(
      selected.outputs[names.finish],
      "${{ steps.native-finish.outputs." + names.finish + " }}",
    );
    assert.equal(
      steps[finish].env.CHECKTRAIL_NATIVE_ARTIFACT_ID,
      "${{ steps.native-upload.outputs.artifact-id }}",
    );
    assert.equal(
      steps[finish].env.CHECKTRAIL_NATIVE_ARTIFACT_NAME,
      steps[upload].with.name,
    );
    assert.equal(
      steps[finish].env.CHECKTRAIL_NATIVE_JOB_START,
      "${{ steps.native-start.outputs.claim }}",
    );
    if (job === "tasks-runtime") {
      assert.equal(steps[start].if, "matrix.consumer");
      assert.equal(steps[finish].if, "matrix.consumer");
    } else if (job === "cpp-extensions-arm64") {
      assert.equal(steps[start].if, "matrix.phase == 'acceptance'");
      assert.equal(steps[finish].if, "matrix.phase == 'acceptance'");
    } else {
      assert.equal(steps[start].if, undefined);
      assert.equal(steps[finish].if, undefined);
    }
  }
  assert.equal(visited.size, 25);
  const steps = workflow.jobs["ci-complete"].steps,
    gate = steps.findIndex(
      (step: { run?: string }) =>
        step.run === "node scripts/check-ci-completion.mjs",
    ),
    selection = steps.findIndex(
      (step: { id?: string }) => step.id === "native-capsules",
    );
  assert.ok(gate < selection);
  assert.equal(
    steps[selection].env.CHECKTRAIL_CI_NEEDS,
    "${{ toJSON(needs) }}",
  );
  const download = steps.find((step: { uses?: string }) =>
    step.uses?.startsWith("actions/download-artifact@"),
  );
  assert.equal(download.with.pattern, undefined);
  assert.equal(
    download.with["artifact-ids"],
    "${{ steps.native-capsules.outputs.artifact_ids }}",
  );
});

test("native failure diagnostic uploads preserve the capsule publication order and cannot supply completion outputs", async () => {
  const { consumerNativeAcceptanceScopes } = await import(
    new URL(
      "../../scripts/consumer-native-acceptance-scope.mjs",
      import.meta.url,
    ).href
  );
  const { consumerNativeScopeJob } = await import(
    new URL(
      "../../scripts/consumer-native-acceptance-capsule.mjs",
      import.meta.url,
    ).href
  );
  const data = async (file: string) =>
    JSON.parse(await readFile(new URL(file, root), "utf8"));
  const scopes = consumerNativeAcceptanceScopes(
    await data("docs/gate-a-consumer-witnesses.v1.json"),
    await data("docs/gate-a-profiles.v1.json"),
    await data("scripts/required-native-tests.json"),
  );
  const owners = new Set(scopes.map(consumerNativeScopeJob));
  for (const [id, job] of Object.entries(workflow.jobs) as Array<
    [
      string,
      {
        steps: Array<{
          name?: string;
          id?: string;
          run?: string;
          env?: Record<string, string>;
        }>;
      },
    ]
  >) {
    const diagnostics = job.steps.filter(
      (step) =>
        step.name === "Retain sanitized incomplete native consumer diagnostics",
    );
    assert.equal(diagnostics.length, owners.has(id) ? 1 : 0, id);
    if (!owners.has(id)) continue;
    const diagnostic = diagnostics[0]!;
    assert.deepEqual(diagnostic, {
      name: "Retain sanitized incomplete native consumer diagnostics",
      if:
        id === "tasks-runtime"
          ? "${{ failure() && !cancelled() && matrix.consumer }}"
          : "${{ failure() && !cancelled() }}",
      uses: "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
      with: {
        name:
          "consumer-attempt-diagnostics-" +
          id +
          (id === "tasks-runtime"
            ? "-${{ matrix.slot }}-${{ github.run_attempt }}"
            : "-single-${{ github.run_attempt }}"),
        path: "${{ runner.temp }}/checktrail-native-diagnostics/*.json",
        "if-no-files-found": "ignore",
        "retention-days": 7,
        "include-hidden-files": false,
      },
    });
    const upload = job.steps.findIndex((step) => step.id === "native-upload"),
      finish = job.steps.findIndex((step) => step.id === "native-finish");
    assert.equal(job.steps.indexOf(diagnostic) + 1, upload);
    assert.equal(upload + 1, finish);
    assert.equal(finish, job.steps.length - 1);
    const captures = job.steps.filter((step) =>
      /(?:^|\n)\s*node scripts\/verify-consumer-native-acceptance\.mjs /.test(
        step.run ?? "",
      ),
    );
    assert.ok(captures.length > 0, id);
    for (const capture of captures) {
      assert.equal(
        capture.env?.CHECKTRAIL_NATIVE_DIAGNOSTIC_DIRECTORY,
        "${{ runner.temp }}/checktrail-native-diagnostics",
        id,
      );
      assert.equal(
        capture.env?.CHECKTRAIL_NATIVE_CAPSULE_DIRECTORY,
        "${{ runner.temp }}/checktrail-native-capsules",
        id,
      );
    }
  }
});

test("CI confidence reuses exactly the existing core runtime slots and raw consumer bytes have separate bounded artifact custody", async () => {
  const matrix = workflow.jobs["tasks-runtime"].strategy.matrix.include;
  assert.equal(matrix.filter((row: { core: boolean }) => row.core).length, 7);
  const confidence = workflow.jobs["tasks-runtime"].steps.filter(
    (step: { run?: string }) => step.run?.includes("confidence-provenance"),
  );
  assert.equal(confidence.length, 1);
  assert.equal(confidence[0].if, "matrix.core");
  assert.equal(
    confidence[0].run,
    "node scripts/verify-review-runtime.mjs ${{ matrix.slot }} confidence-provenance",
  );
  const arm = await readFile(
    new URL("scripts/verify-tasks-runtime-arm64.mjs", root),
    "utf8",
  );
  assert.equal(
    arm.split(
      "node scripts/verify-review-runtime.mjs native-linux-arm64-node22 confidence-provenance",
    ).length - 1,
    1,
  );
  for (const id of ["tasks-runtime", "tasks-runtime-arm64"]) {
    const job = workflow.jobs[id];
    const capture = job.steps.find((step: { run?: string }) =>
      step.run?.includes(
        "scripts/verify-consumer-native-acceptance.mjs consumer-impact ",
      ),
    );
    assert.equal(capture.id, "consumer-runtime");
    assert.equal(
      capture.env.CHECKTRAIL_NATIVE_RUNTIME_RECEIPT_DIRECTORY,
      "${{ runner.temp }}/checktrail-native-runtime-receipts",
    );
    const uploads = job.steps.filter(
      (step: { name?: string }) =>
        step.name === "Retain original bounded consumer runtime receipt bytes",
    );
    assert.equal(uploads.length, 1);
    assert.equal(
      uploads[0].if,
      id === "tasks-runtime"
        ? "${{ !cancelled() && matrix.consumer && steps.consumer-runtime.outcome == 'success' }}"
        : "${{ !cancelled() && steps.consumer-runtime.outcome == 'success' }}",
    );
    assert.equal(
      uploads[0].uses,
      "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
    );
    assert.equal(
      uploads[0].with.path,
      "${{ runner.temp }}/checktrail-native-runtime-receipts/*/*",
    );
    assert.equal(uploads[0].with["if-no-files-found"], "error");
    assert.equal(uploads[0].with["retention-days"], 7);
    assert.equal(uploads[0].with["include-hidden-files"], false);
    assert.ok(uploads[0].with.name.startsWith("consumer-runtime-receipts-"));
    assert.ok(
      job.steps.indexOf(uploads[0]) <
        job.steps.findIndex(
          (step: { id?: string }) => step.id === "native-upload",
        ),
    );
    const capsule = job.steps.find(
      (step: { id?: string }) => step.id === "native-upload",
    );
    assert.equal(
      capsule.with.path,
      "${{ runner.temp }}/checktrail-native-capsules/*.json",
    );
  }
});

test("CI pinned delivery metadata preserves imports without selecting URL profile names and restores full coverage for execution", async () => {
  const helper = "scripts/request-pinned-artifact.mjs";
  const families = ["scala", "kubeconform", "swift"];
  const source =
    "import pins from './artifact-map.json' with {type:'json'}; const urls=['https://github.com/scala/scala/releases/download/v2/file.zip','https://api.github.com/repos/yannh/kubeconform/releases/assets/1'];";
  const build = (body: string, file = helper) =>
    buildNativeInputs({
      workflow: {
        jobs: {
          delivery: { steps: [{ run: "node " + file }] },
          native: {
            steps: [
              { run: "node scripts/verify-required-native-tests.mjs scala" },
            ],
          },
        },
      },
      requirements: Object.fromEntries(
        families.map((name) => [
          name,
          [{ file: "dist/test/" + name + "-native.test.js" }],
        ]),
      ),
      files: [
        file,
        "scripts/artifact-map.json",
        ...families.map((name) => "test/" + name + "-native.test.ts"),
      ],
      readText: async (name: string) => (name === file ? body : "{}"),
    });
  const data = await build(source);
  assert.deepEqual(data[helper], ["delivery"]);
  assert.deepEqual(data["scripts/artifact-map.json"], ["delivery"]);
  assert.deepEqual(data["test/scala-native.test.ts"], ["native"]);
  assert.equal(Object.hasOwn(data, "test/kubeconform-native.test.ts"), false);
  for (const call of [
    "runRequiredTests([])",
    "execFileSync('node', [])",
    "import('./native-controller.mjs')",
    "import x from 'node:child_process'",
  ]) {
    const executed = await build(source + ";" + call);
    for (const name of families)
      assert.ok(
        executed["test/" + name + "-native.test.ts"]?.includes("delivery"),
        call + ":" + name,
      );
  }
  const adjacent = await build(
    source,
    "scripts/request-pinned-artifact-extra.mjs",
  );
  assert.ok(adjacent["test/kubeconform-native.test.ts"]?.includes("delivery"));
});

test("Playwright fixture artifacts retain full verification and both host lanes install the locked native profile", () => {
  for (const file of [
    "scripts/prepare-playwright-tools.mjs",
    "scripts/prepare-playwright-browser.mjs",
    "scripts/prepare-ubuntu-mirrors.mjs",
    "test/prepare-playwright-browser.test.ts",
    "test/prepare-ubuntu-mirrors.test.ts",
    "scripts/playwright-tools/package.json",
    "scripts/playwright-tools/package-lock.json",
    "test/playwright-tool-preparation.test.ts",
    "test/development-playwright.test.ts",
  ]) {
    const result = plan([file]);
    assert.equal(result.mode, "full", file);
    assert.deepEqual(selected(result), jobs, file);
  }
  for (const name of ["checks", "host-validation"]) {
    const steps = workflow.jobs[name].steps;
    const preparation = steps.find(
      (step: { name?: string }) =>
        step.name === "Prepare locked native Playwright fixtures",
    );
    assert.ok(preparation, name);
    assert.equal(
      preparation.if,
      undefined,
      "Affected source tests also need the pinned native fixture",
    );
    assert.equal(
      preparation.run,
      "node scripts/prepare-playwright-tools.mjs\nnpm ci --prefix .checktrail/playwright-tools --ignore-scripts --no-audit --no-fund\n",
    );
    const browser = steps.find(
      (step: { name?: string }) =>
        step.name === "Prepare pinned Chromium for native browser fixtures",
    );
    assert.equal(
      browser.run,
      [
        "browser_node=\"$(node -p 'process.execPath')\"",
        'if [ "$RUNNER_OS" = "Linux" ]; then',
        '  sudo -n --preserve-env=CI,GITHUB_ACTIONS,RUNNER_ENVIRONMENT,HTTP_PROXY,HTTPS_PROXY,ALL_PROXY,NO_PROXY,http_proxy,https_proxy,all_proxy,no_proxy,NODE_EXTRA_CA_CERTS,SSL_CERT_FILE,SSL_CERT_DIR,PLAYWRIGHT_DOWNLOAD_HOST,PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST,PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT -- "$browser_node" scripts/prepare-playwright-browser.mjs',
        "else",
        '  "$browser_node" scripts/prepare-playwright-browser.mjs',
        "fi",
      ].join("\n") + "\n",
    );
    assert.equal(browser["timeout-minutes"], 10);
    assert.equal(browser.shell, "bash");
    const builds = steps.filter(
      (step: { run?: string }) => step.run === "npm run build",
    );
    assert.equal(builds.length, 1, "Build exactly once for the watchdog");
    assert.ok(steps.indexOf(builds[0]) < steps.indexOf(browser));
    assert.ok(steps.indexOf(preparation) < steps.indexOf(browser));
    const setup = steps.find((step: { uses?: string }) =>
      step.uses?.startsWith("actions/setup-node@"),
    );
    const cachedLocks = setup.with["cache-dependency-path"].trim().split("\n");
    for (const required of [
      "package-lock.json",
      "scripts/playwright-tools/package-lock.json",
    ])
      assert.ok(cachedLocks.includes(required), name + ":" + required);
  }
});

test("generator CI keeps three closed shards original runtime limits and unique retained claims within the initial runner ceiling", async () => {
  const api = await import(
    new URL("../../scripts/check-dotnet-generator-ci.mjs", import.meta.url).href
  );
  const job = workflow.jobs[api.generatorCIJob];
  assert.equal(
    job.name,
    "dotnet-generator-extensions-arm64 (${{ matrix.shard }})",
  );
  assert.deepEqual(job.needs, ["ci-plan", "actionlint"]);
  assert.deepEqual(job.strategy, {
    "fail-fast": false,
    "max-parallel": 3,
    matrix: { include: [{ shard: "0" }, { shard: "1" }, { shard: "2" }] },
  });
  assert.equal(job["runs-on"], "ubuntu-26.04-arm");
  assert.deepEqual(job.permissions, { contents: "read", actions: "read" });
  const keys = ["0", "1", "2"].flatMap((id) =>
    Object.values(api.generatorCIOutputKeys(id)),
  );
  assert.deepEqual(Object.keys(job.outputs).sort(), keys.sort());
  for (const id of ["0", "1", "2"]) {
    const names = api.generatorCIOutputKeys(id);
    for (const stage of ["start", "finish"] as const)
      assert.equal(
        job.outputs[names[stage]],
        "${{ steps.dotnet-" + stage + ".outputs." + names[stage] + " }}",
      );
  }
  const steps = job.steps,
    start = steps.findIndex(
      (row: { id?: string }) => row.id === "dotnet-start",
    ),
    upload = steps.findIndex(
      (row: { id?: string }) => row.id === "dotnet-upload",
    ),
    finish = steps.findIndex(
      (row: { id?: string }) => row.id === "dotnet-finish",
    );
  const node = steps.findIndex((row: { uses?: string }) =>
    row.uses?.startsWith("actions/setup-node@"),
  );
  assert.equal(start, node + 1);
  assert.equal(steps[node].with["node-version"], "22.23.2");
  assert.equal(
    steps[start].run,
    "node scripts/check-dotnet-generator-ci.mjs start --shard ${{ matrix.shard }}",
  );
  assert.equal(steps[start].env.CHECKTRAIL_DOTNET_JOB, "${{ toJSON(job) }}");
  assert.equal(steps[start + 1].run, "npm ci --ignore-scripts");
  assert.equal(upload + 1, finish);
  assert.equal(finish, steps.length - 1);
  for (const index of [start, upload, finish]) {
    assert.equal(steps[index].if, undefined);
    assert.equal(steps[index]["continue-on-error"], undefined);
  }
  assert.equal(
    steps[upload - 1].run,
    "node scripts/check-dotnet-generator-ci.mjs run --shard ${{ matrix.shard }}",
  );
  assert.equal(
    steps[upload - 1].env.CHECKTRAIL_DOTNET_GENERATOR_JOB_CONTEXT,
    "${{ steps.dotnet-start.outputs.context }}",
  );
  assert.equal(steps[upload - 1].env.GITHUB_TOKEN, undefined);
  assert.deepEqual(steps[upload].with, {
    name: "native-dotnet-generator-shard-${{ matrix.shard }}-${{ github.run_attempt }}",
    path: "${{ runner.temp }}/checktrail-dotnet-fragments/dotnet-generator-shard-${{ matrix.shard }}.json",
    "if-no-files-found": "error",
    "retention-days": 7,
    "include-hidden-files": false,
  });
  assert.equal(
    steps[upload].uses,
    "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
  );
  assert.equal(
    steps[finish].env.CHECKTRAIL_DOTNET_ARTIFACT_ID,
    "${{ steps.dotnet-upload.outputs.artifact-id }}",
  );
  assert.equal(
    steps[finish].env.CHECKTRAIL_DOTNET_ARTIFACT_DIGEST,
    "${{ steps.dotnet-upload.outputs.artifact-digest }}",
  );
  assert.equal(
    steps[finish].env.CHECKTRAIL_DOTNET_ARTIFACT_NAME,
    steps[upload].with.name,
  );
  const complete = workflow.jobs["ci-complete"],
    selection = complete.steps.findIndex(
      (row: { id?: string }) => row.id === "dotnet-fragments",
    );
  assert.deepEqual(complete.permissions, { contents: "read", actions: "read" });
  assert.ok(
    selection >
      complete.steps.findIndex(
        (row: { run?: string }) =>
          row.run === "node scripts/check-ci-completion.mjs",
      ),
  );
  assert.equal(
    complete.steps[selection].run,
    "node scripts/check-dotnet-generator-ci.mjs selection",
  );
  assert.equal(
    complete.steps[selection].env.CHECKTRAIL_CI_NEEDS,
    "${{ toJSON(needs) }}",
  );
  assert.deepEqual(complete.steps[selection + 1], {
    name: "Acquire exact retained generator fragment artifacts",
    if: "steps.dotnet-fragments.outputs.selected == 'true'",
    uses: "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333",
    with: {
      "artifact-ids": "${{ steps.dotnet-fragments.outputs.artifact_ids }}",
      path: "${{ runner.temp }}/checktrail-dotnet-fragment-artifacts",
      "merge-multiple": false,
      "digest-mismatch": "error",
    },
  });
  assert.equal(
    complete.steps[selection + 2].run,
    "node scripts/check-dotnet-generator-ci.mjs aggregate",
  );
  for (const file of [
    "scripts/check-dotnet-generator-ci.mjs",
    "scripts/dotnet-generator-shards.mjs",
    "scripts/dotnet-generator-shards.v1.json",
    "test/dotnet-generator-ci.test.ts",
    "test/dotnet-generator-shards.test.ts",
  ]) {
    assert.equal(plan([file]).selected[api.generatorCIJob], true, file);
    assert.ok(inputs[file]?.includes(api.generatorCIJob), file);
  }
  assert.deepEqual(
    inputs["scripts/native-ci-artifact-storage.mjs"],
    [
      ...new Set([
        ...inputs["scripts/consumer-native-ci-artifacts.mjs"],
        api.generatorCIJob,
      ]),
    ].sort(),
  );
  for (const file of [
    "scripts/verify-javascript-extensions-container.mjs",
    "test/gate-javascript-extensions.test.ts",
    "test/go-race.test.ts",
    "test/scala.test.ts",
    "test/playwright.test.ts",
  ])
    assert.equal(
      plan([file]).selected[api.generatorCIJob],
      false,
      "Transport reuse must not add unrelated producer owners: " + file,
    );
  const shared = plan([
    "scripts/check-dotnet-generator-ci.mjs",
  ]).sharedTestFiles;
  assert.ok(shared.includes("dist/test/dotnet-generator-ci.test.js"));
  assert.ok(shared.includes("dist/test/dotnet-generator-shards.test.js"));
  assert.equal(plan(["scripts/new-unreviewed-dotnet-helper.mjs"]).mode, "full");
  const names = workflowJobNames(workflow);
  for (const id of ["0", "1", "2"])
    assert.equal(
      names.filter((name: string) => name === api.generatorCIJobName(id))
        .length,
      1,
    );
  assert.equal(names.includes(api.generatorCIJob), false);
});

const acceptedMainPush = Object.freeze({
  schemaVersion: 1,
  repository: "synthetic/project",
  githubRepository: "synthetic/project",
  ref: "refs/heads/main",
  before: "a".repeat(40),
  after: "b".repeat(40),
  githubSha: "b".repeat(40),
  checkoutSha: "b".repeat(40),
  ancestorVerified: true,
  comparison: "before..after",
  forced: false,
  deleted: false,
});
test("main push routing requires qualified metadata in addition to caller-provided changed paths", () => {
  const changed = ["test/gate-scala-extensions.test.ts"];
  assert.equal(plan(changed, { eventName: "push" }).mode, "full");
  const scoped = plan(changed, {
    eventName: "push",
    qualifiedPush: acceptedMainPush,
  });
  assert.equal(scoped.mode, "affected");
  assert.deepEqual(selected(scoped), ["scala-extensions-arm64"]);
  assert.equal(
    scoped.baseline,
    null,
    "PR baseline observations cannot qualify a main push",
  );
  for (const qualifiedPush of [
    true,
    { qualified: true },
    { ...acceptedMainPush, extra: true },
    { ...acceptedMainPush, repository: "foreign/project" },
    { ...acceptedMainPush, githubRepository: undefined },
    {
      ...acceptedMainPush,
      repository: "../project",
      githubRepository: "../project",
    },
    { ...acceptedMainPush, ref: "refs/tags/synthetic" },
    { ...acceptedMainPush, ref: "refs/heads/main-extra" },
    { ...acceptedMainPush, before: "0".repeat(40) },
    { ...acceptedMainPush, after: "0".repeat(40) },
    { ...acceptedMainPush, after: "--help" },
    { ...acceptedMainPush, githubSha: "c".repeat(40) },
    { ...acceptedMainPush, checkoutSha: "c".repeat(40) },
    { ...acceptedMainPush, ancestorVerified: false },
    { ...acceptedMainPush, forced: true },
    { ...acceptedMainPush, deleted: true },
    { ...acceptedMainPush, forced: undefined },
    { ...acceptedMainPush, comparison: "before...after" },
  ])
    assert.deepEqual(
      selected(plan(changed, { eventName: "push", qualifiedPush })),
      jobs,
    );
  for (const eventName of [
    "schedule",
    "workflow_dispatch",
    "pull_request_target",
    undefined,
  ])
    assert.equal(
      plan(changed, { eventName, qualifiedPush: acceptedMainPush }).mode,
      "full",
    );
  for (const changed of [
    [],
    ["src/shared-synthetic-runtime.ts"],
    [".github/workflows/ci.yml"],
    ["test/gate-scala-extensions.test.ts", "package-lock.json"],
  ])
    assert.equal(
      plan(changed, { eventName: "push", qualifiedPush: acceptedMainPush })
        .mode,
      "full",
    );
  assert.equal(
    plan(changed, {
      eventName: "push",
      qualifiedPush: acceptedMainPush,
      contractCurrent: false,
    }).mode,
    "full",
  );
});

async function mainPushFixture(
  t: Parameters<typeof fixture>[0],
  kind = "scoped",
) {
  const workflowText =
    "name: Synthetic\non: push\njobs:\n  native-a:\n    steps:\n      - run: node scripts/native-a.mjs\n  native-b:\n    steps:\n      - run: node scripts/native-b.mjs\n";
  const a = "// synthetic original A\n",
    b = "// synthetic original B\n";
  const nativeInputs: Record<string, string[]> = {
    "scripts/native-a.mjs": ["native-a"],
    "scripts/native-b.mjs": ["native-b"],
    "test/scoped-a.test.ts": ["native-a"],
    "test/scoped-b.test.ts": ["native-b"],
  };
  if (kind === "stale") nativeInputs["test/scoped-a.test.ts"] = ["native-b"];
  const directory = await fixture(t, {
    "repository/.github/workflows/ci.yml": workflowText,
    "repository/scripts/ci-native-inputs.json": JSON.stringify(nativeInputs),
    "repository/scripts/required-native-tests.json": "{}",
    "repository/scripts/native-a.mjs":
      "import {writeFileSync} from 'node:fs';const input='test/scoped-a.test.ts';writeFileSync('.native-executed','a');throw Error('Planner must not execute controllers');",
    "repository/scripts/native-b.mjs":
      "import {writeFileSync} from 'node:fs';const input='test/scoped-b.test.ts';writeFileSync('.native-executed','b');throw Error('Planner must not execute controllers');",
    "repository/test/scoped-a.test.ts": a,
    "repository/test/scoped-b.test.ts": b,
    "repository/README.md": "Synthetic planner fixture.\n",
  });
  const f = {
    root: directory,
    cleanup: () => rm(directory, { recursive: true, force: true }),
  };
  const repository = path.join(f.root, "repository");
  const git = (args: string[]) =>
    execFileSync(
      "git",
      ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", ...args],
      {
        cwd: repository,
        encoding: "utf8",
        timeout: 10000,
        maxBuffer: 1048576,
        env: {
          ...process.env,
          GIT_AUTHOR_NAME: "Synthetic CI",
          GIT_AUTHOR_EMAIL: "synthetic@example.invalid",
          GIT_COMMITTER_NAME: "Synthetic CI",
          GIT_COMMITTER_EMAIL: "synthetic@example.invalid",
          GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z",
          GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z",
          GIT_CONFIG_NOSYSTEM: "1",
        },
      },
    ).trim();
  git(["init", "-b", "main"]);
  git(["add", "."]);
  git(["commit", "-m", "synthetic initial"]);
  const before = git(["rev-parse", "HEAD"]);
  await writeFile(
    path.join(repository, "test/scoped-a.test.ts"),
    "// synthetic updated A\n",
  );
  git(["add", "."]);
  git(["commit", "-m", "synthetic A"]);
  if (kind === "net") {
    await writeFile(path.join(repository, "test/scoped-a.test.ts"), a);
    await writeFile(
      path.join(repository, "test/scoped-b.test.ts"),
      "// synthetic updated B\n",
    );
    git(["add", "."]);
    git(["commit", "-m", "synthetic net B"]);
  }
  if (kind === "deletion") {
    await rm(path.join(repository, "test/scoped-a.test.ts"));
    await writeFile(
      path.join(repository, "test/scoped-b.test.ts"),
      "// synthetic updated B after deleting A\n",
    );
    delete nativeInputs["test/scoped-a.test.ts"];
    await writeFile(
      path.join(repository, "scripts/ci-native-inputs.json"),
      JSON.stringify(nativeInputs),
    );
    git(["add", "."]);
    git(["commit", "-m", "synthetic deleted A and updated B"]);
  }
  if (kind === "empty") {
    git(["checkout", before]);
    git(["commit", "--allow-empty", "-m", "synthetic empty"]);
  }
  if (kind === "unknown") {
    await writeFile(
      path.join(repository, "unclassified.synthetic"),
      "synthetic unknown input",
    );
    git(["add", "."]);
    git(["commit", "-m", "synthetic unknown"]);
  }
  const after = git(["rev-parse", "HEAD"]);
  let nonAncestor = before;
  if (kind === "fork") {
    git(["checkout", "-b", "synthetic-side", before]);
    await writeFile(
      path.join(repository, "test/scoped-b.test.ts"),
      "// synthetic divergent B\n",
    );
    git(["add", "."]);
    git(["commit", "-m", "synthetic fork"]);
    nonAncestor = git(["rev-parse", "HEAD"]);
    git(["checkout", "main"]);
  }
  const marker = path.join(f.root, "git-calls.jsonl"),
    loader = path.join(f.root, "observe-git.mjs");
  await writeFile(
    loader,
    String.raw`import fs from 'node:fs';import child from 'node:child_process';import {syncBuiltinESMExports} from 'node:module';const original=child.execFileSync;child.execFileSync=(file,args,...options)=>{if(file==='git')fs.appendFileSync(${JSON.stringify(marker)},JSON.stringify(args)+'\n');return original(file,args,...options);};syncBuiltinESMExports();globalThis.fetch=()=>{throw Error('A push must not request PR baseline observations');};`,
  );
  return { ...f, repository, before, after, nonAncestor, marker, loader, git };
}

async function runMainPushPlanner(
  f: Awaited<ReturnType<typeof mainPushFixture>>,
  edit: {
    event?: Record<string, unknown>;
    env?: Record<string, string | undefined>;
    payload?: string;
    missingEvent?: boolean;
  } = {},
) {
  const event = {
    ref: "refs/heads/main",
    forced: false,
    deleted: false,
    repository: {
      full_name: "synthetic/project",
      name: "project",
      owner: { login: "synthetic" },
    },
    before: f.before,
    after: f.after,
    commits: [{ modified: ["README.md"] }],
    ...edit.event,
  };
  const eventFile = path.join(f.root, "event.json");
  if (!edit.missingEvent)
    await writeFile(eventFile, edit.payload ?? JSON.stringify(event));
  await writeFile(f.marker, "");
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    GITHUB_EVENT_NAME: "push",
    GITHUB_REPOSITORY: "synthetic/project",
    GITHUB_REF: "refs/heads/main",
    GITHUB_SHA: f.after,
    GITHUB_EVENT_PATH: edit.missingEvent
      ? path.join(f.root, "missing.json")
      : eventFile,
    GITHUB_OUTPUT: path.join(f.root, "output"),
    GITHUB_STEP_SUMMARY: path.join(f.root, "summary"),
    CHECKTRAIL_CI_OBSERVE_BASELINE: "1",
    ...edit.env,
  };
  delete env.NODE_TEST_CONTEXT;
  const result = spawnSync(
    process.execPath,
    [
      "--import",
      pathToFileURL(f.loader).href,
      fileURLToPath(new URL("scripts/plan-ci-impact.mjs", root)),
    ],
    {
      cwd: f.repository,
      env,
      encoding: "utf8",
      timeout: 30000,
      maxBuffer: 1048576,
    },
  );
  assert.equal(result.signal, null);
  assert.equal(result.status, 0, result.stderr);
  const actual = JSON.parse(result.stdout);
  const calls = (await readFile(f.marker, "utf8"))
    .split("\n")
    .filter(Boolean)
    .map((value) => JSON.parse(value) as string[]);
  assert.equal(
    await readFile(path.join(f.repository, ".native-executed"), "utf8").then(
      () => true,
      (error) => {
        assert.equal((error as NodeJS.ErrnoException).code, "ENOENT");
        return false;
      },
    ),
    false,
  );
  return { actual, calls, stderr: result.stderr };
}

test("planner qualifies actual main pushes from exact Git endpoints without trusting payload changed-file claims", async (t) => {
  for (const kind of ["scoped", "net"]) {
    const f = await mainPushFixture(t, kind);
    try {
      const { actual, calls } = await runMainPushPlanner(f);
      assert.equal(actual.mode, "affected", actual.reason);
      assert.deepEqual(selected(actual), [
        kind === "net" ? "native-b" : "native-a",
      ]);
      assert.equal(actual.baseline, null);
      // The added-record lookup is a separate, additions-only diff of the
      // same endpoints; the routing diff below must keep every change kind.
      const added = calls.filter((args) => args.includes("--diff-filter=A"));
      assert.equal(added.length, 1);
      assert.ok(added[0]!.includes(f.before + ".." + f.after));
      const net = calls.filter(
        (args) => args.includes("--name-only") && !added.includes(args),
      );
      assert.equal(net.length, 1);
      assert.ok(net[0]!.includes(f.before + ".." + f.after));
      assert.ok(net[0]!.includes("--no-renames"));
      assert.ok(net[0]!.includes("--no-ext-diff"));
      assert.ok(net[0]!.includes("--no-textconv"));
      assert.ok(!net[0]!.some((value) => value.includes("...")));
    } finally {
      await f.cleanup();
    }
  }
});

test("planner retains deleted inputs in a multi-commit main push and requires full verification", async (t) => {
  const f = await mainPushFixture(t, "deletion");
  try {
    assert.equal(
      f.git(["rev-list", "--count", f.before + ".." + f.after]),
      "2",
    );
    assert.equal(
      f.git([
        "diff",
        "--name-status",
        f.before + ".." + f.after,
        "--",
        "test/scoped-a.test.ts",
      ]),
      "D\ttest/scoped-a.test.ts",
    );
    const { actual, calls } = await runMainPushPlanner(f);
    assert.equal(actual.mode, "full", actual.reason);
    assert.deepEqual(selected(actual), ["native-a", "native-b"]);
    assert.match(actual.reason, /[Uu]nclassified/);
    assert.ok(actual.reason.includes("test/scoped-a.test.ts"), actual.reason);
    const diffs = calls.filter(
      (args) =>
        args.includes("--name-only") && !args.includes("--diff-filter=A"),
    );
    assert.equal(
      diffs.length,
      1,
      "Current canonical ownership must admit the actual endpoint diff",
    );
    assert.ok(diffs[0]!.includes(f.before + ".." + f.after));
    assert.ok(
      !diffs[0]!.some((arg) => arg.startsWith("--diff-filter")),
      "The endpoint diff must preserve deleted inputs",
    );
  } finally {
    await f.cleanup();
  }
});

test("planner rejects uncertain main push metadata before any changed-file diff is admitted", async (t) => {
  const f = await mainPushFixture(t);
  try {
    const cases: [string, Parameters<typeof runMainPushPlanner>[1]][] = [
      ["missing repository", { event: { repository: undefined } }],
      [
        "foreign repository",
        {
          event: {
            repository: {
              full_name: "foreign/project",
              name: "project",
              owner: { login: "foreign" },
            },
          },
        },
      ],
      [
        "malformed repository",
        {
          event: {
            repository: {
              full_name: "../project",
              name: "project",
              owner: { login: ".." },
            },
          },
        },
      ],
      [
        "repository name mismatch",
        {
          event: {
            repository: {
              full_name: "synthetic/project",
              name: "other",
              owner: { login: "synthetic" },
            },
          },
        },
      ],
      [
        "repository owner mismatch",
        {
          event: {
            repository: {
              full_name: "synthetic/project",
              name: "project",
              owner: { login: "other" },
            },
          },
        },
      ],
      [
        "missing repository environment",
        { env: { GITHUB_REPOSITORY: undefined } },
      ],
      ["forced", { event: { forced: true } }],
      ["deleted", { event: { deleted: true } }],
      ["missing forced", { event: { forced: undefined } }],
      ["zero before", { event: { before: "0".repeat(40) } }],
      [
        "zero after",
        {
          event: { after: "0".repeat(40) },
          env: { GITHUB_SHA: "0".repeat(40) },
        },
      ],
      ["malformed before", { event: { before: "--help" } }],
      ["missing before", { event: { before: undefined } }],
      ["missing local commit", { event: { before: "f".repeat(40) } }],
      [
        "unknown after",
        {
          event: { after: "f".repeat(40) },
          env: { GITHUB_SHA: "f".repeat(40) },
        },
      ],
      ["mismatched environment SHA", { env: { GITHUB_SHA: f.before } }],
      ["missing environment SHA", { env: { GITHUB_SHA: undefined } }],
      ["mismatched event ref", { event: { ref: "refs/heads/other" } }],
      [
        "mismatched environment ref",
        { env: { GITHUB_REF: "refs/heads/main-extra" } },
      ],
      [
        "tag",
        {
          event: { ref: "refs/tags/synthetic" },
          env: { GITHUB_REF: "refs/tags/synthetic" },
        },
      ],
      ["missing event", { missingEvent: true }],
      ["malformed JSON", { payload: "{synthetic invalid metadata" }],
      ["bounded metadata", { payload: " ".repeat(4 * 1048576 + 1) }],
      ["dispatch", { env: { GITHUB_EVENT_NAME: "workflow_dispatch" } }],
      ["schedule", { env: { GITHUB_EVENT_NAME: "schedule" } }],
    ];
    for (const [name, edit] of cases) {
      const { actual, calls } = await runMainPushPlanner(f, edit);
      assert.equal(actual.mode, "full", name + ": " + actual.reason);
      assert.deepEqual(selected(actual), ["native-a", "native-b"]);
      assert.equal(
        calls.filter((args) => args.includes("--name-only")).length,
        0,
        name,
      );
    }
    f.git(["checkout", f.before]);
    const { actual, calls } = await runMainPushPlanner(f);
    assert.equal(actual.mode, "full");
    assert.equal(
      calls.filter((args) => args.includes("--name-only")).length,
      0,
    );
  } finally {
    await f.cleanup();
  }
});

test("planner keeps non-ancestor, empty, unknown and stale-contract main transitions on full verification", async (t) => {
  for (const kind of ["fork", "empty", "unknown", "stale"]) {
    const f = await mainPushFixture(t, kind);
    try {
      const { actual, calls } = await runMainPushPlanner(
        f,
        kind === "fork" ? { event: { before: f.nonAncestor } } : {},
      );
      assert.equal(actual.mode, "full", kind + ": " + actual.reason);
      assert.deepEqual(selected(actual), ["native-a", "native-b"]);
      if (["fork", "stale"].includes(kind))
        assert.equal(
          calls.filter((args) => args.includes("--name-only")).length,
          0,
        );
    } finally {
      await f.cleanup();
    }
  }
});

test("CI profile expansion rejects helper identifier fragments while preserving native calls and conservative module metadata", async () => {
  const requirements = Object.fromEntries(
    ["kotlin", "maven", "fsharp-format"].map((profile) => [
      profile,
      [
        {
          file: `dist/test/original-${profile}.test.js`,
          name: `${profile} original acceptance`,
        },
      ],
    ]),
  );
  const collect = async (code: string, inline = true) => {
    const files: Record<string, string> = {
      "scripts/profile-token-fixture.mjs": code,
      ...Object.fromEntries(
        Object.keys(requirements).map((profile) => [
          `test/original-${profile}.test.ts`,
          "export {};\n",
        ]),
      ),
    };
    return buildNativeInputs({
      workflow: {
        jobs: {
          formatter: {
            steps: [
              { run: inline ? code : "node scripts/profile-token-fixture.mjs" },
            ],
          },
        },
      },
      requirements,
      files: Object.keys(files),
      readText: async (file: string) => files[file]!,
    });
  };
  for (const inline of [true, false]) {
    const code = inline
      ? [
          "node scripts/verify-required-native-tests.mjs fsharp-format",
          "node --input-type=module <<'NODE'",
          "import { kotlinRead } from './dist/src/kotlin-io.js';",
          "const manifest = (await kotlinRead(process.env.MANIFEST, 16384)).toString('utf8');",
          "NODE",
        ].join("\n")
      : [
          'const profiles = ["fsharp-format"];',
          "import { kotlinRead } from '../dist/src/kotlin-io.js';",
          "import { mavenHash } from '../dist/src/maven.js';",
          "const manifest = (await kotlinRead(process.env.MANIFEST, 16384)).toString('utf8');",
          "mavenHash(Buffer.from(manifest));",
        ].join("\n");
    const result = await collect(code, inline);
    assert.deepEqual(result["test/original-fsharp-format.test.ts"], [
      "formatter",
    ]);
    assert.equal(result["test/original-kotlin.test.ts"], undefined);
    assert.deepEqual(
      result["test/original-maven.test.ts"],
      inline ? undefined : ["formatter"],
    );
  }
  const helperOnly = await collect('const result = mavenHash("synthetic");');
  assert.equal(helperOnly["test/original-maven.test.ts"], undefined);
  for (const [code, expected] of [
    [
      "node scripts/verify-required-native-tests.mjs kotlin maven fsharp-format",
      ["kotlin", "maven", "fsharp-format"],
    ],
    [
      'const profiles = ["kotlin", "maven", "fsharp-format"];',
      ["kotlin", "maven", "fsharp-format"],
    ],
    ["const profile = 'maven';", ["maven"]],
    ["const profile = `fsharp-format`;", ["fsharp-format"]],
    [
      "CHECKTRAIL_IMPORT_CONTEXT_PROFILE=kotlin node scripts/native.mjs",
      ["kotlin"],
    ],
  ] as Array<[string, string[]]>) {
    const result = await collect(code);
    for (const profile of Object.keys(requirements))
      assert.deepEqual(
        result[`test/original-${profile}.test.ts`],
        expected.includes(profile) ? ["formatter"] : undefined,
        code + ": " + profile,
      );
  }
});

test("CI profile tokens reject full identifier continuations on both sides including Unicode", async () => {
  const requirements = {
    kotlin: [
      {
        file: "dist/test/original-kotlin.test.js",
        name: "kotlin original acceptance",
      },
    ],
  };
  const excluded = [
    "kotlinRead",
    "prefixKotlin",
    "pre_kotlin",
    "kotlin_suffix",
    "$kotlin",
    "kotlin$",
    "#kotlin",
    "1kotlin",
    "kotlin2",
    "akotlin",
    "kotlina",
    "extra-kotlin",
    "kotlin-extra",
    "kotlinπ",
    "πkotlin",
    "𐐀kotlin",
    "kotlin𐐀",
    "kotlin\u200cRead",
    "kotlin\u200d",
    "\u200dkotlin",
  ];
  for (const token of excluded) {
    const files: Record<string, string> = {
      "scripts/native-profile-fixture.mjs": token,
      "test/original-kotlin.test.ts": "export {};",
    };
    const result = await buildNativeInputs({
      workflow: {
        jobs: {
          original: {
            steps: [{ run: "node scripts/native-profile-fixture.mjs" }],
          },
        },
      },
      requirements,
      files: Object.keys(files),
      readText: async (file: string) => files[file]!,
    });
    assert.equal(result["test/original-kotlin.test.ts"], undefined, token);
  }
});

test("CI observer helper consumers retain its complete two-callback regression without profile-name inference", async () => {
  const helper = "test/native-process-observer.ts";
  const regression = "test/native-process-observer.test.ts";
  const files: Record<string, string> = {
    "scripts/first-observer-consumer.mjs":
      'import { readNativeProcCommand } from "../test/native-process-observer.js";',
    "scripts/unrelated-consumer.mjs": "export {};",
    [helper]: "export const readNativeProcCommand = () => null;",
    [regression]:
      'import { readNativeProcCommand } from "./native-process-observer.js"; export const originalControls = readNativeProcCommand;',
  };
  const requirements = {
    "original-observer-controls": [
      {
        file: "dist/test/native-process-observer.test.js",
        name: "original observer exclusion",
      },
      {
        file: "dist/test/native-process-observer.test.js",
        name: "original observer retained command",
      },
    ],
  };
  const result = await buildNativeInputs({
    workflow: {
      jobs: {
        first: { steps: [{ run: "node scripts/first-observer-consumer.mjs" }] },
        second: {
          steps: [
            {
              run: "node --input-type=module -e 'import { readNativeProcCommand } from \"./dist/test/native-process-observer.js\";'",
            },
          ],
        },
        unrelated: { steps: [{ run: "node scripts/unrelated-consumer.mjs" }] },
      },
    },
    requirements,
    files: Object.keys(files),
    readText: async (file: string) => files[file]!,
  });
  assert.deepEqual(result[helper], ["first", "second"]);
  assert.deepEqual(result[regression], ["first", "second"]);
  assert.ok(!result[regression]!.includes("unrelated"));
  const actualRequirements = JSON.parse(
    await readFile(new URL("scripts/required-native-tests.json", root), "utf8"),
  );
  const rows = actualRequirements["native-process-observer"] as Array<{
    file: string;
    name: string;
  }>;
  assert.equal(rows.length, 2);
  assert.ok(
    rows.every(
      (row) => row.file === "dist/test/native-process-observer.test.js",
    ),
  );
  const actual = await buildNativeInputs({
    workflow,
    requirements: actualRequirements,
    files: checkoutProducerInventory,
    readText: (file: string) => readFile(new URL(file, root), "utf8"),
  });
  assert.ok(actual[helper]?.length > 0);
  assert.deepEqual(actual[regression], actual[helper]);
  const source = ts.createSourceFile(
    regression,
    await readFile(new URL(regression, root), "utf8"),
    ts.ScriptTarget.Latest,
    true,
  );
  assert.ok(
    source.statements.some(
      (node) =>
        ts.isImportDeclaration(node) &&
        ts.isStringLiteral(node.moduleSpecifier) &&
        node.moduleSpecifier.text === "./native-process-observer.js",
    ),
  );
  const declared = source.statements.flatMap((statement) => {
    if (
      !ts.isExpressionStatement(statement) ||
      !ts.isCallExpression(statement.expression)
    )
      return [];
    const call = statement.expression;
    return ts.isIdentifier(call.expression) &&
      call.expression.text === "test" &&
      call.arguments[0] &&
      ts.isStringLiteral(call.arguments[0])
      ? [call.arguments[0].text]
      : [];
  });
  assert.deepEqual(
    declared,
    rows.map((row) => row.name),
  );
});

test("full completion requires all shared file shards and scoped runs cannot credit them", () => {
  const full = plan(["package.json"]);
  assert.equal(full.mode, "full");
  const needs = Object.fromEntries(
    ["ci-plan", "checks", "full-suite-shards", "host-validation", ...jobs].map(
      (id) => [id, { result: "success" }],
    ),
  );
  assert.equal(requireCiCompletion(full, needs).fullRevisionVerification, true);
  for (const result of ["failure", "cancelled", "skipped", "neutral"]) {
    assert.throws(
      () =>
        requireCiCompletion(full, {
          ...needs,
          "full-suite-shards": { result },
        }),
      /outcome disagrees/,
    );
  }
  const missing = structuredClone(needs);
  delete missing["full-suite-shards"];
  assert.throws(() => requireCiCompletion(full, missing), /inventory differs/);
  const scoped = plan(["README.md"]);
  const scopedNeeds = Object.fromEntries(
    ["ci-plan", "checks", "full-suite-shards", "host-validation", ...jobs].map(
      (id) => [
        id,
        { result: ["ci-plan", "checks"].includes(id) ? "success" : "skipped" },
      ],
    ),
  );
  assert.equal(requireCiCompletion(scoped, scopedNeeds).complete, true);
  assert.throws(
    () =>
      requireCiCompletion(scoped, {
        ...scopedNeeds,
        "full-suite-shards": { result: "success" },
      }),
    /outcome disagrees/,
  );
});

test("Scala extension phase inputs select their complete routing controls without widening the legacy Scala job", () => {
  for (const file of [
    "scripts/scala-native-ci-phases.mjs",
    "test/scala-native-ci-phases.test.ts",
  ]) {
    const actual = plan([file]);
    assert.equal(actual.mode, "affected");
    assert.deepEqual(selected(actual), ["scala-extensions-arm64"]);
    assert.ok(
      actual.sharedTestFiles.includes(
        "dist/test/scala-native-ci-phases.test.js",
      ),
    );
  }
});

test("CI preserved native binding labels retain exact controller ownership and restore conservative coverage if the binding starts executing", async () => {
  const binding = "scripts/preserved-native-baseline-bindings.mjs";
  const families = ["ruby", "java", "go"];
  const data =
    "import frozen from './preserved-baseline-cohorts.v1.json' with {type:'json'}; const runtimeBindings={ruby:{tools:['ruby']},java:{tools:['java']},go:{tools:['go']}};";
  const build = (body: string, helper = binding) =>
    buildNativeInputs({
      workflow: {
        jobs: {
          ruby: { steps: [{ run: "node scripts/ruby-controller.mjs" }] },
          java: {
            steps: [
              { run: "node scripts/verify-required-native-tests.mjs java" },
            ],
          },
        },
      },
      requirements: Object.fromEntries(
        families.map((name) => [
          name,
          [{ file: "dist/test/original-" + name + ".test.js" }],
        ]),
      ),
      files: [
        "scripts/ruby-controller.mjs",
        helper,
        "scripts/preserved-baseline-evidence.mjs",
        "scripts/required-test-evidence.mjs",
        "scripts/preserved-baseline-cohorts.v1.json",
        ...families.map((name) => "test/original-" + name + ".test.ts"),
      ],
      readText: async (file: string) =>
        file === "scripts/ruby-controller.mjs"
          ? `import "./${helper.slice("scripts/".length)}"; import "./preserved-baseline-evidence.mjs"; const selection=['ruby'];`
          : file === helper
            ? body
            : file === "scripts/preserved-baseline-evidence.mjs"
              ? "import './required-test-evidence.mjs'; const runtimeToolName='go';"
              : "{}",
    });
  const actual = await build(data);
  assert.deepEqual(actual[binding], ["ruby"]);
  assert.deepEqual(actual["scripts/preserved-baseline-evidence.mjs"], ["ruby"]);
  assert.deepEqual(actual["scripts/required-test-evidence.mjs"], ["ruby"]);
  assert.deepEqual(actual["scripts/preserved-baseline-cohorts.v1.json"], [
    "ruby",
  ]);
  assert.deepEqual(actual["test/original-ruby.test.ts"], ["ruby"]);
  assert.deepEqual(actual["test/original-java.test.ts"], ["java"]);
  assert.equal(Object.hasOwn(actual, "test/original-go.test.ts"), false);
  for (const mutation of [
    "runRequiredTests([])",
    "execFileSync('node', [])",
    "import('./unknown-native-controller.mjs')",
    "import child from 'node:child_process'",
  ]) {
    const changed = await build(data + mutation);
    for (const family of families)
      assert.ok(
        changed["test/original-" + family + ".test.ts"]?.includes("ruby"),
        mutation + ":" + family,
      );
  }
  const adjacent = await build(
    data,
    "scripts/preserved-native-baseline-bindings-extra.mjs",
  );
  assert.ok(adjacent["test/original-java.test.ts"]?.includes("ruby"));
});

test("CI reviewed host baseline dispatcher keeps exact arguments and shared imports while changed or adjacent dispatchers remain conservative", async () => {
  const dispatcher = "scripts/verify-native-baseline-host.mjs";
  const body = await readFile(new URL(dispatcher, root), "utf8");
  const families = ["swift", "gradle-preparation", "maven-preparation", "ruby"];
  const build = (text: string, helper = dispatcher) => {
    const files: Record<string, string> = {
      [helper]: text,
      "scripts/preserved-baseline-fresh-coordinator.mjs": "export {};",
      "scripts/preserved-baseline-source-worker.mjs":
        'import "./original-host-dependency.mjs";',
      "scripts/original-host-dependency.mjs": "export {};",
      ...Object.fromEntries(
        families.map((name) => [
          "test/original-" + name + ".test.ts",
          "export {}; ",
        ]),
      ),
    };
    return buildNativeInputs({
      workflow: {
        jobs: Object.fromEntries(
          families
            .slice(0, 3)
            .map((name) => [
              name,
              { steps: [{ run: "node " + helper + " " + name }] },
            ]),
        ),
      },
      requirements: Object.fromEntries(
        families.map((name) => [
          name,
          [
            {
              file: "dist/test/original-" + name + ".test.js",
              name: "original " + name,
            },
          ],
        ]),
      ),
      files: Object.keys(files),
      readText: async (file: string) => files[file]!,
    });
  };
  const actual = await build(body);
  for (const family of families.slice(0, 3))
    assert.deepEqual(actual["test/original-" + family + ".test.ts"], [family]);
  assert.equal(actual["test/original-ruby.test.ts"], undefined);
  assert.deepEqual(
    actual["scripts/original-host-dependency.mjs"],
    families.slice(0, 3).sort(),
  );
  for (const changed of [
    body +
      "\nexecFileSync('node', ['scripts/verify-required-native-tests.mjs', 'ruby']);\n",
    body + "\nawait import('./unknown-native-controller.mjs');\n",
    body + "\n// A changed dispatcher requires a fresh ownership review.\n",
  ]) {
    const mutation = await build(changed);
    for (const family of families)
      assert.deepEqual(
        mutation["test/original-" + family + ".test.ts"],
        families.slice(0, 3).sort(),
      );
  }
  const adjacent = await build(
    body,
    "scripts/verify-native-baseline-host-extra.mjs",
  );
  assert.ok(
    adjacent["test/original-swift.test.ts"]?.includes("maven-preparation"),
  );
});

test("CI actual native baseline graph preserves Java Ruby and separate Swift Maven Gradle paths", async () => {
  const files = execFileSync(
    "git",
    ["ls-files", "--cached", "--others", "--exclude-standard", "-z"],
    { cwd: root, encoding: "utf8" },
  )
    .split("\0")
    .filter(Boolean);
  const actual = await buildNativeInputs({
    workflow,
    requirements: JSON.parse(
      await readFile(
        new URL("scripts/required-native-tests.json", root),
        "utf8",
      ),
    ),
    files,
    readText: (file: string) => readFile(new URL(file, root), "utf8"),
  });
  assert.ok(actual["test/ruby.test.ts"].includes("ruby"));
  assert.ok(!actual["test/ruby.test.ts"].includes("java"));
  assert.ok(!actual["test/ruby.test.ts"].includes("maven"));
  assert.ok(actual["test/java.test.ts"].includes("java"));
  assert.ok(!actual["test/java.test.ts"].includes("ruby"));
  assert.ok(!actual["test/java.test.ts"].includes("swift"));
  assert.ok(actual["test/swift.test.ts"].includes("swift"));
  assert.ok(!actual["test/swift.test.ts"].includes("maven"));
  assert.ok(!actual["test/swift.test.ts"].includes("gradle"));
  assert.deepEqual(actual["test/gradle-preparation.test.ts"], ["gradle"]);
  assert.deepEqual(actual["test/maven-preparation.test.ts"], [
    "jvm-wrappers-arm64",
    "maven",
  ]);
  assert.deepEqual(actual["scripts/verify-native-baseline-host.mjs"], [
    "gradle",
    "jvm-wrappers-arm64",
    "maven",
    "swift",
  ]);
  for (const consumer of ["ruby", "java"])
    assert.ok(
      actual["scripts/preserved-native-baseline-controller.mjs"].includes(
        consumer,
      ),
    );
});

test("CI failed C diagnostic controls require the reviewed producer inventory and preserve conservative adjacent-file fallback", () => {
  const file = "test/c-producer-failed-diagnostics.test.ts";
  assert.ok(cProducerSharedBoundary.testFiles.includes(file));
  const qualified = plan([file], { baseline: null });
  assert.equal(qualified.mode, "affected");
  assert.ok(
    qualified.sharedTestFiles.includes(
      "dist/test/c-producer-failed-diagnostics.test.js",
    ),
  );
  assert.deepEqual(selected(qualified), inputs[file] ?? []);
  const missing = plan([file], {
    producerInventory: producerInventory.filter((member) => member !== file),
  });
  assert.equal(missing.mode, "full");
  assert.match(missing.reason, /review new test\/helper\/workflow names/);
  for (const changed of [
    "test/c-producer-failed-diagnostics-extra.test.ts",
    "adjacent/" + file,
    file + ".backup",
  ])
    assert.equal(plan([changed]).mode, "full", changed);
});
