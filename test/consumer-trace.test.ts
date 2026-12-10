import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFile, spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath, URL } from "node:url";
import { promisify } from "node:util";
import { parse } from "yaml";
const exec = promisify(execFile);
const root = fileURLToPath(new URL("../../", import.meta.url));
const image =
  "docker.io/coqorg/coq@sha256:1f69b9224f068d408e6be7a3f536f67395d00c3497b97bdb99ee2d2c4c91954c";
const observer = "scripts/producer-qualification/consumer-trace.py";

type Step = {
  name?: string;
  id?: string;
  uses?: string;
  run?: string;
  if?: string;
  shell?: string;
  with?: Record<string, unknown>;
  "timeout-minutes": number;
};
type Job = {
  "runs-on": string;
  "timeout-minutes": number;
  env?: Record<string, string>;
  steps: Step[];
};
type Workflow = {
  on: { push: { branches: string[] }; workflow_dispatch: null };
  permissions: Record<string, string>;
  jobs: Record<string, Job>;
};

const workflow = async (name: string) =>
  parse(
    await readFile(path.join(root, ".github/workflows", name), "utf8"),
  ) as Workflow;

const traced = [
  {
    trace: "consumer-trace-go-bootstrap.yml",
    traceJob: "go-bootstrap-consumer-trace",
    original: "upstream-go-bootstrap.yml",
    originalJob: "original-go-bootstrap-observation",
    branch: "pr/consumer-trace/go-bootstrap-*",
    // The pinned image is delivered by its own step.
    delivered: "Deliver the exact original pinned image",
    native:
      "Observe the closed original source chain within its startup window",
  },
  {
    trace: "consumer-trace-glibc-u13.yml",
    traceJob: "glibc-u13-consumer-trace",
    original: "upstream-glibc-u13.yml",
    originalJob: "original-glibc-u13-observation",
    branch: "pr/consumer-trace/glibc-u13-*",
    // Preparation pulls the pinned image before the native step.
    delivered: "Prepare the exact original GLIBC inputs without compilation",
    native: "Observe the original four-hour GLIBC profile and physical outputs",
  },
  {
    trace: "consumer-trace-glibc-u14.yml",
    traceJob: "glibc-u14-consumer-trace",
    original: "upstream-glibc.yml",
    originalJob: "original-glibc-observation",
    branch: "pr/consumer-trace/glibc-u14-*",
    delivered: "Prepare the exact original GLIBC inputs without compilation",
    native: "Observe the original four-hour GLIBC profile and physical outputs",
  },
];
const observerSteps = {
  start: "Attach the host exec and open observer before any consumer container",
  control:
    "Calibrate the observer with a control container from the pinned image",
  stop: "Detach the observer and require a complete trace",
  upload: "Retain the consumer trace",
};

test(
  "Consumer trace observer refuses incomplete, duplicated, replaced, truncated and out-of-scope observations on synthetic data",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/consumer-trace-cases.py"),
        path.join(root, "scripts/producer-qualification"),
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 70 tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);

test(
  "Consumer trace operator steps refuse to run without explicit operator trust",
  { skip: process.platform === "win32" },
  async () => {
    for (const command of [
      ["start", "--output", "/nonexistent-consumer-trace-137"],
      ["stop", "--output", "/nonexistent-consumer-trace-137"],
      [
        "control",
        "--output",
        "/nonexistent-consumer-trace-137",
        "--image",
        image,
        "--record",
        "scripts/producer-qualification/gcc12-publisher-attestation.v1.json",
      ],
    ])
      await assert.rejects(
        exec("python3", ["-I", "-S", "-B", observer, ...command], {
          cwd: root,
          timeout: 30000,
        }),
        (error: { code?: number; stderr?: string }) =>
          error.code === 2 &&
          /needs --operator-trust-execution/u.test(error.stderr ?? ""),
      );
  },
);

for (const row of traced)
  test(`${row.trace} runs the original carrier steps unchanged around a host-side observer`, async () => {
    const original = (await workflow(row.original)).jobs[row.originalJob]!;
    const value = await workflow(row.trace);
    assert.deepEqual(Object.keys(value.jobs), [row.traceJob]);
    assert.deepEqual(value.permissions, { contents: "read" });
    assert.ok(value.on.workflow_dispatch === null);
    // CI ignores pushes to pr/**, so a trace branch starts only this workflow.
    assert.deepEqual(value.on.push.branches, [row.branch]);
    const job = value.jobs[row.traceJob]!;
    assert.equal(job["runs-on"], original["runs-on"]);
    assert.equal(job["timeout-minutes"], original["timeout-minutes"]);
    assert.deepEqual(job.env, original.env);

    const names = Object.values(observerSteps);
    const u14 = row.traceJob === "glibc-u14-consumer-trace";
    const engineSteps = [
      "Provision the qualified GLIBC Docker Engine",
      "Restore the stock Docker Engine",
    ];
    const carrierSteps = u14
      ? job.steps.filter((s) => !engineSteps.includes(s.name!))
      : job.steps;
    if (u14) {
      const script = "scripts/producer-qualification/u14-docker-engine.sh";
      const digest = createHash("sha256")
        .update(await readFile(path.join(root, script)))
        .digest("hex");
      const setup = job.steps.filter((s) => engineSteps.includes(s.name!));
      assert.deepEqual(
        setup.map((s) => s.name),
        engineSteps,
      );
      assert.equal(setup[0]!.id, "u14_engine");
      assert.equal(setup[0]!.if, undefined);
      assert.equal(
        setup[1]!.if,
        "always() && steps.u14_engine.outputs.owned == 'true'",
      );
      assert.deepEqual(
        setup.map((s) => s["timeout-minutes"]),
        [5, 3],
      );
      for (const [i, verb] of ["prepare", "restore"].entries())
        assert.equal(
          setup[i]!.run!.trim(),
          `echo '${digest}  ${script}' | sha256sum --check\nbash ${script} ${verb}`,
        );
      assert.equal(
        job.steps[job.steps.indexOf(setup[0]!) + 1]!.name,
        observerSteps.start,
      );
      assert.equal(job.steps.at(-2)!.name, observerSteps.upload);
      assert.equal(job.steps.at(-1), setup[1]);
    }
    const carrier = carrierSteps.filter((step) => !names.includes(step.name!));
    const inserted = job.steps.filter((step) => names.includes(step.name!));
    assert.deepEqual(
      inserted.map((step) => step.name),
      names,
      "every observer step appears once, in order",
    );
    // Timeouts included: the observer does not take minutes from the
    // carrier, so a carrier deadline keeps its original step allowance.
    assert.deepEqual(carrier, original.steps);
    const insertedMinutes = inserted.reduce(
      (sum, step) => sum + step["timeout-minutes"],
      0,
    );
    assert.equal(insertedMinutes, 13);
    const at = (name: string) =>
      carrierSteps.findIndex((step) => step.name === name);
    const firstCarrierRun = carrierSteps.findIndex(
      (step) => step.run && !names.includes(step.name!),
    );
    assert.equal(at(observerSteps.start), firstCarrierRun - 1);
    assert.ok(at(observerSteps.control) > at(row.delivered));
    assert.equal(at(observerSteps.control), at(row.native) - 1);
    assert.equal(at(observerSteps.stop), at(row.native) + 1);
    assert.equal(at(observerSteps.upload), carrierSteps.length - 1);

    const step = (name: string) => carrierSteps[at(name)]!;
    assert.equal(
      step(observerSteps.start).run,
      `sudo python3 -I -S -B ${observer} start --operator-trust-execution --output "$RUNNER_TEMP/consumer-trace"`,
    );
    assert.equal(
      step(observerSteps.control).run,
      `sudo python3 -I -S -B ${observer} control --operator-trust-execution --output "$RUNNER_TEMP/consumer-trace" --image ${image} --record scripts/producer-qualification/gcc12-publisher-attestation.v1.json`,
    );
    assert.equal(step(observerSteps.control).if, undefined);
    const stop = step(observerSteps.stop);
    assert.equal(stop.if, "always()");
    assert.ok(stop.run!.includes(" stop --operator-trust-execution "));
    assert.ok(stop.run!.includes(" summarize "));
    assert.ok(
      /test "\$trace_stop_status" -eq 0 && test "\$trace_summary_status" -eq 0\s*$/u.test(
        stop.run!,
      ),
    );
    const upload = step(observerSteps.upload);
    assert.equal(upload.if, "always()");
    assert.equal(
      upload.uses,
      original.steps.find((inside) =>
        inside.uses?.startsWith("actions/upload-artifact@"),
      )!.uses,
    );
    assert.match(String(upload.with!.name), /^consumer-trace-/u);
    assert.equal(upload.with!["if-no-files-found"], "error");
    for (const inside of job.steps)
      if (inside.run && !names.includes(inside.name!))
        assert.ok(
          !inside.run.includes("consumer-trace"),
          "a carrier step mentions the observer",
        );
  });

const u14Steps = async () =>
  (await workflow("consumer-trace-glibc-u14.yml")).jobs[
    "glibc-u14-consumer-trace"
  ]!.steps;

test("u14 retains the raw trace and summary under the run and attempt identity for seven days", async () => {
  const upload = (await u14Steps()).find(
    (step) => step.name === observerSteps.upload,
  )!.with!;
  assert.equal(
    upload.name,
    "consumer-trace-glibc-u14-${{ github.run_id }}-${{ github.run_attempt }}",
  );
  assert.equal(upload["retention-days"], 7);
  assert.ok(typeof upload.path === "string");
  assert.deepEqual(upload.path.trim().split("\n").sort(), [
    "${{ runner.temp }}/consumer-trace-summary.json",
    "${{ runner.temp }}/consumer-trace/",
  ]);
});

test(
  "u14 runs stop and summary in order and fails if either command fails",
  { skip: process.platform === "win32" },
  async (t) => {
    const stop = (await u14Steps()).find(
      (step) => step.name === observerSteps.stop,
    )!;
    assert.equal(stop.shell, "bash");
    assert.ok(stop.run);
    // Exercise the workflow's Bash options and redirection with synthetic commands.
    const commands = `
      sudo() { "$@"; }
      python3() {
        printf '%s\\n' "$5" >&2
        case "$5" in
          stop) return "$STOP_STATUS" ;;
          summarize) echo "synthetic summary"; return "$SUMMARY_STATUS" ;;
          *) return 127 ;;
        esac
      }
    `;
    for (const stopStatus of [0, 17]) {
      for (const summaryStatus of [0, 23]) {
        await t.test(
          `stop=${stopStatus}, summary=${summaryStatus}`,
          async (t) => {
            const dir = await mkdtemp(path.join(tmpdir(), "u14-trace-"));
            t.after(() => rm(dir, { recursive: true, force: true }));
            const result = spawnSync(
              "/bin/bash",
              [
                "--noprofile",
                "--norc",
                "-eo",
                "pipefail",
                "-c",
                commands + stop.run,
              ],
              {
                cwd: dir,
                encoding: "utf8",
                timeout: 5000,
                env: {
                  PATH: dir,
                  RUNNER_TEMP: dir,
                  STOP_STATUS: String(stopStatus),
                  SUMMARY_STATUS: String(summaryStatus),
                },
              },
            );
            assert.ifError(result.error);
            assert.equal(result.signal, null);
            assert.equal(result.stderr, "stop\nsummarize\n");
            assert.equal(
              await readFile(
                path.join(dir, "consumer-trace-summary.json"),
                "utf8",
              ),
              "synthetic summary\n",
            );
            assert.equal(
              result.status === 0,
              stopStatus === 0 && summaryStatus === 0,
            );
          },
        );
      }
    }
  },
);

test("Consumer trace calibration runs the same observer steps around the control container only", async () => {
  const calibration = (await workflow("consumer-trace-calibration.yml")).jobs[
    "consumer-trace-calibration"
  ]!;
  const reference = (await workflow(traced[0]!.trace)).jobs[
    traced[0]!.traceJob
  ]!;
  const byName = (steps: Step[], name: string) =>
    steps.find((step) => step.name === name)!;
  for (const name of Object.values(observerSteps)) {
    const expected = { ...byName(reference.steps, name) };
    const actual = { ...byName(calibration.steps, name) };
    assert.ok(actual["timeout-minutes"] > 0 && actual["timeout-minutes"] <= 5);
    expected["timeout-minutes"] = actual["timeout-minutes"];
    if (name === observerSteps.upload)
      assert.equal(
        (actual.with as { name: string }).name,
        "consumer-trace-calibration-${{ github.run_id }}-${{ github.run_attempt }}",
      );
    else assert.deepEqual(actual, expected, name);
  }
  // Besides the observer, the only command is the image pull: no consumer
  // recipe and no compiler runs in the calibration job.
  const names = Object.values(observerSteps) as (string | undefined)[];
  assert.deepEqual(
    calibration.steps
      .filter((step) => step.run && !names.includes(step.name))
      .map((step) => step.run),
    ["docker pull --platform linux/amd64 " + image],
  );
  assert.ok(calibration["timeout-minutes"] <= 30);
});

test("Consumer trace control image is the attestation record's pinned image", async () => {
  const record = JSON.parse(
    await readFile(
      path.join(
        root,
        "scripts/producer-qualification/gcc12-publisher-attestation.v1.json",
      ),
      "utf8",
    ),
  ) as { image: { reference: string } };
  assert.equal(record.image.reference, image);
});
