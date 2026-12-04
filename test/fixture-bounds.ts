import { spawnSync } from "node:child_process";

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
function observe(pid: number): FixtureProcess | undefined {
  // Synchronous, so the exit hook can use it; POSIX `ps` on macOS and Linux.
  if (process.platform === "win32") return undefined;
  const result = spawnSync("ps", ["-o", "pgid=,lstart=", "-p", String(pid)], {
    encoding: "utf8",
    timeout: 5000,
  });
  const match = /^\s*(\d+)\s+(.+?)\s*$/.exec(result.stdout ?? "");
  if (result.status !== 0 || !match) return undefined;
  return { pid, group: Number(match[1]), started: match[2]! };
}

const registered = new Map<number, FixtureProcess>();
let reaperInstalled = false;
/**
 * Record fixture PIDs the test has just observed alive, with the group and
 * start time that identify them, and reap them if this test process exits or
 * is terminated by SIGTERM, SIGINT or SIGHUP before the test's own cleanup
 * runs. SIGKILL of the test process cannot be intercepted; the fixtures' own
 * lifetimes bound that case.
 */
export function captureFixtureProcesses(
  pids: Iterable<number | undefined>,
): FixtureProcess[] {
  const captured: FixtureProcess[] = [];
  for (const pid of pids) {
    if (pid === undefined || !Number.isSafeInteger(pid) || pid <= 1) continue;
    if (pid === process.pid) continue;
    const row = observe(pid);
    if (!row) continue;
    captured.push(row);
    registered.set(pid, row);
  }
  if (!reaperInstalled) {
    reaperInstalled = true;
    process.once("exit", () => killFixtureProcesses([...registered.values()]));
    for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"] as const)
      process.once(signal, () => {
        killFixtureProcesses([...registered.values()]);
        process.kill(process.pid, signal);
      });
  }
  return captured;
}

/**
 * SIGKILL each captured fixture process that is still the same process (same
 * PID, group and start time), and the group it leads. A PID that has exited,
 * or now names another process, is left alone. For `finally` blocks that run
 * whether or not the test failed.
 */
export function killFixtureProcesses(fixtures: Iterable<FixtureProcess>): void {
  for (const fixture of fixtures) {
    registered.delete(fixture.pid);
    const current = observe(fixture.pid);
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
