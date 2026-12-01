import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import {
  reviewEvaluationProtocolInputSchema,
  reviewEvaluationProtocolSchema,
  reviewEvaluationPairedProtocol,
} from "./review-evaluation-protocol.js";
import {
  reviewMultiProtocolSchema,
  reviewMultiSummarySchema,
} from "./review-multi-scoring.js";

/** The declared thresholds; every field is required, so a partial declaration is refused. */
export const reviewEvaluationThresholdsSchema =
  reviewEvaluationProtocolSchema.shape.scoring.shape.thresholds;
/**
 * Thresholds are inclusive ("at least", "at most"). Scores are ratios of counts and
 * percentile interpolations in binary floating point, so 49/50 - 1 evaluates to
 * -0.020000000000000018; a value within this distance of a threshold is at it.
 */
export const REVIEW_EVALUATION_THRESHOLD_TOLERANCE = 1e-9;
const tolerance = REVIEW_EVALUATION_THRESHOLD_TOLERANCE;
const hash = (value: unknown) =>
  createHash("sha256").update(JSON.stringify(value)).digest("hex");
type Outcome = "pass" | "fail" | "inconclusive";
type Summary = ReturnType<typeof reviewMultiSummarySchema.parse>;
type Metric = Summary["aggregate"]["differences"][number]["metric"];
type Reason =
  | "at-or-above-minimum"
  | "below-minimum"
  | "at-or-below-maximum"
  | "above-maximum"
  | "insufficient-coverage"
  | "undefined-point"
  | "lower-bound-within-margin"
  | "upper-bound-beyond-margin"
  | "interval-spans-margin"
  | "insufficient-clusters"
  | "undefined-resamples"
  | "degenerate";
export interface ReviewEvaluationThresholdCriterion {
  metric: Metric;
  arm: "verifier" | "comparator" | "paired";
  rule: "minimum" | "maximum" | "noninferiority-margin";
  threshold: number;
  value: number | null;
  interval: { lower: number; upper: number } | null;
  outcome: Outcome;
  reason: Reason;
}
export interface ReviewEvaluationThresholdComparison {
  outcome: Outcome;
  reasons: string[];
  criteria: ReviewEvaluationThresholdCriterion[];
}
type Thresholds = ReturnType<typeof reviewEvaluationThresholdsSchema.parse>;

function absolute(
  metric: Metric,
  arm: "verifier" | "comparator",
  rule: "minimum" | "maximum",
  threshold: number,
  value: number | null,
  shortfall: Reason = rule === "minimum" ? "below-minimum" : "above-maximum",
): ReviewEvaluationThresholdCriterion {
  const base = { metric, arm, rule, threshold, value, interval: null };
  if (value === null)
    return { ...base, outcome: "inconclusive", reason: "undefined-point" };
  const met =
    rule === "minimum"
      ? value >= threshold - tolerance
      : value <= threshold + tolerance;
  if (met)
    return {
      ...base,
      outcome: "pass",
      reason:
        rule === "minimum" ? "at-or-above-minimum" : "at-or-below-maximum",
    };
  return {
    ...base,
    outcome: shortfall === "insufficient-coverage" ? "inconclusive" : "fail",
    reason: shortfall,
  };
}
/**
 * Verifier minus comparator, higher is better. The lower bound of the declared
 * two-sided interval is a one-sided bound at (1 + confidenceLevel) / 2.
 */
function noninferiority(
  summary: Summary,
  metric: "materialDefectRecall" | "supportedClaimPrecision",
  margin: number,
): ReviewEvaluationThresholdCriterion {
  const row = summary.aggregate.differences.find((d) => d.metric === metric)!;
  const base = {
    metric,
    arm: "paired" as const,
    rule: "noninferiority-margin" as const,
    threshold: margin,
    value: row.differenceBMinusA,
    interval: row.bootstrap.interval,
  };
  if (row.bootstrap.state !== "available" || !row.bootstrap.interval)
    return {
      ...base,
      outcome: "inconclusive",
      reason:
        row.bootstrap.state === "available"
          ? "undefined-resamples"
          : row.bootstrap.state,
    };
  const { lower, upper } = row.bootstrap.interval;
  if (lower >= -margin - tolerance)
    return { ...base, outcome: "pass", reason: "lower-bound-within-margin" };
  if (upper < -margin - tolerance)
    return { ...base, outcome: "fail", reason: "upper-bound-beyond-margin" };
  return { ...base, outcome: "inconclusive", reason: "interval-spans-margin" };
}
function compare(
  summary: Summary,
  thresholds: Thresholds,
  minimumClusters: number,
  scoringBindingsComplete: boolean,
): ReviewEvaluationThresholdComparison {
  const { a, b } = summary.aggregate.arms;
  const criteria = [
    absolute(
      "completedCoverage",
      "verifier",
      "minimum",
      thresholds.minimumCompletedCoverage,
      b.completedCoverage.value,
      "insufficient-coverage",
    ),
    absolute(
      "completedCoverage",
      "comparator",
      "minimum",
      thresholds.minimumCompletedCoverage,
      a.completedCoverage.value,
      "insufficient-coverage",
    ),
    absolute(
      "supportedClaimPrecision",
      "verifier",
      "minimum",
      thresholds.minimumSupportedClaimPrecision,
      b.supportedClaimPrecision.value,
    ),
    absolute(
      "materialDefectRecall",
      "verifier",
      "minimum",
      thresholds.minimumMaterialDefectRecall,
      b.materialDefectRecall.value,
    ),
    absolute(
      "falseAlarmRate",
      "verifier",
      "maximum",
      thresholds.maximumValidCaseFalseAlarmRate,
      b.falseAlarmRate.value,
    ),
    absolute(
      "nearMissFalseAlarmRate",
      "verifier",
      "maximum",
      thresholds.maximumNearMissFalseAlarmRate,
      b.nearMissFalseAlarmRate.value,
    ),
    noninferiority(
      summary,
      "materialDefectRecall",
      thresholds.maximumRecallNoninferiorityMargin,
    ),
    noninferiority(
      summary,
      "supportedClaimPrecision",
      thresholds.maximumPrecisionNoninferiorityMargin,
    ),
  ];
  const label = (c: ReviewEvaluationThresholdCriterion) =>
    c.arm + ":" + c.metric + ":" + c.reason;
  // Missing bindings, too few clusters or unfinished reviews make every other
  // verdict conditional on the slots that happened to complete.
  const blockers = [
    ...(scoringBindingsComplete ? [] : ["scoring-bindings-incomplete"]),
    ...(summary.aggregate.clusters < minimumClusters
      ? ["below-minimum-clusters"]
      : []),
    ...criteria
      .filter((c) => c.metric === "completedCoverage" && c.outcome !== "pass")
      .map(label),
  ];
  if (blockers.length)
    return { outcome: "inconclusive", reasons: blockers, criteria };
  for (const outcome of ["fail", "inconclusive"] as const) {
    const decisive = criteria.filter((c) => c.outcome === outcome);
    if (decisive.length)
      return { outcome, reasons: decisive.map(label), criteria };
  }
  return { outcome: "pass", reasons: [], criteria };
}

/** The summary repeats each fraction and difference; a verdict uses only agreeing copies. */
function reconciles(summary: Summary) {
  const { arms, differences } = summary.aggregate;
  for (const row of differences) {
    const a = arms.a[row.metric],
      b = arms.b[row.metric];
    for (const f of [a, b])
      if (
        f.numerator > f.denominator ||
        f.value !== (f.denominator ? f.numerator / f.denominator : null)
      )
        return false;
    const point =
      a.value === null || b.value === null ? null : b.value - a.value;
    const { state, interval } = row.bootstrap;
    if (
      !isDeepStrictEqual(row.a, a) ||
      !isDeepStrictEqual(row.b, b) ||
      row.differenceBMinusA !== point ||
      (state === "available") !== (interval !== null) ||
      (state === "available" && point === null) ||
      (interval !== null && interval.lower > interval.upper)
    )
      return false;
  }
  return true;
}

/**
 * Applies the protocol's declared thresholds to projected paired scores without
 * reading artifacts. A pass describes the supplied, unverified labels and
 * judgments only; it is never an assessment of reviewer quality.
 */
export function assessReviewEvaluationThresholds(
  declarationValue: unknown,
  scored: {
    protocolSha256: string;
    scoringBindingsComplete: boolean;
    comparisons: { baseline: unknown; reference: unknown };
  },
) {
  const declared = reviewEvaluationThresholdsSchema.safeParse(
    (
      declarationValue as {
        protocol?: { scoring?: { thresholds?: unknown } };
      } | null
    )?.protocol?.scoring?.thresholds,
  );
  if (!declared.success)
    throw new Error("Evaluation protocol declares no complete thresholds");
  if (typeof scored.scoringBindingsComplete !== "boolean")
    throw new Error("Scoring binding completeness must be a boolean");
  const declaration =
      reviewEvaluationProtocolInputSchema.parse(declarationValue),
    protocol = reviewEvaluationProtocolSchema.parse(declaration.protocol);
  if (hash(protocol) !== scored.protocolSha256)
    throw new Error(
      "Evaluation thresholds do not belong to the scored protocol",
    );
  const { thresholds, minimumClusters, confidenceLevel } = protocol.scoring;
  // Both comparisons score the same declared trials, clusters, seed and interval
  // settings; a summary of any other trial set carries a different digest.
  // The scorer digests its protocol with trials in code-unit order.
  const paired = reviewMultiProtocolSchema.parse(
    reviewEvaluationPairedProtocol(declaration),
  );
  const pairedDigest = hash({
    ...paired,
    trials: [...paired.trials].sort((a, b) =>
      a.id < b.id ? -1 : a.id > b.id ? 1 : 0,
    ),
  });
  const summaries = {
    baseline: reviewMultiSummarySchema.parse(scored.comparisons.baseline),
    reference: reviewMultiSummarySchema.parse(scored.comparisons.reference),
  };
  for (const summary of Object.values(summaries)) {
    if (
      summary.protocolDigest !== pairedDigest ||
      summary.purpose !== paired.purpose ||
      summary.confidenceLevel !== paired.confidenceLevel ||
      summary.resamples !== paired.resamples
    )
      throw new Error("Paired scores were not computed under this protocol");
    if (!reconciles(summary))
      throw new Error("Paired score summary does not reconcile");
  }
  return {
    schemaVersion: 1 as const,
    profile: "declared-threshold-noninferiority-v1" as const,
    protocolSha256: scored.protocolSha256,
    thresholdsSha256: hash(thresholds),
    thresholds,
    confidenceLevel,
    minimumClusters,
    boundary: "inclusive" as const,
    tolerance,
    absoluteBasis: "verifier-point-estimate" as const,
    marginBasis: "paired-whole-cluster-percentile-lower-bound" as const,
    comparisons: {
      baseline: compare(
        summaries.baseline,
        thresholds,
        minimumClusters,
        scored.scoringBindingsComplete,
      ),
      reference: compare(
        summaries.reference,
        thresholds,
        minimumClusters,
        scored.scoringBindingsComplete,
      ),
    },
    labelsVerified: false as const,
    claimTruthVerified: false as const,
    qualityAssessed: false as const,
    gateAClosed: false as const,
    inferenceInvoked: false as const,
  };
}
export type ReviewEvaluationThresholdAssessment = ReturnType<
  typeof assessReviewEvaluationThresholds
>;
