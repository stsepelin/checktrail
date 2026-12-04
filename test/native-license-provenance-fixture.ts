import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, readFile, realpath, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { fileURLToPath, pathToFileURL } from "node:url";
import type { TestContext } from "node:test";
import { nodeHolder } from "./fixture-bounds.js";
import { fixture } from "./helpers.js";
import { validate } from "../src/engine.js";
import type { Report } from "../src/types.js";

export const provenanceRepository = fileURLToPath(
  new URL("../../", import.meta.url),
);
export const provenanceNotice =
  "Original synthetic notice for fictional components.\r\nCopyright Synthetic Contributors\r\n";
export const hash = (raw: string | Buffer) =>
  createHash("sha256").update(raw).digest("hex");
const installedPackage =
  process.env.CHECKTRAIL_NATIVE_PROVENANCE_INSTALLED_PACKAGE;
if (process.env.CHECKTRAIL_NATIVE_PROVENANCE_INSTALLED === "1") {
  assert.ok(
    installedPackage && path.isAbsolute(installedPackage),
    "Installed fixture requires the selected package root",
  );
}
export const coordinator = await import(
  pathToFileURL(
    path.join(
      process.env.CHECKTRAIL_NATIVE_PROVENANCE_INSTALLED === "1"
        ? installedPackage!
        : provenanceRepository,
      "scripts/native-provenance-coordinator.mjs",
    ),
  ).href
);
// Per-callback test budgets. Each callback creates its own fixtures and runs
// several provenance validations, every one of which starts Node audit
// children; Windows process creation makes the same work several times slower
// there (docs/measurements/native-provenance-windows-budget-2026-12-03.json).
export const provenanceCallbackBudgetsMs = Object.freeze({
  broken: { posix: 60000, win32: 60000 },
  fixed: { posix: 60000, win32: 60000 },
  "near-miss": { posix: 60000, win32: 60000 },
  prerequisite: { posix: 120000, win32: 120000 },
  stale: { posix: 90000, win32: 180000 },
  empty: { posix: 90000, win32: 90000 },
  privacy: { posix: 120000, win32: 120000 },
  lifecycle: { posix: 90000, win32: 90000 },
  installed: { posix: 180000, win32: 180000 },
});
export function provenanceCallbackTimeoutMs(
  kind: keyof typeof provenanceCallbackBudgetsMs,
  platform: NodeJS.Platform = process.platform,
) {
  return provenanceCallbackBudgetsMs[kind][
    platform === "win32" ? "win32" : "posix"
  ];
}
export interface ProvenanceReceipt {
  schemaVersion: number;
  scope: string;
  runId: string;
  state: "incomplete" | "error";
  rawOutputRetentionComplete: boolean;
  sourceFingerprint: string;
  operatorPolicySha256: string;
  inputs: Record<string, { files: number; bytes: number; sha256: string }>;
  audits: Array<{
    phase: string;
    state: string;
    exitCode?: number;
    auditorSha256?: string;
    stdoutSha256?: string;
    stderrSha256?: string;
    timedOut?: boolean;
    truncated?: boolean;
    gaps?: number;
    inspectedPackageCount?: number;
    lockedPackageCount?: number;
  }>;
  proofs: Array<{
    family: string;
    state: string;
    nativeVerificationObservedByCoordinator: boolean;
  }>;
  unresolved: Array<{ family: string; dimension: string; state: string }>;
  legalComplianceAssessed: false;
  cryptographicVerificationExecutedByCoordinator: false;
  fullCompilerSdkBootstrapClosureVerified: false;
  completeOriginalNoticeClosureVerified: false;
  gateAComplete: false;
  error?: string;
}
export async function provenanceFixture(t: TestContext) {
  const root = await realpath(await fixture(t, {}));
  const project = path.join(root, "project"),
    npm = path.join(root, "npm"),
    artifacts = path.join(root, "artifacts"),
    journal = path.join(root, "private-journal/operator-observation.jsonl");
  await mkdir(path.dirname(journal), { mode: 0o700 });
  if (process.platform === "win32") {
    const acl = await import("../src/windows-task-access.js");
    acl.ensureWindowsTaskAccess(path.dirname(journal), "directory", true);
  }
  await mkdir(project);
  await mkdir(npm);
  await mkdir(artifacts);
  await writeFile(
    path.join(project, "native-provenance.project"),
    "Original synthetic provenance control; private marker contents\n",
  );
  const manifest = {
    name: "synthetic-native-provenance",
    version: "1.0.0",
    private: true,
    dependencies: { "synthetic-production": "1.0.0" },
    devDependencies: { "synthetic-development": "1.0.0" },
  };
  const packages: Record<string, unknown> = {
    "": {
      name: manifest.name,
      version: manifest.version,
      dependencies: manifest.dependencies,
      devDependencies: manifest.devDependencies,
    },
  };
  await mkdir(path.join(npm, "scripts"));
  await writeFile(
    path.join(npm, "scripts/audit-dependencies.mjs"),
    await readFile(
      path.join(provenanceRepository, "scripts/audit-dependencies.mjs"),
    ),
  );
  await writeFile(path.join(npm, "scripts/license-sources.json"), "{}");
  for (const [name, dev] of [
    ["synthetic-production", false],
    ["synthetic-development", true],
  ] as const) {
    const local = "node_modules/" + name;
    packages[local] = {
      name,
      version: "1.0.0",
      resolved:
        "https://registry.npmjs.org/" + name + "/-/" + name + "-1.0.0.tgz",
      integrity: "sha512-" + Buffer.alloc(64, 1).toString("base64"),
      license: "MIT",
      ...(dev ? { dev: true } : {}),
    };
    await mkdir(path.join(npm, local), { recursive: true });
    await writeFile(
      path.join(npm, local, "package.json"),
      JSON.stringify({ name, version: "1.0.0", license: "MIT" }),
    );
    await writeFile(
      path.join(npm, local, "LICENSE"),
      "Original synthetic license text for " + name + "\n",
    );
  }
  await writeFile(path.join(npm, "package.json"), JSON.stringify(manifest));
  await writeFile(
    path.join(npm, "package-lock.json"),
    JSON.stringify({
      name: manifest.name,
      version: manifest.version,
      lockfileVersion: 3,
      requires: true,
      packages,
    }),
  );
  const directory = "docs/measurements/artifact-identities-2026-10-21",
    evidence = path.join(artifacts, directory);
  await mkdir(evidence, { recursive: true });
  await mkdir(path.join(artifacts, "src"));
  const source = Buffer.from("export const syntheticProvenance = 1;\n"),
    sourcePin = {
      file: "src/synthetic.ts",
      bytes: source.length,
      sha256: hash(source),
    };
  await writeFile(path.join(artifacts, sourcePin.file), source);
  const notice = Buffer.from(provenanceNotice),
    noticePin = {
      file: "NOTICE-synthetic.txt",
      bytes: notice.length,
      sha256: hash(notice),
    };
  await writeFile(path.join(evidence, noticePin.file), notice);
  const entries = [noticePin];
  for (const [name, scope] of [
    ["scala2.json", "scala2"],
    ["fantomas.json", "fantomas"],
    ["random-provider.json", "random-provider"],
    ["wasm-toolchain.json", "wasm-toolchain"],
  ]) {
    const body = Buffer.from(
      JSON.stringify({
        schemaVersion: 1,
        scope,
        repositoryInputs: [sourcePin],
        observations: {
          originalNotice: {
            bytes: notice.length,
            sha256: hash(notice),
            originalBytesBase64: notice.toString("base64"),
          },
        },
        retainedNotices: [noticePin],
        remainingInputs: [
          "Original producer and complete notice applicability not qualified",
        ],
        gateAComplete: false,
        completeArtifactAndNoticeClosureVerified: false,
        preparationAndReceiptIntegrationVerified: false,
      }),
    );
    await writeFile(path.join(evidence, name!), body);
    entries.push({ file: name!, bytes: body.length, sha256: hash(body) });
  }
  await writeFile(
    path.join(evidence, "artifact-evidence-index.v1.json"),
    JSON.stringify({
      schemaVersion: 1,
      observationsOnly: true,
      retainedReferences: 4,
      files: entries,
      repositoryInputs: [sourcePin],
    }),
  );
  const engineRoot = await realpath(
    fileURLToPath(new URL("../src/", import.meta.url)),
  );
  const prepare = async (
    options: {
      engineRoot?: string;
      npmCliFile?: string;
      proofs?: unknown[];
      limits?: { auditTimeoutMs: number; auditOutputBytes: number };
    } = {},
  ) => {
    const bundle = await coordinator.createNativeProvenanceBundle({
      engineRoot: options.engineRoot ?? engineRoot,
      npmRoot: npm,
      artifactRoot: artifacts,
      journal,
      ...options,
    });
    const target = path.join(
      root,
      "adapter-" + hash(bundle.bytes) + ".bundle.json",
    );
    await writeFile(target, bundle.bytes);
    return {
      reference: { path: target, sha256: hash(bundle.bytes) },
      policy: bundle.policy,
      manifest: bundle.manifest,
      bytes: bundle.bytes as Buffer,
    };
  };
  return {
    root,
    project,
    npm,
    artifacts,
    evidence,
    journal,
    engineRoot,
    prepare,
  };
}
export function retainedProvenanceReceipt(report: Report): ProvenanceReceipt {
  const process = report.checks[0]!.processes.at(-1)!;
  assert.ok(process.stdout, JSON.stringify(process));
  const envelope = JSON.parse(process.stdout) as {
    stdout: string;
    stderr: string;
  };
  assert.ok(
    envelope.stderr.startsWith("CHECKTRAIL_PROVENANCE_RECEIPT "),
    envelope.stderr,
  );
  const raw = envelope.stderr
    .slice("CHECKTRAIL_PROVENANCE_RECEIPT ".length)
    .trim();
  const result = JSON.parse(envelope.stdout) as {
    tools: Array<{ version: string }>;
  };
  assert.equal(result.tools[0]!.version, "v1-" + hash(raw));
  return JSON.parse(raw) as ProvenanceReceipt;
}
export async function runProvenance(
  project: string,
  reference: { path: string; sha256: string },
  options: { timeoutMs?: number; signal?: AbortSignal } = {},
) {
  return validate(project, {
    trusted: true,
    externalAdapters: [reference],
    timeoutMs: 30000,
    ...options,
  });
}
// Polls `observe` until it returns a value or the run settles. A settled run
// can no longer produce what is awaited, so no wall-clock window is needed:
// every provenance run is itself bounded by its validation deadline.
async function untilProvenanceSettles<T>(
  running: Promise<unknown>,
  observe: () => Promise<T | undefined>,
): Promise<T | undefined> {
  let settled = false;
  running.then(
    () => (settled = true),
    () => (settled = true),
  );
  for (;;) {
    // Read the flag before observing: anything written before the run
    // settled is then always seen by this observation.
    const finished = settled;
    const value = await observe();
    if (value !== undefined || finished) return value;
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}
// Waits for the real audit child's journal row, for as long as the run that
// would write it is still going.
export async function observeProvenanceBootstrap(
  journal: string,
  running: Promise<unknown>,
) {
  const event = await untilProvenanceSettles(running, async () => {
    const text = await readFile(journal, "utf8").catch(() => "");
    return text
      .split("\n")
      .filter(Boolean)
      .map(
        (line) =>
          JSON.parse(line) as {
            state: string;
            pid?: number;
            temporary?: string;
          },
      )
      .find((row) => row.state === "audit-bootstrap-entered");
  });
  assert.ok(
    event,
    "The real pinned audit child bootstrap must be reached before steering; the provenance run settled before its audit child entered bootstrap",
  );
  assert.ok(event.pid);
  return event as { state: string; pid: number; temporary: string };
}
// Waits for a synthetic inspection's ready file under the same rule.
export async function observeProvenanceInspection(
  ready: string,
  running: Promise<unknown>,
) {
  return untilProvenanceSettles(running, () =>
    readFile(ready, "utf8")
      .then((raw) => JSON.parse(raw) as { pid: number })
      .catch(() => undefined),
  );
}
export async function assertProvenanceProcessGone(pid: number) {
  const end = Date.now() + 5000;
  while (Date.now() < end) {
    try {
      process.kill(pid, 0);
    } catch (error) {
      assert.equal((error as NodeJS.ErrnoException).code, "ESRCH");
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  assert.fail("Owned audit child remains after terminal cleanup");
}
export function completeAccounting(receipt: ProvenanceReceipt) {
  assert.deepEqual(
    receipt.audits.map((row) => row.phase),
    ["npm-production", "npm-development", "selected-artifact-evidence"],
  );
  assert.deepEqual(
    receipt.proofs.map((row) => row.family),
    ["random-provider", "scala2", "fantomas", "context-runtime"],
  );
  assert.equal(receipt.unresolved.length, 4);
  assert.ok(receipt.unresolved.every((row) => row.state === "unverified"));
  for (const key of [
    "legalComplianceAssessed",
    "cryptographicVerificationExecutedByCoordinator",
    "fullCompilerSdkBootstrapClosureVerified",
    "completeOriginalNoticeClosureVerified",
    "gateAComplete",
  ] as const)
    assert.equal(receipt[key], false);
}
// The audit deadline of the lifecycle timeout control. The runner starts it
// when the audit process is requested, before the platform supervisor has
// created the audit child, so it has to cover that start as well as the child's
// bootstrap and its first inspection. Nothing else orders the deadline after
// the bootstrap the control observes. The Windows supervisor is a PowerShell
// process that compiles its native job helper before it creates the child
// (docs/measurements/native-provenance-lifecycle-audit-start-2026-12-04.json).
export const provenanceLifecycleDeadlinesMs = Object.freeze({
  posix: 2000,
  win32: 5000,
});
export function provenanceLifecycleDeadlineMs(
  platform: NodeJS.Platform = process.platform,
) {
  return provenanceLifecycleDeadlinesMs[
    platform === "win32" ? "win32" : "posix"
  ];
}
// One lifecycle control: the pinned synthetic inspection executable never
// returns metadata. It only proves the real auditor reached its child before
// the cancellation or the audit deadline stopped it.
export async function runProvenanceLifecycleControl(
  t: TestContext,
  mode: "cancel" | "timeout",
  options: {
    auditTimeoutMs: number;
    engineRoot?: string;
    inspectionDelayMs?: number;
  },
) {
  const f = await provenanceFixture(t),
    tools = path.join(f.root, "inspection-tools"),
    ready = path.join(f.root, "inspection-ready.json"),
    go = path.join(f.root, "inspection-go");
  await mkdir(tools);
  const mark = `writeFileSync(${JSON.stringify(ready)},JSON.stringify({pid:process.pid}))`;
  // A delayed inspection starts its delay only once the parent has begun
  // polling for it, so the parent's measured wait covers the whole delay
  // however late the parent reaches its first poll.
  const program =
    options.inspectionDelayMs === undefined
      ? `import{writeFileSync}from'node:fs';${mark};${nodeHolder()};\n`
      : `import{existsSync,writeFileSync}from'node:fs';const wait=setInterval(()=>{if(existsSync(${JSON.stringify(go)})){clearInterval(wait);setTimeout(()=>${mark},${options.inspectionDelayMs});}},5);${nodeHolder()};\n`;
  await writeFile(path.join(tools, "slow-inspection.mjs"), program);
  const packed = await f.prepare({
    npmCliFile: path.join(tools, "slow-inspection.mjs"),
    ...(options.engineRoot ? { engineRoot: options.engineRoot } : {}),
    limits: {
      auditTimeoutMs: options.auditTimeoutMs,
      auditOutputBytes: 1024 * 1024,
    },
  });
  const control = new AbortController(),
    running = runProvenance(f.project, packed.reference, {
      signal: control.signal,
    });
  let child: { pid: number; temporary: string } | undefined,
    inspection: { pid: number } | undefined;
  try {
    child = await observeProvenanceBootstrap(f.journal, running);
    // Start timing before publishing the go file: the inspection's delay can
    // begin as soon as the file exists.
    const inspectionWaitStarted = performance.now();
    await writeFile(go, "");
    inspection = await observeProvenanceInspection(ready, running);
    const inspectionWaitMs = performance.now() - inspectionWaitStarted;
    assert.ok(
      inspection,
      "Actual audit must reach the non-returning inspection process",
    );
    // A cancellation must find the inspection still running. Under the audit
    // deadline the marker may be read only after the deadline reaped it; the
    // timed-out receipt and the reaping checks below cover that mode.
    if (mode === "cancel") {
      process.kill(inspection.pid, 0);
      control.abort();
    }
    const report = await running;
    assert.equal(report.outcome, "incomplete");
    if (mode === "cancel")
      assert.equal(report.checks[0]!.processes[0]!.cancelled, true);
    else {
      const receipt = retainedProvenanceReceipt(report);
      assert.equal(receipt.audits[0]!.timedOut, true);
      assert.ok(receipt.audits.slice(1).every((row) => row.state === "unrun"));
      completeAccounting(receipt);
    }
    await assertProvenanceProcessGone(child.pid);
    await assertProvenanceProcessGone(inspection.pid);
    await assert.rejects(
      readFile(path.join(child.temporary, "npm-production.json")),
    );
    return { child, inspection, inspectionWaitMs };
  } finally {
    control.abort();
    await running;
  }
}
export async function removeProvenanceNotice(npm: string) {
  await rm(path.join(npm, "node_modules/synthetic-development/LICENSE"));
}
