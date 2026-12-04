import { spawn } from "node:child_process";
import { chmodSync, lstatSync, readdirSync, rmSync } from "node:fs";
import { mkdtemp, readdir } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import process from "node:process";

// Names this repository's tests and scripts give their temporary entries. One
// left in the run's TMPDIR after its batch is a leak and fails the run.
export const ownedTemporaryName = /^\.?(?:checktrail|ct)-/u;

const interrupting = ["SIGINT", "SIGTERM", "SIGHUP"];

function writable(directory) {
  // Read-only trees (Go module caches, staged 0555 inputs) refuse unlinking
  // their entries. lstat never follows a link out of the run directory.
  const stat = lstatSync(directory, { throwIfNoEntry: false });
  if (!stat?.isDirectory()) return;
  chmodSync(directory, stat.mode | 0o700);
  for (const name of readdirSync(directory))
    writable(path.join(directory, name));
}

function remove(directory) {
  const options = { recursive: true, force: true, maxRetries: 3 };
  try {
    rmSync(directory, options);
  } catch {
    writable(directory);
    rmSync(directory, options);
  }
}

function runBatch(args, { cwd, env }, started) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, args, { cwd, env, stdio: "inherit" });
    started(child);
    child.once("error", reject);
    child.once("exit", (status, signal) => resolve({ status, signal }));
  });
}

/**
 * Run each batch with TMPDIR, TEMP and TMP set to one private directory, report
 * what each batch leaves there, and remove that directory however the run ends
 * short of SIGKILL. An interrupting signal stops the batch, then ends this
 * process by the same signal once the directory is gone.
 */
export async function runIsolatedBatches(
  batches,
  {
    cwd,
    env = process.env,
    parent = tmpdir(),
    keep = env.CHECKTRAIL_KEEP_TEST_TMPDIR === "1",
    report = (line) => process.stderr.write(line + "\n"),
  },
) {
  let child = null,
    received = null;
  // Installed before the directory exists and kept until it is gone, so no
  // signal takes the default path while either is in progress.
  const handlers = interrupting.map((signal) => {
    const handler = () => {
      received ??= signal;
      // The node --test coordinator stops its workers on SIGTERM; on SIGHUP it
      // would exit alone and leave them running.
      child?.kill("SIGTERM");
    };
    process.on(signal, handler);
    return [signal, handler];
  });
  const restore = () => {
    for (const [signal, handler] of handlers)
      process.removeListener(signal, handler);
  };
  let directory;
  try {
    directory = await mkdtemp(path.join(parent, "checktrail-run-"));
  } catch (error) {
    restore();
    throw error;
  }
  const removeAtExit = () => remove(directory);
  if (!keep) process.on("exit", removeAtExit);
  const isolated = {
    ...env,
    TMPDIR: directory,
    TEMP: directory,
    TMP: directory,
  };
  const leaks = [],
    residue = new Set();
  let exitCode = 0,
    batchSignal = null;
  try {
    for (const batch of batches) {
      if (received) break;
      const result = await runBatch(
        batch.args,
        { cwd, env: isolated },
        (spawned) => (child = spawned),
      );
      child = null;
      for (const name of (await readdir(directory)).sort()) {
        if (!ownedTemporaryName.test(name)) residue.add(name);
        else if (!leaks.some((leak) => leak.name === name))
          leaks.push({ batch: batch.label, name });
      }
      if (result.signal) {
        batchSignal = result.signal;
        break;
      }
      if (result.status !== 0) exitCode ||= result.status ?? 1;
    }
  } finally {
    if (leaks.length > 0) {
      exitCode ||= 1;
      report(
        "Test temporary directory leak: " +
          leaks.length +
          " entr" +
          (leaks.length === 1 ? "y" : "ies") +
          " left in the run's isolated TMPDIR",
      );
      for (const leak of leaks) report("  " + leak.batch + ": " + leak.name);
    }
    if (residue.size > 0)
      report(
        "Third-party temporary residue, removed with the run: " +
          [...residue].join(", "),
      );
    try {
      if (keep) report("Test TMPDIR retained at " + directory);
      else {
        remove(directory);
        process.removeListener("exit", removeAtExit);
      }
    } finally {
      restore();
    }
  }
  const signal = received ?? batchSignal;
  if (signal) {
    // A run a signal cut short never passes, even if this process survives
    // the signal because its caller handles it.
    exitCode ||= 1;
    process.kill(process.pid, signal);
  }
  return { exitCode, leaks, residue: [...residue], directory, signal };
}
