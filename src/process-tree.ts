import { spawnSync } from "node:child_process";
import { readFile, readdir } from "node:fs/promises";
export interface ProcessIdentity {
  pid: number;
  parent: number;
  group: number;
  identity: string;
  state?: "running" | "stopped" | "exited";
}
export function ownedDescendants(rows: ProcessIdentity[], root: number) {
  if (
    !Number.isSafeInteger(root) ||
    root <= 1 ||
    rows.length > 65536 ||
    new Set(rows.map((r) => r.pid)).size !== rows.length
  )
    throw Error("Process tree snapshot invalid");
  const owned = new Map<number, { process: ProcessIdentity; depth: number }>();
  for (const row of rows)
    if (row.pid === root || row.group === root)
      owned.set(row.pid, { process: row, depth: 0 });
  for (let round = 0; round < 64; round++) {
    let changed = false;
    for (const row of rows)
      if (!owned.has(row.pid) && owned.has(row.parent)) {
        const depth = owned.get(row.parent)!.depth + 1;
        if (depth > 64) throw Error("Process tree depth exceeds bound");
        owned.set(row.pid, { process: row, depth });
        changed = true;
      }
    if (!changed) {
      // Group membership finds orphaned members; ancestry supplies actual ordering.
      for (const item of owned.values()) {
        let parent = item.process.parent;
        item.depth = 0;
        while (owned.has(parent)) {
          item.depth++;
          if (item.depth > 64) throw Error("Process tree depth exceeds bound");
          parent = owned.get(parent)!.process.parent;
        }
      }
      return [...owned.values()]
        .filter((r) => r.process.pid !== root)
        .sort((a, b) => b.depth - a.depth);
    }
  }
  throw Error("Process tree depth exceeds bound");
}
export function linuxProcessIdentity(
  pid: number,
  text: string,
): ProcessIdentity {
  const end = text.lastIndexOf(") "),
    fields = text
      .slice(end + 2)
      .trim()
      .split(/\s+/);
  // Linux do_task_stat initializes ppid=0, pgid=-1 and sid=-1 when an
  // already-dead task no longer has a lockable sighand. Retain that exited
  // identity instead of invalidating snapshots because an unrelated task died.
  // This sentinel never proves ownership of a live process or physical reaping.
  const deadWithoutGroup =
    /^[ZX]$/.test(fields[0]!) &&
    fields[1] === "0" &&
    fields[2] === "-1" &&
    fields[3] === "-1";
  if (
    text.length > 4096 ||
    !text.startsWith(pid + " (") ||
    end < 0 ||
    fields.length < 20 ||
    !/^[A-Za-z]$/.test(fields[0]!) ||
    !/^[0-9]+$/.test(fields[1]!) ||
    (!/^[0-9]+$/.test(fields[2]!) && !deadWithoutGroup) ||
    !/^[0-9]+$/.test(fields[19]!)
  )
    throw Error("Process identity invalid");
  return {
    pid,
    parent: Number(fields[1]),
    group: Number(fields[2]),
    identity: fields[19]!,
    state: /^[Tt]$/.test(fields[0]!)
      ? "stopped"
      : /^[ZX]$/.test(fields[0]!)
        ? "exited"
        : "running",
  };
}
export async function processSnapshot(
  pid?: number | readonly number[],
  timeoutMs = 1000,
): Promise<ProcessIdentity[]> {
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 1000)
    throw Error("Process snapshot observation limit invalid");
  const observationStarted = performance.now();
  let selected: readonly number[] | undefined;
  if (pid !== undefined) {
    if (typeof pid === "number") selected = [pid];
    else if (Array.isArray(pid)) selected = pid.slice();
    else throw Error("Process snapshot selection invalid");
    if (
      selected.length === 0 ||
      selected.length > 65536 ||
      new Set(selected).size !== selected.length ||
      selected.some(
        (value) =>
          !Number.isSafeInteger(value) || value < 1 || value > 999999999,
      )
    )
      throw Error("Process snapshot selection invalid");
    // Keep ps arguments finite without enumerating unrelated identities. Only
    // frozen, already-discovered families use this selected observation path.
    if (selected.length > 128) {
      const rows: ProcessIdentity[] = [];
      for (let offset = 0; offset < selected.length; offset += 128) {
        const remaining =
          process.platform === "darwin"
            ? Math.floor(timeoutMs - (performance.now() - observationStarted))
            : timeoutMs;
        if (remaining < 1)
          throw Error("Process snapshot observation limit exhausted");
        rows.push(
          ...(await processSnapshot(
            selected.slice(offset, offset + 128),
            remaining,
          )),
        );
      }
      return rows;
    }
  }
  if (process.platform === "linux") {
    const ids =
      selected === undefined
        ? (await readdir("/proc")).filter((p) => /^[1-9][0-9]{0,8}$/.test(p))
        : selected.map(String);
    if (ids.length > 65536) throw Error("Process snapshot exceeds bound");
    const rows: ProcessIdentity[] = [];
    // Batch reads; processes can exit during collection. No command lines or environments are read.
    for (let i = 0; i < ids.length; i += 64) {
      const batch = await Promise.all(
        ids.slice(i, i + 64).map(async (id) => {
          try {
            return linuxProcessIdentity(
              Number(id),
              await readFile("/proc/" + id + "/stat", "utf8"),
            );
          } catch (error) {
            if (
              ["ENOENT", "ESRCH", "EACCES", "EPERM"].includes(
                (error as NodeJS.ErrnoException).code ?? "",
              )
            )
              return undefined;
            throw error;
          }
        }),
      );
      rows.push(...batch.filter((r) => r !== undefined));
    }
    return rows;
  }
  if (process.platform !== "darwin")
    throw Error("Process snapshot platform unsupported");
  const result = spawnSync(
    "/bin/ps",
    selected === undefined
      ? ["-axo", "pid=,ppid=,pgid=,stat=,lstart="]
      : ["-p", selected.join(","), "-o", "pid=,ppid=,pgid=,stat=,lstart="],
    {
      encoding: "utf8",
      maxBuffer: 2 * 1024 * 1024,
      timeout: timeoutMs,
      env: { PATH: "/usr/bin:/bin", LC_ALL: "C" },
    },
  );
  if (
    selected !== undefined &&
    result.status === 1 &&
    !result.error &&
    !result.signal &&
    !result.stdout.trim() &&
    !result.stderr.trim()
  )
    return [];
  if (
    result.status !== 0 ||
    result.error ||
    result.signal ||
    result.stderr.trim()
  )
    throw new Error("Process snapshot unavailable", { cause: result.error });
  const rows = darwinProcessIdentities(result.stdout).filter(
    (row) => row.pid !== result.pid,
  );
  if (
    selected !== undefined &&
    (new Set(rows.map((row) => row.pid)).size !== rows.length ||
      rows.some((row) => !selected.includes(row.pid)) ||
      (typeof pid === "number" && (rows.length !== 1 || rows[0]!.pid !== pid)))
  )
    throw Error("Process snapshot selection invalid");
  return rows;
}
/** Unknown Darwin status is never evidence of quiescence. */
export function darwinProcessIdentities(text: string): ProcessIdentity[] {
  if (!text.trim()) throw Error("Process snapshot is empty");
  const rows = text
    .trim()
    .split("\n")
    .map((line) => {
      const match =
        /^\s*([0-9]+)\s+([0-9]+)\s+([0-9]+)\s+([A-Za-z?][A-Za-z0-9+<>?-]{0,15})\s+(.+)$/.exec(
          line,
        );
      if (!match) throw Error("Process snapshot malformed");
      return {
        pid: Number(match[1]),
        parent: Number(match[2]),
        group: Number(match[3]),
        identity: match[5]!.trim(),
        state: match[4]!.startsWith("T")
          ? ("stopped" as const)
          : match[4]!.startsWith("Z")
            ? ("exited" as const)
            : ("running" as const),
      };
    });
  if (rows.length > 65536) throw Error("Process snapshot exceeds bound");
  return rows;
}
interface StopDescendantIo {
  snapshot(
    pids?: readonly number[],
    timeoutMs?: number,
  ): Promise<ProcessIdentity[]>;
  stop(pid: number): void;
  kill(pid: number): void;
  exists(pid: number): boolean;
  now(): number;
  wait(ms: number): Promise<void>;
}
const nativeControl: StopDescendantIo = {
  snapshot: processSnapshot,
  stop: (pid) => {
    process.kill(pid, "SIGSTOP");
  },
  kill: (pid) => {
    process.kill(pid, "SIGKILL");
  },
  exists: (pid) => {
    try {
      process.kill(pid, 0);
      return true;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ESRCH") return false;
      throw error;
    }
  },
  now: () => performance.now(),
  wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
};
/** Quiesce the observed family before any child can trigger replacement work.
 * Signal deepest children before their stopped parents, then confirm every observed
 * identity disappeared. Stopped parents cannot reap children, so reaping is checked
 * after the family and root are terminated. One deadline bounds the entire cleanup:
 * two seconds unless the caller grants a longer budget it already owns. Aborting
 * `abort` shortens a longer budget to two seconds from the abort.
 */
export async function stopDescendants(
  root: number,
  io = nativeControl,
  stopRoot?: () => void,
  budgetMs = 2000,
  abort?: AbortSignal,
) {
  if (!Number.isSafeInteger(budgetMs) || budgetMs < 1 || budgetMs > 120_000)
    throw Error("Process cleanup budget invalid");
  let rootStopped = false;
  const finishRoot = () => {
    if (!rootStopped) {
      rootStopped = true;
      stopRoot?.();
    }
  };
  let deadline = io.now() + budgetMs;
  const shorten = () => {
    deadline = Math.min(deadline, io.now() + 2000);
  };
  if (abort?.aborted) shorten();
  else abort?.addEventListener("abort", shorten, { once: true });
  const observed = new Map<
    number,
    { process: ProcessIdentity; depth: number }
  >();
  const signalled = new Set<number>();
  const sameProcess = (
    child: ProcessIdentity,
    current: Map<number, ProcessIdentity>,
  ) => {
    const identity = current.get(child.pid);
    if (!identity) {
      if (io.exists(child.pid))
        throw Error("Process cleanup identity unavailable");
      return false;
    }
    if (identity.identity !== child.identity) return false;
    // Linux can clear parent/group during final task teardown. The held start
    // identity still binds this exited task; final physical reaping is required.
    const exitedWithoutGroup =
      identity.state === "exited" &&
      identity.parent === 0 &&
      identity.group === -1;
    if (identity.group !== child.group && !exitedWithoutGroup)
      throw Error("Process cleanup identity changed group");
    return true;
  };
  const checkDeadline = () => {
    if (io.now() >= deadline) throw Error("Process cleanup deadline exceeded");
  };
  const snapshot = async (
    pids?: readonly number[],
  ): Promise<ProcessIdentity[]> => {
    // Each host read is bounded to one second, so a longer budget admits more
    // reads. The count bound keeps a read that fails fast from spinning.
    const attempts = Math.max(2, Math.ceil(budgetMs / 1000));
    for (let attempt = 0; attempt < attempts; attempt++) {
      checkDeadline();
      const remaining = Math.floor(deadline - io.now());
      if (remaining < 1) throw Error("Process cleanup deadline exceeded");
      try {
        const rows = await io.snapshot(pids, Math.min(1000, remaining));
        checkDeadline();
        // A Darwin read blocks the event loop; yield so a queued abort can
        // shorten the deadline before this observation is used.
        if (abort) {
          await io.wait(0);
          checkDeadline();
        }
        return rows;
      } catch (error) {
        if (
          attempt === attempts - 1 ||
          !(error instanceof Error) ||
          !(error.cause instanceof Error) ||
          (error.cause as NodeJS.ErrnoException).code !== "ETIMEDOUT"
        )
          throw error;
        // A timed-out read proves nothing. Retry only within the same cleanup
        // deadline, and require a complete new identity observation.
        if (abort) await io.wait(0);
        checkDeadline();
      }
    }
    throw Error("Process snapshot unavailable");
  };
  const signal = (pid: number, kind: "stop" | "kill") => {
    try {
      io[kind](pid);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ESRCH") throw error;
    }
  };
  const first = await snapshot().catch((error: unknown) => {
      abort?.removeEventListener("abort", shorten);
      throw error;
    }),
    initialRoot = first.find((p) => p.pid === root);
  let rows = first;
  try {
    // A parent can fork between the initial snapshot and its SIGSTOP. Capture again
    // until every discovered identity is observed stopped or already exited.
    for (;;) {
      checkDeadline();
      const current = new Map(rows.map((p) => [p.pid, p]));
      if (
        initialRoot &&
        current.get(root) &&
        current.get(root)!.identity !== initialRoot.identity
      )
        throw Error("Process cleanup root identity changed");
      const selected = ownedDescendants(rows, root);
      let added = false;
      for (const entry of selected) {
        if (!observed.has(entry.process.pid)) {
          observed.set(entry.process.pid, entry);
          added = true;
        }
      }
      let pending = false;
      for (const child of [...observed.values()].sort(
        (a, b) => a.depth - b.depth,
      )) {
        if (!sameProcess(child.process, current)) continue;
        const state = current.get(child.process.pid)!.state;
        if (state !== "stopped" && state !== "exited") {
          pending = true;
          signal(child.process.pid, "stop");
        }
      }
      if (!added && !pending) break;
      await io.wait(Math.min(10, deadline - io.now()));
      rows = await snapshot();
    }
    for (const depth of [
      ...new Set([...observed.values()].map((entry) => entry.depth)),
    ].sort((a, b) => b - a)) {
      const children = [...observed.values()].filter(
        (entry) => entry.depth === depth,
      );
      const current = new Map(
        (await snapshot(children.map((entry) => entry.process.pid))).map(
          (p) => [p.pid, p],
        ),
      );
      for (const entry of children) {
        checkDeadline();
        if (!sameProcess(entry.process, current)) continue;
        signal(entry.process.pid, "kill");
        signalled.add(entry.process.pid);
      }
      if (depth <= 1) finishRoot();
      // A stopped parent cannot reap a zombie. Confirm physical exit (or complete
      // disappearance) before signalling the next parent, then require final reaping.
      for (;;) {
        // ESRCH already proves physical disappearance. Only remaining PIDs need
        // a fresh identity/state snapshot; a surviving or reused PID still does.
        const remaining = children.filter((entry) =>
          io.exists(entry.process.pid),
        );
        if (!remaining.length) break;
        const current = new Map(
          (await snapshot(remaining.map((entry) => entry.process.pid))).map(
            (p) => [p.pid, p],
          ),
        );
        if (
          !remaining.some(
            (entry) =>
              sameProcess(entry.process, current) &&
              current.get(entry.process.pid)!.state !== "exited",
          )
        )
          break;
        checkDeadline();
        await io.wait(Math.min(25, deadline - io.now()));
      }
    }
    finishRoot();
    for (;;) {
      const remaining = [...observed.values()].filter((child) =>
        io.exists(child.process.pid),
      );
      if (!remaining.length) break;
      const current = new Map(
        (await snapshot(remaining.map((entry) => entry.process.pid))).map(
          (p) => [p.pid, p],
        ),
      );
      if (!remaining.some((child) => sameProcess(child.process, current)))
        break;
      checkDeadline();
      await io.wait(Math.min(25, deadline - io.now()));
    }
  } catch (error) {
    // An incomplete cleanup must still try to release each safely identified stopped
    // process. Never signal a reused or unreadable identity as a recovery shortcut.
    try {
      const current = new Map(
        (await io.snapshot(undefined, 1000)).map((p) => [p.pid, p]),
      );
      for (const child of observed.values()) {
        try {
          if (
            !signalled.has(child.process.pid) &&
            sameProcess(child.process, current)
          )
            signal(child.process.pid, "kill");
        } catch {
          /* The original cleanup error remains incomplete. */
        }
      }
    } catch {
      /* Unavailable recovery evidence never authorizes a signal. */
    }
    throw error;
  } finally {
    abort?.removeEventListener("abort", shorten);
    finishRoot();
  }
}
