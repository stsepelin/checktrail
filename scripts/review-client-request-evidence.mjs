import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { realpath } from "node:fs/promises";

// Development evidence only. Never retain native request prose or credentials.
export function inspectClientRequest(
  body,
  assignment,
  hiddenCanaries,
  priorAssignments,
) {
  const validObject =
    body !== null && typeof body === "object" && !Array.isArray(body);
  const input = validObject ? (body.input ?? body.messages ?? []) : [];
  const validInput = Array.isArray(input);
  const validTools =
    validObject && (body.tools === undefined || Array.isArray(body.tools));
  const strings = [];
  const walk = (value, at = []) => {
    if (typeof value === "string") strings.push({ at: at.join("/"), value });
    else if (Array.isArray(value))
      value.forEach((child, index) => walk(child, [...at, index]));
    else if (value !== null && typeof value === "object")
      Object.entries(value).forEach(([key, child]) =>
        walk(child, [...at, key]),
      );
  };
  walk(body);
  const text = (item) =>
    typeof item.content === "string"
      ? [item.content]
      : Array.isArray(item.content)
        ? item.content
            .filter(
              (part) => part?.type === "input_text" || part?.type === "text",
            )
            .map((part) => part.text)
            .filter((value) => typeof value === "string")
        : [];
  const userTexts = validInput
    ? input.filter((item) => item?.role === "user").flatMap(text)
    : [];
  const exactAssignmentTexts = userTexts.filter(
    (value) => value === assignment.prompt,
  );
  const sourceIncluded = exactAssignmentTexts.some((value) => {
    try {
      return JSON.parse(value).files.some(
        (file) =>
          file.path === "subject.mjs" && file.content === assignment.source,
      );
    } catch {
      return false;
    }
  });
  // A marker inside the exact assigned source packet is data, not a host instruction.
  const outsideAssignment = strings.filter(
    ({ value }) => value !== assignment.prompt && value !== assignment.system,
  );
  const hostRules = outsideAssignment.filter(
    ({ value }) =>
      value.includes("The review bar") ||
      value.includes("Shared agent environments on this Mac"),
  );
  const contains = (markers) =>
    strings.some(({ value }) =>
      markers.some((marker) => value.includes(marker)),
    );
  const counts = {
    selectedAssignment: exactAssignmentTexts.length,
    other: userTexts.length - exactAssignmentTexts.length,
    total: userTexts.length,
  };
  return {
    malformedRequest: !validObject || !validInput || !validTools,
    model: validObject && typeof body.model === "string" ? body.model : null,
    tools: validTools
      ? (body.tools ?? []).map((tool) => tool?.name ?? tool?.type ?? "unknown")
      : ["unknown"],
    // A function needs its own name; only a built-in is identified by its
    // type. A compound entry (a namespace or nested tool list) hides its
    // members, so it leaves the inventory unidentified.
    toolsIdentified:
      validTools &&
      (body.tools ?? []).every(
        (tool) =>
          tool !== null &&
          typeof tool === "object" &&
          !Array.isArray(tool) &&
          tool.type !== "namespace" &&
          !Object.hasOwn(tool, "tools") &&
          !Object.hasOwn(tool, "functions") &&
          (typeof tool.name === "string" ||
            (tool.name === undefined &&
              typeof tool.type === "string" &&
              tool.type !== "function")),
      ),
    inputRoles: validInput
      ? input.map((item) => item?.role ?? item?.type ?? "unknown")
      : [],
    userTextCounts: counts,
    assignedSourceIncluded: sourceIncluded,
    originalCanariesIncluded: contains(hiddenCanaries),
    priorAssignmentIncluded: contains(priorAssignments),
    previousResponse:
      validObject && Object.hasOwn(body, "previous_response_id"),
    conversation: validObject && Object.hasOwn(body, "conversation"),
    agentInstructionMessages: outsideAssignment
      .filter(
        ({ value }) =>
          value.includes("# AGENTS.md instructions for") ||
          value.includes("# CLAUDE.md"),
      )
      .map(({ at }) => at),
    hostReviewRulesDetected: hostRules.length > 0,
    hostReviewRulesLocations: hostRules.map(({ at }) => at),
    additionalInstructionScope: "not-fully-classified",
  };
}

// Inspect native JSON events without exposing error prose or client paths.
export function inspectClientEvents(
  stdout,
  kind,
  expectedModel,
  expectedVersion,
  expectedOutput,
) {
  const events = [];
  let malformedEventStream = false;
  for (const line of stdout.split("\n").filter((value) => value.trim())) {
    try {
      const event = JSON.parse(line);
      if (!event || typeof event !== "object" || Array.isArray(event))
        malformedEventStream = true;
      else events.push(event);
    } catch {
      malformedEventStream = true;
    }
  }
  const starts = events.filter((event) =>
    kind === "codex"
      ? event.type === "thread.started"
      : event.type === "system" && event.subtype === "init",
  );
  const start = starts[0];
  const session = kind === "codex" ? start?.thread_id : start?.session_id;
  const nativeSessionId =
    typeof session === "string" &&
    /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(
      session,
    )
      ? session
      : null;
  const completions = events.filter((event) =>
    kind === "codex"
      ? event.type === "turn.completed"
      : event.type === "result" &&
        event.subtype === "success" &&
        event.is_error === false,
  );
  const outputTexts = events
    .filter(
      (event) =>
        event.type === "item.completed" && event.item?.type === "agent_message",
    )
    .map((event) => event.item.text);
  const outputContractObserved =
    kind === "codex"
      ? outputTexts.length === 1 && outputTexts[0] === expectedOutput
      : completions.length === 1 && completions[0].result === expectedOutput;
  const modelMetadataFallback = events.some(
    (event) =>
      typeof event.item?.message === "string" &&
      event.item.message.includes("Defaulting to fallback metadata"),
  );
  return {
    malformedEventStream,
    nativeSessionId,
    inconsistentSessionIds: events.some(
      (event) =>
        typeof event.session_id === "string" &&
        event.session_id !== nativeSessionId,
    ),
    singleNativeSessionStart: starts.length === 1 && nativeSessionId !== null,
    nativeCompletionObserved: completions.length === 1,
    outputContractObserved,
    runtimeModelObserved:
      kind === "claude" ? start?.model === expectedModel : null,
    runtimeVersionObserved:
      kind === "claude" ? start?.claude_code_version === expectedVersion : null,
    runtimeToolsAbsent:
      kind === "claude"
        ? Array.isArray(start?.tools) && start.tools.length === 0
        : null,
    runtimeMcpAbsent:
      kind === "claude"
        ? Array.isArray(start?.mcp_servers) && start.mcp_servers.length === 0
        : null,
    runtimeModel:
      kind === "claude" && typeof start?.model === "string"
        ? start.model
        : null,
    runtimeVersion:
      kind === "claude" && typeof start?.claude_code_version === "string"
        ? start.claude_code_version
        : null,
    runtimeTools:
      kind === "claude" && Array.isArray(start?.tools)
        ? start.tools.map((tool) => (typeof tool === "string" ? tool : null))
        : null,
    runtimeMcpServers:
      kind === "claude" && Array.isArray(start?.mcp_servers)
        ? start.mcp_servers.map((server) =>
            typeof server === "string"
              ? server
              : typeof server?.name === "string"
                ? server.name
                : null,
          )
        : null,
    modelMetadataFallback,
  };
}

// The version text each client prints for `--version`, as the operator pins it.
export function parseClientVersion(kind, stdout) {
  if (typeof stdout !== "string") return null;
  const text = stdout.trim();
  return kind === "codex"
    ? text.replace(/^codex-cli /, "")
    : text.replace(/ \(Claude Code\)$/, "");
}

// Hash the resolved executable bytes; a PATH lookup is the caller's decision.
export async function clientExecutableSha256(executable) {
  const hash = createHash("sha256");
  for await (const chunk of createReadStream(await realpath(executable)))
    hash.update(chunk);
  return hash.digest("hex");
}

/**
 * Launch-side memory controls handed to the child process. Codex applies its
 * `-c`/`--config` assignments in order (`-c k=v`, `--config k=v`,
 * `--config=k=v`, `-ck=v`), so the last one for a key decides. Any other
 * argument naming the key is an override this parser cannot read and counts as
 * enabled. Claude needs both the environment switch and the explicit setting.
 * An absent control counts as enabled. Provider-side retention is not
 * observable here.
 */
export function inspectClientMemoryControls(kind, args, environment, settings) {
  if (kind === "codex") {
    const assignments = [];
    for (let index = 0; index < args.length; index++) {
      const arg = String(args[index]);
      // Everything after the terminator is positional, such as the prompt.
      if (arg === "--") break;
      if ((arg === "-c" || arg === "--config") && index + 1 < args.length)
        assignments.push({ text: String(args[++index]), recognized: true });
      else if (arg.startsWith("--config="))
        assignments.push({ text: arg.slice(9), recognized: true });
      else if (arg.startsWith("-c") && !arg.startsWith("--"))
        assignments.push({ text: arg.slice(2), recognized: true });
      else assignments.push({ text: arg, recognized: false });
    }
    // Any other assignment under `memories` (a parent table such as
    // `memories={...}`, a quoted key) may set the key in a way this parser does
    // not resolve, as may any other argument naming it.
    const keys = ["memories.use_memories", "memories.generate_memories"];
    const last = (key) => {
      let value = null;
      for (const { text, recognized } of assignments) {
        const assignment = text.trimStart();
        const assigned = assignment.split("=", 1)[0].trim();
        if (recognized && assigned === key)
          value = assignment.slice(assignment.indexOf("=") + 1).trim();
        else if (recognized && keys.includes(assigned)) continue;
        else if (
          (recognized && assigned.includes("memories")) ||
          text.includes(key)
        )
          value = "unrecognized";
      }
      return value;
    };
    return {
      injectionEnabled: last("memories.use_memories") !== "false",
      generationEnabled: last("memories.generate_memories") !== "false",
    };
  }
  const disabled =
    environment?.CLAUDE_CODE_DISABLE_AUTO_MEMORY === "1" &&
    settings?.autoMemoryEnabled === false;
  return { injectionEnabled: !disabled, generationEnabled: !disabled };
}

/**
 * Assemble the capture read by inspectReviewArmEffectiveConfiguration from one
 * non-inference client run: its `--version` output, executable digest, the
 * inference-path request records from inspectClientRequest, its
 * inspectClientEvents result and its launch memory controls. A malformed
 * request, or a tool entry without a name, keeps its slot with null fields so
 * the inspector refuses it. Runtime values come only from a well-formed stream
 * with exactly one initialization event and one session id.
 */
export function effectiveConfigurationCapture({
  kind,
  versionOutput,
  executableSha256,
  requests,
  events,
  memory,
}) {
  const ambiguous =
    events.malformedEventStream ||
    events.inconsistentSessionIds ||
    !events.singleNativeSessionStart;
  return {
    schemaVersion: 1,
    profile: "non-inference-client-configuration-capture-v1",
    client:
      kind === "codex" ? "codex" : kind === "claude" ? "claude-code" : null,
    clientVersion: parseClientVersion(kind, versionOutput),
    executableSha256,
    requests: requests.map((record) => ({
      model: record.malformedRequest ? null : record.model,
      tools:
        record.malformedRequest || record.toolsIdentified !== true
          ? null
          : record.tools,
    })),
    runtime:
      kind === "claude"
        ? ambiguous
          ? { model: null, version: null, tools: null, mcpServers: null }
          : {
              model: events.runtimeModel,
              version: events.runtimeVersion,
              tools: events.runtimeTools,
              mcpServers: events.runtimeMcpServers,
            }
        : null,
    memory,
  };
}
