import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { linuxProcessIdentity } from "../src/process-tree.js";

/**
 * Bounds for fixture processes that tests spawn to hold a slot open or to
 * flood a stream.
 *
 * A test run that is interrupted (a killed runner, a crashed test file, an
 * aborted CI step) cannot clean up the fixtures it started, and many of them
 * deliberately live in their own process group or session so that the
 * product has something to stop. Each fixture therefore ends on its own:
 *
 * - a holder exits after a lifetime well beyond what its test waits for;
 * - a writer stops after its lifetime or FIXTURE_WRITE_LIMIT_BYTES, whichever
 *   comes first, and records that natural end in a marker file.
 *
 * Tests that prove the product stops a runaway writer assert that marker is
 * absent, so a writer that merely ran out of budget never reads as stopped.
 * The byte limit is 64 times the product's default 1 MiB output bound, and
 * each lifetime is at least three times the product timeout of the tests
 * that use it, so a broken stop still leaves the fixture running when the
 * test looks.
 */
export const FIXTURE_WRITE_LIMIT_BYTES = 64 * 1024 * 1024;
/** Lifetime of a fixture under a product timeout of at most 15 seconds. */
export const FIXTURE_LIFETIME_MS = 60_000;
/** Lifetime of a fixture under a product timeout of at most 60 seconds. */
export const FIXTURE_LONG_LIFETIME_MS = 180_000;
/** Default lifetime of a Node holder that only keeps its process alive. */
export const FIXTURE_HOLD_MS = 120_000;

/** Node expression keeping its process alive for at most `ms`. */
export function nodeHolder(ms: number = FIXTURE_HOLD_MS): string {
  return `setTimeout(()=>process.exit(0),${ms})`;
}

/**
 * Node statement that floods `stream` with `chunk` (a JavaScript expression
 * for a string or Buffer; `fs` is in scope) every millisecond while `release`
 * (a JavaScript condition, `fs` in scope) holds, for at most `lifetimeMs` and
 * exactly FIXTURE_WRITE_LIMIT_BYTES encoded bytes. On its natural end, or when
 * the stream closes under it, it writes `reason bytes` to `exhausted` and
 * exits; only a signal ends it without that marker. It uses single quotes
 * only, so it embeds in any JavaScript string, and works in CommonJS and ES
 * modules alike.
 */
export function nodeBoundedWriter(options: {
  stream: "stdout" | "stderr";
  chunk: string;
  release: string;
  exhausted: string;
  lifetimeMs: number;
}): string {
  if (/['\\\n]/.test(options.exhausted))
    throw Error("Exhausted marker path must not need escaping");
  const target = "'" + options.exhausted + "'",
    limit = FIXTURE_WRITE_LIMIT_BYTES;
  return `{const fs=process.getBuiltinModule('node:fs'),stop=Date.now()+${options.lifetimeMs};let written=0;const end=reason=>{fs.writeFileSync(${target},reason+' '+written);process.exit(0)};process.${options.stream}.on('error',()=>end('stream-closed'));setInterval(()=>{if(Date.now()>=stop||written>=${limit})end('bound');if(${options.release}){const chunk=${options.chunk},bytes=(typeof chunk==='string'?Buffer.from(chunk):chunk).subarray(0,${limit}-written);process.${options.stream}.write(bytes);written+=bytes.length;}},1);}`;
}

/** A fixture process as observed alive: its PID, group and start time. */
export interface FixtureProcess {
  pid: number;
  group: number;
  started: string;
}
interface Row extends FixtureProcess {
  parent: number;
}
/**
 * Looks processes up by PID with their parent, group and start time.
 * Synchronous, so the exit hook can use it. `undefined` means the PID names no
 * process; a lookup that cannot answer throws, so it never reads as "exited".
 */
type Lookup = (pid: number) => Row | undefined;

/**
 * Linux: `/proc/<pid>/stat`, whose start time (field 22, clock ticks since
 * boot) identifies a process for as long as the test process can live. It
 * works in containers whose `ps` is BusyBox, or absent.
 */
export function procLookup(root = "/proc"): Lookup {
  return (pid) => {
    let text: string;
    try {
      text = readFileSync(`${root}/${pid}/stat`, "utf8");
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return undefined;
      throw error;
    }
    const row = linuxProcessIdentity(pid, text);
    return {
      pid,
      parent: row.parent,
      group: row.group,
      started: row.identity,
    };
  };
}
/** POSIX `ps` with `lstart`, as on macOS; one table per lookup function. */
export function psLookup(command = "ps"): Lookup {
  const result = spawnSync(command, ["-A", "-o", "pid=,ppid=,pgid=,lstart="], {
    encoding: "utf8",
    timeout: 10000,
    maxBuffer: 16 * 1024 * 1024,
  });
  if (result.error) throw result.error;
  if (result.status !== 0 || !result.stdout.trim())
    throw Error("Fixture process lookup failed: " + result.stderr);
  const rows = new Map<number, Row>();
  for (const line of result.stdout.trim().split("\n")) {
    const match = /^\s*(\d+)\s+(\d+)\s+(\d+)\s+(.+?)\s*$/.exec(line);
    if (!match) throw Error("Fixture process lookup malformed: " + line);
    const pid = Number(match[1]);
    rows.set(pid, {
      pid,
      parent: Number(match[2]),
      group: Number(match[3]),
      started: match[4]!,
    });
  }
  return (pid) => rows.get(pid);
}
let procAvailable: boolean | undefined;
/** `/proc` when this process can read its own entry there, `ps` otherwise. */
function lookup(): Lookup {
  if (procAvailable === undefined) {
    try {
      const own = procLookup()(process.pid);
      procAvailable = own?.pid === process.pid;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
      procAvailable = false;
    }
  }
  return procAvailable ? procLookup() : psLookup();
}
function descendsFromThisProcess(find: Lookup, pid: number) {
  let current = find(pid);
  for (let hops = 0; current && hops < 64; hops++) {
    if (current.parent === process.pid) return true;
    if (current.parent <= 1) return false;
    current = find(current.parent);
  }
  return false;
}

const registered = new Map<number, FixtureProcess>();
let reaperInstalled = false;
function reap() {
  try {
    killFixtureProcesses([...registered.values()]);
  } catch {
    // Exit and signal paths cannot report; the fixtures' own lifetimes remain.
  }
}
/**
 * Record fixture PIDs the test has just observed alive, with the group and
 * start time that identify them, and reap them if this test process exits or
 * is terminated by SIGTERM, SIGINT or SIGHUP before the test's own cleanup
 * runs. Only a process descended from this test process is captured, so a
 * PID that was reused after its fixture exited is never adopted. SIGKILL of
 * the test process cannot be intercepted; the fixtures' own lifetimes bound
 * that case. POSIX only: Windows captures nothing.
 */
export function captureFixtureProcesses(
  pids: Iterable<number | undefined>,
): FixtureProcess[] {
  if (process.platform === "win32") return [];
  const find = lookup(),
    captured: FixtureProcess[] = [];
  for (const pid of pids) {
    if (pid === undefined || !Number.isSafeInteger(pid) || pid <= 1) continue;
    const row = find(pid);
    if (!row || pid === process.pid || !descendsFromThisProcess(find, pid))
      continue;
    const fixture = { pid, group: row.group, started: row.started };
    captured.push(fixture);
    registered.set(pid, fixture);
  }
  if (!reaperInstalled) {
    reaperInstalled = true;
    process.once("exit", reap);
    for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"] as const)
      process.once(signal, () => {
        reap();
        process.kill(process.pid, signal);
      });
  }
  return captured;
}

/**
 * SIGKILL each captured fixture process that is still the same process (same
 * PID, group and start time), and the group it leads. A PID that has exited,
 * or now names another process, is left alone. For `finally` blocks that run
 * whether or not the test failed; a failed process lookup throws.
 */
export function killFixtureProcesses(fixtures: Iterable<FixtureProcess>): void {
  const list = [...fixtures];
  if (!list.length) return;
  const find = lookup();
  for (const fixture of list) {
    registered.delete(fixture.pid);
    const current = find(fixture.pid);
    if (
      !current ||
      current.started !== fixture.started ||
      current.group !== fixture.group
    )
      continue;
    const targets =
      fixture.group === fixture.pid
        ? [-fixture.pid, fixture.pid]
        : [fixture.pid];
    for (const target of targets) {
      try {
        process.kill(target, "SIGKILL");
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        if (code !== "ESRCH" && code !== "EPERM") throw error;
      }
    }
  }
}
