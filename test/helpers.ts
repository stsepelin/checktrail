import assert from "node:assert/strict";
import { chmodSync, lstatSync, readdirSync, rmSync } from "node:fs";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import type { TestContext } from "node:test";
import type { ProcessIdentity } from "../src/process-tree.js";

// A test process removes only the exact directories it created here. t.after
// covers passing, failing, throwing and timed-out tests; the exit hook covers a
// process that ends before its hooks run, such as process.exit() or an
// uncaught exception. No signal handler is installed: one would hold a test
// blocked in spawnSync past its parent's deadline. npm test removes what a
// signal leaves behind with its own TMPDIR.
const ownedTemporaryDirectories = new Set<string>();
let temporaryExitHookInstalled = false;
function makeWritable(directory: string): void {
  // Read-only trees (Go module caches, staged 0555 inputs) refuse unlinking
  // their entries. lstat never follows a link out of the owned tree.
  const stat = lstatSync(directory, { throwIfNoEntry: false });
  if (!stat?.isDirectory()) return;
  chmodSync(directory, stat.mode | 0o700);
  for (const name of readdirSync(directory))
    makeWritable(path.join(directory, name));
}
function removeRemainingTemporaryDirectories(): void {
  for (const directory of ownedTemporaryDirectories) {
    try {
      makeWritable(directory);
      rmSync(directory, { recursive: true, force: true, maxRetries: 3 });
    } catch (error) {
      process.stderr.write(
        "Test temporary directory cleanup failed at " +
          directory +
          ": " +
          String(error).slice(0, 512) +
          "\n",
      );
    }
  }
  ownedTemporaryDirectories.clear();
}
/** Remove a directory from temporaryDirectory before its test ends. */
export async function removeTemporaryDirectory(directory: string) {
  if (!ownedTemporaryDirectories.has(directory))
    throw Error("Temporary directory is not owned by this test process");
  try {
    await rm(directory, { recursive: true, force: true, maxRetries: 3 });
  } catch {
    makeWritable(directory);
    await rm(directory, { recursive: true, force: true, maxRetries: 3 });
  }
  ownedTemporaryDirectories.delete(directory);
}
/**
 * A private directory under os.tmpdir() that is removed after the test however
 * it ends. Pass a suite or file context to share one directory across tests.
 */
export async function temporaryDirectory(
  t: { after(fn: () => Promise<void>): void },
  prefix = "checktrail-",
): Promise<string> {
  const directory = await mkdtemp(path.join(tmpdir(), prefix));
  if (!temporaryExitHookInstalled) {
    temporaryExitHookInstalled = true;
    process.on("exit", removeRemainingTemporaryDirectories);
  }
  ownedTemporaryDirectories.add(directory);
  t.after(async () => {
    if (ownedTemporaryDirectories.has(directory))
      await removeTemporaryDirectory(directory);
  });
  return directory;
}

export async function fixture(
  t: Pick<TestContext, "after">,
  files: Record<string, string>,
): Promise<string> {
  const root = await temporaryDirectory(t);
  for (const [file, contents] of Object.entries(files)) {
    await mkdir(path.dirname(path.join(root, file)), { recursive: true });
    await writeFile(path.join(root, file), contents);
  }
  return root;
}

export const nodeManifest = JSON.stringify({
  private: true,
  type: "module",
  scripts: { test: "node --test" },
});
export const passingTest =
  "import { test } from 'node:test'; import assert from 'node:assert/strict'; test('adds integers', () => assert.equal(2 + 3, 5));";

export interface FixtureProcessGroup {
  owner: ProcessIdentity;
  members: ProcessIdentity[];
}
export async function captureFixtureProcessGroup(
  pid: number,
  parent: number,
): Promise<FixtureProcessGroup> {
  if (
    !Number.isSafeInteger(pid) ||
    pid <= 1 ||
    !Number.isSafeInteger(parent) ||
    parent <= 0
  )
    throw Error("Invalid fixture process identity");
  const { processSnapshot, ownedDescendants } =
    await import("../src/process-tree.js");
  const rows = await processSnapshot();
  const body = rows.find((row) => row.pid === pid);
  if (!body || body.parent !== parent)
    throw Error("Fixture process parent differs");
  const owner = rows.find((row) => row.pid === body.group);
  if (!owner || owner.group !== owner.pid || owner.pid === process.pid)
    throw Error("Process group is outside this fixture");
  let ancestor = owner.parent;
  const seen = new Set<number>();
  while (ancestor !== process.pid && !seen.has(ancestor) && seen.size < 64) {
    seen.add(ancestor);
    const row = rows.find((row) => row.pid === ancestor);
    if (!row) break;
    ancestor = row.parent;
  }
  if (ancestor !== process.pid)
    throw Error("Process group is outside this fixture");
  return {
    owner,
    members: ownedDescendants(rows, owner.pid).map((row) => row.process),
  };
}
export interface FixtureCleanupControl {
  snapshot(
    pids: readonly number[],
    timeoutMs: number,
  ): Promise<ProcessIdentity[]>;
  exists(pid: number): boolean;
  kill(pid: number): void;
  now(): number;
  wait(ms: number): Promise<void>;
}
export async function cleanupFixtureProcessGroup(
  group: FixtureProcessGroup,
  provided?: FixtureCleanupControl,
): Promise<void> {
  const { processSnapshot } = await import("../src/process-tree.js");
  const io: FixtureCleanupControl = provided ?? {
    snapshot: processSnapshot,
    exists: (pid) => {
      try {
        process.kill(pid, 0);
        return true;
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code === "ESRCH") return false;
        throw error;
      }
    },
    kill: (pid) => {
      process.kill(pid, "SIGKILL");
    },
    now: () => performance.now(),
    wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  };
  const captured = [...group.members, group.owner],
    deadline = io.now() + 5000;
  const checkDeadline = () => {
    if (io.now() >= deadline)
      throw Error("Observed fixture process group survived cleanup");
  };
  const snapshot = async (pids: number[]) => {
    checkDeadline();
    const rows = await io.snapshot(
      pids,
      Math.max(1, Math.min(1000, Math.floor(deadline - io.now()))),
    );
    checkDeadline();
    return new Map(rows.map((row) => [row.pid, row]));
  };
  const same = (row: ProcessIdentity, rows: Map<number, ProcessIdentity>) => {
    const current = rows.get(row.pid);
    if (!current) {
      if (io.exists(row.pid))
        throw Error("Fixture process identity unavailable");
      return false;
    }
    if (current.identity !== row.identity) return false;
    const exiting =
      current.state === "exited" &&
      current.parent === 0 &&
      current.group === -1;
    if (current.group !== row.group && !exiting)
      throw Error("Fixture process identity changed group");
    return true;
  };
  for (const row of captured) {
    checkDeadline();
    // ESRCH is physical disappearance. A dead family needs no host enumeration.
    if (!io.exists(row.pid)) continue;
    const rows = await snapshot([row.pid]);
    if (!same(row, rows) || rows.get(row.pid)!.state === "exited") continue;
    try {
      io.kill(row.pid);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ESRCH") throw error;
    }
  }
  for (;;) {
    checkDeadline();
    const remaining = captured.filter((row) => io.exists(row.pid));
    if (!remaining.length) return;
    const rows = await snapshot(remaining.map((row) => row.pid));
    if (!remaining.some((row) => same(row, rows))) return;
    await io.wait(Math.min(25, deadline - io.now()));
  }
}

export function lifecyclePidPublication(
  language: "javascript" | "python" | "php",
  name: "parent" | "child",
): string {
  if (language === "javascript")
    return `fs.writeFileSync('${name}.pending',String(process.pid));fs.renameSync('${name}.pending','${name}.ready');`;
  if (language === "python")
    return `pathlib.Path('${name}.pending').write_text(str(os.getpid()));os.replace('${name}.pending','${name}.ready')`;
  return `file_put_contents('${name}.pending',(string)getmypid());rename('${name}.pending','${name}.ready');`;
}
export function assertLifecyclePids(ids: {
  parent: unknown;
  child: unknown;
}): asserts ids is { parent: number; child: number } {
  for (const role of ["parent", "child"] as const) {
    const pid = ids[role];
    assert.ok(
      typeof pid === "number" && Number.isSafeInteger(pid) && pid > 1,
      `Native lifecycle ${role} PID must identify an individual process`,
    );
  }
  assert.notEqual(
    ids.parent,
    ids.child,
    "Native lifecycle parent and child PIDs must be distinct",
  );
}
