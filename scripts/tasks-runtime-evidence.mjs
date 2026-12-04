import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile, readdir, realpath } from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import process from "node:process";
import { fileURLToPath, URL } from "node:url";
import { runRequiredTests } from "./required-test-evidence.mjs";
import { withRuntimeInstallationCapture } from "./runtime-installation-capture.mjs";
import { windowsEnvironment } from "../dist/src/windows-process.js";
const root = fileURLToPath(new URL("../", import.meta.url));
const hash = (b) => createHash("sha256").update(b).digest("hex");
export function selectTasksRuntimeRequirements(profiles, selected, platform) {
  assert.ok(
    ["darwin", "linux", "win32"].includes(platform),
    "Unknown Tasks runtime platform",
  );
  assert.equal(selected?.id, "tasks-matrix", "Unknown frozen Tasks profile");
  assert.equal(selected.acceptanceFile, "dist/test/gate-tasks-matrix.test.js");
  assert.deepEqual(
    selected.acceptanceCases.map((row) => row.id),
    [
      "broken",
      "fixed",
      "near-miss",
      "prerequisite",
      "stale",
      "empty",
      "privacy",
      "lifecycle",
      "installed",
    ],
    "Frozen Tasks acceptance categories changed",
  );
  const frozen = selected.acceptanceCases.map((row) => ({
    file: selected.acceptanceFile,
    name: row.name,
  }));
  assert.deepEqual(
    profiles["tasks-matrix"],
    frozen,
    "Frozen Tasks acceptance bindings changed",
  );
  assert.ok(
    Array.isArray(profiles["mcp-tasks"]) && profiles["mcp-tasks"].length === 10,
    "Preserved MCP Tasks cohort changed",
  );
  for (const row of [...profiles["mcp-tasks"], ...frozen]) {
    assert.deepEqual(
      Object.keys(row).sort(),
      ["file", "name"],
      "Invalid Tasks requirement fields",
    );
    assert.match(row.file, /^dist\/test\/[a-z0-9-]+\.test\.js$/);
    assert.ok(
      typeof row.name === "string" &&
        row.name.length > 0 &&
        row.name.length <= 512,
    );
  }
  const requirements = [
    ...profiles["mcp-tasks"].map((row) => ({ ...row })),
    {
      file: "dist/test/tasks-runtime-harness.test.js",
      name: "Tasks installed wrapper bounds Windows and macOS observation while preserving Linux deadlines and failed child status",
    },
    {
      file: "dist/test/tasks-runtime-harness.test.js",
      name: "Tasks wire fixtures select bounded Windows budgets and preserve explicit lifecycle execution limits",
    },
    {
      file: "dist/test/tasks-runtime-harness.test.js",
      name: "Tasks runtime selection binds every frozen acceptance case and preserves the complete platform control family",
    },
    ...(platform === "win32"
      ? [
          {
            file: "dist/test/tasks-runtime-harness.test.js",
            name: "Windows isolated harness namespace cleanup waits for native cwd release and reports exhausted locks",
          },
        ]
      : []),
    {
      file: "dist/test/mcp-validation-tasks.test.js",
      name: "Tasks fixture teardown closes every live SQLite server before removing its directories",
    },
    ...frozen,
    {
      file: "dist/test/tasks-sdk-fallback.test.js",
      name: "Tasks-enabled servers retain ordinary native validation with pinned SDK modern and legacy clients",
    },
    ...[
      "Windows task ACL validation admits only the exact caller rule and actual caller or token owner",
      "Windows task ACL validation refuses each private-access boundary independently",
      ...(platform === "win32"
        ? [
            "native Windows task storage uses private ACLs for literal Unicode paths and native SQLite owner journals",
            "native Windows task storage refuses a publicly readable directory without changing its ACL or creating a database",
          ]
        : []),
    ].map((name) => ({ file: "dist/test/windows-task-access.test.js", name })),
  ];
  assert.equal(
    requirements.length,
    platform === "win32" ? 29 : 26,
    "Tasks platform control family changed",
  );
  assert.equal(
    new Set(requirements.map((row) => JSON.stringify([row.file, row.name])))
      .size,
    requirements.length,
    "Duplicate Tasks runtime control",
  );
  assert.deepEqual(
    requirements.filter((row) => row.file === selected.acceptanceFile),
    frozen,
    "Frozen Tasks acceptance omitted from runtime selection",
  );
  return requirements;
}

export async function tasksRuntimeRequirements() {
  const [profiles, scope] = await Promise.all([
    readFile(
      path.join(root, "scripts/required-native-tests.json"),
      "utf8",
    ).then(JSON.parse),
    readFile(path.join(root, "docs/gate-a-profiles.v1.json"), "utf8").then(
      JSON.parse,
    ),
  ]);
  return selectTasksRuntimeRequirements(
    profiles,
    scope.extensionProfiles.find((row) => row.id === "tasks-matrix"),
    process.platform,
  );
}

async function treeHash(directory) {
  const parts = [];
  async function walk(relative) {
    for (const entry of (
      await readdir(path.join(directory, relative), { withFileTypes: true })
    ).sort((a, b) => a.name.localeCompare(b.name, "en"))) {
      const file = path.join(relative, entry.name);
      if (entry.isDirectory()) await walk(file);
      else {
        assert.equal(entry.isFile(), true);
        parts.push([
          file.split(path.sep).join("/"),
          hash(await readFile(path.join(directory, file))),
        ]);
      }
    }
  }
  await walk("");
  return hash(JSON.stringify(parts));
}
// Hosted metadata concerns the outer runner; container /etc/os-release is separate.
export function checkTasksHostedLinuxImage(selected, imageOS) {
  const expected = new Map([
    [
      "ubuntu-26.04",
      { family: "Ubuntu 26.04", architecture: "x64", imageOS: "ubuntu26" },
    ],
    [
      "ubuntu-26.04-arm",
      {
        family: "Ubuntu 26.04",
        architecture: "arm64",
        imageOS: "ubuntu26-arm64",
      },
    ],
  ]).get(selected.runnerLabel);
  assert.ok(expected, "Unknown selected hosted Linux runner");
  assert.equal(selected.platform, "linux");
  assert.equal(selected.architecture, expected.architecture);
  assert.equal(
    selected.architecture === "arm64"
      ? selected.hostOsFamily
      : selected.osFamily,
    expected.family,
  );
  assert.equal(
    imageOS,
    expected.imageOS,
    "Selected hosted Linux image family differs",
  );
}
export async function verifyTasksRuntime({
  slot = null,
  requireHostedIdentity = false,
} = {}) {
  const scope = JSON.parse(
    await readFile(path.join(root, "docs/gate-a-profiles.v1.json"), "utf8"),
  );
  let selected = null;
  if (slot !== null) {
    selected = scope.runtimeProfiles.find((p) => p.id === slot);
    assert.ok(selected, "Unknown frozen runtime slot");
    assert.equal(process.platform, selected.platform);
    assert.equal(process.arch, selected.architecture);
    assert.equal(process.versions.node, selected.node);
  }
  const imageVersion = process.env.ImageVersion ?? null,
    imageOS = process.env.ImageOS ?? null;
  if (requireHostedIdentity) {
    assert.ok(imageVersion && /^20\d{6}\.\d+\.\d+$/.test(imageVersion));
    assert.ok(imageOS && /^[A-Za-z0-9-]+$/.test(imageOS));
    if (selected?.platform === "linux")
      checkTasksHostedLinuxImage(selected, imageOS);
  }
  const installed = process.env.CHECKTRAIL_TASKS_MATRIX_INSTALLED === "1";
  return await withRuntimeInstallationCapture(
    "tasks",
    { installed, slot },
    async (capture) => {
      const requirements = await tasksRuntimeRequirements();
      const harnessFiles = tasksRuntimeHarnessFiles(requirements);
      const inputs = await Promise.all(
        harnessFiles.map(async (file) => [
          file,
          hash(await readFile(path.join(root, file))),
        ]),
      );
      const nodeExecutableSha256 = hash(await readFile(process.execPath));
      let systemPowerShell = null,
        systemPowerShellSha256 = null;
      if (process.platform === "win32") {
        const environment = windowsEnvironment(process.env);
        assert.ok(environment.SYSTEMROOT);
        systemPowerShell = await realpath(
          path.win32.join(
            environment.SYSTEMROOT,
            "System32/WindowsPowerShell/v1.0/powershell.exe",
          ),
        );
        systemPowerShellSha256 = hash(await readFile(systemPowerShell));
      }
      const sourceBefore = await treeHash(path.join(root, "dist/src"));
      const startedAt = new Date().toISOString();
      const profile = await runRequiredTests(
        requirements.map((p) => ({ ...p, file: path.join(root, p.file) })),
        {
          timeoutMs: 600000,
          isolatedCaseWorkers: 1,
          onCaseProgress: (event) =>
            process.stderr.write(
              JSON.stringify({ profile: "tasks-runtime", ...event }) + "\n",
            ),
        },
      );
      assert.equal(profile.complete, true, JSON.stringify(profile.problems));
      assert.equal(profile.required, requirements.length);
      assert.equal(profile.passed, requirements.length);
      assert.equal(profile.ledger.truncated, false);
      assert.equal(profile.ledger.cases.length, requirements.length);
      assert.ok(profile.ledger.cases.every((c) => c.outcome === "passed"));
      assert.equal(await treeHash(path.join(root, "dist/src")), sourceBefore);
      const after = await Promise.all(
        harnessFiles.map(async (file) => [
          file,
          hash(await readFile(path.join(root, file))),
        ]),
      );
      assert.deepEqual(after, inputs);
      assert.equal(
        hash(await readFile(process.execPath)),
        nodeExecutableSha256,
      );
      if (systemPowerShell !== null)
        assert.equal(
          hash(await readFile(systemPowerShell)),
          systemPowerShellSha256,
        );
      const result = {
        schemaVersion: 1,
        profile: "tasks-runtime-foundation-v1",
        installed,
        installedEvidence: null,
        runtime: {
          slot,
          node: process.versions.node,
          platform: process.platform,
          architecture: process.arch,
          nodeExecutableSha256,
          systemPowerShellSha256,
          sqliteVersion: process.versions.sqlite ?? null,
          osRelease: os.release(),
          osVersion: os.version(),
          imageVersion,
          imageOS,
          hostedImageMetadataAttested: false,
        },
        startedAt,
        finishedAt: new Date().toISOString(),
        runtimeArtifactsSha256: sourceBefore,
        harnessSha256: hash(JSON.stringify(inputs)),
        inputSources: inputs,
        profileEvidence: profile,
        windowsPrivateStorageNativeVerified: process.platform === "win32",
        inferenceInvoked: false,
        fieldEvaluationExecuted: false,
        gateATasksMatrixComplete: false,
      };
      if (!installed)
        result.installedEvidence = requireTasksRuntimeInstallation(
          await capture.read(),
          result,
          requirements,
        );
      return result;
    },
  );
}

export function tasksRuntimeHarnessFiles(requirements) {
  return [
    ...new Set([
      ...requirements.map((row) => row.file),
      "dist/test/helpers.js",
      "dist/test/fixture-bounds.js",
      "dist/test/tool-fixture.js",
      "package.json",
      "package-lock.json",
      "docs/gate-a-profiles.v1.json",
      "scripts/verify-tasks-runtime.mjs",
      "scripts/verify-tasks-runtime-package.mjs",
      "dist/test/tasks-wire-fixture.js",
      "scripts/required-test-evidence.mjs",
      "scripts/required-native-tests.json",
      "scripts/tasks-runtime-evidence.mjs",
      "scripts/runtime-installation-capture.mjs",
      "scripts/install-acceptance-package.mjs",
    ]),
  ];
}
export function requireTasksRuntimeInstallation(receipt, source, requirements) {
  assert.equal(receipt.schemaVersion, 1);
  assert.equal(receipt.profile, "tasks-runtime-foundation-installed-v1");
  assert.equal(receipt.offlineProductionInstall, true);
  assert.equal(receipt.lifecycleScriptsExecuted, false);
  assert.equal(receipt.harnessOutsideInstalledPackage, true);
  assert.match(receipt.tarballSha256, /^[a-f0-9]{64}$/);
  assert.match(receipt.productionDependencyLockSha256, /^[a-f0-9]{64}$/);
  const evidence = receipt.evidence;
  assert.equal(evidence.profile, "tasks-runtime-foundation-v1");
  assert.equal(evidence.installed, true);
  assert.equal(evidence.installedEvidence, null);
  assert.deepEqual(
    evidence.runtime,
    source.runtime,
    "Installed Tasks runtime differs from source",
  );
  assert.equal(
    evidence.runtimeArtifactsSha256,
    source.runtimeArtifactsSha256,
    "Installed Tasks engine differs from source",
  );
  assert.equal(
    evidence.harnessSha256,
    source.harnessSha256,
    "Installed Tasks harness differs from source",
  );
  assert.deepEqual(evidence.inputSources, source.inputSources);
  const profile = evidence.profileEvidence;
  assert.equal(profile.complete, true);
  assert.equal(profile.required, requirements.length);
  assert.equal(profile.passed, requirements.length);
  assert.equal(profile.ledger.truncated, false);
  assert.equal(profile.ledger.cases.length, requirements.length);
  assert.ok(profile.ledger.cases.every((row) => row.outcome === "passed"));
  assert.deepEqual(
    profile.ledger.cases.map((row) => row.name).sort(),
    requirements.map((row) => row.name).sort(),
  );
  assert.equal(evidence.inferenceInvoked, false);
  assert.equal(evidence.fieldEvaluationExecuted, false);
  assert.equal(evidence.gateATasksMatrixComplete, false);
  return receipt;
}
