import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { temporaryDirectory } from "./helpers.js";

const testHelpers = pathToFileURL(
  fileURLToPath(new URL("./helpers.js", import.meta.url)),
).href;

// Each synthetic test file gets its own parent TMPDIR, so "empty afterwards"
// observes exactly what that file left behind.
async function isolated(t: Parameters<typeof temporaryDirectory>[0]) {
  const root = await temporaryDirectory(t, "checktrail-helper-test-");
  const parent = path.join(root, "parent");
  await mkdir(parent, { mode: 0o700 });
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    TMPDIR: parent,
    TEMP: parent,
    TMP: parent,
  };
  delete env.NODE_TEST_CONTEXT;
  delete env.NODE_OPTIONS;
  // The counts below are read from plain spec output.
  delete env.FORCE_COLOR;
  env.NO_COLOR = "1";
  return { root, parent, env };
}
function runTestFile(file: string, env: NodeJS.ProcessEnv) {
  // The spec reporter is chosen explicitly: piped output defaults to TAP on
  // some Node lines, and the counts below are read from the spec summary.
  return spawnSync(process.execPath, ["--test", "--test-reporter=spec", file], {
    env,
    encoding: "utf8",
    timeout: 30000,
  });
}
const header =
  "import{test}from'node:test';import assert from'node:assert/strict';import fs from'node:fs';" +
  `import{temporaryDirectory,removeTemporaryDirectory}from${JSON.stringify(testHelpers)};`;

const outcomes = {
  passing: "",
  "assertion failure": "assert.equal(137,138);",
  "thrown error": "throw Error('synthetic 6173');",
  timeout: "await new Promise(r=>setTimeout(r,2000));",
};
test("the test helper removes its directory after passing, failing, throwing and timed-out tests", async (t) => {
  const { root, parent, env } = await isolated(t);
  const created = path.join(root, "created"),
    observed = path.join(root, "observed"),
    file = path.join(root, "outcomes.test.mjs");
  await writeFile(
    file,
    header +
      Object.entries(outcomes)
        .map(
          ([name, body]) =>
            `test(${JSON.stringify(name)},{timeout:300},async(t)=>{const d=await temporaryDirectory(t);fs.writeFileSync(d+'/value','137.75');fs.appendFileSync(${JSON.stringify(created)},d+'\\n');${body}});`,
        )
        .join("") +
      // Runs after the four tests' hooks while the process is still alive, so
      // the exit hook cannot stand in for the per-test removal.
      `test('observer',()=>{const left=fs.readFileSync(${JSON.stringify(created)},'utf8').trim().split('\\n').filter(fs.existsSync);fs.writeFileSync(${JSON.stringify(observed)},JSON.stringify(left));});`,
  );
  const result = runTestFile(file, env);
  assert.equal(result.status, 1, result.stdout + result.stderr);
  assert.match(result.stdout, /ℹ pass 2\n/);
  assert.match(result.stdout, /ℹ fail 2\n/);
  assert.match(result.stdout, /ℹ cancelled 1\n/);
  const directories = (await readFile(created, "utf8")).trim().split("\n");
  assert.equal(directories.length, 4);
  for (const directory of directories)
    assert.equal(path.dirname(directory), parent);
  assert.deepEqual(JSON.parse(await readFile(observed, "utf8")), []);
  assert.deepEqual(await readdir(parent), []);
});

test("the test helper removes its directory when the process exits before the hooks run", async (t) => {
  const { root, parent, env } = await isolated(t);
  const file = path.join(root, "exit.test.mjs"),
    created = path.join(root, "created");
  await writeFile(
    file,
    header +
      `test('exits early',async(t)=>{const d=await temporaryDirectory(t);fs.writeFileSync(${JSON.stringify(created)},d);process.exit(3);});`,
  );
  const result = runTestFile(file, env);
  assert.notEqual(result.status, 0, result.stdout + result.stderr);
  assert.equal(
    path.dirname(await readFile(created, "utf8")),
    parent,
    "The synthetic test did not create its directory",
  );
  assert.deepEqual(await readdir(parent), []);
});

test("the test helper clears read-only trees and never removes a same-prefix directory it did not create", async (t) => {
  const { root, parent, env } = await isolated(t);
  const foreign = path.join(parent, "checktrail-foreign-6173");
  await mkdir(foreign);
  await writeFile(path.join(foreign, "value"), "6173");
  const file = path.join(root, "readonly.test.mjs"),
    refused = path.join(root, "refused");
  await writeFile(
    file,
    header +
      "test('read-only module cache',async(t)=>{const d=await temporaryDirectory(t);" +
      "fs.mkdirSync(d+'/mod/pkg',{recursive:true});fs.writeFileSync(d+'/mod/pkg/go.mod','module x');" +
      "fs.chmodSync(d+'/mod/pkg/go.mod',0o444);fs.chmodSync(d+'/mod/pkg',0o555);fs.chmodSync(d+'/mod',0o555);" +
      `await assert.rejects(removeTemporaryDirectory(${JSON.stringify(foreign)}),/not owned/);fs.writeFileSync(${JSON.stringify(refused)},'yes');});`,
  );
  const result = runTestFile(file, env);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.equal(await readFile(refused, "utf8"), "yes");
  assert.deepEqual(await readdir(parent), ["checktrail-foreign-6173"]);
  assert.equal(await readFile(path.join(foreign, "value"), "utf8"), "6173");
});
