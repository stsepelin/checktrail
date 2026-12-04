import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { access, chmod, mkdir, readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import {
  captureFixtureProcesses,
  killFixtureProcesses,
  nodeBoundedWriter,
  nodeHolder,
  procLookup,
  psLookup,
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

// Every loop written without a condition in test sources, with the code that
// ends it, which must appear within the loop or just before it. A new loop, or
// a reviewed one that lost what stops it, fails this test.
const reviewedUnconditionalLoops: [string, string, number][] = [
  ["binutils-download.test.ts", "assert.ok(performance.now() < deadline,", 1],
  ["c-producer-report-capture.test.ts", "if not raw:break", 1],
  ["consumer-witness-fixture.ts", "if (bytesRead === 0) break;", 1],
  [
    "gate-assembly-vue-router.test.ts",
    "child.once('close',()=>process.exit(0));",
    1,
  ],
  ["gate-context-hcl.test.ts", "child.once('close',()=>process.exit(0));", 1],
  ["gate-context-yaml.test.ts", "child.once('close',()=>process.exit(0));", 1],
  // Analysed Java sample source, never executed.
  ["gate-context-java.test.ts", "{break label;}", 1],
  ["gate-context-swift.test.ts", "if byte == EOF {", 1],
  ["helpers.ts", "checkDeadline();", 1],
  ["lifecycle-platforms-fixture.ts", "if(Date.now()>=end)throw", 2],
  ["native-invoke.test.ts", "performance.now() < deadline,", 1],
  // Ends once the provenance run settles; that run has its own deadline.
  [
    "native-license-provenance-fixture.ts",
    "if (value !== undefined || finished) return value;",
    1,
  ],
  ["review-fastapi-assembly-fixture.ts", "if (elapsedMs >= observationMs)", 1],
  ["review-probe.test.ts", "Date.now() < deadline", 3],
  ["review-workflow-multi.test.ts", "if (performance.now() >= deadline)", 1],
  [
    "tasks-runtime-harness.test.ts",
    "setTimeout(()=>process.exit(0),${FIXTURE_HOLD_MS});",
    2,
  ],
];
test("every unconditional loop in test sources is reviewed as bounded", async () => {
  const loop =
    /while ?\(true\)|while ?\(1\)|while True\b|while true\b|while 1\b|while :|for ?\(;;\)|\bloop \{|\bloop do\b/g;
  const normal = (text: string) => text.replace(/\s+/g, " ");
  const found: Record<string, number> = {};
  for (const [file, text] of await testSources()) {
    if (file === "fixture-bounds.test.ts") continue;
    for (const match of text.matchAll(loop)) {
      const window = normal(
        text.slice(Math.max(0, match.index - 800), match.index + 800),
      );
      const stop = reviewedUnconditionalLoops.find(
        ([reviewed, ends]) =>
          reviewed === file && window.includes(normal(ends)),
      );
      const key = file + " " + (stop ? stop[1] : "unreviewed");
      found[key] = (found[key] ?? 0) + 1;
    }
  }
  assert.deepEqual(
    found,
    Object.fromEntries(
      reviewedUnconditionalLoops.map(([file, ends, count]) => [
        file + " " + ends,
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
    byBytes.bytes > 0 && byBytes.bytes <= 64 * 1024 * 1024,
    String(byBytes.bytes),
  );
  // Multibyte strings count encoded bytes, and a chunk that does not divide
  // the limit is cut to it: 1,000,001 two-byte characters per write.
  const encoded = await runNode(
    nodeBoundedWriter({
      stream: "stdout",
      chunk: "'é'.repeat(1000001)",
      release: "true",
      exhausted: "encoded.exhausted",
      lifetimeMs: 60_000,
    }),
    root,
    "pipe",
  );
  assert.deepEqual([encoded.code, encoded.signal], [0, null]);
  assert.equal(
    await readFile(path.join(root, "encoded.exhausted"), "utf8"),
    "bound " + 64 * 1024 * 1024,
  );
  assert.ok(encoded.bytes > 0 && encoded.bytes <= 64 * 1024 * 1024);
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
  const exited = once(child, "exit");
  t.after(() => {
    if (child.exitCode === null && child.signalCode === null)
      child.kill("SIGKILL");
  });
  let seen = 0;
  child.stdout.on("data", (chunk: Buffer) => {
    seen += chunk.length;
    if (seen >= 8192) child.kill("SIGKILL");
  });
  const [code, signal] = await exited;
  assert.deepEqual([code, signal], [null, "SIGKILL"]);
  assert.equal(
    await readFile(path.join(root, "writer.pid"), "utf8"),
    String(child.pid),
  );
  await assert.rejects(access(path.join(root, "signal.exhausted")), {
    code: "ENOENT",
  });
});

test("a holder stays alive for its lifetime and then ends on its own", async (t) => {
  const started = Date.now();
  const child = spawn(process.execPath, ["-e", nodeHolder(1500)], {
    stdio: "ignore",
  });
  const exited = once(child, "exit");
  t.after(() => {
    if (child.exitCode === null && child.signalCode === null)
      child.kill("SIGKILL");
  });
  await delay(700);
  assert.equal(
    child.exitCode,
    null,
    "The holder must outlive its first 700 ms",
  );
  // A holder that never ends is killed here, which fails the assertion below.
  const guard = setTimeout(() => child.kill("SIGKILL"), 20_000);
  const [code, signal] = (await exited) as [
    number | null,
    NodeJS.Signals | null,
  ];
  clearTimeout(guard);
  assert.deepEqual([code, signal], [0, null]);
  assert.ok(Date.now() - started >= 1500);
});

test(
  "fixture cleanup kills a captured detached group, spares a PID that no longer names the captured process, and reaps captured fixtures when the test process is terminated",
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
    const captured = captureFixtureProcesses([leader.pid, member]);
    t.after(() => killFixtureProcesses(captured));
    assert.deepEqual(
      captured.map((row) => [row.pid, row.group]),
      [
        [leader.pid, leader.pid],
        [member, leader.pid],
      ],
    );
    // The same PID with another start time is another process: left alone.
    killFixtureProcesses([
      { ...captured[0]!, started: "Thu Jan  1 00:00:00 1970" },
    ]);
    await delay(300);
    assert.equal(alive(leader.pid!), true);
    assert.equal(alive(member), true);
    killFixtureProcesses([captured[0]!]);
    assert.equal(await until(() => !alive(member), 5000), true);
    assert.equal(await until(() => !alive(leader.pid!), 5000), true);

    // A test process registers a detached holder and is then sent SIGTERM.
    const helpers = new URL("./fixture-bounds.js", import.meta.url).href;
    const runner = spawn(
      process.execPath,
      [
        "--input-type=module",
        "-e",
        `import{spawn}from'node:child_process';import{captureFixtureProcesses}from${JSON.stringify(helpers)};const h=spawn(process.execPath,['-e',${JSON.stringify(nodeHolder(60_000))}],{detached:true,stdio:'ignore'});await new Promise(r=>h.once('spawn',r));captureFixtureProcesses([h.pid]);process.stdout.write(String(h.pid));${nodeHolder(60_000)}`,
      ],
      { stdio: ["ignore", "pipe", "ignore"] },
    );
    const [held] = (await once(runner.stdout, "data")) as [Buffer];
    const holder = Number(String(held));
    const leftovers = captureFixtureProcesses([runner.pid, holder]);
    t.after(() => killFixtureProcesses(leftovers));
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

test("the /proc lookup reads parent, group and start time, reports a missing PID as absent and refuses what it cannot read", async (t) => {
  const root = await fixture(t, {
    // Field 22 (start time) is 9137; the command name holds spaces and ") ".
    "4242/stat":
      "4242 (synthetic ) name) S 4100 4101 4101 0 -1 4194560 0 0 0 0 0 0 0 0 20 0 1 0 9137 1 1 18446744073709551615 0 0 0 0 0 0 0 0 0 0 0 0 17 0 0 0 0 0 0\n",
    "4343/stat": "not a stat line\n",
  });
  // A stat entry that exists but cannot be read as a file.
  await mkdir(path.join(root, "4444/stat"), { recursive: true });
  const find = procLookup(root);
  assert.deepEqual(find(4242), {
    pid: 4242,
    parent: 4100,
    group: 4101,
    started: "9137",
  });
  assert.equal(find(5555), undefined);
  assert.throws(() => find(4343), /Process identity invalid/);
  assert.throws(() => find(4444), { code: "EISDIR" });
});

test(
  "a ps without lstart, as BusyBox has, is a failed lookup and never an empty table",
  { skip: process.platform === "win32" ? "POSIX shell fixture" : false },
  async (t) => {
    const root = await fixture(t, {
      ps: "#!/bin/sh\necho \"ps: bad -o argument 'lstart', supported arguments: user,group,comm,args,pid,ppid,pgid,etime,nice,rgroup,ruser,time,tty,vsz,sid,stat,rss\" >&2\nexit 1\n",
    });
    await chmod(path.join(root, "ps"), 0o755);
    assert.throws(
      () => psLookup(path.join(root, "ps")),
      /Fixture process lookup failed: ps: bad -o argument 'lstart'/,
    );
    assert.throws(() => psLookup(path.join(root, "missing-ps")), {
      code: "ENOENT",
    });
  },
);
