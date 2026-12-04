import { readFile } from "node:fs/promises";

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
 * Node statement that floods `stream` with `chunk` (a JavaScript expression)
 * every millisecond while `release` (a JavaScript condition) holds, for at
 * most `lifetimeMs` and FIXTURE_WRITE_LIMIT_BYTES. On its natural end, or when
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
  const target = "'" + options.exhausted + "'";
  return `{const fs=process.getBuiltinModule('node:fs'),stop=Date.now()+${options.lifetimeMs};let written=0;const end=reason=>{fs.writeFileSync(${target},reason+' '+written);process.exit(0)};process.${options.stream}.on('error',()=>end('stream-closed'));setInterval(()=>{if(Date.now()>=stop||written>=${FIXTURE_WRITE_LIMIT_BYTES})end('bound');if(${options.release}){const bytes=${options.chunk};process.${options.stream}.write(bytes);written+=bytes.length;}},1);}`;
}

const registered = new Set<number>();
let reaperInstalled = false;
/**
 * Remember fixture PIDs so they and the groups they lead are killed when this
 * test process exits or is terminated by SIGTERM, SIGINT or SIGHUP before the
 * test's own cleanup ran. SIGKILL of the test process cannot be intercepted;
 * the fixtures' own lifetimes bound that case.
 */
export function registerFixtureProcesses(
  pids: Iterable<number | undefined>,
): void {
  for (const pid of pids)
    if (pid !== undefined && Number.isSafeInteger(pid) && pid > 1)
      registered.add(pid);
  if (reaperInstalled) return;
  reaperInstalled = true;
  process.once("exit", () => killFixtureProcesses([...registered]));
  for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"] as const)
    process.once(signal, () => {
      killFixtureProcesses([...registered]);
      process.kill(process.pid, signal);
    });
}

/**
 * SIGKILL each fixture process and the group it leads, for `finally` blocks
 * that run whether or not the test failed. Absent processes are skipped; the
 * PIDs come from the test's own witnesses, observed alive in this test.
 */
export function killFixtureProcesses(pids: Iterable<number | undefined>): void {
  for (const pid of pids) {
    if (pid === undefined || !Number.isSafeInteger(pid) || pid <= 1) continue;
    registered.delete(pid);
    if (pid === process.pid) continue;
    for (const target of process.platform === "win32" ? [pid] : [-pid, pid]) {
      try {
        process.kill(target, "SIGKILL");
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        if (code !== "ESRCH" && code !== "EPERM") throw error;
      }
    }
  }
}

/** PID a fixture published as the whole contents of `file`, if any. */
export async function readFixturePid(
  file: string,
): Promise<number | undefined> {
  try {
    const pid = Number((await readFile(file, "utf8")).trim());
    return Number.isSafeInteger(pid) && pid > 1 ? pid : undefined;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return undefined;
    throw error;
  }
}
