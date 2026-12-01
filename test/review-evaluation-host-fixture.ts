import { createHash } from "node:crypto";
import type { ReviewEvaluationArmConfiguration } from "../src/index.js";
import { reviewEvaluationProtocolSchema } from "../src/review-evaluation-protocol.js";
import { protocolFixture } from "./review-evaluation-protocol-fixture.js";

export const sha = (text: string) =>
  createHash("sha256").update(text).digest("hex");

/** Synthetic host declarations; every value is distinct between hosts. */
export const hosts = {
  codex: {
    client: "codex",
    clientVersion: "7.31.9",
    executableSha256: sha("synthetic codex executable 137"),
    requestedModel: "synthetic-codex-model-4f2c",
    reasoningEffort: "xhigh",
    settingsSha256: sha("synthetic codex settings 241"),
  },
  "claude-code": {
    client: "claude-code",
    clientVersion: "4.62.17",
    executableSha256: sha("synthetic claude executable 359"),
    requestedModel: "synthetic-claude-model-8d1e",
    reasoningEffort: null,
    settingsSha256: sha("synthetic claude settings 467"),
  },
} as const satisfies Record<string, ReviewEvaluationArmConfiguration["host"]>;
export type HostClient = keyof typeof hosts;

/**
 * One host's declared pair. `bind` copies the protocol's native, budget and
 * engine digests into both arms first, so a protocol edit stays internally
 * consistent and only a cross-protocol guard can notice it.
 */
export function hostPair(client: HostClient) {
  const { protocol } = protocolFixture();
  const baseline: ReviewEvaluationArmConfiguration = {
    schemaVersion: 1,
    profile: "prospective-review-arm-configuration-v1",
    role: "priorWorkflow",
    host: { ...hosts[client] },
    context: {
      taskSha256: sha("synthetic review task 571"),
      repositoryInstructionsSha256: sha("synthetic instructions 683"),
    },
    native: {
      toolsSha256: protocol.implementation.nativeToolsSha256,
      environmentSha256: protocol.implementation.environmentSha256,
    },
    budgets: structuredClone(protocol.budgets),
    isolation: {
      session: "fresh-per-arm",
      sharedHistory: false,
      sharedOutputs: false,
    },
    treatment: { checktrailEnabled: false },
  };
  const verifier: ReviewEvaluationArmConfiguration = {
    ...structuredClone(baseline),
    role: "verifier",
    treatment: {
      checktrailEnabled: true,
      engineArtifactsSha256: protocol.implementation.engineArtifactsSha256,
      usageInstructionsSha256: sha("synthetic tool usage 797"),
    },
  };
  const bind = () => {
    for (const arm of [baseline, verifier]) {
      arm.native = {
        toolsSha256: protocol.implementation.nativeToolsSha256,
        environmentSha256: protocol.implementation.environmentSha256,
      };
      arm.budgets = structuredClone(protocol.budgets);
    }
    if (verifier.treatment.checktrailEnabled)
      verifier.treatment.engineArtifactsSha256 =
        protocol.implementation.engineArtifactsSha256;
    const priorWorkflow = JSON.stringify(baseline);
    const checked = JSON.stringify(verifier);
    protocol.priorWorkflow.configurationSha256 = sha(priorWorkflow);
    protocol.verifierConfigurationSha256 = sha(checked);
    return {
      input: {
        protocol: structuredClone(protocol),
        configurations: { priorWorkflow, verifier: checked },
      },
      pin: sha(JSON.stringify(reviewEvaluationProtocolSchema.parse(protocol))),
    };
  };
  return { protocol, baseline, verifier, bind };
}
