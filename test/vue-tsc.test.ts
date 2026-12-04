import assert from "node:assert/strict";
import { access, writeFile } from "node:fs/promises";
import path from "node:path";
import { test } from "node:test";
import { validate, createPlan } from "../src/engine.js";
import { fixture } from "./helpers.js";
import { copyInstalledPackages } from "./tool-fixture.js";

const policy = JSON.stringify({
  schemaVersion: 1,
  projects: [{ path: ".", checks: ["javascript.vue-tsc"] }],
});
const config = {
  compilerOptions: {
    strict: true,
    target: "ES2022",
    module: "ESNext",
    moduleResolution: "Bundler",
    types: [],
    noCheck: true,
    incremental: true,
  },
  vueCompilerOptions: { strictTemplates: true },
  include: ["src/**/*.vue", "src/**/*.ts"],
};
const good =
  '<script setup lang="ts">const value: number = 42;</script><template>{{ value.toFixed(2) }}</template>\n';

/**
 * Each validation carries its own deadline, so a hung compiler fails that
 * step's outcome assertion instead of consuming the whole test budget. The
 * test budget only has to cover the steps' combined deadlines: four of the five
 * validations run a full vue-tsc type check, which is CPU-bound and stretches
 * with the load of concurrent test files.
 */
const validation = { trusted: true, timeoutMs: 30_000 } as const;
const validations = 5;

test(
  "native Vue type checking detects script and template errors, rejects excluded files and prevents disabled template checks",
  { timeout: validations * validation.timeoutMs + 30_000 },
  async (t) => {
    const root = await fixture(t, {
      "package.json": "{}",
      "checktrail.json": policy,
      "tsconfig.json": JSON.stringify(config),
      "src/Example Component.vue": good,
    });
    await copyInstalledPackages(root, ["vue-tsc", "typescript", "vue"]);
    const passed = await validate(root, validation);
    assert.equal(passed.outcome, "passed", JSON.stringify(passed.checks));
    assert.equal(passed.sourceChanged, false);
    await assert.rejects(access(path.join(root, "tsconfig.tsbuildinfo")));
    await assert.rejects(
      access(path.join(root, "src/Example Component.vue.js")),
    );
    for (const source of [
      good.replace("= 42", '= "bad"'),
      good.replace("value.toFixed(2)", "value.toUpperCase()"),
    ]) {
      await writeFile(path.join(root, "src/Example Component.vue"), source);
      const failed = await validate(root, validation);
      assert.equal(failed.outcome, "failed", JSON.stringify(failed.checks));
      assert.match(failed.checks[0]!.processes[0]!.stdout, /TS(?:2322|2339)/);
    }
    await writeFile(path.join(root, "src/Example Component.vue"), good);
    await writeFile(
      path.join(root, "Excluded.vue"),
      good.replace("= 42", '= "bad"'),
    );
    const excluded = await validate(root, validation);
    assert.equal(excluded.checks[0]!.processes[0]!.exitCode, 0);
    assert.equal(excluded.outcome, "incomplete");
    await writeFile(
      path.join(root, "tsconfig.json"),
      JSON.stringify({ ...config, extends: "./base.json" }),
    );
    await writeFile(
      path.join(root, "base.json"),
      JSON.stringify({ vueCompilerOptions: { skipTemplateCodegen: true } }),
    );
    const disabled = await validate(root, validation);
    assert.notEqual(disabled.outcome, "passed");
    assert.match(
      disabled.checks[0]!.processes[0]!.stderr,
      /skipTemplateCodegen/,
    );
  },
);

test("Vue compiler planning requires local tooling and does not execute it", async (t) => {
  const root = await fixture(t, {
    "package.json": "{}",
    "checktrail.json": policy,
    "tsconfig.json": JSON.stringify(config),
    "src/App.vue": good,
  });
  assert.equal(
    (await validate(root, { trusted: true })).checks[0]!.status,
    "unavailable",
  );
  await writeFile(path.join(root, "tsconfig.json"), "{ invalid json");
  assert.equal(
    (await createPlan(root)).plan.checks[0]!.id,
    "javascript.vue-tsc",
  );
});
