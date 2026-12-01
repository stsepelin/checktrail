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
  | "configuration-treatment"
  | "runtime-unexpected"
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

/**
 * Model-visible names that give an arm Checktrail: the evaluation gateway's two
 * treatment tools and every tool the Checktrail MCP server can register. The
 * test suite fails when the server registers a name missing here.
 */
export const reviewArmChecktrailToolNames = [
  "checktrail_plan",
  "checktrail_validate",
  "architecture_validation",
  "contract_validation",
  "finding_comparison",
  "import_context",
  "mutation_experiment",
  "project_context",
  "review_benchmark",
  "review_calibration_apply",
  "review_calibration_fit",
  "review_context",
  "review_findings",
  "review_guidance",
  "review_hypotheses",
  "review_multi_score",
  "review_paired_score",
  "review_probe",
  "review_provenance",
  "review_receipt",
  "review_refute",
  "review_run",
  "review_score",
  "review_verify",
  "review_workflow",
  "runtime_comparison",
  "validation_archive_read",
  "validation_plan",
  "validation_report",
  "validation_run",
] as const;
const treatmentNames = new Set<string>(reviewArmChecktrailToolNames);
/**
 * Both clients expose MCP tools as `mcp__<server>__<tool>`. Such a tool is
 * treatment access when its tool part is a Checktrail name or its server is
 * `checktrail`; any other name must itself be a Checktrail name. An MCP server
 * named `checktrail` is treatment access by itself.
 */
const checktrail = (tool: string) => {
  const parts = tool.split("__");
  if (parts.length >= 3 && parts[0] === "mcp")
    return (
      treatmentNames.has(parts.slice(2).join("__")) ||
      parts[1]!.toLowerCase() === "checktrail"
    );
  return treatmentNames.has(tool);
};
const checktrailServer = (server: string) =>
  server.toLowerCase() === "checktrail";
const set = (values: readonly string[]) => [...new Set(values)].sort();

function decodeConfiguration(text: string) {
  try {
    if (Buffer.byteLength(text) > 1048576) return null;
    return reviewEvaluationArmConfigurationSchema.parse(JSON.parse(text));
  } catch {
    return null;
  }
}

/** Parse a value against one schema; anything else is absent. */
function maybe<T extends z.ZodType>(schema: T, value: unknown) {
  const parsed = schema.safeParse(value);
  return parsed.success ? (parsed.data as z.infer<T>) : undefined;
}
const plain = (value: unknown): Record<string, unknown> | null =>
  value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
const only = (record: Record<string, unknown>, keys: readonly string[]) =>
  Object.keys(record).every((key) => keys.includes(key));

/**
 * Each observation is parsed on its own, so one malformed value marks only its
 * own field missing and the others are still compared.
 */
function observe(capture: unknown) {
  const record = plain(capture) ?? {};
  const field = <K extends keyof typeof captureFields>(
    key: K,
  ): z.infer<(typeof captureFields)[K]> | undefined =>
    Object.hasOwn(record, key)
      ? (maybe(captureFields[key], record[key]) as
          z.infer<(typeof captureFields)[K]> | undefined)
      : undefined;
  let recognized =
    record.schemaVersion === 1 &&
    record.profile === "non-inference-client-configuration-capture-v1" &&
    only(record, captureKeys);
  const rawRequests = record.requests;
  const requests =
    Array.isArray(rawRequests) &&
    rawRequests.length >= 1 &&
    rawRequests.length <= 64
      ? rawRequests.map((entry) => {
          const row = plain(entry) ?? {};
          if (!only(row, ["model", "tools"])) recognized = false;
          return {
            model: maybe(name, row.model),
            tools: maybe(tools, row.tools),
          };
        })
      : undefined;
  let runtime:
    | {
        model: string | undefined;
        version: string | undefined;
        tools: string[] | undefined;
        mcpServers: string[] | undefined;
      }
    | null
    | undefined;
  if (!Object.hasOwn(record, "runtime")) runtime = undefined;
  else if (record.runtime === null) runtime = null;
  else {
    const row = plain(record.runtime) ?? {};
    if (!only(row, ["model", "version", "tools", "mcpServers"]))
      recognized = false;
    runtime = {
      model: maybe(name, row.model),
      version: maybe(name, row.version),
      tools: maybe(tools, row.tools),
      mcpServers: maybe(z.array(toolName).max(64), row.mcpServers),
    };
  }
  return {
    recognized,
    client: field("client"),
    clientVersion: field("clientVersion"),
    executableSha256: field("executableSha256"),
    requests,
    runtime,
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
  const declared = configuration?.host;
  // Claude's initialization event repeats version, model and tools; Codex has
  // none, so a Codex capture must state `runtime: null`.
  const client = declared?.client ?? observed.client;
  const runtime = observed.runtime;
  const runtimeAbsent =
    runtime === undefined || (client === "claude-code" && runtime === null);
  if (client === "codex" && runtime) {
    for (const field of [
      "clientVersion",
      "requestedModel",
      "toolInventory",
    ] as const)
      refuse(field, false, "runtime-unexpected");
  }

  if (observed.client === undefined) refuse("client", true, "client-missing");
  else if (declared && observed.client !== declared.client)
    refuse("client", false, "client-mismatch");

  const versions = [
    observed.clientVersion,
    ...(runtime ? [runtime.version] : []),
  ];
  if (runtimeAbsent || versions.includes(undefined))
    refuse("clientVersion", true, "client-version-missing");
  if (
    declared &&
    versions.some(
      (value) => value !== undefined && value !== declared.clientVersion,
    )
  )
    refuse("clientVersion", false, "client-version-drift");

  if (observed.executableSha256 === undefined)
    refuse("executableSha256", true, "executable-missing");
  else if (declared && observed.executableSha256 !== declared.executableSha256)
    refuse("executableSha256", false, "executable-drift");

  const requests = observed.requests;
  const models = [
    ...(requests ?? []).map((request) => request.model),
    ...(runtime ? [runtime.model] : []),
  ];
  if (requests === undefined || runtimeAbsent || models.includes(undefined))
    refuse("requestedModel", true, "model-missing");
  if (
    declared &&
    models.some(
      (value) => value !== undefined && value !== declared.requestedModel,
    )
  )
    refuse("requestedModel", false, "model-mismatch");

  let inventory: SharedInventory | null = null;
  const lists = (requests ?? []).map((request) => request.tools);
  if (
    requests === undefined ||
    runtimeAbsent ||
    lists.includes(undefined) ||
    (runtime &&
      (runtime.tools === undefined || runtime.mcpServers === undefined))
  )
    refuse("toolInventory", true, "tools-missing");
  const known = lists.filter((list) => list !== undefined).map(set);
  if (known.some((list) => !isDeepStrictEqual(list, known[0])))
    refuse("toolInventory", false, "tool-inventory-drift");
  const requestTools = set(known.flat());
  const runtimeTools = runtime?.tools ? set(runtime.tools) : [];
  const servers = runtime?.mcpServers ? set(runtime.mcpServers) : [];
  const enabled = configuration?.treatment.checktrailEnabled;
  if (
    enabled === false &&
    ([...requestTools, ...runtimeTools].some(checktrail) ||
      servers.some(checktrailServer))
  )
    refuse("toolInventory", false, "checktrail-tools-in-baseline");
  if (enabled === true && known.some((list) => !list.some(checktrail)))
    refuse("toolInventory", false, "checktrail-tools-absent");
  if (status.toolInventory !== "missing")
    inventory = {
      requestTools: requestTools.filter((tool) => !checktrail(tool)),
      runtimeTools: runtime
        ? runtimeTools.filter((tool) => !checktrail(tool))
        : null,
      mcpServers: runtime
        ? servers.filter((server) => !checktrailServer(server))
        : null,
    };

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
  // The pair inspector refuses these too; a standalone arm must not rely on it.
  if (
    declared &&
    declared.treatment.checktrailEnabled !== (declared.role === "verifier")
  )
    issues.add("configuration-treatment");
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
