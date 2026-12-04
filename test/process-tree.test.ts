import assert from "node:assert/strict";
import { test } from "node:test";
import { readFile } from "node:fs/promises";
import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";
import path from "node:path";
import { runProcess } from "../src/runner.js";
import { fixture } from "./helpers.js";
import {
  darwinProcessIdentities,
  ownedDescendants,
  type ProcessIdentity,
  processSnapshot,
  stopDescendants,
} from "../src/process-tree.js";

// Native witnesses become visible only after the complete JSON is written.
const nativeWitnessWriter =
  'function publishWitness(filename,value){const pending=filename+".pending";fs.writeFileSync(pending,JSON.stringify(value));fs.renameSync(pending,filename);}';

test("process ownership includes escaped descendants and orphaned group members but excludes sibling tasks", () => {
  const rows = [
    { pid: 41, parent: 10, group: 41, identity: "first" },
    { pid: 42, parent: 41, group: 42, identity: "second" },
    { pid: 43, parent: 42, group: 43, identity: "third" },
    { pid: 44, parent: 1, group: 41, identity: "orphan" },
    { pid: 45, parent: 10, group: 45, identity: "sibling" },
    { pid: 46, parent: 45, group: 46, identity: "sibling-child" },
  ];
  assert.deepEqual(
    ownedDescendants(rows, 41).map((r) => [r.process.pid, r.depth]),
    [
      [43, 2],
      [42, 1],
      [44, 0],
    ],
  );
  assert.deepEqual(
    ownedDescendants([...rows].reverse(), 41).map((r) => [
      r.process.pid,
      r.depth,
    ]),
    [
      [43, 2],
      [42, 1],
      [44, 0],
    ],
  );
  // Membership in the original group does not erase parent/child ordering.
  assert.deepEqual(
    ownedDescendants(
      [
        { pid: 41, parent: 10, group: 41, identity: "root" },
        { pid: 42, parent: 41, group: 41, identity: "waiting-parent" },
        { pid: 43, parent: 42, group: 41, identity: "child" },
      ],
      41,
    ).map((r) => [r.process.pid, r.depth]),
    [
      [43, 2],
      [42, 1],
    ],
  );
  assert.throws(() => ownedDescendants([...rows, rows[0]!], 41));
  assert.throws(() => ownedDescendants(rows, 1));
});

test(
  "native POSIX cancellation kills a detached descendant before its waiting parent and leaves no owned process",
  { skip: process.platform === "win32" },
  async (t) => {
    const cleanupErrors: string[] = [];
    t.after(() =>
      assert.deepEqual(cleanupErrors, [], "Owned helper cleanup failed"),
    );
    const root = await fixture(t, {}),
      marker = path.join(root, "started.json"),
      controller = new AbortController();
    const body =
      'const fs=require("node:fs"),cp=require("node:child_process");' +
      nativeWitnessWriter +
      'const child=cp.spawn(process.execPath,["-e","setTimeout(()=>process.exit(0),120000)"],{detached:true,stdio:"ignore"});child.on("spawn",()=>publishWitness(process.argv[1],{parent:process.pid,child:child.pid}));setTimeout(()=>process.exit(0),120000);';
    const running = runProcess(
      root,
      { executable: process.execPath, args: ["-e", body, marker], cwd: "." },
      { timeoutMs: 5000, signal: controller.signal },
    );
    let record: { parent: number; child: number } | undefined;
    try {
      const deadline = Date.now() + 3000;
      while (Date.now() < deadline) {
        try {
          record = JSON.parse(await readFile(marker, "utf8"));
          break;
        } catch (error) {
          if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
        }
        await new Promise((resolve) => setTimeout(resolve, 10));
      }
      assert.ok(record, "Detached helper actually started");
      controller.abort();
      const result = await running;
      assert.equal(result.cancelled, true);
      assert.equal(result.errorCode, undefined);
      for (const pid of [record.parent, record.child]) {
        let alive = true;
        for (let attempt = 0; attempt < 100; attempt++) {
          try {
            process.kill(pid, 0);
          } catch (error) {
            if ((error as NodeJS.ErrnoException).code === "ESRCH") {
              alive = false;
              break;
            }
            throw error;
          }
          await new Promise((resolve) => setTimeout(resolve, 10));
        }
        assert.equal(alive, false, "Owned native PID still alive: " + pid);
      }
    } finally {
      controller.abort();
      await running;
      if (record)
        for (const pid of [record.child, record.parent]) {
          try {
            process.kill(pid, "SIGKILL");
          } catch (error) {
            if ((error as NodeJS.ErrnoException).code !== "ESRCH")
              cleanupErrors.push(
                (error as NodeJS.ErrnoException).code ?? "UNKNOWN",
              );
          }
        }
    }
  },
);

test("POSIX cleanup quiesces parents before children, signals children first, and waits for all identities to disappear without touching siblings", async () => {
  const root = { pid: 41, parent: 10, group: 41, identity: "root" };
  const parent = {
    pid: 42,
    parent: 41,
    group: 42,
    identity: "parent",
    state: "running" as "running" | "stopped" | "exited",
  };
  const child = {
    pid: 43,
    parent: 42,
    group: 43,
    identity: "child",
    state: "running" as "running" | "stopped" | "exited",
  };
  const sibling = { pid: 44, parent: 10, group: 44, identity: "unrelated" };
  const rows = new Map([root, parent, child, sibling].map((p) => [p.pid, p]));
  const events: string[] = [];
  const remaining = new Map<number, number>();
  let elapsed = 0;
  await stopDescendants(41, {
    snapshot: async () => {
      for (const [pid, rounds] of remaining) {
        if (rounds === 0) {
          rows.delete(pid);
          remaining.delete(pid);
        } else remaining.set(pid, rounds - 1);
      }
      return [...rows.values()];
    },
    exists: (pid) => rows.has(pid),
    stop: (pid) => {
      assert.notEqual(pid, sibling.pid);
      events.push("stop-" + pid);
      (rows.get(pid)! as typeof parent).state = "stopped";
    },
    kill: (pid) => {
      assert.equal(
        parent.state,
        "stopped",
        "A waiting parent cannot start replacement work",
      );
      if (pid === child.pid) {
        assert.equal(child.state, "stopped");
        child.state = "exited";
      }
      if (pid === parent.pid)
        assert.ok(
          remaining.has(child.pid),
          "Child signal precedes the parent signal",
        );
      events.push("kill-" + pid);
      remaining.set(pid, 2);
    },
    now: () => elapsed,
    wait: async (ms) => {
      elapsed += ms;
    },
  });
  assert.deepEqual(events, ["stop-42", "stop-43", "kill-43", "kill-42"]);
  assert.deepEqual([...rows.keys()], [41, 44]);
  assert.ok(
    elapsed > 25,
    "Signal delivery alone cannot confirm either descendant's exit",
  );
  for (const reaps of [true, false]) {
    const exited = {
      pid: 52,
      parent: 51,
      group: 52,
      identity: "unreaped-child",
      state: "stopped" as "stopped" | "exited",
    };
    const rows = new Map([exited].map((p) => [p.pid, p]));
    let elapsed = 0,
      signalled = false,
      rootStopped = false;
    const running = stopDescendants(
      51,
      {
        snapshot: async () => {
          if (reaps && rootStopped && elapsed >= 50) rows.delete(exited.pid);
          return [
            { pid: 51, parent: 10, group: 51, identity: "root" },
            ...rows.values(),
          ];
        },
        exists: (pid) => rows.has(pid),
        stop: () => assert.fail("The child was already observed stopped"),
        kill: (pid) => {
          assert.equal(pid, exited.pid);
          assert.equal(signalled, false);
          signalled = true;
          exited.state = "exited";
        },
        now: () => elapsed,
        wait: async (ms) => {
          elapsed += ms;
        },
      },
      () => {
        rootStopped = true;
      },
    );
    if (reaps) {
      await running;
      assert.equal(rows.size, 0);
    } else {
      await assert.rejects(running, /cleanup deadline/);
      assert.equal(rows.size, 1);
    }
    assert.equal(signalled, true);
    assert.equal(rootStopped, true);
    assert.ok(
      elapsed <= 2000,
      "An exited but unreaped process still shares the cleanup deadline",
    );
  }
});

test("POSIX cleanup confirms every observed descendant disappeared before killing its waiting parent and never touches unrelated siblings", async () => {
  const root = { pid: 41, parent: 10, group: 41, identity: "root" };
  const parent = {
    pid: 42,
    parent: 41,
    group: 42,
    identity: "parent",
    state: "running" as "running" | "stopped",
  };
  const child = {
    pid: 43,
    parent: 42,
    group: 43,
    identity: "child",
    state: "running" as "running" | "stopped",
  };
  const sibling = { pid: 44, parent: 10, group: 44, identity: "unrelated" };
  const rows = new Map([root, parent, child, sibling].map((p) => [p.pid, p]));
  const killed: number[] = [];
  const remaining = new Map<number, number>();
  let elapsed = 0;
  await stopDescendants(41, {
    snapshot: async () => {
      for (const [pid, rounds] of remaining) {
        if (rounds === 0) {
          rows.delete(pid);
          remaining.delete(pid);
        } else remaining.set(pid, rounds - 1);
      }
      return [...rows.values()];
    },
    exists: (pid) => rows.has(pid),
    stop: (pid) => {
      (rows.get(pid)! as typeof parent).state = "stopped";
    },
    kill: (pid) => {
      if (pid === parent.pid)
        assert.equal(
          rows.has(child.pid),
          false,
          "waiting parent must remain until its child exited",
        );
      killed.push(pid);
      remaining.set(pid, 2);
    },
    now: () => elapsed,
    wait: async (ms) => {
      elapsed += ms;
    },
  });
  assert.deepEqual(killed, [43, 42]);
  assert.deepEqual([...rows.keys()], [41, 44]);
  assert.ok(
    elapsed > 25,
    "signal delivery alone cannot confirm either descendant's exit",
  );
});

test("POSIX cleanup refuses surviving unreadable or changed-group identities and preserves reused PIDs instead of inventing completion", async () => {
  const root = { pid: 41, parent: 10, group: 41, identity: "root" };
  const child = { pid: 42, parent: 41, group: 42, identity: "child" };
  for (const state of [
    "survives",
    "unreadable",
    "changed-group",
    "reused",
    "reused-after-signal",
  ] as const) {
    let snapshots = 0,
      elapsed = 0,
      stopped = false;
    const killed: number[] = [];
    const control = {
      snapshot: async () => {
        snapshots++;
        if (snapshots === 1) return [root, child];
        if (state === "unreadable") return [root];
        if (state === "changed-group") return [root, { ...child, group: 90 }];
        if (
          state === "reused" ||
          (state === "reused-after-signal" && killed.length)
        )
          return [root, { ...child, identity: "unrelated-new-process" }];
        return [
          root,
          {
            ...child,
            state: stopped ? ("stopped" as const) : ("running" as const),
          },
        ];
      },
      stop: (pid: number) => {
        assert.equal(pid, child.pid);
        stopped = true;
      },
      exists: () => true,
      kill: (pid: number) => {
        killed.push(pid);
      },
      now: () => elapsed,
      wait: async (ms: number) => {
        elapsed += ms;
      },
    };
    if (state === "reused" || state === "reused-after-signal") {
      await assert.doesNotReject(stopDescendants(41, control));
      assert.deepEqual(killed, state === "reused" ? [] : [42]);
    } else {
      await assert.rejects(stopDescendants(41, control), /Process cleanup/);
      assert.deepEqual(killed, state === "survives" ? [42] : []);
    }
    assert.ok(elapsed <= 2000, "all depths share the cleanup bound");
  }
});

test("POSIX cleanup stops a quiesced root after direct children are signalled and before requiring their reaping", async () => {
  const root = { pid: 41, parent: 10, group: 41, identity: "root" },
    child = { pid: 42, parent: 41, group: 42, identity: "child" };
  const rows = new Map([root, child].map((p) => [p.pid, p]));
  const events: string[] = [];
  let signalled = false,
    stopped = false;
  await stopDescendants(
    41,
    {
      snapshot: async () =>
        [...rows.values()].map((p) =>
          p.pid === child.pid
            ? {
                ...p,
                state: stopped ? ("stopped" as const) : ("running" as const),
              }
            : p,
        ),
      stop: (pid) => {
        assert.equal(pid, child.pid);
        stopped = true;
      },
      kill: (pid) => {
        assert.equal(stopped, true);
        assert.equal(pid, 42);
        signalled = true;
        events.push("child-signalled");
      },
      exists: (pid) => rows.has(pid),
      now: () => 0,
      wait: async () => {
        assert.equal(
          rows.has(root.pid),
          true,
          "No reaping wait after root termination",
        );
        assert.equal(
          signalled,
          false,
          "Release the stopped root before waiting to reap signalled direct children",
        );
      },
    },
    () => {
      assert.equal(signalled, true);
      events.push("root-stopped");
      rows.delete(41);
      rows.delete(42);
    },
  );
  assert.deepEqual(events, ["child-signalled", "root-stopped"]);
  let noChildrenStopped = 0;
  await stopDescendants(
    41,
    {
      snapshot: async () => [root],
      stop: () => assert.fail("No descendant"),
      kill: () => assert.fail("No descendant"),
      exists: () => false,
      now: () => 0,
      wait: async () => assert.fail("No waiting"),
    },
    () => {
      noChildrenStopped++;
    },
  );
  assert.equal(noChildrenStopped, 1);
});

test(
  "native POSIX cancellation prevents a detached waiting parent from replacing its killed child",
  { skip: process.platform === "win32" },
  async (t) => {
    const cleanupErrors: string[] = [];
    t.after(() =>
      assert.deepEqual(
        cleanupErrors,
        [],
        "Owned replacement helper cleanup failed",
      ),
    );
    for (let iteration = 0; iteration < 3; iteration++) {
      const root = await fixture(t, {}),
        ready = path.join(root, "ready.json"),
        replaced = path.join(root, "replacement.json"),
        started = path.join(root, "root.json"),
        controller = new AbortController();
      const middle =
        'const fs=require("node:fs"),cp=require("node:child_process");' +
        nativeWitnessWriter +
        'const leaf=cp.spawn(process.execPath,["-e","setTimeout(()=>process.exit(0),120000)"],{detached:true,stdio:"ignore"});leaf.on("spawn",()=>publishWitness(process.argv[1],{middle:process.pid,leaf:leaf.pid}));leaf.on("exit",()=>{const replacement=cp.spawn(process.execPath,["-e","setTimeout(()=>process.exit(0),120000)"],{detached:true,stdio:"ignore"});replacement.on("spawn",()=>publishWitness(process.argv[2],{replacement:replacement.pid}));});setTimeout(()=>process.exit(0),120000);';
      const outer =
        'const fs=require("node:fs"),cp=require("node:child_process");' +
        nativeWitnessWriter +
        'cp.spawn(process.execPath,["-e",process.argv[1],process.argv[2],process.argv[3]],{detached:true,stdio:"ignore"});publishWitness(process.argv[4],{root:process.pid});setTimeout(()=>process.exit(0),120000);';
      const running = runProcess(
        root,
        {
          executable: process.execPath,
          args: ["-e", outer, middle, ready, replaced, started],
          cwd: ".",
        },
        { timeoutMs: 10000, signal: controller.signal },
      );
      const owned = new Map<
        number,
        Awaited<ReturnType<typeof processSnapshot>>[number]
      >();
      const witness = async (
        filename: string,
      ): Promise<Record<string, number>> => {
        for (let count = 0; count < 500; count++) {
          try {
            return JSON.parse(await readFile(filename, "utf8"));
          } catch (error) {
            if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
          }
          await delay(10);
        }
        assert.fail("Native process witness was not reached");
      };
      try {
        const initial = {
          ...(await witness(started)),
          ...(await witness(ready)),
        };
        for (const row of await processSnapshot())
          if (Object.values(initial).includes(row.pid)) owned.set(row.pid, row);
        assert.equal(
          owned.size,
          3,
          "All three actual family members are alive before cancellation",
        );
        controller.abort();
        const stopped = await running;
        assert.equal(stopped.cancelled, true);
        assert.equal(stopped.errorCode, undefined);
        await delay(50);
        let replacement: number | undefined;
        try {
          replacement = JSON.parse(
            await readFile(replaced, "utf8"),
          ).replacement;
        } catch (error) {
          if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
        }
        const after = new Map(
          (await processSnapshot()).map((row) => [row.pid, row]),
        );
        if (replacement !== undefined && after.has(replacement))
          owned.set(replacement, after.get(replacement)!);
        assert.equal(
          replacement,
          undefined,
          "A waiting descendant must not spawn new work during cleanup",
        );
        for (const observed of owned.values())
          assert.notEqual(
            after.get(observed.pid)?.identity,
            observed.identity,
            "An observed native family member survived cleanup",
          );
      } finally {
        controller.abort();
        await running;
        const after = new Map(
          (await processSnapshot()).map((row) => [row.pid, row]),
        );
        for (const before of owned.values())
          if (after.get(before.pid)?.identity === before.identity)
            try {
              process.kill(before.pid, "SIGKILL");
            } catch (error) {
              if ((error as NodeJS.ErrnoException).code !== "ESRCH")
                cleanupErrors.push(
                  (error as NodeJS.ErrnoException).code ?? "UNKNOWN",
                );
            }
      }
    }
  },
);

test("POSIX cleanup captures a child forked before its parent's stop acknowledgement and never accepts an unacknowledged stop", async () => {
  for (const acknowledges of [true, false]) {
    const root = { pid: 41, parent: 10, group: 41, identity: "root" },
      parent = {
        pid: 42,
        parent: 41,
        group: 42,
        identity: "parent",
        state: "running" as "running" | "stopped",
      },
      lateChild = {
        pid: 43,
        parent: 42,
        group: 43,
        identity: "late-child",
        state: "running" as "running" | "stopped",
      };
    const rows = new Map([root, parent].map((p) => [p.pid, p]));
    const killed: number[] = [],
      stopped: number[] = [];
    let elapsed = 0;
    const running = stopDescendants(41, {
      snapshot: async () => [...rows.values()],
      exists: (pid) => rows.has(pid),
      stop: (pid) => {
        stopped.push(pid);
        if (pid === parent.pid) rows.set(lateChild.pid, lateChild);
        if (acknowledges) (rows.get(pid)! as typeof parent).state = "stopped";
      },
      kill: (pid) => {
        killed.push(pid);
        rows.delete(pid);
      },
      now: () => elapsed,
      wait: async (ms) => {
        elapsed += ms;
      },
    });
    if (acknowledges) {
      await running;
      assert.deepEqual(stopped, [42, 43]);
      assert.deepEqual(killed, [43, 42]);
    } else {
      await assert.rejects(running, /cleanup deadline/);
      assert.ok(elapsed <= 2000);
      assert.ok(stopped.includes(43));
    }
    assert.deepEqual(
      [...rows.keys()],
      [41],
      "Recovery also releases safely identified family members after an incomplete stop",
    );
  }
});

test("Darwin process status parser retains unknown status without inventing quiescence and canonicalises physical start identities", () => {
  const rows = darwinProcessIdentities(
    "42 41 42 ? Mon Jan 5 12:00:00 2026    \n43 42 43 T Mon Jan 5 12:00:00 2026\n44 41 44 Z+ Mon Jan 5 12:00:00 2026\n45 41 45 ST Mon Jan 5 12:00:00 2026\n",
  );
  assert.deepEqual(
    rows.map((p) => p.state),
    ["running", "stopped", "exited", "running"],
  );
  assert.equal(
    rows[0]!.identity,
    rows[1]!.identity,
    "ps column padding is not part of the start identity",
  );
  for (const bad of [
    "",
    "42 41 42 T",
    "42 invalid 42 T Mon Jan 5 12:00:00 2026",
  ])
    assert.throws(() => darwinProcessIdentities(bad), /snapshot/);
});

test("Linux procfs teardown sentinel retains only exited identities without breaking unrelated owned families", async () => {
  const { linuxProcessIdentity, ownedDescendants } =
    await import("../src/process-tree.js");
  function stat({
    pid = 730,
    state = "X",
    parent = "0",
    group = "-1",
    session = "-1",
    start = "123456",
  } = {}) {
    const fields = [
      state,
      parent,
      group,
      session,
      ...Array(15).fill("0"),
      start,
    ];
    return `${pid} (original name ) with delimiters) ${fields.join(" ")}\n`;
  }
  for (const state of ["X", "Z"]) {
    const identity = linuxProcessIdentity(730, stat({ state }));
    assert.deepEqual(identity, {
      pid: 730,
      parent: 0,
      group: -1,
      identity: "123456",
      state: "exited",
    });
    assert.deepEqual(
      ownedDescendants(
        [
          identity,
          { pid: 800, parent: 1, group: 800, identity: "10", state: "running" },
          {
            pid: 801,
            parent: 800,
            group: 800,
            identity: "11",
            state: "running",
          },
        ],
        800,
      ).map((row) => row.process.pid),
      [801],
    );
  }
  assert.deepEqual(
    linuxProcessIdentity(
      730,
      stat({ state: "S", parent: "42", group: "42", session: "42" }),
    ),
    { pid: 730, parent: 42, group: 42, identity: "123456", state: "running" },
  );
  for (const input of [
    stat({ state: "R" }),
    stat({ state: "T" }),
    stat({ state: "?" }),
    stat({ group: "-2" }),
    stat({ group: "-01" }),
    stat({ parent: "1" }),
    stat({ session: "42" }),
    stat({ start: "invalid" }),
    stat({ pid: 731 }),
    "730 (original) X 0 -1 -1",
    "",
    "x".repeat(4097),
  ])
    assert.throws(
      () => linuxProcessIdentity(730, input),
      /Process identity invalid/,
    );
});

test("POSIX cleanup does not enumerate unrelated processes after every observed PID is physically absent", async () => {
  for (const withChild of [false, true]) {
    const root = { pid: 41, parent: 10, group: 41, identity: "root" },
      child = {
        pid: 42,
        parent: 41,
        group: 42,
        identity: "child",
        state: "stopped" as const,
      };
    let snapshots = 0;
    const rows = new Map(
      (withChild ? [root, child] : [root]).map((row) => [row.pid, row]),
    );
    const killed: number[] = [];
    await stopDescendants(41, {
      snapshot: async () => {
        snapshots++;
        if (snapshots > (withChild ? 3 : 1))
          throw Error(
            "Unrelated process enumeration unavailable after physical reaping",
          );
        return [...rows.values()];
      },
      exists: (pid) => rows.has(pid),
      stop: () => assert.fail("The observed child is already stopped"),
      kill: (pid) => {
        assert.equal(pid, child.pid);
        killed.push(pid);
        rows.delete(pid);
      },
      now: () => 0,
      wait: async (ms) => assert.equal(ms, 10),
    });
    assert.deepEqual(killed, withChild ? [child.pid] : []);
    assert.equal(rows.has(child.pid), false);
    assert.equal(snapshots, withChild ? 3 : 1);
  }
});

test(
  "native POSIX targeted snapshots retain only their exact PID and preserve global snapshot failure",
  { skip: process.platform === "win32" },
  () => {
    const module = new URL("../src/process-tree.js", import.meta.url).href;
    const program = `
      import assert from 'node:assert/strict';
      import cp from 'node:child_process';
      import {syncBuiltinESMExports} from 'node:module';
      const original = cp.spawnSync;
      let globalCalls = 0;
      if (process.platform === 'darwin') {
        cp.spawnSync = (executable, args, options) => {
          if (executable === '/bin/ps' && args[0] === '-axo') {
            globalCalls++;
            return {status:null,signal:'SIGTERM',error:Object.assign(Error('observed global snapshot timeout'),{code:'ETIMEDOUT'}),stdout:'',stderr:'',pid:0};
          }
          if (executable === '/bin/ps' && args[0] === '-p') {
            const selected = Number(args[1]);
            const row = selected+' '+process.ppid+' '+process.pid+' S Mon Jan 5 12:00:00 2026';
            const clean = {status:0,signal:null,error:undefined,stdout:row,stderr:'',pid:0};
            switch (selected) {
              case 999999999:return {...clean,status:1,stdout:''};
              case 999999998:return {...clean,status:1,stdout:'',error:Error('unreadable')};
              case 999999997:return {...clean,status:1,stdout:'',signal:'SIGTERM'};
              case 999999996:return {...clean,status:1,stdout:'',stderr:'unavailable'};
              case 999999995:return {...clean,status:2};
              case 999999994:return {...clean,stdout:row.replace(String(selected),String(process.pid))};
              case 999999993:return {...clean,stdout:row+String.fromCharCode(10)+row};
              case 999999992:return {...clean,error:Error('unreadable')};
              case 999999991:return {...clean,signal:'SIGTERM'};
              case 999999990:return {...clean,stderr:'unavailable'};
              case 999999989:return {...clean,status:2,stdout:''};
            }
          }
          return original(executable,args,options);
        };
        syncBuiltinESMExports();
      }
      const {processSnapshot} = await import(${JSON.stringify(module)});
      const rows = await processSnapshot(process.pid);
      assert.equal(rows.length, 1);
      assert.equal(rows[0].pid, process.pid);
      assert.equal(rows[0].parent, process.ppid);
      assert.ok(Number.isSafeInteger(rows[0].group) && rows[0].group > 0);
      assert.ok(rows[0].identity.length > 0);
      for (const invalid of [0,-1,1.5,NaN,Infinity,1000000000,'1',[],{}])
        await assert.rejects(() => processSnapshot(invalid), /selection invalid/);
      if (process.platform === 'darwin') {
        assert.equal(globalCalls,0,'selected identity must not take a global snapshot');
        await assert.rejects(() => processSnapshot(), /snapshot unavailable/);
        assert.equal(globalCalls,1,'global discovery still reports its original failure');
        assert.deepEqual(await processSnapshot(999999999),[],'only a clean missing selection is empty');
        for (const invalid of [999999998,999999997,999999996,999999995,999999994,999999993,999999992,999999991,999999990,999999989])
          await assert.rejects(() => processSnapshot(invalid), /snapshot (?:selection invalid|unavailable)/);
      }
    `;
    const result = spawnSync(
      process.execPath,
      ["--input-type=module", "-e", program],
      {
        encoding: "utf8",
        timeout: 10000,
        maxBuffer: 128 * 1024,
      },
    );
    assert.equal(
      result.error,
      undefined,
      result.error?.message ?? "Snapshot helper must start",
    );
    assert.equal(result.signal, null, result.stderr);
    assert.equal(result.status, 0, result.stderr);
  },
);

test("POSIX cleanup retains full discovery and uses only frozen owned identities during child exit and final reaping", async () => {
  const root = {
    pid: 41,
    parent: 10,
    group: 41,
    identity: "root",
    state: "running" as const,
  };
  const child = {
    pid: 42,
    parent: 41,
    group: 42,
    identity: "owned",
    state: "stopped" as "stopped" | "exited",
  };
  const sibling = {
    pid: 45,
    parent: 10,
    group: 45,
    identity: "unrelated",
    state: "running" as const,
  };
  const selections: (number[] | null)[] = [];
  const killed: number[] = [];
  let discoveries = 0,
    selectedReads = 0,
    alive = true,
    stoppedRoot = 0,
    elapsed = 0;
  await assert.doesNotReject(
    stopDescendants(
      41,
      {
        snapshot: async (pids) => {
          selections.push(pids ? [...pids] : null);
          if (pids === undefined) {
            if (++discoveries > 2)
              throw Error(
                "Unrelated process enumeration after family quiescence",
              );
            return [root, { ...child }, sibling];
          }
          assert.equal(
            discoveries,
            2,
            "Selected observation must follow complete discovery and quiescence",
          );
          assert.deepEqual(pids, [42]);
          if (++selectedReads === 3) {
            alive = false;
            return [];
          }
          return [{ ...child }];
        },
        stop: () => {
          throw Error("Already stopped fixture must not need another stop");
        },
        kill: (pid) => {
          assert.equal(pid, 42);
          killed.push(pid);
          child.state = "exited";
        },
        exists: (pid) => {
          assert.equal(pid, 42);
          return alive;
        },
        now: () => elapsed,
        wait: async (ms) => {
          elapsed += ms;
        },
      },
      () => {
        stoppedRoot++;
      },
    ),
  );
  assert.deepEqual(killed, [42]);
  assert.equal(stoppedRoot, 1);
  assert.equal(alive, false);
  assert.equal(discoveries, 2);
  assert.deepEqual(selections.slice(0, 2), [null, null]);
  assert.ok(
    selections.length > 3,
    "Both exit observation and final reaping must be reached",
  );
  assert.ok(
    selections.slice(2).every((pids) => JSON.stringify(pids) === "[42]"),
  );
});

test("POSIX selected process snapshots reject empty duplicate unsafe and oversized selections before observing processes", async () => {
  for (const pids of [
    [],
    [0],
    [-1],
    [1.5],
    [NaN],
    [Infinity],
    [1000000000],
    [process.pid, process.pid],
    Array.from({ length: 65537 }, (_, index) => index + 1),
  ])
    await assert.rejects(
      processSnapshot(pids),
      /Process snapshot selection invalid/,
    );
});

test(
  "native POSIX selected process snapshots retain both batch boundaries and captured caller selections without unrelated rows",
  { skip: process.platform === "win32", timeout: 30000 },
  async () => {
    const helpers: { child: ChildProcess; closed: Promise<void> }[] = [];
    try {
      // One more live owned helper than a native query batch arms both reads.
      // These fixed OS helpers are tracked before any assertion or observation.
      for (let index = 0; index < 129; index++) {
        const child = spawn("/bin/sleep", ["60"], { stdio: "ignore" });
        const closed = new Promise<void>((resolve) =>
          child.once("close", () => resolve()),
        );
        helpers.push({ child, closed });
        await once(child, "spawn");
      }
      const expected = helpers
        .map(({ child }) => child.pid!)
        .sort((a, b) => a - b);
      assert.equal(new Set(expected).size, 129);
      const requested = [...expected];
      const pending = processSnapshot(requested);
      requested.length = 0;
      const observed = await pending;
      assert.deepEqual(
        observed.map((row) => row.pid).sort((a, b) => a - b),
        expected,
      );
      assert.ok(
        observed.every(
          (row) => row.parent === process.pid && row.identity.length > 0,
        ),
      );
    } finally {
      for (const { child } of helpers)
        if (child.exitCode === null && child.signalCode === null)
          child.kill("SIGKILL");
      let timer: ReturnType<typeof setTimeout> | undefined;
      try {
        await Promise.race([
          Promise.all(helpers.map(({ closed }) => closed)),
          new Promise<never>((_, reject) => {
            timer = setTimeout(
              () => reject(Error("Owned snapshot helpers did not close")),
              5000,
            );
          }),
        ]);
      } finally {
        if (timer) clearTimeout(timer);
      }
    }
  },
);

test("POSIX cleanup recognizes an already-owned Linux teardown sentinel while requiring final reaping", async () => {
  const { linuxProcessIdentity } = await import("../src/process-tree.js");
  type Row = Awaited<ReturnType<typeof processSnapshot>>[number];
  for (const state of ["X", "Z"]) {
    for (const reaps of [true, false]) {
      const root: Row = {
        pid: 41,
        parent: 10,
        group: 41,
        identity: "4100",
        state: "stopped",
      };
      const parent: Row = {
        pid: 42,
        parent: 41,
        group: 42,
        identity: "4200",
        state: "running",
      };
      const child: Row = {
        pid: 43,
        parent: 42,
        group: 43,
        identity: "4300",
        state: "running",
      };
      const sibling: Row = {
        pid: 44,
        parent: 10,
        group: 44,
        identity: "4400",
        state: "running",
      };
      const rows = new Map(
        [root, parent, child, sibling].map((row) => [row.pid, row]),
      );
      const events: string[] = [];
      let elapsed = 0,
        rootStopped = false;
      const running = stopDescendants(
        41,
        {
          snapshot: async (pids) =>
            [...rows.values()]
              .filter((row) => pids === undefined || pids.includes(row.pid))
              .map((row) => ({ ...row })),
          exists: (pid) => rows.has(pid),
          stop: (pid) => {
            events.push("stop-" + pid);
            rows.get(pid)!.state = "stopped";
          },
          kill: (pid) => {
            const held = rows.get(pid)!;
            assert.equal(held.state, "stopped");
            if (pid === parent.pid)
              assert.equal(
                rows.get(child.pid)!.state,
                "exited",
                "The deeper child must physically exit before its parent is terminated",
              );
            events.push("kill-" + pid);
            const fields = [
              state,
              "0",
              "-1",
              "-1",
              ...Array(15).fill("0"),
              held.identity,
            ];
            rows.set(
              pid,
              linuxProcessIdentity(
                pid,
                `${pid} (original) ${fields.join(" ")}\n`,
              ),
            );
          },
          now: () => elapsed,
          wait: async (ms) => {
            elapsed += ms;
            if (rootStopped && reaps && elapsed >= 60) {
              for (const [pid, row] of rows)
                if (row.state === "exited") rows.delete(pid);
            }
          },
        },
        () => {
          assert.equal(rootStopped, false);
          rootStopped = true;
          events.push("root-stopped");
          rows.delete(root.pid);
        },
      );
      if (reaps) {
        await assert.doesNotReject(running);
        assert.deepEqual([...rows.values()], [sibling]);
        assert.equal(
          elapsed,
          60,
          "Exit metadata alone must not replace observed final reaping",
        );
      } else {
        await assert.rejects(running, /Process cleanup deadline exceeded/);
        assert.equal(elapsed, 2000);
        assert.deepEqual([...rows.keys()], [42, 43, 44]);
      }
      assert.deepEqual(events, [
        "stop-42",
        "stop-43",
        "kill-43",
        "kill-42",
        "root-stopped",
      ]);
      assert.deepEqual(rows.get(sibling.pid), sibling);
    }
  }
});

test("POSIX cleanup keeps terminal sentinel matching narrow and never signals a reused identity", async () => {
  type Row = Awaited<ReturnType<typeof processSnapshot>>[number];
  for (const change of [
    { state: "running", parent: 0, group: -1 },
    { state: "stopped", parent: 0, group: -1 },
    { state: "exited", parent: 1, group: -1 },
    { state: "exited", parent: 0, group: -2 },
    { state: "exited", parent: 0, group: 99 },
    { state: "exited", parent: 0, group: -1, identity: "reused" },
  ] as const) {
    const root: Row = {
      pid: 41,
      parent: 10,
      group: 41,
      identity: "4100",
      state: "stopped",
    };
    const child: Row = {
      pid: 42,
      parent: 41,
      group: 42,
      identity: "4200",
      state: "running",
    };
    let snapshots = 0,
      elapsed = 0,
      stops = 0;
    const current = { ...child, ...change };
    const running = stopDescendants(41, {
      snapshot: async () => {
        snapshots++;
        return [root, snapshots === 1 ? child : current];
      },
      exists: () => true,
      stop: (pid) => {
        assert.equal(pid, child.pid);
        stops++;
      },
      kill: () =>
        assert.fail(
          "Changed group and reused identities must not be signalled",
        ),
      now: () => elapsed,
      wait: async (ms) => {
        elapsed += ms;
      },
    });
    if (current.identity === "reused") await running;
    else
      await assert.rejects(running, /Process cleanup identity changed group/);
    assert.equal(stops, 1);
    assert.equal(elapsed, 10);
    assert.deepEqual(current, { ...child, ...change });
  }
});

test("cleanup retries only a transient snapshot timeout with fresh ownership evidence inside the original deadline", async () => {
  for (const failedCall of [1, 2, 3]) {
    const rows = new Map<number, ProcessIdentity>([
      [
        41,
        { pid: 41, parent: 10, group: 41, identity: "owner", state: "stopped" },
      ],
      [
        42,
        { pid: 42, parent: 41, group: 42, identity: "child", state: "running" },
      ],
      [
        44,
        {
          pid: 44,
          parent: 10,
          group: 44,
          identity: "sibling",
          state: "running",
        },
      ],
    ]);
    const events: string[] = [];
    let elapsed = 0,
      calls = 0,
      boundedReads = 0;
    await stopDescendants(
      41,
      {
        snapshot: async (pids?: readonly number[], timeoutMs = 1000) => {
          calls++;
          assert.ok(timeoutMs > 0 && timeoutMs <= 1000);
          assert.ok(
            timeoutMs <= 2000 - elapsed,
            "Every retry and selected read shares the original deadline",
          );
          boundedReads++;
          if (calls === failedCall) {
            elapsed += timeoutMs;
            throw new Error("Process snapshot unavailable", {
              cause: Object.assign(
                new Error("Original transient host query timeout"),
                { code: "ETIMEDOUT" },
              ),
            });
          }
          elapsed += 20;
          return [...rows.values()]
            .filter((row) => pids === undefined || pids.includes(row.pid))
            .map((row) => ({ ...row }));
        },
        stop: (pid) => {
          assert.equal(pid, 42);
          events.push("stop-child");
          rows.get(pid)!.state = "stopped";
        },
        kill: (pid) => {
          assert.equal(pid, 42);
          assert.equal(rows.get(pid)!.identity, "child");
          assert.equal(rows.get(pid)!.state, "stopped");
          events.push("kill-child");
          rows.delete(pid);
        },
        exists: (pid) => rows.has(pid),
        now: () => elapsed,
        wait: async (ms) => {
          elapsed += ms;
        },
      },
      () => events.push("root"),
    );
    assert.deepEqual(events, ["stop-child", "kill-child", "root"]);
    assert.deepEqual([...rows.keys()], [41, 44]);
    assert.equal(
      boundedReads,
      4,
      "The failed read cannot stand in for any fresh ownership observation",
    );
    assert.ok(elapsed < 2000);
  }
});

test("cleanup persistent unavailable or malformed snapshots cannot earn success or authorize descendant signals", async () => {
  const timeout = () =>
    new Error("Process snapshot unavailable", {
      cause: Object.assign(new Error("Original persistent timeout"), {
        code: "ETIMEDOUT",
      }),
    });
  for (const failure of [
    timeout,
    () => new Error("Process snapshot malformed"),
    () =>
      new Error("Process snapshot unavailable", {
        cause: Object.assign(new Error("Original denied query"), {
          code: "EACCES",
        }),
      }),
    () =>
      new Error("Process snapshot unavailable", {
        cause: { code: "ETIMEDOUT" },
      }),
  ]) {
    let elapsed = 0,
      calls = 0;
    const signals: number[] = [];
    const error = failure();
    await assert.rejects(
      stopDescendants(41, {
        snapshot: async (_pids?: readonly number[], timeoutMs = 1000) => {
          calls++;
          assert.ok(timeoutMs <= 2000 - elapsed);
          elapsed += timeoutMs;
          throw error;
        },
        stop: (pid) => signals.push(pid),
        kill: (pid) => signals.push(pid),
        exists: () => true,
        now: () => elapsed,
        wait: async (ms) => {
          elapsed += ms;
        },
      }),
      (actual) =>
        actual === error || /Process cleanup deadline/.test(String(actual)),
    );
    assert.deepEqual(signals, []);
    assert.equal(
      calls,
      failure === timeout ? 2 : 1,
      "Only a genuine transient timeout can be retried",
    );
    assert.ok(elapsed <= 2000, "A retry cannot extend cleanup admission");
  }
});

test("cleanup keeps retrying timed-out host reads within a caller-granted budget and never beyond it", async () => {
  const budget = 7375;
  const timeout = () =>
    new Error("Process snapshot unavailable", {
      cause: Object.assign(new Error("Original loaded host timeout"), {
        code: "ETIMEDOUT",
      }),
    });
  // Four stalled reads exceed the standard two-second cleanup bound.
  for (const stalls of [4, Infinity]) {
    const rows = new Map<number, ProcessIdentity>([
      [41, { pid: 41, parent: 10, group: 41, identity: "owner" }],
      [
        42,
        { pid: 42, parent: 41, group: 41, identity: "child", state: "running" },
      ],
    ]);
    const events: string[] = [];
    let elapsed = 0,
      reads = 0,
      timedOut = 0;
    const cleanup = stopDescendants(
      41,
      {
        snapshot: async (pids?: readonly number[], timeoutMs = 1000) => {
          reads++;
          assert.ok(timeoutMs > 0 && timeoutMs <= 1000);
          assert.ok(
            timeoutMs <= budget - elapsed,
            "Every read stays inside the granted budget",
          );
          if (timedOut < stalls) {
            timedOut++;
            elapsed += timeoutMs;
            throw timeout();
          }
          elapsed += 20;
          return [...rows.values()]
            .filter((row) => pids === undefined || pids.includes(row.pid))
            .map((row) => ({ ...row }));
        },
        stop: (pid) => {
          assert.equal(pid, 42);
          events.push("stop-child");
          rows.get(pid)!.state = "stopped";
        },
        kill: (pid) => {
          assert.equal(pid, 42);
          events.push("kill-child");
          rows.delete(pid);
        },
        exists: (pid) => rows.has(pid),
        now: () => elapsed,
        wait: async (ms) => {
          elapsed += ms;
        },
      },
      () => events.push("root"),
      budget,
    );
    if (stalls === Infinity) {
      await assert.rejects(cleanup, /Process snapshot unavailable/);
      assert.deepEqual(events, [], "An unobserved family is never signalled");
      assert.equal(reads, 8);
      assert.equal(elapsed, budget);
    } else {
      await assert.doesNotReject(cleanup);
      assert.equal(timedOut, 4);
      assert.deepEqual(events, ["stop-child", "kill-child", "root"]);
      assert.deepEqual([...rows.keys()], [41]);
      assert.ok(elapsed > 4000 && elapsed < budget);
    }
  }
  for (const invalid of [0, -1, 1.5, NaN, 120001]) {
    let reads = 0;
    await assert.rejects(
      stopDescendants(
        41,
        {
          snapshot: async () => {
            reads++;
            return [];
          },
          stop: () => assert.fail("No signal"),
          kill: () => assert.fail("No signal"),
          exists: () => false,
          now: () => 0,
          wait: async () => undefined,
        },
        undefined,
        invalid,
      ),
      /Process cleanup budget invalid/,
    );
    assert.equal(reads, 0);
  }
});

test("an aborted caller shortens a granted cleanup budget to two seconds from the abort", async () => {
  for (const abortAtRead of [0, 3]) {
    const controller = new AbortController();
    if (abortAtRead === 0) controller.abort();
    let elapsed = 0,
      reads = 0;
    const signals: number[] = [];
    await assert.rejects(
      stopDescendants(
        41,
        {
          snapshot: async (_pids?: readonly number[], timeoutMs = 1000) => {
            reads++;
            if (reads === abortAtRead) controller.abort();
            elapsed += timeoutMs;
            throw new Error("Process snapshot unavailable", {
              cause: Object.assign(new Error("Original loaded host timeout"), {
                code: "ETIMEDOUT",
              }),
            });
          },
          stop: (pid) => signals.push(pid),
          kill: (pid) => signals.push(pid),
          exists: () => true,
          now: () => elapsed,
          wait: async (ms) => {
            elapsed += ms;
          },
        },
        undefined,
        7375,
        controller.signal,
      ),
      /Process cleanup deadline exceeded/,
    );
    assert.deepEqual(signals, []);
    // Already aborted: two seconds from the start. Aborted during the third
    // read, which began at 2000 ms: two seconds from then.
    assert.equal(elapsed, abortAtRead === 0 ? 2000 : 4000);
    assert.equal(reads, abortAtRead === 0 ? 2 : 4);
  }
  // A blocking host read delays an abort queued meanwhile until the cleanup
  // yields. Here reads succeed and a child never acknowledges its stop, so
  // only a yield after a successful read can deliver the abort in time.
  const controller = new AbortController();
  let elapsed = 0,
    queued = false;
  const stopped: number[] = [];
  await assert.rejects(
    stopDescendants(
      41,
      {
        snapshot: async () => {
          queued = true;
          elapsed += 20;
          return [
            { pid: 41, parent: 10, group: 41, identity: "owner" },
            {
              pid: 42,
              parent: 41,
              group: 41,
              identity: "child",
              state: "running" as const,
            },
          ];
        },
        stop: (pid) => stopped.push(pid),
        kill: () => assert.fail("An unacknowledged stop never earns a kill"),
        exists: () => true,
        now: () => elapsed,
        wait: async (ms) => {
          if (ms === 0 && queued && !controller.signal.aborted)
            controller.abort();
          elapsed += ms;
        },
      },
      undefined,
      7375,
      controller.signal,
    ),
    /Process cleanup deadline exceeded/,
  );
  assert.ok(stopped.length > 0 && stopped.every((pid) => pid === 42));
  assert.ok(elapsed >= 2000 && elapsed < 2100, String(elapsed));
});

test("process snapshots reject invalid observation budgets before invoking a host query", async () => {
  for (const budget of [0, -1, 1001, NaN, 1.5])
    await assert.rejects(
      Reflect.apply(processSnapshot, undefined, [process.pid, budget]),
      /snapshot observation limit/,
    );
});

test(
  "native POSIX cleanup obtains a fresh host snapshot after an injected timeout and closes only its original child",
  {
    skip:
      !["darwin", "linux"].includes(process.platform) &&
      "Native POSIX host-query control",
  },
  () => {
    const moduleUrl = new URL("../src/process-tree.js", import.meta.url).href;
    const code = `import assert from'node:assert/strict';import cp from'node:child_process';import{syncBuiltinESMExports}from'node:module';const originalSpawn=cp.spawnSync,originalKill=process.kill;let injected=0,fresh=0;const signals=[],budgets=[];cp.spawnSync=(...args)=>{if(process.platform==='darwin'&&args[0]==='/bin/ps'&&injected===0){injected++;Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,1100);return{pid:0,status:null,signal:'SIGTERM',stdout:'',stderr:'',error:Object.assign(new Error('Original synthetic host timeout'),{code:'ETIMEDOUT'})};}if(args[0]==='/bin/ps')budgets.push(args[2].timeout);const result=originalSpawn(...args);if(args[0]==='/bin/ps'&&result.status===0)fresh++;return result;};syncBuiltinESMExports();process.kill=(pid,signal)=>{if(signal!==0)signals.push({pid,signal,fresh});return originalKill(pid,signal);};const target=cp.spawn(process.execPath,['-e',"process.send('ready');setTimeout(()=>process.exit(0),120000);"],{stdio:['ignore','ignore','ignore','ipc']});const closed=new Promise(resolve=>target.once('close',resolve));try{await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('Original native child did not become ready')),5000);target.once('message',message=>{clearTimeout(timer);assert.equal(message,'ready');resolve();});});const{stopDescendants,processSnapshot}=await import(${JSON.stringify(moduleUrl)});const io=process.platform==='darwin'?undefined:{snapshot:async(pids,timeoutMs=1000)=>{if(injected===0){injected++;Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,1100);throw new Error('Process snapshot unavailable',{cause:Object.assign(new Error('Original synthetic host timeout'),{code:'ETIMEDOUT'})});}budgets.push(timeoutMs);const rows=await processSnapshot(pids,timeoutMs);fresh++;return rows;},stop:pid=>process.kill(pid,'SIGSTOP'),kill:pid=>process.kill(pid,'SIGKILL'),exists:pid=>{try{originalKill(pid,0);return true;}catch(error){if(error.code==='ESRCH')return false;throw error;}},now:()=>performance.now(),wait:ms=>new Promise(resolve=>setTimeout(resolve,ms))};await stopDescendants(process.pid,io);await closed;assert.equal(injected,1);assert.ok(fresh>=3);assert.ok(budgets.length>=3&&budgets.every(value=>value>0&&value<=900),'Every real host query uses only the remaining cleanup budget');assert.ok(signals.some(event=>event.signal==='SIGSTOP'));assert.ok(signals.some(event=>event.signal==='SIGKILL'));assert.ok(signals.every(event=>event.pid===target.pid&&event.fresh>0));assert.throws(()=>originalKill(target.pid,0),error=>error.code==='ESRCH');process.stdout.write(JSON.stringify({injected,fresh,ownedChildClosed:true,foreignSignals:signals.filter(event=>event.pid!==target.pid).length}));}finally{cp.spawnSync=originalSpawn;process.kill=originalKill;syncBuiltinESMExports();target.kill('SIGKILL');await closed;}`;
    const result = spawnSync(
      process.execPath,
      ["--input-type=module", "-e", code],
      { encoding: "utf8", timeout: 15000, maxBuffer: 1048576 },
    );
    assert.equal(result.error, undefined);
    assert.equal(result.signal, null);
    assert.equal(result.status, 0, result.stdout + result.stderr);
    const report = JSON.parse(result.stdout);
    assert.equal(report.injected, 1);
    assert.equal(report.ownedChildClosed, true);
    assert.equal(report.foreignSignals, 0);
  },
);

test("cleanup refuses late disappearance evidence and bounds failure recovery without promoting success", async () => {
  const rows = new Map<number, ProcessIdentity>([
    [
      41,
      { pid: 41, parent: 10, group: 41, identity: "owner", state: "stopped" },
    ],
    [
      42,
      { pid: 42, parent: 41, group: 42, identity: "child", state: "running" },
    ],
  ]);
  let elapsed = 0,
    reads = 0,
    killed = false,
    rootClosed = false;
  await assert.rejects(
    stopDescendants(
      41,
      {
        snapshot: async (pids?: readonly number[], timeoutMs = 1000) => {
          reads++;
          if (elapsed > 2000)
            assert.equal(
              timeoutMs,
              1000,
              "Failure recovery retains its separate single-query bound",
            );
          else assert.ok(timeoutMs > 0 && timeoutMs <= 2000 - elapsed);
          if (killed) {
            elapsed = 2001;
            rows.delete(42);
          } else elapsed += 20;
          return [...rows.values()]
            .filter((row) => pids === undefined || pids.includes(row.pid))
            .map((row) => ({ ...row }));
        },
        stop: (pid) => {
          assert.equal(pid, 42);
          rows.get(pid)!.state = "stopped";
        },
        kill: (pid) => {
          assert.equal(pid, 42);
          assert.ok(elapsed < 2000);
          killed = true;
          rows.get(pid)!.state = "exited";
        },
        exists: (pid) => rows.has(pid),
        now: () => elapsed,
        wait: async (ms) => {
          elapsed += ms;
        },
      },
      () => {
        rootClosed = true;
      },
    ),
    /Process cleanup deadline exceeded/,
  );
  assert.equal(killed, true);
  assert.equal(rootClosed, true);
  assert.equal(
    reads,
    5,
    "One bounded failure-recovery read cannot promote late evidence to success",
  );
});
