import assert from "node:assert/strict";
import { readFile, readdir, mkdir, cp, writeFile, rm } from "node:fs/promises";
import { execFileSync, spawn, spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { test } from "node:test";
import { fixture } from "./helpers.js";
const suiteScripts = [
  "run-test-suite.mjs",
  "required-test-evidence.mjs",
  "suite-temporary-guard.mjs",
];
test("full test entry point retains every ordinary and exclusive body after success failure and an empty inventory", async (t) => {
  const repository = fileURLToPath(new URL("../../", import.meta.url));
  for (const [failed, exclusiveFailed] of [
    [false, false],
    [true, false],
    [false, true],
    [true, true],
  ] as const) {
    const root = await fixture(t, {
      "package.json": '{"type":"module"}',
      "dist/test/ordinary.test.js": `import{test}from'node:test';import assert from'node:assert/strict';import{appendFileSync}from'node:fs';test('original ordinary body',()=>{appendFileSync('reached.jsonl',JSON.stringify({body:'ordinary',pid:process.pid})+String.fromCharCode(10));assert.equal(${failed},false);});`,
      "dist/test/gate-resource-release-readiness.test.js": `import{test}from'node:test';import assert from'node:assert/strict';import{appendFileSync}from'node:fs';test('original exclusive body',()=>{appendFileSync('reached.jsonl',JSON.stringify({body:'exclusive',pid:process.pid})+String.fromCharCode(10));assert.equal(${exclusiveFailed},false);});`,
    });
    await mkdir(path.join(root, "scripts"));
    for (const file of suiteScripts)
      await cp(
        path.join(repository, "scripts", file),
        path.join(root, "scripts", file),
      );
    const env = { ...process.env };
    delete env.NODE_TEST_CONTEXT;
    delete env.CHECKTRAIL_KEEP_TEST_TMPDIR;
    const result = spawnSync(process.execPath, ["scripts/run-test-suite.mjs"], {
      cwd: root,
      env,
      encoding: "utf8",
      timeout: 15000,
      maxBuffer: 1048576,
    });
    assert.equal(result.error, undefined);
    assert.equal(result.signal, null);
    assert.equal(
      result.status,
      failed || exclusiveFailed ? 1 : 0,
      result.stdout + result.stderr,
    );
    const bodies = (await readFile(path.join(root, "reached.jsonl"), "utf8"))
      .trimEnd()
      .split("\n")
      .map((line) => JSON.parse(line));
    assert.deepEqual(
      bodies.map((row) => row.body),
      ["ordinary", "exclusive"],
    );
    assert.equal(new Set(bodies.map((row) => row.pid)).size, 2);
  }
  const empty = await fixture(t, { "package.json": '{"type":"module"}' });
  await mkdir(path.join(empty, "dist/test"), { recursive: true });
  await mkdir(path.join(empty, "scripts"));
  for (const file of suiteScripts)
    await cp(
      path.join(repository, "scripts", file),
      path.join(empty, "scripts", file),
    );
  assert.throws(
    () =>
      execFileSync(process.execPath, ["scripts/run-test-suite.mjs"], {
        cwd: empty,
        encoding: "utf8",
        stdio: "pipe",
      }),
    (error: unknown) => {
      assert.equal((error as { status: number }).status, 1);
      assert.match(
        (error as { stderr: string }).stderr,
        /Compiled full suite is empty/,
      );
      return true;
    },
  );
});

test("native process full-suite bodies wait for the shared wave and retain every callback after a failure", async (t) => {
  const repository = fileURLToPath(new URL("../../", import.meta.url));
  const root = await fixture(t, {
    "package.json": '{"type":"module"}',
    "dist/test/gate-lifecycle-platforms-extra.test.js": `import{test}from'node:test';import{writeFileSync}from'node:fs';test('adjacent shared body',async()=>{await new Promise(r=>setTimeout(r,250));writeFileSync('adjacent-shared-finished','yes');});`,
    "dist/test/ordinary.test.js": `import{test}from'node:test';import{writeFileSync}from'node:fs';test('shared body',async()=>{await new Promise(r=>setTimeout(r,250));writeFileSync('shared-finished','yes');});`,
  });
  const files = [
    "process-tree.test.js",
    "posix-owner.test.js",
    "clang.test.js",
    "gate-go-extensions.test.js",
    "gate-lifecycle-platforms.test.js",
    "go-matrix.test.js",
    "review-json-probe.test.js",
    "review-probe.test.js",
  ].sort();
  for (const [index, file] of files.entries())
    await writeFile(
      path.join(root, "dist/test", file),
      `import{test}from'node:test';import assert from'node:assert/strict';import{readFileSync,appendFileSync,existsSync,writeFileSync,unlinkSync}from'node:fs';test('native body ${index}',async()=>{assert.equal(readFileSync('shared-finished','utf8'),'yes','Shared work must finish before native admission');assert.equal(readFileSync('adjacent-shared-finished','utf8'),'yes','Adjacent names must remain in the shared wave');assert.equal(existsSync('native-active'),false,'Native files must not overlap');writeFileSync('native-active','yes');try{await new Promise(r=>setTimeout(r,100));appendFileSync('native-events','${index}\\n');assert.equal(${index},0,'Original later-file failure must remain a failure');}finally{unlinkSync('native-active');}});test('unlisted body ${index}',()=>appendFileSync('native-events','unlisted-${index}\\n'));`,
    );
  await mkdir(path.join(root, "scripts"));
  for (const file of suiteScripts)
    await cp(
      path.join(repository, "scripts", file),
      path.join(root, "scripts", file),
    );
  const env = { ...process.env };
  delete env.NODE_TEST_CONTEXT;
  delete env.CHECKTRAIL_KEEP_TEST_TMPDIR;
  const result = spawnSync(process.execPath, ["scripts/run-test-suite.mjs"], {
    cwd: root,
    env,
    encoding: "utf8",
    timeout: 15000,
    maxBuffer: 1048576,
  });
  assert.equal(result.error, undefined);
  assert.equal(result.signal, null);
  assert.equal(result.status, 1, result.stdout + result.stderr);
  assert.deepEqual(
    (await readFile(path.join(root, "native-events"), "utf8"))
      .trim()
      .split("\n"),
    files.flatMap((_, index) => [String(index), "unlisted-" + index]),
  );
  await rm(path.join(root, "native-events"));
  await rm(path.join(root, "shared-finished"));
  await rm(path.join(root, "adjacent-shared-finished"));
  const collected = spawnSync(
    process.execPath,
    [
      "--input-type=module",
      "-e",
      "const {runRequiredTests}=await import(process.argv[1]);const root=process.argv[2],files=JSON.parse(process.argv[3]);console.log(JSON.stringify(await runRequiredTests([{file:root+'/dist/test/ordinary.test.js',name:'shared body'}],{timeoutMs:15000,additionalFiles:[root+'/dist/test/gate-lifecycle-platforms-extra.test.js',...files.map(file=>root+'/dist/test/'+file)]})));",
      pathToFileURL(path.join(root, "scripts/required-test-evidence.mjs")).href,
      root,
      JSON.stringify(files),
    ],
    { cwd: root, env, encoding: "utf8", timeout: 20000, maxBuffer: 1048576 },
  );
  assert.equal(collected.error, undefined);
  assert.equal(collected.status, 0, collected.stdout + collected.stderr);
  const report = JSON.parse(collected.stdout);
  assert.equal(
    report.complete,
    false,
    "Native failures cannot be promoted to success",
  );
  assert.equal(report.exclusiveFullSuiteFileCount, files.length);
  // Node can additionally report file-level failures. Count the actual named
  // callbacks exactly and retain every other terminal event in the full ledger.
  assert.equal(report.ledger.terminalEventCount, report.ledger.events.length);
  assert.equal(report.ledger.truncated, false);
  const expected = [
    { name: "shared body", outcome: "passed" },
    { name: "adjacent shared body", outcome: "passed" },
    ...files.flatMap((_, index) => [
      {
        name: "native body " + index,
        outcome: index === 0 ? "passed" : "failed",
      },
      { name: "unlisted body " + index, outcome: "passed" },
    ]),
  ];
  const names = new Set(expected.map((event) => event.name));
  const named = report.ledger.events
    .filter((event: { name: string }) => names.has(event.name))
    .map(({ name, outcome }: { name: string; outcome: string }) => ({
      name,
      outcome,
    }));
  const order = (a: { name: string }, b: { name: string }) =>
    a.name.localeCompare(b.name);
  assert.deepEqual(named.sort(order), expected.sort(order));
  assert.deepEqual(
    (await readFile(path.join(root, "native-events"), "utf8"))
      .trim()
      .split("\n"),
    files.flatMap((_, index) => [String(index), "unlisted-" + index]),
  );
});

async function suiteRoot(
  t: Parameters<typeof fixture>[0],
  tests: Record<string, string>,
) {
  const repository = fileURLToPath(new URL("../../", import.meta.url));
  const root = await fixture(t, { "package.json": '{"type":"module"}' });
  await mkdir(path.join(root, "dist/test"), { recursive: true });
  for (const [name, body] of Object.entries(tests))
    await writeFile(path.join(root, "dist/test", name), body);
  await mkdir(path.join(root, "scripts"));
  for (const file of suiteScripts)
    await cp(
      path.join(repository, "scripts", file),
      path.join(root, "scripts", file),
    );
  // The runner's own parent TMPDIR, so every assertion sees only this run.
  const parent = path.join(root, "parent-tmp");
  await mkdir(parent, { mode: 0o700 });
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    TMPDIR: parent,
    TEMP: parent,
    TMP: parent,
  };
  delete env.NODE_TEST_CONTEXT;
  delete env.CHECKTRAIL_KEEP_TEST_TMPDIR;
  return { root, parent, env };
}
const leakingTest = (prefix: string, failed = false) =>
  `import{test}from'node:test';import assert from'node:assert/strict';import{mkdtempSync,writeFileSync}from'node:fs';import{tmpdir}from'node:os';import path from'node:path';test('leaves ${prefix}',()=>{writeFileSync(path.resolve('observed-tmpdir'),tmpdir());mkdtempSync(path.join(tmpdir(),'${prefix}'));assert.equal(${failed},false);});`;

test("full test entry point fails a run whose test leaves a checktrail temporary entry and still removes the run TMPDIR", async (t) => {
  for (const failed of [false, true]) {
    const { root, parent, env } = await suiteRoot(t, {
      "leaky.test.js": leakingTest("checktrail-leak-137-", failed),
    });
    const result = spawnSync(process.execPath, ["scripts/run-test-suite.mjs"], {
      cwd: root,
      env,
      encoding: "utf8",
      timeout: 15000,
      maxBuffer: 1048576,
    });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 1, result.stdout + result.stderr);
    assert.match(result.stderr, /Test temporary directory leak: 1 entry/);
    assert.match(result.stderr, /shared batch: checktrail-leak-137-\w{6}\n/);
    const observed = await readFile(path.join(root, "observed-tmpdir"), "utf8");
    assert.equal(path.dirname(observed), parent);
    assert.match(path.basename(observed), /^checktrail-run-\w{6}$/);
    assert.deepEqual(await readdir(parent), []);
  }
});

test("full test entry point passes a test that removes its own entry and reports other tools' residue without failing", async (t) => {
  const { root, parent, env } = await suiteRoot(t, {
    "tidy.test.js": `import{test}from'node:test';import{mkdtempSync,mkdirSync,rmSync,writeFileSync}from'node:fs';import{tmpdir}from'node:os';import path from'node:path';test('tidy',()=>{writeFileSync(path.resolve('observed-tmpdir'),tmpdir());const own=mkdtempSync(path.join(tmpdir(),'checktrail-tidy-'));writeFileSync(path.join(own,'value'),'137.75');rmSync(own,{recursive:true});mkdirSync(path.join(tmpdir(),'tool-cache-137'));});`,
  });
  const result = spawnSync(process.execPath, ["scripts/run-test-suite.mjs"], {
    cwd: root,
    env,
    encoding: "utf8",
    timeout: 15000,
    maxBuffer: 1048576,
  });
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.doesNotMatch(result.stderr, /Test temporary directory leak/);
  assert.match(
    result.stderr,
    /Third-party temporary residue, removed with the run: tool-cache-137\n/,
  );
  assert.deepEqual(await readdir(parent), []);
});

test("full test entry point keeps its TMPDIR only on request and prints where", async (t) => {
  const { root, parent, env } = await suiteRoot(t, {
    "leaky.test.js": leakingTest("ct-kept-6173-"),
  });
  const result = spawnSync(process.execPath, ["scripts/run-test-suite.mjs"], {
    cwd: root,
    env: { ...env, CHECKTRAIL_KEEP_TEST_TMPDIR: "1" },
    encoding: "utf8",
    timeout: 15000,
    maxBuffer: 1048576,
  });
  assert.equal(result.status, 1, result.stdout + result.stderr);
  const observed = await readFile(path.join(root, "observed-tmpdir"), "utf8");
  assert.ok(result.stderr.includes("Test TMPDIR retained at " + observed));
  assert.deepEqual(await readdir(parent), [path.basename(observed)]);
  assert.match((await readdir(observed)).join(), /^ct-kept-6173-\w{6}$/);
});

// Windows has no signal to forward: kill() there ends the launcher outright.
const posixSignals = {
  skip: process.platform === "win32" ? "POSIX signal delivery" : false,
};
function alive(pid: number) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ESRCH") return false;
    throw error;
  }
}
test(
  "an interrupted full test run stops its workers, removes its TMPDIR and dies by the same signal",
  posixSignals,
  async (t) => {
    for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"] as const) {
      const { root, parent, env } = await suiteRoot(t, {
        "slow.test.js": `import{test}from'node:test';import{mkdtempSync,writeFileSync}from'node:fs';import{tmpdir}from'node:os';import path from'node:path';test('slow',async()=>{mkdtempSync(path.join(tmpdir(),'checktrail-interrupted-'));writeFileSync(path.resolve('started'),JSON.stringify({pid:process.pid,tmpdir:tmpdir()}));await new Promise(r=>setTimeout(r,20000));writeFileSync(path.resolve('finished'),'late');});`,
      });
      const child = spawn(process.execPath, ["scripts/run-test-suite.mjs"], {
        cwd: root,
        env,
        stdio: "ignore",
      });
      const exited = new Promise<[number | null, string | null]>((resolve) =>
        child.once("exit", (status, received) => resolve([status, received])),
      );
      let worker = 0;
      try {
        const deadline = Date.now() + 15000;
        let started = "";
        while (!started && Date.now() < deadline) {
          started = await readFile(path.join(root, "started"), "utf8").catch(
            () => "",
          );
          if (!started) await new Promise((resolve) => setTimeout(resolve, 25));
        }
        const observed = JSON.parse(started) as { pid: number; tmpdir: string };
        worker = observed.pid;
        assert.match(path.basename(observed.tmpdir), /^checktrail-run-\w{6}$/);
        assert.equal((await readdir(observed.tmpdir)).length, 1);
        child.kill(signal);
        assert.deepEqual(await exited, [null, signal], signal);
        // The test worker was stopped, not left to finish after cleanup.
        const stopped = Date.now() + 10000;
        while (alive(worker) && Date.now() < stopped)
          await new Promise((resolve) => setTimeout(resolve, 25));
        assert.equal(alive(worker), false, signal + " left its worker running");
        await assert.rejects(readFile(path.join(root, "finished")), {
          code: "ENOENT",
        });
        assert.deepEqual(await readdir(parent), [], signal);
      } finally {
        child.kill("SIGKILL");
        if (worker && alive(worker)) process.kill(worker, "SIGKILL");
      }
    }
  },
);

test(
  "a full test run whose batch dies by a signal fails and still removes its TMPDIR",
  posixSignals,
  async (t) => {
    const { root, parent, env } = await suiteRoot(t, {
      "killer.test.js": `import{test}from'node:test';import{mkdtempSync,writeFileSync}from'node:fs';import{tmpdir}from'node:os';import path from'node:path';test('signals its coordinator',async()=>{writeFileSync(path.resolve('worker'),String(process.pid));mkdtempSync(path.join(tmpdir(),'checktrail-batch-signal-'));process.kill(process.ppid,'SIGHUP');await new Promise(r=>setTimeout(r,3000));});`,
    });
    const result = spawnSync(process.execPath, ["scripts/run-test-suite.mjs"], {
      cwd: root,
      env,
      encoding: "utf8",
      timeout: 15000,
    });
    // The coordinator dies alone here, so the test reaps its worker.
    const worker = Number(
      await readFile(path.join(root, "worker"), "utf8").catch(() => "0"),
    );
    if (worker > 1 && alive(worker)) process.kill(worker, "SIGKILL");
    assert.ok(worker > 1, "The synthetic worker never started");
    assert.equal(result.error, undefined);
    assert.notEqual(result.status, 0, result.stderr);
    assert.equal(result.signal, "SIGHUP", result.stderr);
    assert.deepEqual(await readdir(parent), []);
  },
);
