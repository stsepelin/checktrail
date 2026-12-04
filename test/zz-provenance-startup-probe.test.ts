import { appendFile, mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import {
  provenanceFixture,
  runProvenance,
} from "./native-license-provenance-fixture.js";

const out = process.env.PROBE_OUT;
test(
  "provenance audit startup probe",
  { skip: !out && "probe output not selected", timeout: 900000 },
  async (t) => {
    const runs = Number(process.env.PROBE_RUNS ?? "12");
    for (let i = 0; i < runs; i++) {
      const f = await provenanceFixture(t),
        tools = path.join(f.root, "inspection-tools"),
        ready = path.join(f.root, "inspection-ready.json");
      await mkdir(tools);
      await writeFile(
        path.join(tools, "slow-inspection.mjs"),
        `import{writeFileSync}from'node:fs';writeFileSync(${JSON.stringify(ready)},JSON.stringify({pid:process.pid,at:Date.now()}));setInterval(()=>{},1000);\n`,
      );
      const packed = await f.prepare({
        npmCliFile: path.join(tools, "slow-inspection.mjs"),
        limits: { auditTimeoutMs: 30000, auditOutputBytes: 1024 * 1024 },
      });
      const control = new AbortController(),
        start = Date.now(),
        running = runProvenance(f.project, packed.reference, {
          signal: control.signal,
          timeoutMs: 60000,
        });
      const seen: Record<string, number> = {};
      const end = start + 45000;
      while (Date.now() < end && seen.ready === undefined) {
        const text = await readFile(f.journal, "utf8").catch(() => "");
        for (const line of text.split("\n").filter(Boolean)) {
          const row = JSON.parse(line) as { state: string };
          seen[row.state] ??= Date.now() - start;
        }
        if (
          await readFile(ready, "utf8").then(
            () => true,
            () => false,
          )
        )
          seen.ready = Date.now() - start;
        else await new Promise((resolve) => setTimeout(resolve, 5));
      }
      control.abort();
      const report = await running;
      const row = {
        i,
        coordinatorStarted: seen["coordinator-started"] ?? null,
        bootstrap: seen["audit-bootstrap-entered"] ?? null,
        ready: seen.ready ?? null,
        coordinatorToBootstrap:
          seen["audit-bootstrap-entered"] !== undefined &&
          seen["coordinator-started"] !== undefined
            ? seen["audit-bootstrap-entered"] - seen["coordinator-started"]
            : null,
        coordinatorToReady:
          seen.ready !== undefined && seen["coordinator-started"] !== undefined
            ? seen.ready - seen["coordinator-started"]
            : null,
        total: Date.now() - start,
        outcome: report.outcome,
      };
      await appendFile(out!, JSON.stringify(row) + "\n");
    }
  },
);
