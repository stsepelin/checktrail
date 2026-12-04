import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { access, readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import {
  killFixtureProcesses,
  nodeBoundedWriter,
  nodeHolder,
  readFixturePid,
} from "./fixture-bounds.js";
import { fixture } from "./helpers.js";

const sources = fileURLToPath(new URL("../../test/", import.meta.url));

async function testSources(): Promise<Map<string, string>> {
  const files = new Map<string, string>();
  for (const entry of await readdir(sources, {
    recursive: true,
    withFileTypes: true,
  })) {
    if (!entry.isFile() || !entry.name.endsWith(".ts")) continue;
    const file = path.relative(
      sources,
      path.join(entry.parentPath, entry.name),
    );
    if (file.split(path.sep)[0] === "fixtures") continue;
    files.set(
      file.split(path.sep).join("/"),
      await readFile(path.join(sources, file), "utf8"),
    );
  }
  assert.ok(files.size > 100, "The test source scan found the test tree");
  return files;
}

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ESRCH") return false;
    throw error;
  }
}
async function until(check: () => boolean, ms: number): Promise<boolean> {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (check()) return true;
    await delay(20);
  }
  return check();
}

test("no test fixture keeps a process alive with a bare interval", async () => {
  // A Node process holding only `setInterval(()=>{},N)` never ends: an
  // interrupted run leaves it orphaned for good. Use nodeHolder() or another
  // self-expiring hold instead.
  const offenders: string[] = [];
  for (const [file, text] of await testSources()) {
    if (file === "fixture-bounds.test.ts") continue;
    for (const match of text.matchAll(
      /setInterval\(\s*\(\)\s*=>\s*\{\s*\}\s*,/g,
    ))
      offenders.push(
        `${file}:${text.slice(0, match.index).split("\n").length}`,
      );
  }
  assert.deepEqual(offenders, []);
});

// Every loop written without a condition in test sources, with what ends it.
// A new one fails this test until it is bounded or listed here with its reason.
const reviewedUnconditionalLoops: Record<string, [number, string]> = {
  "c-producer-report-capture.test.ts": [1, "reads a file to EOF"],
  "ci-validation.test.ts": [1, "lock retry released by the other bounded body"],
  "consumer-witness-fixture.ts": [1, "reads a bounded file to EOF"],
  "gate-assembly-vue-router.test.ts": [
    1,
    "parent exits when its bounded child closes",
  ],
  "gate-context-hcl.test.ts": [1, "parent exits when its bounded child closes"],
  "gate-context-yaml.test.ts": [
    1,
    "parent exits when its bounded child closes",
  ],
  "gate-context-java.test.ts": [1, "analysed sample source, never executed"],
  "gate-context-swift.test.ts": [1, "reads a bounded file to EOF"],
  "helpers.ts": [1, "cleanup loop with a five second deadline"],
  "lifecycle-platforms-fixture.ts": [
    2,
    "throws once the fixture lifetime ends",
  ],
  "native-invoke.test.ts": [1, "test-side poll with a deadline"],
  "review-fastapi-assembly-fixture.ts": [1, "test-side poll with a budget"],
  "review-probe.test.ts": [3, "test-side polls with deadlines"],
  "review-workflow-multi.test.ts": [1, "test-side poll with a deadline"],
  "tasks-runtime-harness.test.ts": [
    2,
    "body exits at its own process lifetime",
  ],
};
test("every unconditional loop in test sources is reviewed as bounded", async () => {
  const loop =
    /while ?\(true\)|while ?\(1\)|while True\b|while true\b|while 1\b|while :|for ?\(;;\)|\bloop \{|\bloop do\b/g;
  const found: Record<string, number> = {};
  for (const [file, text] of await testSources()) {
    if (file === "fixture-bounds.test.ts") continue;
    const count = [...text.matchAll(loop)].length;
    if (count) found[file] = count;
  }
  assert.deepEqual(
    found,
    Object.fromEntries(
      Object.entries(reviewedUnconditionalLoops).map(([file, [count]]) => [
        file,
        count,
      ]),
    ),
  );
});

async function runNode(code: string, cwd: string, stdio: "pipe" | "closed") {
  const child = spawn(process.execPath, ["-e", code], {
    cwd,
    stdio: ["ignore", "pipe", "ignore"],
  });
  let bytes = 0;
  child.stdout.on("data", (chunk: Buffer) => {
    bytes += chunk.length;
    if (stdio === "closed") child.stdout.destroy();
  });
  const [code_, signal] = (await once(child, "exit")) as [
    number | null,
    NodeJS.Signals | null,
  ];
  return { code: code_, signal, bytes, pid: child.pid! };
}

test("a bounded writer ends by its byte limit, its lifetime or a closed stream, and marks each", async (t) => {
  const root = await fixture(t, {});
  // Byte limit: 64 MiB of 1 MiB chunks well inside a 60 s lifetime.
  const byBytes = await runNode(
    nodeBoundedWriter({
      stream: "stdout",
      chunk: "Buffer.alloc(1048576,120)",
      release: "true",
      exhausted: "bytes.exhausted",
      lifetimeMs: 60_000,
    }),
    root,
    "pipe",
  );
  assert.deepEqual([byBytes.code, byBytes.signal], [0, null]);
  assert.equal(
    await readFile(path.join(root, "bytes.exhausted"), "utf8"),
    "bound " + 64 * 1024 * 1024,
  );
  // Exit can drop writes still queued on an asynchronous pipe, never add any.
  assert.ok(
    byBytes.bytes > 32 * 1024 * 1024 && byBytes.bytes <= 64 * 1024 * 1024,
    String(byBytes.bytes),
  );
  // Lifetime: a release that never holds still ends at 300 ms.
  const started = Date.now();
  const byTime = await runNode(
    nodeBoundedWriter({
      stream: "stdout",
      chunk: "'x'",
      release: "fs.existsSync('never')",
      exhausted: "time.exhausted",
      lifetimeMs: 300,
    }),
    root,
    "pipe",
  );
  assert.deepEqual([byTime.code, byTime.signal], [0, null]);
  assert.ok(Date.now() - started < 20_000);
  assert.equal(
    await readFile(path.join(root, "time.exhausted"), "utf8"),
    "bound 0",
  );
  // A reader that goes away ends the writer too, and says so.
  const closed = await runNode(
    nodeBoundedWriter({
      stream: "stdout",
      chunk: "'y'.repeat(65536)",
      release: "true",
      exhausted: "closed.exhausted",
      lifetimeMs: 60_000,
    }),
    root,
    "closed",
  );
  assert.deepEqual([closed.code, closed.signal], [0, null]);
  assert.match(
    await readFile(path.join(root, "closed.exhausted"), "utf8"),
    /^stream-closed \d+$/,
  );
});

test("a writer stopped by a signal leaves no exhausted marker", async (t) => {
  const root = await fixture(t, {});
  const child = spawn(
    process.execPath,
    [
      "-e",
      "require('node:fs').writeFileSync('writer.pid',String(process.pid));" +
        nodeBoundedWriter({
          stream: "stdout",
          chunk: "'z'.repeat(4096)",
          release: "true",
          exhausted: "signal.exhausted",
          lifetimeMs: 60_000,
        }),
    ],
    { cwd: root, stdio: ["ignore", "pipe", "ignore"] },
  );
  t.after(() => killFixtureProcesses([child.pid]));
  const exited = once(child, "exit");
  let seen = 0;
  child.stdout.on("data", (chunk: Buffer) => {
    seen += chunk.length;
    if (seen >= 8192) child.kill("SIGKILL");
  });
  const [code, signal] = await exited;
  assert.deepEqual([code, signal], [null, "SIGKILL"]);
  assert.equal(await readFixturePid(path.join(root, "writer.pid")), child.pid);
  await assert.rejects(access(path.join(root, "signal.exhausted")), {
    code: "ENOENT",
  });
});

test("a holder ends on its own after its lifetime", async () => {
  const child = spawn(process.execPath, ["-e", nodeHolder(250)], {
    stdio: "ignore",
  });
  const [code, signal] = await once(child, "exit");
  assert.deepEqual([code, signal], [0, null]);
});

test(
  "fixture cleanup kills a detached group, and the exit reaper kills registered fixtures when the test process is terminated",
  { skip: process.platform === "win32" ? "POSIX process groups" : false },
  async (t) => {
    // A detached leader with a member in its group: both go.
    const leader = spawn(
      process.execPath,
      [
        "-e",
        `const c=require('node:child_process').spawn(process.execPath,['-e',${JSON.stringify(nodeHolder(60_000))}],{stdio:'ignore'});process.stdout.write(String(c.pid));${nodeHolder(60_000)}`,
      ],
      { detached: true, stdio: ["ignore", "pipe", "ignore"] },
    );
    const [chunk] = (await once(leader.stdout, "data")) as [Buffer];
    const member = Number(String(chunk));
    t.after(() => killFixtureProcesses([leader.pid, member]));
    assert.equal(alive(member), true);
    killFixtureProcesses([leader.pid]);
    assert.equal(await until(() => !alive(member), 5000), true);
    assert.equal(await until(() => !alive(leader.pid!), 5000), true);

    // A test process registers a detached holder and is then sent SIGTERM.
    const helpers = new URL("./fixture-bounds.js", import.meta.url).href;
    const runner = spawn(
      process.execPath,
      [
        "--input-type=module",
        "-e",
        `import{spawn}from'node:child_process';import{registerFixtureProcesses}from${JSON.stringify(helpers)};const h=spawn(process.execPath,['-e',${JSON.stringify(nodeHolder(60_000))}],{detached:true,stdio:'ignore'});registerFixtureProcesses([h.pid]);process.stdout.write(String(h.pid));${nodeHolder(60_000)}`,
      ],
      { stdio: ["ignore", "pipe", "ignore"] },
    );
    const [held] = (await once(runner.stdout, "data")) as [Buffer];
    const holder = Number(String(held));
    t.after(() => killFixtureProcesses([runner.pid, holder]));
    assert.equal(alive(holder), true);
    runner.kill("SIGTERM");
    const [code, signal] = await once(runner, "exit");
    assert.deepEqual([code, signal], [null, "SIGTERM"]);
    assert.equal(
      await until(() => !alive(holder), 5000),
      true,
      "The registered fixture must not outlive its terminated test process",
    );
  },
);
