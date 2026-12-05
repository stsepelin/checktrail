import assert from "node:assert/strict";
import { spawn, type ChildProcess } from "node:child_process";
import { readFile, realpath, writeFile } from "node:fs/promises";
import path from "node:path";
import { test, type TestContext } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import {
  openValidationTasks,
  type ValidationTasks,
} from "../src/validation-tasks.js";
import { openTaskStore, type StoredValidationTask } from "../src/task-store.js";
import {
  fixture,
  nodeManifest,
  passingTest,
  captureFixtureProcessGroup,
  cleanupFixtureProcessGroup,
  type FixtureProcessGroup,
} from "./helpers.js";
const fixtureGroups = new WeakMap<TestContext, FixtureProcessGroup[]>();

async function setup(t: TestContext, source = passingTest, detailed = false) {
  if (!fixtureGroups.has(t)) {
    const groups: FixtureProcessGroup[] = [];
    fixtureGroups.set(t, groups);
    t.after(async () => {
      for (const group of groups.reverse())
        await cleanupFixtureProcessGroup(group);
    });
  }
  const root = await realpath(
    await fixture(t, {
      "package.json": nodeManifest,
      "check.test.js": source,
      ".checktrail/keep": "",
    }),
  );
  const directory = path.join(await realpath(await fixture(t, {})), "store");
  return { root, directory, allowExecution: true, detailed, timeoutMs: 5000 };
}
async function completed(
  tasks: ValidationTasks,
  id: string,
  maximumPolls = 200,
): Promise<StoredValidationTask> {
  for (let attempt = 0; attempt < maximumPolls; attempt++) {
    const task = await tasks.get(id);
    if (task.status !== "working") return task;
    await delay(25);
  }
  throw new Error("Native validation task did not finish");
}
const parentReadinessTimeoutMs = 20_000;
function parentTaskMessage(
  parent: ChildProcess,
): Promise<StoredValidationTask> {
  let diagnostic = "";
  const capture = (chunk: string) => {
    diagnostic = (diagnostic + chunk).slice(-16_384);
  };
  parent.stderr?.setEncoding("utf8").on("data", capture);
  parent.once("close", () => parent.stderr?.off("data", capture));
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (error?: Error, task?: StoredValidationTask) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      parent.off("message", message);
      parent.off("exit", exit);
      parent.off("error", failed);
      if (error) reject(error);
      else resolve(task!);
    };
    const message = (value: unknown) => {
      try {
        assert.ok(value && typeof value === "object");
        assert.ok("taskId" in value && typeof value.taskId === "string");
        assert.ok("status" in value && value.status === "working");
        finish(undefined, value as StoredValidationTask);
      } catch (error) {
        finish(error as Error);
      }
    };
    const exit = (code: number | null, signal: NodeJS.Signals | null) =>
      finish(
        new Error(
          `Parent exited before task IPC: code=${code}, signal=${signal}; ${diagnostic}`,
        ),
      );
    const failed = (error: Error) => finish(error);
    const timer = setTimeout(
      () =>
        finish(
          new Error(`Parent startup did not provide task IPC; ${diagnostic}`),
        ),
      parentReadinessTimeoutMs,
    );
    parent.once("message", message);
    parent.once("exit", exit);
    parent.once("error", failed);
  });
}
function parentExited(parent: ChildProcess): Promise<void> {
  return new Promise((resolve) => {
    const settled = () => {
      parent.off("exit", settled);
      parent.off("error", settled);
      resolve();
    };
    parent.once("exit", settled);
    parent.once("error", settled);
  });
}

const slow = `import {test} from 'node:test'; import fs from 'node:fs'; import {spawn} from 'node:child_process';
test('waits for cancellation', async () => {
  const child = spawn(process.execPath, ['-e', 'setTimeout(()=>process.exit(0),120000)'], {stdio:'inherit'});
  fs.writeFileSync('.checktrail/started.json', JSON.stringify({pid:process.pid,parent:process.ppid,child:child.pid}));
  await new Promise(resolve=>setTimeout(resolve,60000));
});`;
type Pids = { pid: number; parent: number; child: number };
async function live(pid: number): Promise<boolean> {
  try {
    process.kill(pid, 0);
  } catch {
    return false;
  }
  if (process.platform === "linux") {
    try {
      return !/\) Z /.test(await readFile(`/proc/${pid}/stat`, "utf8"));
    } catch {
      return false;
    }
  }
  return true;
}
async function started(t: TestContext, root: string): Promise<Pids> {
  const deadline = performance.now() + parentReadinessTimeoutMs;
  while (performance.now() < deadline) {
    try {
      const pids = JSON.parse(
        await readFile(path.join(root, ".checktrail/started.json"), "utf8"),
      ) as Pids;
      if (process.platform !== "win32")
        fixtureGroups
          .get(t)!
          .push(await captureFixtureProcessGroup(pids.pid, pids.parent));
      assert.ok(await live(pids.pid));
      assert.ok(await live(pids.child));
      return pids;
    } catch {
      await delay(25);
    }
  }
  throw new Error("Native task test and descendant did not start");
}
async function stopped(pids: Pids): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (!(await live(pids.pid)) && !(await live(pids.child))) return;
    await delay(25);
  }
  assert.fail("Native task test or descendant survived cancellation");
}

test("durable validation tasks preserve native passed, failed and incomplete outcomes through reopening", async (t) => {
  const opt = await setup(t);
  const tasks = await openValidationTasks(opt);
  t.after(() => tasks.close());
  const retained: StoredValidationTask[] = [];
  for (const [source, outcome] of [
    [passingTest, "passed"],
    [passingTest.replace("2 + 3, 5", "2 + 3, 6"), "failed"],
    ["", "incomplete"],
  ] as const) {
    await writeFile(path.join(opt.root, "check.test.js"), source);
    const task = await tasks.start();
    assert.equal(task.status, "working");
    const result = await completed(tasks, task.taskId);
    assert.equal(result.status, "completed");
    assert.equal(
      (result.result!.structuredContent as { outcome: string }).outcome,
      outcome,
    );
    assert.ok(!JSON.stringify(result).includes(opt.root));
    assert.ok(!JSON.stringify(result).includes("check.test.js"));
    retained.push(result);
  }
  await tasks.close();
  const reopened = await openValidationTasks({ ...opt, allowExecution: false });
  try {
    for (const result of retained)
      assert.deepEqual(await reopened.get(result.taskId), result);
    await assert.rejects(reopened.start(), /denied/);
    assert.deepEqual(await reopened.cancel(retained[0]!.taskId), retained[0]);
  } finally {
    await reopened.close();
  }
});

test("durable task startup does not grant execution, load project code or inherit Node preloads", async (t) => {
  const opt = await setup(
    t,
    "throw new Error('must not execute during startup');",
  );
  const marker = path.join(opt.root, ".checktrail/preloaded");
  const preload = path.join(opt.root, ".checktrail/preload.mjs");
  await writeFile(
    preload,
    `import fs from 'node:fs'; fs.writeFileSync(${JSON.stringify(marker)},'loaded');`,
  );
  const previous = process.env.NODE_OPTIONS;
  let tasks: ValidationTasks | undefined;
  try {
    process.env.NODE_OPTIONS = `--import=${preload}`;
    tasks = await openValidationTasks({ ...opt, allowExecution: false });
    await assert.rejects(tasks.start(), /denied/);
    await assert.rejects(readFile(marker), { code: "ENOENT" });
  } finally {
    if (previous === undefined) delete process.env.NODE_OPTIONS;
    else process.env.NODE_OPTIONS = previous;
    await tasks?.close();
  }
  for (const timeoutMs of [0, -1, 120001, 1.1])
    await assert.rejects(openValidationTasks({ ...opt, timeoutMs }));
  await assert.rejects(
    openValidationTasks({ ...opt, root: path.join(opt.root, "missing") }),
  );
});

for (const method of ["cancel", "close"] as const)
  test(
    `durable task ${method} stops a live process group before recording cancellation or releasing ownership`,
    { timeout: 10000 },
    async (t) => {
      const opt = await setup(t, slow);
      const tasks = await openValidationTasks(opt);
      t.after(() => tasks.close());
      const task = await tasks.start();
      const pids = await started(t, opt.root);
      await assert.rejects(tasks.start(), /busy/);
      assert.equal((await tasks.get(task.taskId)).status, "working");
      await assert.rejects(openTaskStore(opt), /locked/);
      await assert.rejects(openValidationTasks(opt), /unavailable/);
      if (method === "cancel") {
        const cancelled = await tasks.cancel(task.taskId);
        assert.equal(cancelled.status, "cancelled");
        assert.equal(cancelled.result, undefined);
        assert.deepEqual(await tasks.cancel(task.taskId), cancelled);
        assert.equal((await tasks.get(task.taskId)).status, "cancelled");
        await stopped(pids);
        await writeFile(path.join(opt.root, "check.test.js"), passingTest);
        const next = await tasks.start();
        assert.equal((await completed(tasks, next.taskId)).status, "completed");
      }
      await tasks.close();
      await stopped(pids);
      const store = await openTaskStore(opt);
      try {
        assert.equal(store.get(task.taskId).status, "cancelled");
      } finally {
        store.close();
      }
    },
  );

test(
  "durable task parent SIGKILL triggers worker cleanup and retains cancellation across restart",
  { timeout: 30000 },
  async (t) => {
    const opt = await setup(t, slow);
    const moduleURL = new URL("../src/validation-tasks.js", import.meta.url)
      .href;
    const parent = spawn(
      process.execPath,
      [
        "--input-type=module",
        "-e",
        `import {openValidationTasks} from ${JSON.stringify(moduleURL)}; await new Promise(resolve=>setTimeout(resolve,6000)); const tasks=await openValidationTasks(${JSON.stringify(opt)}); process.send(await tasks.start());`,
      ],
      { stdio: ["ignore", "ignore", "pipe", "ipc"] },
    );
    const exited = parentExited(parent);
    try {
      const task = await parentTaskMessage(parent);
      const pids = await started(t, opt.root);
      await assert.rejects(openTaskStore(opt), /locked/);
      assert.ok(parent.kill("SIGKILL"));
      await exited;
      await stopped(pids);
      let store;
      for (let attempt = 0; attempt < 100; attempt++) {
        try {
          store = await openTaskStore(opt);
          break;
        } catch (error) {
          assert.match(String(error), /locked/);
          await delay(25);
        }
      }
      assert.ok(
        store,
        "Disconnected worker must release ownership after cleanup",
      );
      try {
        assert.equal(store.get(task.taskId).status, "cancelled");
      } finally {
        store.close();
      }
    } finally {
      if (parent.exitCode === null && parent.signalCode === null)
        parent.kill("SIGKILL");
      await exited;
    }
  },
);

test(
  "durable parent readiness reports early native startup exit instead of waiting for task IPC",
  { timeout: 30000 },
  async () => {
    const parent = spawn(
      process.execPath,
      [
        "-e",
        "process.stderr.write('synthetic startup failure'); process.exit(7);",
      ],
      { stdio: ["ignore", "ignore", "pipe", "ipc"] },
    );
    const exited = parentExited(parent);
    try {
      await assert.rejects(
        parentTaskMessage(parent),
        /Parent exited before task IPC: code=7/,
      );
    } finally {
      if (parent.exitCode === null && parent.signalCode === null)
        parent.kill("SIGKILL");
      await exited;
    }
  },
);

test("durable task timeout retains incomplete native evidence rather than a passing result", async (t) => {
  const opt = await setup(t, slow, true);
  // Use the fixture's bounded execution budget so startup can reach both live PIDs.
  const tasks = await openValidationTasks(opt);
  t.after(() => tasks.close());
  const task = await tasks.start();
  const pids = await started(t, opt.root);
  const result = await completed(tasks, task.taskId, 400);
  assert.equal(
    (result.result!.structuredContent as { outcome: string }).outcome,
    "incomplete",
  );
  assert.match(JSON.stringify(result.result), /"timedOut":true/);
  await stopped(pids);
});

test("oversized durable detail becomes an explicit tool error while the same native run fits summary mode", async (t) => {
  const source = passingTest + "\nconsole.log('x'.repeat(300000));";
  for (const detailed of [false, true]) {
    const opt = await setup(t, source, detailed);
    const tasks = await openValidationTasks(opt);
    try {
      const task = await tasks.start();
      const result = await completed(tasks, task.taskId);
      assert.equal(result.status, "completed");
      if (detailed) {
        assert.equal(result.result!.isError, true);
        assert.equal(result.result!.structuredContent, undefined);
      } else
        assert.equal(
          (result.result!.structuredContent as { outcome: string }).outcome,
          "passed",
        );
    } finally {
      await tasks.close();
    }
  }
});

test("durable task close during planning rejects new work and releases the store", async (t) => {
  const opt = await setup(t);
  const tasks = await openValidationTasks(opt);
  const started = assert.rejects(tasks.start(), /invalid|unavailable/);
  await tasks.close();
  await started;
  await tasks.close();
  await assert.rejects(tasks.start(), /closing/);
  const store = await openTaskStore(opt);
  store.close();
});
