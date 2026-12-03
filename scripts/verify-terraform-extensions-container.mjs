import assert from "node:assert/strict";
import process from "node:process";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, URL } from "node:url";
import { performance } from "node:perf_hooks";
const root = fileURLToPath(new URL("../", import.meta.url)),
  phase = process.argv[2] ?? "all";
assert.ok(
  ["all", "baseline", "acceptance", "guards-1", "guards-2"].includes(phase),
);
const prepared = JSON.parse(
  await readFile(
    path.join(root, ".checktrail/infra-tools-runtime/identity.json"),
    "utf8",
  ),
);
assert.match(prepared.image, /^sha256:[a-f0-9]{64}$/);
assert.match(prepared.task, /^[a-z][a-z0-9-]{0,80}$/);
const [image] = JSON.parse(
  execFileSync("docker", ["image", "inspect", prepared.image], {
    encoding: "utf8",
  }),
);
assert.equal(image.Config.Labels["checktrail.task"], prepared.task);
const cache = execFileSync("npm", ["config", "get", "cache"], {
  encoding: "utf8",
}).trim();
assert.ok(path.isAbsolute(cache));
const base = [
  "run",
  "--rm",
  "--init",
  "--network",
  "none",
  "--read-only",
  "--user",
  "1000:1000",
  "--cpus",
  "2",
  "--memory",
  "3g",
  "--pids-limit",
  "256",
  "--tmpfs",
  "/tmp:rw,nosuid,nodev,exec,size=2048m",
  "--label",
  "checktrail.task=" + prepared.task,
  "--mount",
  `type=bind,src=${root},target=/workspace,readonly`,
  "--mount",
  `type=bind,src=${cache},target=/prepared-cache,readonly`,
  "--workdir",
  "/workspace",
  "--env",
  "npm_config_cache=/tmp/npm-cache",
  "--env",
  "CHECKTRAIL_INFRA_TOOLS_NATIVE=1",
  "--env",
  "CHECKTRAIL_TERRAFORM_EXTENSIONS_NATIVE=1",
  "--env",
  "CHECKTRAIL_TERRAFORM_EXTENSIONS_PROVIDER_ROOT=/workspace/.checktrail/terraform-extensions-tools",
  prepared.image,
];
const started = performance.now(),
  timings = {},
  requirements = JSON.parse(
    await readFile(
      path.join(root, "scripts/required-native-tests.json"),
      "utf8",
    ),
  );
const run = (command) =>
  execFileSync("docker", [...base, "sh", "-c", command], {
    encoding: "utf8",
    timeout: 1200000,
    maxBuffer: 16 * 1048576,
  });
const measured = (name, fn) => {
  process.stderr.write(JSON.stringify({ stage: name }) + "\n");
  const start = performance.now();
  try {
    return fn();
  } finally {
    timings[name] = Math.round(performance.now() - start);
    process.stderr.write(
      JSON.stringify({ stageCompleted: name, durationMs: timings[name] }) +
        "\n",
    );
  }
};
const complete = (r, profile) => {
  assert.equal(r.complete, true);
  assert.equal(r.required, requirements[profile].length);
  const extra =
    profile === "terraform"
      ? [
          "Terraform native process observer binds exact tool-collection and validation parent phases with native identity and current owned workspace",
          "Terraform native process observer rejects phase suffixes unrelated runner identities workspace aliases and processes that exit or change parent before admission",
          "Terraform native process observer stops waiting once validation settles and still admits a process seen in the final pass",
          "Terraform native process observer completes each proc read without yielding to the event loop",
          "Terraform native process observer resolves the installed engine symlink before exact parent matching",
          "Terraform planning reads all JSON module files without executing native tools and rejects empty provider module function duplicate and omitted scope",
        ]
      : [];
  assert.deepEqual(
    r.ledger.events
      .filter((e) => e.kind === "test" && !e.required)
      .map((e) => e.name),
    extra,
  );
  assert.equal(r.passed, r.required + extra.length);
  assert.equal(r.ledger.terminalEventCount, r.required + extra.length);
  assert.equal(r.ledger.events.length, r.ledger.terminalEventCount);
  assert.ok(
    r.ledger.events.every((e) => e.outcome === "passed" && !e.nameTruncated),
  );
  assert.equal(r.ledger.cases.length, r.required);
  assert.ok(
    r.ledger.cases.every(
      (c) => c.outcome === "passed" && c.terminalSequences.length === 1,
    ),
  );
};
const lifecycle = (r) => {
  assert.deepEqual(
    r.witnesses.map((w) => w.mode),
    [
      "cancel",
      "timeout",
      "output",
      "source",
      "copied-source",
      "module-metadata",
      "provider-member",
      "mirror",
      "cli-config",
      "concurrent-cancel",
    ],
  );
  assert.ok(
    r.witnesses.every(
      (w) =>
        ["provider-schema", "validate"].includes(w.phase) &&
        /^[0-9]+$/.test(w.cpuNanoseconds) &&
        BigInt(w.cpuNanoseconds) > 0n,
    ),
  );
  assert.equal(
    r.providerSha256,
    "0dbc7f4ee8038f92f973c248db4a9783a8c3100d14d8aecda69922b1cb423fa2",
  );
  assert.equal(r.allProcessesGone, true);
  assert.equal(r.ownedDirectoriesRemoved, true);
};
const result = {};
if (phase === "all" || phase === "baseline")
  result.preserved = measured(
    "preserved-native-source-and-installation",
    () => {
      const lines = run(
        "set -eu; node scripts/prepare-acceptance-cache-subset.mjs /prepared-cache /tmp/npm-cache; node scripts/verify-required-native-tests.mjs terraform; node scripts/verify-terraform-package.mjs",
      )
        .trim()
        .split("\n");
      assert.equal(lines.length, 3);
      const cache = JSON.parse(lines[0]),
        source = JSON.parse(lines[1]),
        installed = JSON.parse(lines[2]);
      complete(source, "terraform");
      complete(installed.profile, "terraform");
      assert.equal(installed.offlineProductionInstall, true);
      assert.equal(installed.harnessOutsideInstalledPackage, true);
      return { cache, source, installed };
    },
  );
if (phase === "all" || phase === "acceptance")
  result.acceptance = measured(
    "source-and-fresh-production-installation",
    () => {
      const lines = run(
        "set -eu; node scripts/prepare-acceptance-cache-subset.mjs /prepared-cache /tmp/npm-cache; CHECKTRAIL_TERRAFORM_EXTENSIONS_LIFECYCLE_RECEIPT=/tmp/lifecycle.json CHECKTRAIL_TERRAFORM_EXTENSIONS_INSTALL_RECEIPT=/tmp/installed.json node scripts/verify-required-native-tests.mjs terraform-extensions; cat /tmp/installed.json /tmp/lifecycle.json /tmp/lifecycle.json.installed",
      )
        .trim()
        .split("\n");
      assert.equal(lines.length, 5);
      const cache = JSON.parse(lines[0]),
        source = JSON.parse(lines[1]),
        installed = JSON.parse(lines[2]),
        sourceLifecycle = JSON.parse(lines[3]),
        installedLifecycle = JSON.parse(lines[4]);
      complete(source, "terraform-extensions");
      complete(installed.profile, "terraform-extensions");
      assert.equal(installed.offlineProductionInstall, true);
      assert.equal(installed.harnessOutsideInstalledPackage, true);
      lifecycle(sourceLifecycle);
      lifecycle(installedLifecycle);
      return { cache, source, installed, sourceLifecycle, installedLifecycle };
    },
  );
const hash = (value) => createHash("sha256").update(value).digest("hex"),
  controls = JSON.parse(
    await readFile(
      path.join(root, "scripts/terraform-extensions-controls.json"),
      "utf8",
    ),
  ),
  sourceHashes = new Map();
assert.equal(new Set(controls.map((c) => c.id)).size, controls.length);
for (const c of controls)
  sourceHashes.set(
    c.file,
    hash(await readFile(path.join(root, "dist/src", c.file))),
  );
const callbackHash = hash(
    await readFile(
      path.join(root, "dist/test/gate-terraform-extensions.test.js"),
    ),
  ),
  fixtureHash = hash(
    await readFile(
      path.join(root, "dist/test/terraform-extensions-fixture.js"),
    ),
  );
for (const shard of ["1", "2"])
  if (phase === "all" || phase === "guards-" + shard)
    result["guards-" + shard] = measured("paired-guards-" + shard, () => {
      const r = JSON.parse(
        run(
          "set -eu; mkdir /tmp/guards; cp -R dist /tmp/guards/; cp package.json /tmp/guards/; mkdir /tmp/guards/scripts; cp scripts/verify-terraform-extensions-guards.mjs scripts/terraform-extensions-controls.json /tmp/guards/scripts/; ln -s /workspace/node_modules /tmp/guards/node_modules; cd /tmp/guards; node scripts/verify-terraform-extensions-guards.mjs " +
            shard,
        ),
      );
      for (const key of [
        "allComplete",
        "sourceRestored",
        "callbacksUnchanged",
        "fixturesUnchanged",
        "nativeTerraformExecutionReached",
      ])
        assert.equal(r[key], true);
      assert.equal(r.inferenceInvoked, false);
      assert.equal(r.fieldEvaluationExecuted, false);
      assert.deepEqual(
        r.fullControlInventory,
        controls.map((c) => c.id),
      );
      const expected = controls.filter((_, i) => i % 2 === Number(shard) - 1);
      assert.deepEqual(
        r.controls.map((c) => c.id),
        expected.map((c) => c.id),
      );
      assert.deepEqual(r.callbacks, [
        { file: "gate-terraform-extensions.test.js", sha256: callbackHash },
      ]);
      assert.deepEqual(r.fixtures, [
        { file: "terraform-extensions-fixture.js", sha256: fixtureHash },
      ]);
      for (const c of r.controls) {
        assert.equal(
          c.originalSha256,
          sourceHashes.get(expected.find((e) => e.id === c.id).file),
        );
        for (const key of [
          "originalPassed",
          "mutantJavaScriptSyntaxChecked",
          "mutantFailedAssertion",
          "restoredPassed",
        ])
          assert.equal(c[key], true);
        assert.equal(c.expressionsReplaced, 1);
        assert.match(c.originalSha256, /^[a-f0-9]{64}$/);
        assert.match(c.mutantSha256, /^[a-f0-9]{64}$/);
        assert.notEqual(c.originalSha256, c.mutantSha256);
        if (expected.find((e) => e.id === c.id).nativeInvocation) {
          for (const key of [
            "mutatedNativeInitializationReached",
            "completePinnedProviderSchemaReached",
            "nativeValidationCompleted",
          ])
            assert.equal(c[key], true);
          assert.equal(c.declaredModuleInstances, 5);
        }
      }
      return r;
    });
process.stdout.write(
  JSON.stringify({
    schemaVersion: 1,
    profile: "terraform-extensions",
    phase,
    ...result,
    timings,
    durationMs: Math.round(performance.now() - started),
    resourceBounds: {
      maximumConcurrentContainers: 1,
      aggregateCpuQuota: 2,
      aggregateMemoryGiB: 3,
      stageDeadlineMs: 1200000,
      engineInvocationDeadlineMs: 120000,
    },
    inferenceInvoked: false,
    fieldEvaluationExecuted: false,
  }) + "\n",
);
