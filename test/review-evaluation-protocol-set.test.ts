import assert from "node:assert/strict";
import { test } from "node:test";
import {
  inspectReviewEvaluationPair,
  inspectReviewEvaluationProtocolSet as inspectSet,
} from "../src/index.js";
import { reviewEvaluationProtocolSchema } from "../src/review-evaluation-protocol.js";
import {
  hostPair,
  sha,
  type HostClient,
} from "./review-evaluation-host-fixture.js";

function set(
  clients: [HostClient, HostClient] = ["codex", "claude-code"],
  scoreReporting = "separate-per-host",
) {
  const pairs = clients.map((client) => hostPair(client));
  const run = () => {
    const bound = pairs.map((pair) => pair.bind());
    for (const { input, pin } of bound)
      assert.deepEqual(
        inspectReviewEvaluationPair(input, pin).issues,
        [],
        "each host's own pair must stay matched",
      );
    return inspectSet(
      { pairs: bound.map((row) => row.input), scoreReporting },
      bound.map((row) => row.pin),
    );
  };
  return { pairs, run };
}

/** Every leaf of a protocol section, with a schema-valid different value. */
function leaves(value: unknown, at: string[] = []): string[][] {
  if (value !== null && typeof value === "object" && !Array.isArray(value))
    return Object.entries(value).flatMap(([key, child]) =>
      leaves(child, [...at, key]),
    );
  return [at];
}
/** Replace one leaf with the first different value the protocol schema accepts. */
function change(target: Record<string, unknown>, at: string[]) {
  const parent = at
    .slice(0, -1)
    .reduce((node, key) => node[key] as Record<string, unknown>, target);
  const key = at.at(-1)!;
  const old = parent[key];
  const candidates =
    typeof old === "number"
      ? [old + 1, old - 1, old / 2, old - 0.01]
      : typeof old === "string" && /^[a-f0-9]{64}$/.test(old)
        ? [sha("different " + at.join("."))]
        : typeof old === "string" && /^[a-f0-9]{40}$/.test(old)
          ? ["b".repeat(40)]
          : typeof old === "string" && /^[a-z]+-[a-f0-9]{32}$/.test(old)
            ? [old.replace(/-[a-f0-9]{32}$/, "-" + "e".repeat(32))]
            : ["different"];
  for (const candidate of candidates) {
    parent[key] = candidate;
    if (reviewEvaluationProtocolSchema.safeParse(target).success) return true;
  }
  parent[key] = old;
  return false;
}

test("protocol set admits one Codex and one Claude protocol with identical shared fields and different host settings", () => {
  const report = set().run();
  assert.equal(report.declaredSetMatched, true);
  assert.deepEqual(report.issues, []);
  assert.deepEqual(report.hosts, ["codex", "claude-code"]);
  assert.notEqual(report.protocolSha256[0], report.protocolSha256[1]);
  assert.equal(report.scoresPooled, false);
  assert.equal(report.effectiveHostConfigurationVerified, false);
  assert.equal(report.gateAClosed, false);
  assert.equal(report.inferenceExecuted, false);
  const reversed = set(["claude-code", "codex"]).run();
  assert.equal(reversed.declaredSetMatched, true);
  assert.deepEqual(reversed.hosts, ["claude-code", "codex"]);
  // Host isolation is necessarily per client; it is the one procedure allowed to differ.
  const isolated = set();
  isolated.pairs[1]!.protocol.procedures.hostIsolationSha256 = sha(
    "claude host isolation procedure 911",
  );
  assert.deepEqual(isolated.run().issues, []);
  // Protocol inspection keys clusters by case, so row order is not a difference.
  const reordered = set();
  reordered.pairs[1]!.protocol.caseClusters.reverse();
  const report2 = reordered.run();
  assert.deepEqual(report2.issues, []);
  assert.notEqual(report2.protocolSha256[1], report.protocolSha256[1]);
});

test("protocol set refuses the same host twice", () => {
  for (const client of ["codex", "claude-code"] as const) {
    const report = set([client, client]).run();
    assert.equal(report.declaredSetMatched, false);
    assert.deepEqual(report.issues, ["host-duplicate"], client);
  }
});

test("protocol set refuses every differing cohort reference implementation budget scoring and shared procedure field", () => {
  const sections = {
    reference: "reference-mismatch",
    implementation: "implementation-mismatch",
    budgets: "budgets-mismatch",
    scoring: "scoring-mismatch",
    procedures: "procedures-mismatch",
  } as const;
  const skipped: string[] = [];
  let checked = 0;
  for (const [section, issue] of Object.entries(sections)) {
    for (const at of leaves(
      hostPair("codex").protocol[section as keyof typeof sections],
    )) {
      const path = [section, ...at];
      if (path.join(".") === "procedures.hostIsolationSha256") continue;
      const f = set();
      const protocol = f.pairs[1]!.protocol as unknown as Record<
        string,
        unknown
      >;
      if (!change(protocol, path)) {
        skipped.push(path.join("."));
        continue;
      }
      const report = f.run();
      assert.equal(report.declaredSetMatched, false, path.join("."));
      assert.deepEqual(report.issues, [issue], path.join("."));
      checked++;
    }
  }
  // Literal profile fields cannot take another valid value.
  assert.deepEqual(skipped, ["scoring.profile", "scoring.order"]);
  assert.ok(checked >= 30, String(checked));

  const cohort = [
    (p: ReturnType<typeof hostPair>["protocol"]) => {
      p.cohortDeclarationSha256 = sha("other cohort declaration 1201");
    },
    (p: ReturnType<typeof hostPair>["protocol"]) => {
      p.caseClusters[0]!.clusterId = "cluster-" + "c".repeat(32);
    },
    (p: ReturnType<typeof hostPair>["protocol"]) => {
      p.caseClusters.pop();
    },
    (p: ReturnType<typeof hostPair>["protocol"]) => {
      p.priorWorkflow.id = "workflow-" + "d".repeat(32);
    },
  ];
  for (const [index, edit] of cohort.entries()) {
    const f = set();
    edit(f.pairs[1]!.protocol);
    const report = f.run();
    assert.equal(report.declaredSetMatched, false, String(index));
    assert.deepEqual(report.issues, ["cohort-mismatch"], String(index));
  }
});

test("protocol set refuses different assignment context or verifier treatment and an attempt to pool host scores", () => {
  for (const field of ["taskSha256", "repositoryInstructionsSha256"] as const) {
    const f = set();
    const claude = f.pairs[1]!;
    claude.baseline.context[field] = claude.verifier.context[field] = sha(
      "claude-only " + field,
    );
    assert.deepEqual(f.run().issues, ["context-mismatch"], field);
  }
  const treatment = set();
  const verifier = treatment.pairs[1]!.verifier;
  if (verifier.treatment.checktrailEnabled)
    verifier.treatment.usageInstructionsSha256 = sha(
      "claude-only tool usage 1061",
    );
  assert.deepEqual(treatment.run().issues, ["treatment-mismatch"]);
  const pooled = set(["codex", "claude-code"], "pooled-across-hosts").run();
  assert.equal(pooled.declaredSetMatched, false);
  assert.deepEqual(pooled.issues, ["scores-pooled"]);
  assert.equal(pooled.scoresPooled, false);
  assert.throws(() => set(["codex", "claude-code"], "averaged").run());
});

test("protocol set refuses an incomplete host pair and malformed set shapes", () => {
  const f = set();
  const bound = f.pairs.map((pair) => pair.bind());
  const stale = inspectSet(
    {
      pairs: bound.map((row) => row.input),
      scoreReporting: "separate-per-host",
    },
    [bound[0]!.pin, sha("stale claude protocol")],
  );
  assert.deepEqual(stale.issues, ["pair-incomplete"]);
  assert.deepEqual(stale.pairIssues, [[], ["protocol-binding"]]);
  const single = {
    pairs: [bound[0]!.input],
    scoreReporting: "separate-per-host",
  };
  assert.throws(() => inspectSet(single, [bound[0]!.pin]));
  const triple = {
    pairs: [bound[0]!.input, bound[1]!.input, bound[1]!.input],
    scoreReporting: "separate-per-host",
  };
  assert.throws(() =>
    inspectSet(triple, [bound[0]!.pin, bound[1]!.pin, bound[1]!.pin]),
  );
});
