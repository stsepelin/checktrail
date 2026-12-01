import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { Client } from "@modelcontextprotocol/client";
import { StdioClientTransport } from "@modelcontextprotocol/client/stdio";
import { fileURLToPath } from "node:url";
import { fixture, nodeManifest } from "./helpers.js";
import {
  inspectReviewArmEffectiveConfiguration as inspectArm,
  inspectReviewPairEffectiveConfiguration as inspectPair,
  reviewArmChecktrailToolNames,
  reviewArmEffectiveCaptureSchema,
  reviewArmEffectiveFields,
} from "../src/index.js";
// @ts-expect-error Development probe module intentionally has no production type declarations.
import * as evidence from "../../scripts/review-client-request-evidence.mjs";
import {
  hostPair,
  hosts,
  sha,
  type HostClient,
} from "./review-evaluation-host-fixture.js";

const {
  inspectClientRequest,
  inspectClientEvents,
  inspectClientMemoryControls,
  effectiveConfigurationCapture,
  parseClientVersion,
  clientExecutableSha256,
} = evidence;

const source =
  'export function decision(value){return value === "case-563";}\n';
const assignment = {
  source,
  system: "Synthetic pinned system policy 619",
  prompt: JSON.stringify({ files: [{ path: "subject.mjs", content: source }] }),
};
const sessionId = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
const output = '{"result":"synthetic 727"}';
const gateway = ["mcp__eval__evaluation_files", "mcp__eval__evaluation_read"];
const treatment = ["mcp__eval__checktrail_validate"];
const codexMemory = [
  "-c",
  "memories.use_memories=false",
  "--config",
  "memories.generate_memories=false",
];
const claudeMemory = {
  environment: { CLAUDE_CODE_DISABLE_AUTO_MEMORY: "1" },
  settings: { autoMemoryEnabled: false },
};

interface Observation {
  role: "priorWorkflow" | "verifier";
  versionOutput: string;
  runtimeVersion: string;
  executableSha256: string;
  model: string;
  runtimeModel: string;
  requestTools: string[][];
  malformedRequest: boolean;
  unnamedTool: boolean;
  extraToolEntries: Record<string, unknown>[];
  extraEvents: Record<string, unknown>[];
  runtimeTools: string[];
  mcpServers: string[];
  codexArgs: string[];
  claudeEnvironment: Record<string, string>;
  claudeSettings: Record<string, unknown>;
}

/** What an exact client run would show, before any test edit. */
function observation(
  client: HostClient,
  role: Observation["role"],
): Observation {
  const host = hosts[client];
  const tools = role === "verifier" ? [...gateway, ...treatment] : gateway;
  return {
    role,
    versionOutput:
      client === "codex"
        ? "codex-cli " + host.clientVersion + "\n"
        : host.clientVersion + " (Claude Code)\n",
    runtimeVersion: host.clientVersion,
    executableSha256: host.executableSha256,
    model: host.requestedModel,
    runtimeModel: host.requestedModel,
    requestTools: [[...tools]],
    malformedRequest: false,
    unnamedTool: false,
    extraToolEntries: [],
    extraEvents: [],
    runtimeTools: [...tools],
    mcpServers: ["eval"],
    codexArgs: [...codexMemory],
    claudeEnvironment: { ...claudeMemory.environment },
    claudeSettings: { ...claudeMemory.settings },
  };
}

/** Feed a synthetic run through the development evidence module, as the probe would. */
function capture(client: HostClient, seen: Observation) {
  const kind = client === "codex" ? "codex" : "claude";
  const message = {
    role: "user",
    content: [
      {
        type: kind === "codex" ? "input_text" : "text",
        text: assignment.prompt,
      },
    ],
  };
  const bodies: Record<string, unknown>[] = seen.requestTools.map((tools) => ({
    model: seen.model,
    [kind === "codex" ? "input" : "messages"]: [message],
    tools: [
      ...tools.map((name) => ({ type: "function", name })),
      ...(seen.unnamedTool ? [null] : []),
      ...seen.extraToolEntries,
    ],
  }));
  // Otherwise exact, but its input is not a list of messages.
  if (seen.malformedRequest)
    bodies.push({
      model: seen.model,
      [kind === "codex" ? "input" : "messages"]: message,
      tools: seen.requestTools[0]!.map((name) => ({ type: "function", name })),
    });
  const requests = bodies.map((body) =>
    inspectClientRequest(body, assignment, [], []),
  );
  const events =
    kind === "codex"
      ? [
          { type: "thread.started", thread_id: sessionId },
          {
            type: "item.completed",
            item: { type: "agent_message", text: output },
          },
          { type: "turn.completed" },
        ]
      : [
          {
            type: "system",
            subtype: "init",
            session_id: sessionId,
            model: seen.runtimeModel,
            claude_code_version: seen.runtimeVersion,
            tools: seen.runtimeTools,
            mcp_servers: seen.mcpServers.map((name) => ({
              name,
              status: "connected",
            })),
          },
          {
            type: "result",
            subtype: "success",
            is_error: false,
            result: output,
          },
        ];
  return effectiveConfigurationCapture({
    kind,
    versionOutput: seen.versionOutput,
    executableSha256: seen.executableSha256,
    requests,
    events: inspectClientEvents(
      [...events, ...seen.extraEvents]
        .map((event) => JSON.stringify(event))
        .join("\n"),
      kind,
      seen.runtimeModel,
      seen.runtimeVersion,
      output,
    ),
    memory: inspectClientMemoryControls(
      kind,
      seen.codexArgs,
      seen.claudeEnvironment,
      seen.claudeSettings,
    ),
  });
}

function arm(
  client: HostClient,
  role: Observation["role"],
  edit: (seen: Observation) => void = () => {},
) {
  const pair = hostPair(client);
  const { input } = pair.bind();
  const text = input.configurations[role];
  const seen = observation(client, role);
  edit(seen);
  const captured = capture(client, seen);
  return {
    captured,
    report: inspectArm(text, captured, sha(text)),
    inspect: (value: unknown) => inspectArm(text, value, sha(text)),
  };
}
const clients = ["codex", "claude-code"] as const;
const roles = ["priorWorkflow", "verifier"] as const;
const matched = Object.fromEntries(
  reviewArmEffectiveFields.map((field) => [field, "matched"]),
);
function refused(
  report: ReturnType<typeof inspectArm>,
  fields: Record<string, string>,
  issues: string[],
  label: string,
) {
  assert.equal(report.effectiveConfigurationMatched, false, label);
  assert.deepEqual(report.fields, { ...matched, ...fields }, label);
  assert.deepEqual(report.issues, [...issues].sort(), label);
  assert.equal(report.effectiveHostConfigurationVerified, false, label);
}

test("effective configuration matches an exact synthetic capture for each host and arm but leaves host verification pending", () => {
  for (const client of clients)
    for (const role of roles) {
      const { report, captured } = arm(client, role);
      assert.equal(
        reviewArmEffectiveCaptureSchema.parse(captured).client,
        client,
      );
      assert.equal(report.effectiveConfigurationMatched, true, client + role);
      assert.deepEqual(report.fields, matched);
      assert.deepEqual(report.issues, []);
      assert.equal(report.role, role);
      assert.equal(report.effectiveHostConfigurationVerified, false);
      assert.equal(report.finalCapture, "pending-current-source-acceptance");
      assert.equal(report.providerMemoryVerified, false);
      assert.equal(report.inferenceExecuted, false);
      const text = JSON.stringify(report);
      for (const secret of [
        hosts[client].requestedModel,
        hosts[client].clientVersion,
        "evaluation_read",
      ])
        assert.ok(!text.includes(secret), secret);
    }
});

test("effective configuration refuses Checktrail tools in the baseline and their absence in the verifier", () => {
  for (const client of clients) {
    const exposed = arm(client, "priorWorkflow", (seen) => {
      seen.requestTools[0]!.push("mcp__eval__checktrail_validate");
      seen.runtimeTools.push("mcp__eval__checktrail_validate");
    });
    refused(
      exposed.report,
      { toolInventory: "mismatched" },
      ["checktrail-tools-in-baseline"],
      client,
    );
    const missing = arm(client, "verifier", (seen) => {
      seen.requestTools = [[...gateway]];
      seen.runtimeTools = [...gateway];
    });
    refused(
      missing.report,
      { toolInventory: "mismatched" },
      ["checktrail-tools-absent"],
      client,
    );
    const drift = arm(client, "priorWorkflow", (seen) => {
      seen.requestTools.push([...gateway, "web_search"]);
    });
    refused(
      drift.report,
      { toolInventory: "mismatched" },
      ["tool-inventory-drift"],
      client,
    );
    // The same names in another order and repeated are one inventory.
    const reordered = arm(client, "priorWorkflow", (seen) => {
      seen.requestTools.push([...gateway].reverse(), [...gateway, gateway[0]!]);
    });
    assert.equal(reordered.report.effectiveConfigurationMatched, true, client);
  }
  // Claude also lists tools and MCP servers in its initialization event.
  for (const edit of [
    (seen: Observation) => seen.runtimeTools.push("mcp__checktrail__plan"),
    (seen: Observation) => seen.mcpServers.push("checktrail"),
  ])
    refused(
      arm("claude-code", "priorWorkflow", edit).report,
      { toolInventory: "mismatched" },
      ["checktrail-tools-in-baseline"],
      "claude runtime listing",
    );
});

test("effective configuration refuses client version drift executable hash drift and a different requested model", () => {
  for (const client of clients) {
    refused(
      arm(client, "priorWorkflow", (seen) => {
        seen.versionOutput = seen.versionOutput.replace(
          hosts[client].clientVersion,
          hosts[client].clientVersion + "1",
        );
      }).report,
      { clientVersion: "mismatched" },
      ["client-version-drift"],
      client,
    );
    refused(
      arm(client, "verifier", (seen) => {
        seen.executableSha256 = sha("patched executable 1009");
      }).report,
      { executableSha256: "mismatched" },
      ["executable-drift"],
      client,
    );
    refused(
      arm(client, "priorWorkflow", (seen) => {
        seen.model = "synthetic-other-model-1013";
      }).report,
      { requestedModel: "mismatched" },
      ["model-mismatch"],
      client,
    );
    const other = client === "codex" ? "claude-code" : "codex";
    const foreign = arm(client, "priorWorkflow");
    const swapped = { ...foreign.captured, client: other };
    refused(
      foreign.inspect(swapped),
      { client: "mismatched" },
      ["client-mismatch"],
      client,
    );
  }
  // Claude's initialization event is checked even when the request agrees.
  refused(
    arm("claude-code", "verifier", (seen) => {
      seen.runtimeVersion = "4.62.18";
    }).report,
    { clientVersion: "mismatched" },
    ["client-version-drift"],
    "claude runtime version",
  );
  refused(
    arm("claude-code", "verifier", (seen) => {
      seen.runtimeModel = "synthetic-other-model-1019";
    }).report,
    { requestedModel: "mismatched" },
    ["model-mismatch"],
    "claude runtime model",
  );
});

test("effective configuration refuses enabled memory injection or generation", () => {
  const codex = [
    [["-c", "memories.use_memories=false"], ["memory-generation-enabled"]],
    [["-c", "memories.generate_memories=false"], ["memory-injection-enabled"]],
    [
      [...codexMemory, "-c", "memories.use_memories=true"],
      ["memory-injection-enabled"],
    ],
    [[], ["memory-generation-enabled", "memory-injection-enabled"]],
    // Codex applies every accepted assignment form in order.
    [
      [...codexMemory, "--config=memories.use_memories=true"],
      ["memory-injection-enabled"],
    ],
    [
      [...codexMemory, "-cmemories.generate_memories=true"],
      ["memory-generation-enabled"],
    ],
    // A parent-table assignment replaces both dotted settings.
    [
      [
        ...codexMemory,
        "-c",
        "memories={use_memories=true,generate_memories=true}",
      ],
      ["memory-generation-enabled", "memory-injection-enabled"],
    ],
    // After the terminator an argument is prompt text, not a control.
    [
      [
        "-c",
        "memories.use_memories=false",
        "--",
        "-cmemories.generate_memories=false",
      ],
      ["memory-generation-enabled"],
    ],
    // An override this parser cannot resolve is not evidence of a disabled control.
    [
      [...codexMemory, "-c", 'memories."use_memories"=true'],
      ["memory-generation-enabled", "memory-injection-enabled"],
    ],
    [
      [...codexMemory, "memories.generate_memories=true"],
      ["memory-generation-enabled"],
    ],
    [
      [...codexMemory, "--config", "memories.use_memories =true"],
      ["memory-injection-enabled"],
    ],
  ] as const;
  for (const [args, issues] of codex)
    refused(
      arm("codex", "priorWorkflow", (seen) => {
        seen.codexArgs = [...args];
      }).report,
      { memory: "mismatched" },
      [...issues],
      args.join(" "),
    );
  for (const edit of [
    (seen: Observation) => {
      seen.claudeEnvironment = {};
    },
    (seen: Observation) => {
      seen.claudeEnvironment.CLAUDE_CODE_DISABLE_AUTO_MEMORY = "0";
    },
    (seen: Observation) => {
      seen.claudeSettings = {};
    },
    (seen: Observation) => {
      seen.claudeSettings.autoMemoryEnabled = "false";
    },
  ])
    refused(
      arm("claude-code", "verifier", edit).report,
      { memory: "mismatched" },
      ["memory-generation-enabled", "memory-injection-enabled"],
      "claude memory",
    );
});

test("effective configuration refuses every missing or malformed capture field instead of passing it", () => {
  const consequences: Record<string, Record<HostClient, string[]>> = {
    schemaVersion: { codex: [], "claude-code": [] },
    profile: { codex: [], "claude-code": [] },
    client: { codex: ["client"], "claude-code": ["client"] },
    clientVersion: {
      codex: ["clientVersion"],
      "claude-code": ["clientVersion"],
    },
    executableSha256: {
      codex: ["executableSha256"],
      "claude-code": ["executableSha256"],
    },
    requests: {
      codex: ["requestedModel", "toolInventory"],
      "claude-code": ["requestedModel", "toolInventory"],
    },
    runtime: {
      codex: ["clientVersion", "requestedModel", "toolInventory"],
      "claude-code": ["clientVersion", "requestedModel", "toolInventory"],
    },
    memory: { codex: ["memory"], "claude-code": ["memory"] },
  };
  assert.deepEqual(
    Object.keys(consequences).sort(),
    Object.keys(reviewArmEffectiveCaptureSchema.shape).sort(),
  );
  for (const client of clients)
    for (const key of Object.keys(reviewArmEffectiveCaptureSchema.shape)) {
      const exact = arm(client, "priorWorkflow");
      const capture = { ...exact.captured } as Record<string, unknown>;
      delete capture[key];
      const report = exact.inspect(capture);
      assert.equal(report.effectiveConfigurationMatched, false, client + key);
      for (const field of consequences[key]![client])
        assert.equal(
          report.fields[field as keyof typeof report.fields],
          "missing",
          client + key + field,
        );
      if (key === "schemaVersion" || key === "profile")
        assert.deepEqual(report.issues, ["capture-profile"], key);
    }
  // Null is not absence for Codex: its capture states that no runtime event exists.
  assert.equal(arm("codex", "priorWorkflow").captured.runtime, null);
  const claude = arm("claude-code", "priorWorkflow");
  refused(
    claude.inspect({ ...claude.captured, runtime: null }),
    {
      clientVersion: "missing",
      requestedModel: "missing",
      toolInventory: "missing",
    },
    ["client-version-missing", "model-missing", "tools-missing"],
    "claude without initialization event",
  );
  for (const memory of [
    { injectionEnabled: false },
    { generationEnabled: false },
    { injectionEnabled: 0, generationEnabled: 0 },
    null,
  ]) {
    const exact = arm("codex", "priorWorkflow");
    refused(
      exact.inspect({ ...exact.captured, memory }),
      { memory: "missing" },
      ["memory-missing"],
      JSON.stringify(memory),
    );
  }
  // A malformed request keeps its slot in the capture, so it cannot be dropped.
  for (const client of clients)
    refused(
      arm(client, "priorWorkflow", (seen) => {
        seen.malformedRequest = true;
      }).report,
      { requestedModel: "missing", toolInventory: "missing" },
      ["model-missing", "tools-missing"],
      client + " malformed request",
    );
  const none = arm("codex", "priorWorkflow");
  refused(
    none.inspect({ ...none.captured, requests: [] }),
    { requestedModel: "missing", toolInventory: "missing" },
    ["model-missing", "tools-missing"],
    "no inference request",
  );
  refused(
    none.inspect({ ...none.captured, extraField: "PRIVATE_SENTINEL" }),
    {},
    ["capture-profile"],
    "unknown capture field",
  );
  for (const value of [null, [], "capture", 137])
    assert.deepEqual(
      Object.values(none.inspect(value).fields),
      reviewArmEffectiveFields.map(() => "missing"),
    );
});

test("effective configuration binds the exact declared configuration bytes", () => {
  const pair = hostPair("codex");
  const { input } = pair.bind();
  const text = input.configurations.priorWorkflow;
  const captured = capture("codex", observation("codex", "priorWorkflow"));
  assert.deepEqual(
    inspectArm(text, captured, sha("another configuration")).issues,
    ["configuration-binding"],
  );
  const invalid = inspectArm("{}", captured, sha("{}"));
  assert.equal(invalid.effectiveConfigurationMatched, false);
  assert.deepEqual(invalid.issues, ["configuration-invalid"]);
  assert.ok(
    Object.values(invalid.fields).every((status) => status !== "matched"),
  );
});

test("effective pair configuration allows the arms to differ only by Checktrail tools", () => {
  for (const client of clients) {
    const pair = hostPair(client);
    const { input, pin } = pair.bind();
    const run = (
      baseline: (seen: Observation) => void = () => {},
      verifier: (seen: Observation) => void = () => {},
    ) => {
      const seen = {
        priorWorkflow: observation(client, "priorWorkflow"),
        verifier: observation(client, "verifier"),
      };
      baseline(seen.priorWorkflow);
      verifier(seen.verifier);
      return inspectPair(
        {
          pair: input,
          captures: {
            priorWorkflow: capture(client, seen.priorWorkflow),
            verifier: capture(client, seen.verifier),
          },
        },
        pin,
      );
    };
    const exact = run();
    assert.equal(exact.effectiveConfigurationMatched, true, client);
    assert.deepEqual(exact.issues, []);
    assert.equal(exact.effectiveHostConfigurationVerified, false);
    assert.ok(!JSON.stringify(exact).includes("evaluation_read"));
    const extra = run((seen) => {
      seen.requestTools[0]!.push("web_search");
    });
    assert.equal(extra.arms.priorWorkflow.effectiveConfigurationMatched, true);
    assert.equal(extra.arms.verifier.effectiveConfigurationMatched, true);
    assert.deepEqual(extra.issues, ["shared-tool-inventory"], client);
    const verifierExtra = run(undefined, (seen) => {
      seen.requestTools[0]!.push("shell");
    });
    assert.deepEqual(verifierExtra.issues, ["shared-tool-inventory"], client);
    const drifted = run(undefined, (seen) => {
      seen.model = "synthetic-other-model-1031";
    });
    assert.deepEqual(drifted.issues, ["arm-capture"], client);
    assert.deepEqual(drifted.arms.verifier.issues, ["model-mismatch"]);
    const stale = inspectPair(
      {
        pair: input,
        captures: {
          priorWorkflow: capture(client, observation(client, "priorWorkflow")),
          verifier: capture(client, observation(client, "verifier")),
        },
      },
      sha("stale protocol"),
    );
    assert.deepEqual(stale.issues, ["pair-declaration"]);
    assert.deepEqual(stale.declaredIssues, ["protocol-binding"]);
  }
  const claude = hostPair("claude-code");
  const { input, pin } = claude.bind();
  const runtimeExtra = inspectPair(
    {
      pair: input,
      captures: {
        priorWorkflow: capture("claude-code", {
          ...observation("claude-code", "priorWorkflow"),
          mcpServers: ["eval", "browser"],
        }),
        verifier: capture(
          "claude-code",
          observation("claude-code", "verifier"),
        ),
      },
    },
    pin,
  );
  assert.deepEqual(runtimeExtra.issues, ["shared-tool-inventory"]);
});

test("client evidence helpers parse versions hash executables and read memory controls", async () => {
  assert.equal(parseClientVersion("codex", "codex-cli 7.31.9\n"), "7.31.9");
  assert.equal(
    parseClientVersion("claude", "4.62.17 (Claude Code)\n"),
    "4.62.17",
  );
  assert.equal(parseClientVersion("codex", undefined), null);
  const directory = await mkdtemp(
    path.join(tmpdir(), "checktrail-executable-"),
  );
  try {
    const file = path.join(directory, "client-1049");
    await writeFile(file, "synthetic executable bytes 1049");
    assert.equal(
      await clientExecutableSha256(file),
      sha("synthetic executable bytes 1049"),
    );
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
  assert.deepEqual(inspectClientMemoryControls("codex", codexMemory, {}, {}), {
    injectionEnabled: false,
    generationEnabled: false,
  });
  assert.deepEqual(
    inspectClientMemoryControls(
      "codex",
      [
        "--config=memories.use_memories=false",
        "-cmemories.generate_memories=false",
      ],
      {},
      {},
    ),
    { injectionEnabled: false, generationEnabled: false },
  );
  // A longer key sharing the prefix, or a value without its flag, is not a control.
  assert.deepEqual(
    inspectClientMemoryControls(
      "codex",
      [
        "-c",
        "memories.use_memories_v2=false",
        "--config",
        "memories.generate_memoriesfalse",
        "memories.generate_memories=false",
      ],
      {},
      {},
    ),
    { injectionEnabled: true, generationEnabled: true },
  );
  assert.deepEqual(
    inspectClientMemoryControls(
      "claude",
      [],
      claudeMemory.environment,
      claudeMemory.settings,
    ),
    { injectionEnabled: false, generationEnabled: false },
  );
});

test("effective configuration identifies Checktrail by exact tool identifiers and server namespace", () => {
  for (const client of clients) {
    for (const tool of [
      "mcp__renamed__validation_run",
      "mcp__renamed__review_run",
      "checktrail_plan",
      "mcp__checktrail__unlisted_tool",
      "mcp__CheckTrail__unlisted_tool",
    ])
      refused(
        arm(client, "priorWorkflow", (seen) => {
          seen.requestTools[0]!.push(tool);
        }).report,
        { toolInventory: "mismatched" },
        ["checktrail-tools-in-baseline"],
        client + " " + tool,
      );
    // A name that merely mentions the product, or contains a Checktrail name
    // after a non-MCP prefix, is an ordinary tool.
    for (const tool of ["mcp__tools__not_checktrail", "company__review_run"]) {
      const mention = arm(client, "priorWorkflow", (seen) => {
        seen.requestTools[0]!.push(tool);
        seen.runtimeTools.push(tool);
      });
      assert.equal(
        mention.report.effectiveConfigurationMatched,
        true,
        client + " " + tool,
      );
      refused(
        arm(client, "verifier", (seen) => {
          seen.requestTools = [[...gateway, tool]];
          seen.runtimeTools = [...gateway, tool];
        }).report,
        { toolInventory: "mismatched" },
        ["checktrail-tools-absent"],
        client + " verifier with only " + tool,
      );
    }
    refused(
      arm(client, "verifier", (seen) => {
        seen.requestTools = [[...gateway, "mcp__tools__not_checktrail"]];
        seen.runtimeTools = [...gateway, "mcp__tools__not_checktrail"];
      }).report,
      { toolInventory: "mismatched" },
      ["checktrail-tools-absent"],
      client + " verifier with a lookalike",
    );
  }
  refused(
    arm("claude-code", "priorWorkflow", (seen) => {
      seen.mcpServers.push("checktrail");
    }).report,
    { toolInventory: "mismatched" },
    ["checktrail-tools-in-baseline"],
    "claude checktrail server",
  );
});

test("Checktrail tool identifiers cover every tool the MCP server registers", async (t) => {
  const root = await fixture(t, { "package.json": nodeManifest });
  for (const args of [[], ["--allow-execution"]]) {
    const client = new Client({
      name: "checktrail-test-client",
      version: "1.0.0",
    });
    const transport = new StdioClientTransport({
      command: process.execPath,
      args: [
        fileURLToPath(new URL("../src/cli.js", import.meta.url)),
        "serve",
        "--root",
        root,
        ...args,
      ],
      stderr: "pipe",
    });
    try {
      await client.connect(transport);
      const listed = (await client.listTools()).tools.map((tool) => tool.name);
      assert.ok(listed.length >= 20, String(listed.length));
      for (const tool of listed)
        assert.ok(
          (reviewArmChecktrailToolNames as readonly string[]).includes(tool),
          tool,
        );
    } finally {
      await client.close();
    }
  }
});

test("effective configuration refuses ambiguous runtime evidence unnamed tools and foreign runtime evidence", () => {
  const init = (tools: string[]) => ({
    type: "system",
    subtype: "init",
    session_id: sessionId,
    model: hosts["claude-code"].requestedModel,
    claude_code_version: hosts["claude-code"].clientVersion,
    tools,
    mcp_servers: [{ name: "checktrail", status: "connected" }],
  });
  refused(
    arm("claude-code", "priorWorkflow", (seen) => {
      seen.extraEvents = [init([...gateway, "mcp__checktrail__review_run"])];
    }).report,
    {
      clientVersion: "missing",
      requestedModel: "missing",
      toolInventory: "missing",
    },
    ["client-version-missing", "model-missing", "tools-missing"],
    "second initialization event",
  );
  refused(
    arm("claude-code", "priorWorkflow", (seen) => {
      seen.extraEvents = [
        {
          type: "assistant",
          session_id: "ffeeddcc-bbaa-4988-8766-554433221100",
        },
      ];
    }).report,
    {
      clientVersion: "missing",
      requestedModel: "missing",
      toolInventory: "missing",
    },
    ["client-version-missing", "model-missing", "tools-missing"],
    "inconsistent session ids",
  );
  for (const client of clients) {
    for (const edit of [
      (seen: Observation) => {
        seen.unnamedTool = true;
      },
      (seen: Observation) => {
        seen.extraToolEntries = [{ type: "function" }];
      },
      (seen: Observation) => {
        seen.extraToolEntries = [
          {
            type: "namespace",
            name: "eval",
            tools: [{ type: "function", name: "checktrail_validate" }],
          },
        ];
      },
    ])
      refused(
        arm(client, "priorWorkflow", edit).report,
        { toolInventory: "missing" },
        ["tools-missing"],
        client + " unidentified tool entry",
      );
    // A built-in is identified by its type; both arms then expose it.
    const builtIn = arm(client, "priorWorkflow", (seen) => {
      seen.extraToolEntries = [{ type: "web_search" }];
    });
    assert.equal(builtIn.report.effectiveConfigurationMatched, true, client);
  }
  const codex = arm("codex", "priorWorkflow");
  refused(
    codex.inspect({
      ...codex.captured,
      runtime: {
        model: hosts.codex.requestedModel,
        version: hosts.codex.clientVersion,
        tools: gateway,
        mcpServers: ["eval"],
      },
    }),
    {
      clientVersion: "mismatched",
      requestedModel: "mismatched",
      toolInventory: "mismatched",
    },
    ["runtime-unexpected"],
    "codex runtime object",
  );
});

test("effective configuration refuses a standalone arm whose role and treatment disagree", () => {
  const pair = hostPair("codex");
  const role = (
    configuration: typeof pair.baseline,
    captureRole: Observation["role"],
  ) => {
    const text = JSON.stringify(configuration);
    return inspectArm(
      text,
      capture("codex", observation("codex", captureRole)),
      sha(text),
    );
  };
  const untreatedVerifier = role(
    { ...structuredClone(pair.baseline), role: "verifier" },
    "priorWorkflow",
  );
  assert.equal(untreatedVerifier.effectiveConfigurationMatched, false);
  assert.deepEqual(untreatedVerifier.issues, ["configuration-treatment"]);
  const treatedBaseline = role(
    { ...structuredClone(pair.verifier), role: "priorWorkflow" },
    "verifier",
  );
  assert.equal(treatedBaseline.effectiveConfigurationMatched, false);
  assert.deepEqual(treatedBaseline.issues, ["configuration-treatment"]);
});

test("effective configuration reports each malformed observation on its own field", () => {
  for (const client of clients) {
    const exact = arm(client, "priorWorkflow");
    const requests = exact.captured.requests as {
      model: string;
      tools: string[];
    }[];
    refused(
      exact.inspect({
        ...exact.captured,
        requests: [{ model: requests[0]!.model }],
      }),
      { toolInventory: "missing" },
      ["tools-missing"],
      client + " request without tools",
    );
    refused(
      exact.inspect({
        ...exact.captured,
        requests: [{ model: "synthetic-other-model-1051" }],
      }),
      { requestedModel: "mismatched", toolInventory: "missing" },
      ["model-mismatch", "tools-missing"],
      client + " mismatched model beside missing tools",
    );
    refused(
      exact.inspect({
        ...exact.captured,
        requests: [{ ...requests[0], channel: "PRIVATE_SENTINEL" }],
      }),
      {},
      ["capture-profile"],
      client + " unknown request field",
    );
  }
  const claude = arm("claude-code", "priorWorkflow");
  const runtime = claude.captured.runtime as Record<string, unknown>;
  const withoutServers = { ...runtime };
  delete withoutServers.mcpServers;
  refused(
    claude.inspect({ ...claude.captured, runtime: withoutServers }),
    { toolInventory: "missing" },
    ["tools-missing"],
    "claude runtime without servers",
  );
  refused(
    claude.inspect({ ...claude.captured, runtime: { ...runtime, version: 7 } }),
    { clientVersion: "missing" },
    ["client-version-missing"],
    "claude runtime version malformed",
  );
});
