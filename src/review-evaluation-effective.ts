import { Buffer } from "node:buffer";
import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import { z } from "zod";
import {
  inspectReviewEvaluationPair,
  reviewEvaluationArmConfigurationSchema,
  reviewEvaluationPairInputSchema,
  type ReviewEvaluationArmConfiguration,
} from "./review-evaluation-pair.js";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const name = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/);
const toolName = z.string().min(1).max(256);
const tools = z.array(toolName).max(512);
const sha = (bytes: string) => createHash("sha256").update(bytes).digest("hex");

/**
 * One field per observation; the capture is parsed field by field so that an
 * absent or malformed field is reported as missing instead of failing the
 * whole capture or being read as a default.
 */
const captureFields = {
  client: z.enum(["codex", "claude-code"]),
  clientVersion: name,
  executableSha256: digest,
  requests: z
    .array(z.strictObject({ model: name, tools }))
    .min(1)
    .max(64),
  runtime: z
    .strictObject({
      model: name,
      version: name,
      tools,
      mcpServers: z.array(toolName).max(64),
    })
    .nullable(),
  memory: z.strictObject({
    injectionEnabled: z.boolean(),
    generationEnabled: z.boolean(),
  }),
};
const captureKeys = [
  "schemaVersion",
  "profile",
  ...Object.keys(captureFields),
] as const;
export const reviewArmEffectiveCaptureSchema = z.strictObject({
  schemaVersion: z.literal(1),
  profile: z.literal("non-inference-client-configuration-capture-v1"),
  ...captureFields,
});
export type ReviewArmEffectiveCapture = z.infer<
  typeof reviewArmEffectiveCaptureSchema
>;

export const reviewArmEffectiveFields = [
  "client",
  "clientVersion",
  "executableSha256",
  "requestedModel",
  "toolInventory",
  "memory",
] as const;
type Field = (typeof reviewArmEffectiveFields)[number];
type Status = "matched" | "mismatched" | "missing";
type Issue =
  | "configuration-binding"
  | "configuration-invalid"
  | "capture-profile"
  | "client-missing"
  | "client-mismatch"
  | "client-version-missing"
  | "client-version-drift"
  | "executable-missing"
  | "executable-drift"
  | "model-missing"
  | "model-mismatch"
  | "tools-missing"
  | "tool-inventory-drift"
  | "checktrail-tools-in-baseline"
  | "checktrail-tools-absent"
  | "memory-missing"
  | "memory-injection-enabled"
  | "memory-generation-enabled";

/** Any model-visible tool or MCP server naming Checktrail is treatment access. */
const checktrail = (tool: string) => /checktrail/i.test(tool);
const set = (values: readonly string[]) => [...new Set(values)].sort();

function decodeConfiguration(text: string) {
  try {
    if (Buffer.byteLength(text) > 1048576) return null;
    return reviewEvaluationArmConfigurationSchema.parse(JSON.parse(text));
  } catch {
    return null;
  }
}

function observe(capture: unknown) {
  const record =
    capture !== null && typeof capture === "object" && !Array.isArray(capture)
      ? (capture as Record<string, unknown>)
      : {};
  const field = <K extends keyof typeof captureFields>(key: K) => {
    if (!Object.hasOwn(record, key)) return undefined;
    const parsed = captureFields[key].safeParse(record[key]);
    return parsed.success
      ? (parsed.data as z.infer<(typeof captureFields)[K]>)
      : undefined;
  };
  return {
    recognized:
      record.schemaVersion === 1 &&
      record.profile === "non-inference-client-configuration-capture-v1" &&
      Object.keys(record).every((key) =>
        (captureKeys as readonly string[]).includes(key),
      ),
    client: field("client"),
    clientVersion: field("clientVersion"),
    executableSha256: field("executableSha256"),
    requests: field("requests"),
    runtime: field("runtime"),
    memory: field("memory"),
  };
}

/** Request tools and runtime listings without treatment tools; compared across arms, never reported. */
interface SharedInventory {
  requestTools: string[];
  runtimeTools: string[] | null;
  mcpServers: string[] | null;
}

function evaluate(
  configuration: ReviewEvaluationArmConfiguration | null,
  capture: unknown,
) {
  const observed = observe(capture);
  const status = Object.fromEntries(
    reviewArmEffectiveFields.map((field) => [field, "matched"]),
  ) as Record<Field, Status>;
  const issues = new Set<Issue>();
  const refuse = (field: Field, missing: boolean, issue: Issue) => {
    if (missing) status[field] = "missing";
    else if (status[field] !== "missing") status[field] = "mismatched";
    issues.add(issue);
  };
  if (!observed.recognized) issues.add("capture-profile");
  // Claude's initialization event repeats version, model and tools; Codex has none.
  const runtimeRequired =
    (configuration?.host.client ?? observed.client) === "claude-code";
  const runtime = observed.runtime;
  const runtimeMissing =
    runtime === undefined || (runtimeRequired && runtime === null);

  if (observed.client === undefined) refuse("client", true, "client-missing");
  else if (configuration && observed.client !== configuration.host.client)
    refuse("client", false, "client-mismatch");

  if (observed.clientVersion === undefined || runtimeMissing)
    refuse("clientVersion", true, "client-version-missing");
  if (
    configuration &&
    ((observed.clientVersion !== undefined &&
      observed.clientVersion !== configuration.host.clientVersion) ||
      (runtime && runtime.version !== configuration.host.clientVersion))
  )
    refuse("clientVersion", false, "client-version-drift");

  if (observed.executableSha256 === undefined)
    refuse("executableSha256", true, "executable-missing");
  else if (
    configuration &&
    observed.executableSha256 !== configuration.host.executableSha256
  )
    refuse("executableSha256", false, "executable-drift");

  const requests = observed.requests;
  if (requests === undefined || runtimeMissing)
    refuse("requestedModel", true, "model-missing");
  if (
    configuration &&
    ((requests ?? []).some(
      (request) => request.model !== configuration.host.requestedModel,
    ) ||
      (runtime && runtime.model !== configuration.host.requestedModel))
  )
    refuse("requestedModel", false, "model-mismatch");

  let inventory: SharedInventory | null = null;
  if (requests === undefined || runtimeMissing)
    refuse("toolInventory", true, "tools-missing");
  else {
    const first = set(requests[0]!.tools);
    if (
      requests.some((request) => !isDeepStrictEqual(set(request.tools), first))
    )
      refuse("toolInventory", false, "tool-inventory-drift");
    const exposed = [
      ...first,
      ...(runtime ? [...runtime.tools, ...runtime.mcpServers] : []),
    ];
    if (configuration && !configuration.treatment.checktrailEnabled) {
      if (exposed.some(checktrail))
        refuse("toolInventory", false, "checktrail-tools-in-baseline");
    } else if (configuration && !first.some(checktrail))
      refuse("toolInventory", false, "checktrail-tools-absent");
    inventory = {
      requestTools: first.filter((tool) => !checktrail(tool)),
      runtimeTools: runtime
        ? set(runtime.tools).filter((tool) => !checktrail(tool))
        : null,
      mcpServers: runtime
        ? set(runtime.mcpServers).filter((tool) => !checktrail(tool))
        : null,
    };
  }

  // The arm schema fixes sharedHistory and sharedOutputs to false, so a
  // conforming arm never admits saved-memory injection or memory generation.
  const memory = observed.memory;
  if (memory === undefined) refuse("memory", true, "memory-missing");
  else {
    if (memory.injectionEnabled)
      refuse("memory", false, "memory-injection-enabled");
    if (memory.generationEnabled)
      refuse("memory", false, "memory-generation-enabled");
  }
  return { status, issues, inventory };
}

const unverified = {
  effectiveHostConfigurationVerified: false as const,
  finalCapture: "pending-current-source-acceptance" as const,
  providerMemoryVerified: false as const,
  modelAvailabilityVerified: false as const,
  hostIndependenceVerified: false as const,
  gateAClosed: false as const,
  qualityAssessed: false as const,
  inferenceExecuted: false as const,
  fieldEvaluationExecuted: false as const,
  privateIdentitiesIncluded: false as const,
};

/**
 * Compare one non-inference client capture with the exact declared arm
 * configuration bytes. Nothing is launched or read. A match is reported as
 * effectiveConfigurationMatched; effectiveHostConfigurationVerified stays false
 * because only a capture from the accepted current source can establish it.
 */
export function inspectReviewArmEffectiveConfiguration(
  configuration: string,
  capture: unknown,
  expectedConfigurationSha256: string,
) {
  return inspectArm(configuration, capture, expectedConfigurationSha256).report;
}

function inspectArm(
  configuration: string,
  capture: unknown,
  expectedConfigurationSha256: string,
) {
  const text = z.string().max(1048576).parse(configuration);
  const expected = digest.parse(expectedConfigurationSha256);
  const configurationSha256 = sha(text);
  const declared = decodeConfiguration(text);
  const { status, issues, inventory } = evaluate(declared, capture);
  if (configurationSha256 !== expected) issues.add("configuration-binding");
  if (!declared) issues.add("configuration-invalid");
  for (const field of reviewArmEffectiveFields)
    if (!declared && status[field] === "matched") status[field] = "mismatched";
  const report = {
    schemaVersion: 1 as const,
    profile: "prospective-review-arm-effective-configuration-v1" as const,
    configurationSha256,
    role: declared?.role ?? null,
    fields: status,
    issues: [...issues].sort(),
    effectiveConfigurationMatched: issues.size === 0,
    ...unverified,
  };
  return { report, inventory };
}
export type ReviewArmEffectiveConfigurationReport = ReturnType<
  typeof inspectReviewArmEffectiveConfiguration
>;

export const reviewPairEffectiveInputSchema = z.strictObject({
  pair: reviewEvaluationPairInputSchema,
  captures: z.strictObject({
    priorWorkflow: z.unknown(),
    verifier: z.unknown(),
  }),
});

/**
 * Both arms of one declared pair against their captures. Beyond each arm, the
 * arms' model-visible inventories may differ only by Checktrail tools.
 */
export function inspectReviewPairEffectiveConfiguration(
  input: unknown,
  expectedProtocolSha256: string,
) {
  const { pair, captures } = reviewPairEffectiveInputSchema.parse(input);
  const declared = inspectReviewEvaluationPair(pair, expectedProtocolSha256);
  const baseline = inspectArm(
    pair.configurations.priorWorkflow,
    captures.priorWorkflow,
    pair.protocol.priorWorkflow.configurationSha256,
  );
  const verifier = inspectArm(
    pair.configurations.verifier,
    captures.verifier,
    pair.protocol.verifierConfigurationSha256,
  );
  const arms = { priorWorkflow: baseline.report, verifier: verifier.report };
  const issues: (
    "pair-declaration" | "arm-capture" | "shared-tool-inventory"
  )[] = [];
  if (!declared.declaredSettingsMatched) issues.push("pair-declaration");
  if (
    !arms.priorWorkflow.effectiveConfigurationMatched ||
    !arms.verifier.effectiveConfigurationMatched
  )
    issues.push("arm-capture");
  else if (!isDeepStrictEqual(baseline.inventory, verifier.inventory))
    issues.push("shared-tool-inventory");
  return {
    schemaVersion: 1 as const,
    profile: "prospective-review-pair-effective-configuration-v1" as const,
    protocolSha256: declared.protocolSha256,
    declaredIssues: declared.issues,
    arms,
    issues,
    effectiveConfigurationMatched: issues.length === 0,
    ...unverified,
  };
}
export type ReviewPairEffectiveConfigurationReport = ReturnType<
  typeof inspectReviewPairEffectiveConfiguration
>;
