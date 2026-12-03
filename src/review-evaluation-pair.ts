import { Buffer } from "node:buffer";
import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import { z } from "zod";
import {
  reviewEvaluationProtocolSchema,
  type ReviewEvaluationProtocol,
} from "./review-evaluation-protocol.js";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const name = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/);
const sha = (bytes: string) => createHash("sha256").update(bytes).digest("hex");
const treatment = z.discriminatedUnion("checktrailEnabled", [
  z.strictObject({ checktrailEnabled: z.literal(false) }),
  z.strictObject({
    checktrailEnabled: z.literal(true),
    engineArtifactsSha256: digest,
    usageInstructionsSha256: digest,
  }),
]);

/** Prospective settings only; these declarations do not attest an actual host. */
export const reviewEvaluationArmConfigurationSchema = z.strictObject({
  schemaVersion: z.literal(1),
  profile: z.literal("prospective-review-arm-configuration-v1"),
  role: z.enum(["priorWorkflow", "verifier"]),
  host: z.strictObject({
    client: z.enum(["codex", "claude-code"]),
    clientVersion: name,
    executableSha256: digest,
    requestedModel: name,
    reasoningEffort: name.nullable(),
    settingsSha256: digest,
  }),
  context: z.strictObject({
    taskSha256: digest,
    repositoryInstructionsSha256: digest,
  }),
  native: z.strictObject({ toolsSha256: digest, environmentSha256: digest }),
  budgets: reviewEvaluationProtocolSchema.shape.budgets,
  isolation: z.strictObject({
    session: z.literal("fresh-per-arm"),
    sharedHistory: z.literal(false),
    sharedOutputs: z.literal(false),
  }),
  treatment,
});
export type ReviewEvaluationArmConfiguration = z.infer<
  typeof reviewEvaluationArmConfigurationSchema
>;
export const reviewEvaluationPairInputSchema = z.strictObject({
  protocol: reviewEvaluationProtocolSchema,
  configurations: z.strictObject({
    priorWorkflow: z.string().max(1048576),
    verifier: z.string().max(1048576),
  }),
});
type Issue =
  | "protocol-binding"
  | "baseline-kind"
  | "baseline-digest"
  | "verifier-digest"
  | "baseline-configuration"
  | "verifier-configuration"
  | "host-mismatch"
  | "context-mismatch"
  | "native-mismatch"
  | "budgets-mismatch"
  | "native-binding"
  | "budget-binding"
  | "engine-binding";

/** No files, host sessions, case source or services are opened by this check. */
export function inspectReviewEvaluationPair(
  input: unknown,
  expectedProtocolSha256: string,
) {
  const parsed = reviewEvaluationPairInputSchema.parse(input);
  const { protocol, configurations } = parsed;
  const expected = digest.parse(expectedProtocolSha256);
  const protocolSha256 = sha(JSON.stringify(protocol));
  const issues: Issue[] = [];
  if (protocolSha256 !== expected) issues.push("protocol-binding");
  if (protocol.priorWorkflow.kind !== "declared-comparison-baseline")
    issues.push("baseline-kind");
  const configurationSha256 = {
    priorWorkflow: sha(configurations.priorWorkflow),
    verifier: sha(configurations.verifier),
  };
  if (
    configurationSha256.priorWorkflow !==
    protocol.priorWorkflow.configurationSha256
  )
    issues.push("baseline-digest");
  if (configurationSha256.verifier !== protocol.verifierConfigurationSha256)
    issues.push("verifier-digest");
  const decode = (text: string) => {
    try {
      if (Buffer.byteLength(text) > 1048576) return null;
      return reviewEvaluationArmConfigurationSchema.parse(JSON.parse(text));
    } catch {
      return null;
    }
  };
  const baseline = decode(configurations.priorWorkflow);
  const verifier = decode(configurations.verifier);
  if (
    !baseline ||
    baseline.role !== "priorWorkflow" ||
    baseline.treatment.checktrailEnabled
  )
    issues.push("baseline-configuration");
  if (
    !verifier ||
    verifier.role !== "verifier" ||
    !verifier.treatment.checktrailEnabled
  )
    issues.push("verifier-configuration");
  if (baseline && verifier) {
    for (const [field, issue] of [
      ["host", "host-mismatch"],
      ["context", "context-mismatch"],
      ["native", "native-mismatch"],
      ["budgets", "budgets-mismatch"],
    ] as const) {
      if (!isDeepStrictEqual(baseline[field], verifier[field]))
        issues.push(issue);
    }
    if (
      [baseline, verifier].some(
        (arm) =>
          arm.native.toolsSha256 !==
            protocol.implementation.nativeToolsSha256 ||
          arm.native.environmentSha256 !==
            protocol.implementation.environmentSha256,
      )
    )
      issues.push("native-binding");
    if (
      [baseline, verifier].some(
        (arm) => !isDeepStrictEqual(arm.budgets, protocol.budgets),
      )
    )
      issues.push("budget-binding");
    if (
      verifier.treatment.checktrailEnabled &&
      verifier.treatment.engineArtifactsSha256 !==
        protocol.implementation.engineArtifactsSha256
    )
      issues.push("engine-binding");
  }
  return {
    schemaVersion: 1 as const,
    profile: "prospective-review-pair-settings-v1" as const,
    protocolSha256,
    configurationSha256,
    declaredSettingsMatched: issues.length === 0,
    issues,
    effectiveHostConfigurationVerified: false as const,
    modelAvailabilityVerified: false as const,
    hostIndependenceVerified: false as const,
    nativeToolchainsVerified: false as const,
    cohortReadinessVerified: false as const,
    protocolFrozen: false as const,
    gateAClosed: false as const,
    qualityAssessed: false as const,
    inferenceExecuted: false as const,
    fieldEvaluationExecuted: false as const,
    privateIdentitiesIncluded: false as const,
  };
}
export type ReviewEvaluationPairReport = ReturnType<
  typeof inspectReviewEvaluationPair
>;

/**
 * The plain Codex and Claude comparisons as one declared set. Each host keeps
 * its own pair and protocol; the set exists only to confirm that the two
 * protocols measure the same thing and are reported side by side.
 */
export const reviewEvaluationProtocolSetInputSchema = z.strictObject({
  pairs: z.array(reviewEvaluationPairInputSchema).length(2),
  scoreReporting: z.enum(["separate-per-host", "pooled-across-hosts"]),
});
type SetIssue =
  | "pair-incomplete"
  | "host-duplicate"
  | "cohort-mismatch"
  | "reference-mismatch"
  | "implementation-mismatch"
  | "procedures-mismatch"
  | "budgets-mismatch"
  | "scoring-mismatch"
  | "context-mismatch"
  | "treatment-mismatch"
  | "scores-pooled";

/**
 * Host fields (client, version, executable, model, effort, settings) are
 * expected to differ between the protocols. Everything a score depends on must
 * not: cohort and clusters, reference, implementation, budgets, scoring and
 * every procedure except host isolation, which is necessarily per client. The
 * arms' task and repository-instruction digests must also agree, so both hosts
 * review the same captured assignment, and the verifiers' Checktrail usage
 * instructions must be the same.
 */
export function inspectReviewEvaluationProtocolSet(
  input: unknown,
  expectedProtocolSha256: readonly string[],
) {
  const { pairs, scoreReporting } =
    reviewEvaluationProtocolSetInputSchema.parse(input);
  const pins = z.array(digest).length(2).parse(expectedProtocolSha256);
  const reports = pairs.map((pair, index) =>
    inspectReviewEvaluationPair(pair, pins[index]!),
  );
  const decode = (text: string) => {
    try {
      if (Buffer.byteLength(text) > 1048576) return null;
      return reviewEvaluationArmConfigurationSchema.parse(JSON.parse(text));
    } catch {
      return null;
    }
  };
  const decoded = pairs.map((pair) =>
    decode(pair.configurations.priorWorkflow),
  );
  // The engine digest is already bound to `implementation`.
  const usage = pairs.map((pair) => {
    const treatment = decode(pair.configurations.verifier)?.treatment;
    return treatment?.checktrailEnabled
      ? treatment.usageInstructionsSha256
      : null;
  });
  const hosts = decoded.map((arm) => arm?.host.client ?? null);
  const issues: SetIssue[] = [];
  if (reports.some((report) => !report.declaredSettingsMatched))
    issues.push("pair-incomplete");
  if (hosts[0] !== null && hosts[0] === hosts[1]) issues.push("host-duplicate");
  const [a, b] = pairs.map((pair) => pair.protocol) as [
    ReviewEvaluationProtocol,
    ReviewEvaluationProtocol,
  ];
  const differs = (left: unknown, right: unknown) =>
    !isDeepStrictEqual(left, right);
  // Protocol inspection keys clusters by case id, so row order is not part of the cohort.
  const clusters = (protocol: ReviewEvaluationProtocol) =>
    protocol.caseClusters
      .map((row) => [row.caseId, row.clusterId])
      .sort(([left], [right]) =>
        left! < right! ? -1 : left! > right! ? 1 : 0,
      );
  if (
    a.cohortDeclarationSha256 !== b.cohortDeclarationSha256 ||
    differs(clusters(a), clusters(b)) ||
    differs(
      { kind: a.priorWorkflow.kind, id: a.priorWorkflow.id },
      { kind: b.priorWorkflow.kind, id: b.priorWorkflow.id },
    )
  )
    issues.push("cohort-mismatch");
  if (differs(a.reference, b.reference)) issues.push("reference-mismatch");
  if (differs(a.implementation, b.implementation))
    issues.push("implementation-mismatch");
  const shared = (procedures: ReviewEvaluationProtocol["procedures"]) =>
    Object.entries(procedures).filter(([key]) => key !== "hostIsolationSha256");
  if (differs(shared(a.procedures), shared(b.procedures)))
    issues.push("procedures-mismatch");
  if (differs(a.budgets, b.budgets)) issues.push("budgets-mismatch");
  if (differs(a.scoring, b.scoring)) issues.push("scoring-mismatch");
  if (
    decoded[0] &&
    decoded[1] &&
    differs(decoded[0].context, decoded[1].context)
  )
    issues.push("context-mismatch");
  if (usage[0] && usage[1] && usage[0] !== usage[1])
    issues.push("treatment-mismatch");
  if (scoreReporting !== "separate-per-host") issues.push("scores-pooled");
  return {
    schemaVersion: 1 as const,
    profile: "prospective-review-protocol-set-v1" as const,
    hosts,
    protocolSha256: reports.map((report) => report.protocolSha256),
    pairIssues: reports.map((report) => report.issues),
    declaredSetMatched: issues.length === 0,
    issues,
    scoresPooled: false as const,
    effectiveHostConfigurationVerified: false as const,
    hostIndependenceVerified: false as const,
    cohortReadinessVerified: false as const,
    protocolFrozen: false as const,
    gateAClosed: false as const,
    qualityAssessed: false as const,
    inferenceExecuted: false as const,
    fieldEvaluationExecuted: false as const,
    privateIdentitiesIncluded: false as const,
  };
}
export type ReviewEvaluationProtocolSetReport = ReturnType<
  typeof inspectReviewEvaluationProtocolSet
>;
