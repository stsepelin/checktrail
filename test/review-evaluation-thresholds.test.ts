import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import {
  inspectReviewEvaluationProtocol,
  reviewEvaluationPairedProtocol,
  reviewEvaluationPairedTrials,
} from "../src/review-evaluation-protocol.js";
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
type Fraction = {
  numerator: number;
  denominator: number;
  value: number | null;
};
type Summary = {
  protocolDigest: string;
  confidenceLevel: number;
  aggregate: {
    clusters: number;
    arms: Record<"a" | "b", Record<string, Fraction>>;
    differences: {
      metric: string;
      a: Fraction;
      b: Fraction;
      differenceBMinusA: number | null;
      bootstrap: { state: string; interval: Interval | null };
    }[];
  };
};
const declaration = () => protocolFixture();
const protocolSha256 =
  inspectReviewEvaluationProtocol(declaration()).protocolSha256;
function project(
  protocol: { trials: { id: string; clusterId: string }[] } & Record<
    string,
    unknown
  >,
  label: (id: string) => "defect" | "valid" | "near-miss",
) {
  const ids = protocol.trials.map((t) => t.id);
  const review = (id: string) => ({
    id,
    status: "completed" as const,
    claims:
      label(id) === "defect"
        ? [
            {
              id: "claim-" + id,
              family: "types-numeric-semantics" as const,
              judgement: "supported" as const,
              defectId: "defect-" + id,
              probability: 0.75,
            },
          ]
        : [],
  });
  const report = scoreMultiClaimReviewTrials({
    protocol,
    labels: ids.map((id) => ({
      id,
      label: label(id),
      defects:
        label(id) === "defect"
          ? [
              {
                id: "defect-" + id,
                family: "types-numeric-semantics",
                material: true,
              },
            ]
          : [],
    })),
    observations: { a: ids.map(review), b: ids.map(review) },
  });
  return projectMultiClaimReviewScoring(report, false) as unknown as Summary;
}
/**
 * The fixture's declared trials (three single-case clusters, two repetitions):
 * a defect, a valid and a near-miss case on which both arms are perfect.
 */
function summary(): Summary {
  const trials = reviewEvaluationPairedTrials(declaration());
  const kinds = ["defect", "valid", "near-miss"] as const;
  const cases = [...new Set(trials.map((t) => t.caseId))];
  return project(reviewEvaluationPairedProtocol(declaration()), (id) => {
    const trial = trials.find((t) => t.id === id)!;
    return kinds[cases.indexOf(trial.caseId)]!;
  });
}
function interval(s: Summary, metric: string, lower: number, upper: number) {
  const row = s.aggregate.differences.find((d) => d.metric === metric)!;
  row.bootstrap = {
    ...row.bootstrap,
    state: "available",
    interval: { lower, upper },
  };
  return s;
}
/** Sets one arm's counts and every copy of them the summary carries. */
function fraction(
  s: Summary,
  arm: "a" | "b",
  metric: string,
  numerator: number,
  denominator: number,
) {
  const value = denominator ? numerator / denominator : null;
  s.aggregate.arms[arm][metric] = { numerator, denominator, value };
  const row = s.aggregate.differences.find((d) => d.metric === metric)!;
  row[arm] = { numerator, denominator, value };
  row.differenceBMinusA =
    row.a.value === null || row.b.value === null
      ? null
      : row.b.value - row.a.value;
  return s;
}
function passingFrom(s: Summary) {
  interval(s, "materialDefectRecall", -0.0137, 0.0412);
  return interval(s, "supportedClaimPrecision", -0.0113, 0.0388);
}
/** A summary whose paired intervals both straddle zero inside the margin. */
const passing = () => passingFrom(summary());
function run(
  s: Summary,
  options: {
    declaration?: unknown;
    scoringBindingsComplete?: unknown;
    reference?: Summary;
  } = {},
) {
  return assess(options.declaration ?? declaration(), {
    protocolSha256,
    scoringBindingsComplete: (options.scoringBindingsComplete ??
      true) as boolean,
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
  fraction(at, "b", "supportedClaimPrecision", 19, 20);
  fraction(at, "b", "falseAlarmRate", 1, 20);
  assert.equal(run(at).comparisons.baseline.outcome, "pass");
  const below = passing();
  fraction(below, "b", "supportedClaimPrecision", 15, 16);
  fraction(below, "b", "nearMissFalseAlarmRate", 1, 16);
  const r = run(below).comparisons.baseline;
  assert.equal(r.outcome, "fail");
  assert.deepEqual(r.reasons, [
    "verifier:supportedClaimPrecision:below-minimum",
    "verifier:nearMissFalseAlarmRate:above-maximum",
  ]);
  const comparatorOnly = passing();
  fraction(comparatorOnly, "a", "supportedClaimPrecision", 7, 16);
  assert.equal(run(comparatorOnly).comparisons.baseline.outcome, "pass");
});

test("declared thresholds return inconclusive for insufficient or unknown coverage even beside a failing metric", () => {
  const short = passing();
  fraction(short, "b", "completedCoverage", 7, 8);
  fraction(short, "b", "supportedClaimPrecision", 5, 16);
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
  fraction(unknown, "a", "completedCoverage", 0, 0);
  assert.deepEqual(run(unknown).comparisons.baseline.reasons, [
    "comparator:completedCoverage:undefined-point",
  ]);
  const undefinedMetric = passing();
  fraction(undefinedMetric, "b", "falseAlarmRate", 0, 0);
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
  const absent = declaration();
  delete (absent.protocol.scoring as Partial<typeof absent.protocol.scoring>)
    .thresholds;
  assert.throws(
    () => run(passing(), { declaration: absent }),
    /declares no complete thresholds/,
  );
  const partial = declaration();
  delete (
    partial.protocol.scoring.thresholds as Partial<
      typeof partial.protocol.scoring.thresholds
    >
  ).maximumPrecisionNoninferiorityMargin;
  assert.throws(
    () => run(passing(), { declaration: partial }),
    /declares no complete thresholds/,
  );
});

test("declared thresholds refuse thresholds whose protocol hash differs from the scored protocol", () => {
  const changed = declaration();
  changed.protocol.scoring.thresholds.maximumRecallNoninferiorityMargin = 0.0275;
  assert.throws(
    () => run(passing(), { declaration: changed }),
    /do not belong to the scored protocol/,
  );
  const mismatched = passing();
  mismatched.confidenceLevel = 0.9;
  assert.throws(
    () => run(passing(), { reference: mismatched }),
    /not computed under this protocol/,
  );
});

test("declared thresholds refuse paired scores computed over other trials", () => {
  const paired = reviewEvaluationPairedProtocol(declaration());
  const foreign = (trials: { id: string; clusterId: string }[]) =>
    passingFrom(project({ ...paired, trials }, () => "defect"));
  const extra = foreign([
    ...paired.trials,
    { id: "trial-extra-0", clusterId: "cluster-extra" },
  ]);
  assert.throws(() => run(extra), /not computed under this protocol/);
  const regrouped = foreign(
    paired.trials.map((t) => ({ ...t, clusterId: "cluster-single" })),
  );
  assert.throws(
    () => run(passing(), { reference: regrouped }),
    /not computed under this protocol/,
  );
  const development = project(
    { ...paired, purpose: "development" },
    () => "defect",
  );
  assert.throws(
    () => run(passingFrom(development)),
    /not computed under this protocol/,
  );
});

test("declared thresholds refuse summaries whose repeated metrics disagree", () => {
  // Every copy agrees on an empty denominator reported as a zero rate.
  const emptyControls = passing(),
    zero = { numerator: 0, denominator: 0, value: 0 };
  emptyControls.aggregate.arms.b.falseAlarmRate = zero;
  emptyControls.aggregate.differences.find(
    (d) => d.metric === "falseAlarmRate",
  )!.b = { ...zero };
  assert.throws(() => run(emptyControls), /does not reconcile/);
  const pointless = passing();
  pointless.aggregate.differences.find(
    (d) => d.metric === "materialDefectRecall",
  )!.differenceBMinusA = null;
  assert.throws(() => run(pointless), /does not reconcile/);
  const copied = passing();
  copied.aggregate.differences.find(
    (d) => d.metric === "supportedClaimPrecision",
  )!.b = { numerator: 17, denominator: 20, value: 0.85 };
  assert.throws(() => run(copied), /does not reconcile/);
  const reversed = interval(passing(), "materialDefectRecall", 0.0412, -0.0137);
  assert.throws(() => run(reversed), /does not reconcile/);
});

test("declared thresholds require a boolean binding-completeness flag", () => {
  for (const flag of ["false", 0, null, undefined])
    assert.throws(
      () =>
        assess(declaration(), {
          protocolSha256,
          scoringBindingsComplete: flag as unknown as boolean,
          comparisons: { baseline: passing(), reference: passing() },
        }),
      /must be a boolean/,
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
