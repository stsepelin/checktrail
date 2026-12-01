import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { inspectReviewEvaluationProtocol } from "../src/review-evaluation-protocol.js";
import {
  scoreMultiClaimReviewTrials,
  projectMultiClaimReviewScoring,
} from "../src/review-multi-scoring.js";
import {
  assessReviewEvaluationThresholds as assess,
  type ReviewEvaluationThresholdComparison,
} from "../src/review-evaluation-thresholds.js";
import {
  sealReviewEvaluationMappings as seal,
  scoreReviewEvaluationArtifacts as score,
} from "../src/review-evaluation-matching.js";
import { protocolFixture } from "./review-evaluation-protocol-fixture.js";
import { matchingFixture } from "./review-evaluation-matching-fixture.js";

type Interval = { lower: number; upper: number };
type Summary = {
  confidenceLevel: number;
  aggregate: {
    clusters: number;
    arms: Record<"a" | "b", Record<string, { value: number | null }>>;
    differences: {
      metric: string;
      differenceBMinusA: number | null;
      bootstrap: { state: string; interval: Interval | null };
    }[];
  };
};
const claim = (id: string, defectId: string | null) => ({
  id,
  family: "types-numeric-semantics" as const,
  judgement: defectId ? ("supported" as const) : ("refuted" as const),
  defectId,
  probability: 0.75,
});
/** Four single-case clusters on which both arms are perfect, so only the overrides decide. */
function summary(): Summary {
  const trials = ["d1", "d2", "valid", "near"].map((id, i) => ({
    id,
    clusterId: "incident-" + (i + 1),
  }));
  const review = (id: string) => ({
    id,
    status: "completed" as const,
    claims: id.startsWith("d") ? [claim("c-" + id, "x-" + id)] : [],
  });
  const report = scoreMultiClaimReviewTrials({
    protocol: {
      schemaVersion: 1,
      profile: "declared-multi-claim-paired-v1",
      purpose: "held-out",
      seed: "b".repeat(64),
      resamples: 128,
      confidenceLevel: 0.95,
      trials,
    },
    labels: trials.map(({ id }) =>
      id.startsWith("d")
        ? {
            id,
            label: "defect",
            defects: [
              {
                id: "x-" + id,
                family: "types-numeric-semantics",
                material: true,
              },
            ],
          }
        : { id, label: id === "valid" ? "valid" : "near-miss", defects: [] },
    ),
    observations: {
      a: trials.map(({ id }) => review(id)),
      b: trials.map(({ id }) => review(id)),
    },
  });
  return projectMultiClaimReviewScoring(report, false) as unknown as Summary;
}
function interval(s: Summary, metric: string, lower: number, upper: number) {
  const row = s.aggregate.differences.find((d) => d.metric === metric)!;
  row.bootstrap = { ...row.bootstrap, state: "available" };
  row.bootstrap.interval = { lower, upper };
  row.differenceBMinusA = (lower + upper) / 2;
  return s;
}
/** A summary whose paired intervals both straddle zero inside the margin. */
function passing() {
  const s = summary();
  interval(s, "materialDefectRecall", -0.0137, 0.0412);
  return interval(s, "supportedClaimPrecision", -0.0113, 0.0388);
}
const declaration = () => protocolFixture();
const protocolSha256 =
  inspectReviewEvaluationProtocol(declaration()).protocolSha256;
function run(
  s: Summary,
  options: {
    protocol?: unknown;
    scoringBindingsComplete?: boolean;
    reference?: Summary;
  } = {},
) {
  return assess(options.protocol ?? declaration().protocol, {
    protocolSha256,
    scoringBindingsComplete: options.scoringBindingsComplete ?? true,
    comparisons: { baseline: s, reference: options.reference ?? passing() },
  });
}
const criterion = (
  c: ReviewEvaluationThresholdComparison,
  arm: string,
  metric: string,
) => c.criteria.find((x) => x.arm === arm && x.metric === metric)!;

test("declared thresholds pass a paired interval straddling zero inside the margin without asserting quality", () => {
  const r = run(passing());
  assert.equal(r.protocolSha256, protocolSha256);
  assert.equal(r.boundary, "inclusive");
  assert.deepEqual(r.thresholds, declaration().protocol.scoring.thresholds);
  assert.equal(
    r.thresholdsSha256,
    createHash("sha256")
      .update(JSON.stringify(declaration().protocol.scoring.thresholds))
      .digest("hex"),
  );
  assert.equal(r.confidenceLevel, 0.95);
  assert.equal(r.minimumClusters, 2);
  for (const which of ["baseline", "reference"] as const) {
    assert.equal(r.comparisons[which].outcome, "pass", which);
    assert.deepEqual(r.comparisons[which].reasons, []);
    assert.equal(r.comparisons[which].criteria.length, 8);
  }
  const recall = criterion(
    r.comparisons.baseline,
    "paired",
    "materialDefectRecall",
  );
  assert.deepEqual(recall.interval, { lower: -0.0137, upper: 0.0412 });
  assert.equal(recall.reason, "lower-bound-within-margin");
  for (const field of [
    "qualityAssessed",
    "labelsVerified",
    "claimTruthVerified",
    "gateAClosed",
    "inferenceInvoked",
  ] as const)
    assert.equal(r[field], false, field);
});

test("declared thresholds treat an interval exactly at the non-inferiority margin as passing and just beyond as inconclusive", () => {
  for (const lower of [-0.02, 49 / 50 - 1]) {
    const r = run(interval(passing(), "materialDefectRecall", lower, 0.0291));
    const c = criterion(
      r.comparisons.baseline,
      "paired",
      "materialDefectRecall",
    );
    assert.equal(c.outcome, "pass", String(lower));
    assert.equal(c.reason, "lower-bound-within-margin");
    assert.equal(r.comparisons.baseline.outcome, "pass");
  }
  const beyond = run(
    interval(passing(), "supportedClaimPrecision", -0.020000002, 0.0291),
  );
  const c = criterion(
    beyond.comparisons.baseline,
    "paired",
    "supportedClaimPrecision",
  );
  assert.equal(c.outcome, "inconclusive");
  assert.equal(c.reason, "interval-spans-margin");
  assert.deepEqual(beyond.comparisons.baseline.reasons, [
    "paired:supportedClaimPrecision:interval-spans-margin",
  ]);
  assert.equal(beyond.comparisons.reference.outcome, "pass");
});

test("declared thresholds fail only when the whole paired interval lies beyond the margin", () => {
  const inferior = run(
    interval(passing(), "materialDefectRecall", -0.0913, -0.0337),
  );
  assert.equal(inferior.comparisons.baseline.outcome, "fail");
  assert.deepEqual(inferior.comparisons.baseline.reasons, [
    "paired:materialDefectRecall:upper-bound-beyond-margin",
  ]);
  const touching = run(
    interval(passing(), "materialDefectRecall", -0.0913, -0.02),
  );
  assert.equal(
    criterion(touching.comparisons.baseline, "paired", "materialDefectRecall")
      .reason,
    "interval-spans-margin",
  );
  assert.equal(touching.comparisons.baseline.outcome, "inconclusive");
});

test("declared thresholds apply inclusive absolute limits to the verifier point estimates", () => {
  const at = passing();
  at.aggregate.arms.b.supportedClaimPrecision!.value = 19 / 20;
  at.aggregate.arms.b.falseAlarmRate!.value = 1 / 20;
  assert.equal(run(at).comparisons.baseline.outcome, "pass");
  const below = passing();
  below.aggregate.arms.b.supportedClaimPrecision!.value = 15 / 16;
  below.aggregate.arms.b.nearMissFalseAlarmRate!.value = 1 / 16;
  const r = run(below).comparisons.baseline;
  assert.equal(r.outcome, "fail");
  assert.deepEqual(r.reasons, [
    "verifier:supportedClaimPrecision:below-minimum",
    "verifier:nearMissFalseAlarmRate:above-maximum",
  ]);
  const comparatorOnly = passing();
  comparatorOnly.aggregate.arms.a.supportedClaimPrecision!.value = 0.4375;
  assert.equal(run(comparatorOnly).comparisons.baseline.outcome, "pass");
});

test("declared thresholds return inconclusive for insufficient or unknown coverage even beside a failing metric", () => {
  const short = passing();
  short.aggregate.arms.b.completedCoverage!.value = 7 / 8;
  short.aggregate.arms.b.supportedClaimPrecision!.value = 0.3125;
  const r = run(short).comparisons.baseline;
  assert.equal(r.outcome, "inconclusive");
  assert.deepEqual(r.reasons, [
    "verifier:completedCoverage:insufficient-coverage",
  ]);
  assert.equal(
    criterion(r, "verifier", "completedCoverage").outcome,
    "inconclusive",
  );
  assert.equal(
    criterion(r, "verifier", "supportedClaimPrecision").outcome,
    "fail",
  );
  const unknown = passing();
  unknown.aggregate.arms.a.completedCoverage!.value = null;
  assert.deepEqual(run(unknown).comparisons.baseline.reasons, [
    "comparator:completedCoverage:undefined-point",
  ]);
  const undefinedMetric = passing();
  undefinedMetric.aggregate.arms.b.falseAlarmRate!.value = null;
  assert.deepEqual(run(undefinedMetric).comparisons.baseline.reasons, [
    "verifier:falseAlarmRate:undefined-point",
  ]);
});

test("declared thresholds keep unavailable intervals, too few clusters and incomplete bindings inconclusive", () => {
  for (const state of [
    "insufficient-clusters",
    "undefined-point",
    "undefined-resamples",
    "degenerate",
  ]) {
    const s = passing();
    const row = s.aggregate.differences.find(
      (d) => d.metric === "materialDefectRecall",
    )!;
    row.bootstrap = { ...row.bootstrap, state, interval: null };
    const r = run(s).comparisons.baseline;
    assert.equal(r.outcome, "inconclusive", state);
    assert.deepEqual(r.reasons, ["paired:materialDefectRecall:" + state]);
  }
  const few = passing();
  few.aggregate.clusters = 1;
  assert.deepEqual(run(few).comparisons.baseline.reasons, [
    "below-minimum-clusters",
  ]);
  const unbound = run(passing(), { scoringBindingsComplete: false });
  for (const which of ["baseline", "reference"] as const) {
    assert.equal(unbound.comparisons[which].outcome, "inconclusive");
    assert.deepEqual(unbound.comparisons[which].reasons, [
      "scoring-bindings-incomplete",
    ]);
  }
});

test("declared thresholds refuse a protocol missing its thresholds", () => {
  const absent = declaration().protocol as unknown as {
    scoring: Record<string, unknown>;
  };
  delete absent.scoring.thresholds;
  assert.throws(
    () => run(passing(), { protocol: absent }),
    /declares no complete thresholds/,
  );
  const partial = declaration().protocol as unknown as {
    scoring: { thresholds: Record<string, unknown> };
  };
  delete partial.scoring.thresholds.maximumPrecisionNoninferiorityMargin;
  assert.throws(
    () => run(passing(), { protocol: partial }),
    /declares no complete thresholds/,
  );
});

test("declared thresholds refuse thresholds whose protocol hash differs from the scored protocol", () => {
  const changed = declaration();
  changed.protocol.scoring.thresholds.maximumRecallNoninferiorityMargin = 0.0275;
  assert.throws(
    () => run(passing(), { protocol: changed.protocol }),
    /do not belong to the scored protocol/,
  );
  const mismatched = passing();
  mismatched.confidenceLevel = 0.9;
  assert.throws(
    () => run(passing(), { reference: mismatched }),
    /not computed under this protocol/,
  );
});

test("sealed scoring applies the declared thresholds to the verifier and paired scores", async (t) => {
  const f = await matchingFixture(t, {
    judge: (slot, v) => {
      if (slot.role === "verifier" && slot.caseId.endsWith("1"))
        for (const c of v.claims as { judgement: string }[])
          c.judgement = "refuted";
    },
  });
  const rows = await Promise.all(
      f.matching.blindIds.map((id) => f.mappingResponse(id)),
    ),
    r = seal(f.project, f.store, f.matching.bookSha256, rows),
    s = score(f.project, f.store, r.mappingsSha256);
  assert.equal(s.scoringBindingsComplete, true);
  assert.equal(s.thresholds.protocolSha256, s.protocolSha256);
  for (const which of ["baseline", "reference"] as const) {
    const c = s.thresholds.comparisons[which];
    assert.equal(c.outcome, "fail", which);
    assert.deepEqual(c.reasons, [
      "verifier:supportedClaimPrecision:below-minimum",
      "verifier:materialDefectRecall:below-minimum",
    ]);
    const recall = criterion(c, "paired", "materialDefectRecall");
    assert.ok(Math.abs(recall.value! + 1 / 3) < 1e-12);
    assert.equal(recall.outcome, "inconclusive");
  }
  assert.equal(s.thresholds.qualityAssessed, false);
  assert.equal(s.qualityAssessed, false);
});
