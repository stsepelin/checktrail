import {
  captureCompiledEngine,
  requireUnchangedCompiledEngine,
} from "./compiled-engine-evidence.mjs";
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import process from "node:process";
import { URL } from "node:url";
import {
  runRequiredProfiles,
  runRequiredTests,
} from "./required-test-evidence.mjs";
assert.ok(
  process.argv.length >= 3,
  "Pass one or more required native test profiles",
);
const profiles = JSON.parse(
  await readFile(
    new URL("./required-native-tests.json", import.meta.url),
    "utf8",
  ),
);
const compiledEngineRoot = new URL("../dist/src/", import.meta.url);
const fullSuite = process.argv[2] === "--full-suite";
const selection = process.argv.slice(fullSuite ? 3 : 2);
assert.ok(
  selection.length > 0,
  "Pass one or more required native test profiles",
);
assert.equal(new Set(selection).size, selection.length, "Duplicate profile");
for (const profile of selection) {
  assert.ok(
    Object.hasOwn(profiles, profile),
    "Unknown required native test profile",
  );
}
const mutationProfiles = [
  "mutation-vitest",
  "mutation-jest",
  "mutation-pytest",
  "mutation-phpunit",
];
if (
  selection.some(
    (p) => mutationProfiles.includes(p) || p === "mutation-runners",
  )
) {
  assert.equal(
    selection.length,
    1,
    "Native mutation cohorts run separately; aggregate selection cannot reuse one family's execution",
  );
  assert.notEqual(
    selection[0],
    "mutation-runners",
    "Mutation runners require all four per-family source and installed cohorts",
  );
  assert.equal(
    selection[0],
    "mutation-" + process.env.CHECKTRAIL_MUTATION_FAMILY,
    "Selected native mutation family must match its required cohort",
  );
}
const installedExtensionProfile =
  selection.length === 1 &&
  ((selection[0] === "javascript-extensions" &&
    process.env.CHECKTRAIL_JAVASCRIPT_EXTENSIONS_INSTALLED === "1") ||
    (selection[0] === "rust-extensions" &&
      process.env.CHECKTRAIL_RUST_EXTENSIONS_INSTALLED === "1"));
// node:test applies this timeout to the whole selected file, not each callback.
// Ruby lifecycle files perform six or seven fresh offline restores. Keep their
// aggregate file observation separate from each unchanged 120-second engine run.
const timeoutMs =
  !fullSuite &&
  selection.length === 1 &&
  ["cpp-extensions", "terraform-extensions", "helm-extensions"].includes(
    selection[0],
  )
    ? 300000
    : fullSuite ||
        selection.includes("tasks-matrix") ||
        selection.includes("consumer-impact") ||
        selection.includes("attempt-archives") ||
        selection.includes("windows-resource-workloads") ||
        selection.includes("resource-release-readiness") ||
        selection.includes("dotnet-method") ||
        selection.includes("jvm-wrappers") ||
        selection.includes("kotlin-extensions") ||
        selection.includes("scala-extensions") ||
        selection.includes("jvm-analyzer-extensions") ||
        selection.includes("dotnet-format-extensions") ||
        selection.includes("dotnet-generator-extensions") ||
        selection.includes("ruby-extensions") ||
        selection.includes("ruby-tools-lifecycle") ||
        selection.includes("swift-extensions") ||
        selection.some((profile) => mutationProfiles.includes(profile))
      ? 600000
      : selection.some((profile) =>
            ["javascript-extensions", "rust-extensions"].includes(profile),
          )
        ? installedExtensionProfile
          ? 300000
          : 480000
        : selection.some((profile) =>
              [
                "dotnet-build",
                "gradle",
                "detekt",
                "kotlin",
                "scala",
                "maven",
                "dotnet-test",
                "dotnet-format",
                "dotnet-fsharp-format",
                "dotnet-generated",
                "review-benchmark",
                "review-benchmark-judging",
                "review-benchmark-scoring",
                "review-claim-probability",
                "review-benchmark-multi",
                "ruby-tools",
                "ruby-tools-rubocop",
                "ruby-tools-assertions",
                "ruby-tools-evidence",
                "ruby-tools-lifecycle",
                "ruby-tools-defaults",
                "ruby-tools-surfaces",
                "ruby-tools-cancellation",
                "swift-tools",
                "go-extensions",
                "assembly-nuxt",
                "assembly-laravel",
                "javascript",
                "javascript-extensions",
                "rust-workspace",
                "python-extensions",
                "php-extensions",
                "kubernetes-extensions",
                "kustomize-extensions",
              ].includes(profile),
            )
          ? 300000
          : 120000;
// These inventories contain independent callbacks; Laravel acceptance also
// runs a complete fresh-package cohort. Give each selected callback a fresh
// process and file budget, retaining its own deadline. One heavy case runs at
// a time: two Gradle pipelines exhausted native threads under the required
// 256-PID container limit. A full-suite run keeps every file/test in scope.
const isolatedCaseWorkers =
  !fullSuite &&
  (selection.some((profile) =>
    [
      "tasks-matrix",
      "consumer-impact",
      "consumer-native-windows-capture",

      "attempt-archives",
      "windows-resource-workloads",
      "resource-release-readiness",
      "tasks-runtime-manifest",
      "tasks-runtime-cli",
      "native-harness-cleanup",
      "tasks-runtime-startup",
      "go-extensions",
    ].includes(profile),
  ) ||
    (selection.length === 1 &&
      [
        "jvm-wrappers",
        "jvm-analyzer-extensions",
        "kotlin-extensions",
        "scala-extensions",
        "dotnet-format-extensions",
        "dotnet-generator-extensions",
        "ruby-extensions",
        "swift-extensions",
        "cpp-extensions",
        "terraform-extensions",
        "helm-extensions",
        "assembly-laravel",
        "assembly-fastapi",
        ...mutationProfiles,
      ].includes(selection[0])))
    ? 1
    : 0;
// Retain the single-profile report used by installed acceptance harnesses.
const additionalFiles = fullSuite
  ? (await readdir(new URL("../dist/test/", import.meta.url)))
      .filter((name) => name.endsWith(".test.js"))
      .map((name) => new URL(`../dist/test/${name}`, import.meta.url))
  : [];
assert.ok(
  !fullSuite || additionalFiles.length > 0,
  "Compiled full suite is empty",
);
const engineBefore = await captureCompiledEngine(compiledEngineRoot);
const report =
  selection.length === 1 && !fullSuite
    ? {
        profile: selection[0],
        ...(await runRequiredTests(profiles[selection[0]], {
          timeoutMs,
          isolatedCaseWorkers,
        })),
      }
    : await runRequiredProfiles(profiles, selection, {
        timeoutMs,
        additionalFiles,
        isolatedCaseWorkers,
      });
const compiledEngine = requireUnchangedCompiledEngine(
  engineBefore,
  await captureCompiledEngine(compiledEngineRoot),
);
process.stdout.write(
  JSON.stringify({ timeoutMs, ...report, compiledEngine }) + "\n",
);
process.exitCode = report.complete ? 0 : 1;
