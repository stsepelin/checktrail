// Read-only enumeration of the producer and input identities named by the
// Gate A selection sources, mapped onto the A02 reconciliation record.
//
// Nothing here executes project code or reaches the network: the sources are
// read as text and JSON data only.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

export const MAP_PATH = "docs/gate-a-a02-identity-map.v1.json";
export const RECORD_PATH = "docs/GATE-A-A02-RECONCILIATION.md";

// A \${...} template is part of the URL, so its suffix stays in the identity.
const URL_PATTERN = /https?:\/\/(?:\$\{[^}\s"'`]*\}|[^\s"'<>`\\)\]}])+/gu;
const IMAGE_PATTERN =
  /(?<![\w./:-])(?:[a-z0-9][a-z0-9.-]*(?::\d+)?\/)?[a-z0-9][a-z0-9._-]*(?:\/[a-z0-9][a-z0-9._-]*)*(?::[\w.-]+)?@sha256:[0-9a-f]{64}/gu;
// An archive is named by its file name, alone or at the end of a relative
// path; a URL is enumerated as a URL instead.
const ARCHIVE_PATTERN =
  /"(?![a-z][a-z0-9+.-]*:\/\/)(?:[^"\s]*\/)?([A-Za-z0-9][A-Za-z0-9._+~%-]*\.(?:tar\.gz|tgz|tar\.xz|txz|tar\.bz2|tar\.zst|zip|deb|udeb|dsc|jar|nupkg|whl|crate|gem|pkg|dmg|msi|apk))"/gu;
const XCODE_PATTERN = /\/Applications\/(Xcode[\w.-]*)\.app/gu;
const GIT_LABEL_PATTERN =
  /(?<![\w./-])([A-Za-z0-9][\w.-]*\/[A-Za-z0-9][\w.-]*)@([0-9a-f]{40})(?![0-9a-f])/gu;
const GIT_KEY_PAIRS = [
  ["repository", "commit"],
  ["repository", "sourceCommit"],
  ["sourceRepository", "sourceCommit"],
  ["gitlinkRepository", "gitlinkCommit"],
  ["repository", "sourceDigest"],
  ["org.opencontainers.image.source", "org.opencontainers.image.revision"],
];
const SETUP_LANGUAGES = "node|go|python|php|java|dotnet|ruby|rust";
const COMPONENT_NAME_KEYS = [
  "name",
  "expectedName",
  "package",
  "id",
  "component",
  "module",
];
const ARCHIVE_NAME =
  /(?:^|\/)([A-Za-z0-9][A-Za-z0-9._+~%-]*\.(?:tar\.gz|tgz|tar\.xz|txz|tar\.bz2|tar\.zst|zip|deb|udeb|dsc|jar|nupkg|whl|crate|gem|pkg|dmg|msi|apk))$/u;
const PIN_NAME_KEYS = ["url", "file", "name", "filename", "fileName", "path"];

function listFiles(root, relative) {
  const absolute = path.join(root, relative);
  const found = [];
  for (const entry of readdirSync(absolute, { withFileTypes: true })) {
    const child = path.posix.join(relative, entry.name);
    if (entry.isDirectory()) found.push(...listFiles(root, child));
    else if (entry.isFile()) found.push(child);
  }
  return found;
}

function globToRegExp(glob) {
  let pattern = "";
  for (let index = 0; index < glob.length; index += 1) {
    const char = glob[index];
    if (char === "*" && glob[index + 1] === "*") {
      pattern += ".*";
      index += 1;
      if (glob[index + 1] === "/") index += 1;
    } else if (char === "*") pattern += "[^/]*";
    else pattern += char.replace(/[.+?^${}()|[\]\\]/gu, "\\$&");
  }
  return new RegExp("^" + pattern + "$", "u");
}

// The selection sources are directory trees and globs, so a file added under
// them later is enumerated without editing this script.
export function selectionSourceFiles(root, sources) {
  const files = new Set();
  for (const source of sources) {
    const base = source.directory;
    let stat;
    try {
      stat = statSync(path.join(root, base));
    } catch {
      throw new Error("Selection source directory is missing: " + base);
    }
    if (!stat.isDirectory()) {
      files.add(base);
      continue;
    }
    const include = source.include.map(globToRegExp);
    const matched = listFiles(root, base).filter((file) =>
      include.some((rule) => rule.test(path.posix.relative(base, file))),
    );
    if (matched.length === 0)
      throw new Error("Selection source matches no file: " + base);
    for (const file of matched) files.add(file);
  }
  return [...files].sort();
}

function add(identities, key, kind, location) {
  let entry = identities.get(key);
  if (!entry) {
    entry = { key, kind, sources: [] };
    identities.set(key, entry);
  }
  if (!entry.sources.includes(location)) entry.sources.push(location);
}

function trimUrl(url) {
  return url.replace(/[.,;:]+$/u, "");
}

function lineOf(text, index) {
  let line = 1;
  for (let at = text.indexOf("\n"); at !== -1 && at < index;) {
    line += 1;
    at = text.indexOf("\n", at + 1);
  }
  return line;
}

function scanText(identities, file, text) {
  const lines = text.split("\n");
  lines.forEach((line, index) => {
    const location = file + ":" + (index + 1);
    for (const match of line.matchAll(URL_PATTERN))
      add(identities, "url:" + trimUrl(match[0]), "url", location);
    for (const match of line.matchAll(IMAGE_PATTERN))
      add(identities, "image:" + match[0], "image", location);
    for (const match of line.matchAll(XCODE_PATTERN))
      add(identities, "xcode:" + match[1], "xcode", location);
    for (const match of line.matchAll(GIT_LABEL_PATTERN))
      add(identities, gitKey(match[1], match[2]), "git", location);
  });
}

// A repository is named by its owner/name pair whatever URL form spells it.
function gitKey(repository, commit) {
  const name = repository
    .replace(/^https?:\/\/github\.com\//u, "")
    .replace(/\.git$/u, "");
  return "git:" + name + "@" + commit;
}

function scanJson(identities, file, text) {
  const lines = text.split("\n");
  lines.forEach((line, index) => {
    for (const match of line.matchAll(ARCHIVE_PATTERN))
      add(
        identities,
        "archive:" + match[1],
        "archive",
        file + ":" + (index + 1),
      );
  });
  const data = JSON.parse(text);
  // Locate each component object by the line of its version value, searched
  // forward from the previous hit so repeated versions keep distinct lines.
  let cursor = 0;
  let gitCursor = 0;
  const visit = (value, parent) => {
    if (Array.isArray(value)) {
      for (const item of value) visit(item, parent);
      return;
    }
    if (value === null || typeof value !== "object") return;
    const nameKey = COMPONENT_NAME_KEYS.find(
      (key) => typeof value[key] === "string",
    );
    const paired = new Set();
    for (const [repositoryKey, commitKey] of GIT_KEY_PAIRS) {
      const repository = value[repositoryKey];
      const commit = value[commitKey];
      if (typeof repository !== "string" || typeof commit !== "string")
        continue;
      paired.add(commitKey);
      if (!/^[0-9a-f]{40}$/u.test(commit)) continue;
      const found =
        findMember(text, commitKey, commit, gitCursor) ??
        lineOfToken(text, commitKey, commit);
      gitCursor = found.next;
      add(
        identities,
        gitKey(repository, commit),
        "git",
        file + ":" + found.line,
      );
    }
    // A commit pinned without a repository beside it, such as a profile's
    // cargoCommit, is still a selection: its field names what it selects.
    for (const [key, commit] of Object.entries(value)) {
      if (paired.has(key) || !/commit$/iu.test(key)) continue;
      if (typeof commit !== "string" || !/^[0-9a-f]{40}$/u.test(commit))
        continue;
      const found = lineOfToken(text, key, commit);
      add(
        identities,
        "commit:" + key + "@" + commit,
        "commit",
        file + ":" + found.line,
      );
    }
    // A content pin binds an artifact's bytes to its name, so different
    // bytes under the same name or URL are a different identity.
    if (
      typeof value.sha256 === "string" &&
      /^[0-9a-f]{64}$/u.test(value.sha256)
    ) {
      let base = null;
      for (const key of PIN_NAME_KEYS) {
        const named = value[key];
        if (typeof named !== "string") continue;
        if (/^https?:\/\//u.test(named)) base = "url:" + trimUrl(named);
        else {
          const archive = ARCHIVE_NAME.exec(named);
          if (archive) base = "archive:" + archive[1];
        }
        if (base) break;
      }
      if (base) {
        const found = lineOfToken(text, "sha256", value.sha256);
        add(
          identities,
          "pin:" + base + "#" + value.sha256,
          "pin",
          file + ":" + found.line,
        );
      }
    }
    if (typeof value.version === "string" && nameKey) {
      const found =
        findMember(text, "version", value.version, cursor) ??
        lineOfToken(text, "version", value.version);
      cursor = found.next;
      add(
        identities,
        "component:" + parent + ":" + value[nameKey] + "@" + value.version,
        "component",
        file + ":" + found.line,
      );
    }
    // A versions table selects each tool it names, as the carrier's npm.
    if (parent === "versions")
      for (const [tool, version] of Object.entries(value)) {
        if (typeof version !== "string") continue;
        const found = lineOfToken(text, tool, version);
        add(
          identities,
          "version:" + tool + "@" + version,
          "version",
          file + ":" + found.line,
        );
      }
    for (const [key, child] of Object.entries(value)) visit(child, key);
  };
  visit(data, "");
  if (file === "docs/gate-a-profiles.v1.json")
    scanProfiles(identities, file, text, data);
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/gu, "\\$&");
}

// The position of a JSON member, wherever the file puts its whitespace.
function findMember(text, key, value, from = 0) {
  const pattern = new RegExp(
    escapeRegExp(JSON.stringify(key)) +
      "\\s*:\\s*" +
      escapeRegExp(JSON.stringify(value)),
    "gu",
  );
  pattern.lastIndex = from;
  const match = pattern.exec(text);
  return match === null
    ? null
    : { line: lineOf(text, match.index), next: match.index + match[0].length };
}

function lineOfToken(text, key, value, from = 0) {
  const found = findMember(text, key, value, from);
  if (found === null)
    throw new Error("Cannot locate " + JSON.stringify(key) + ": " + value);
  return found;
}

function scanProfiles(identities, file, text, data) {
  let cursor = text.indexOf('"toolVersions"');
  for (const [tool, version] of Object.entries(data.toolVersions)) {
    const found = lineOfToken(text, tool, version, cursor);
    cursor = found.next;
    add(
      identities,
      "tool:" + tool + "@" + version,
      "tool",
      file + ":" + found.line,
    );
  }
  cursor = text.indexOf('"runtimeProfiles"');
  for (const profile of data.runtimeProfiles) {
    const found = lineOfToken(text, "id", profile.id, cursor);
    cursor = found.next;
    const location = file + ":" + found.line;
    add(identities, "node-runtime:" + profile.node, "node-runtime", location);
    if (profile.runnerLabel)
      add(identities, "runner:" + profile.runnerLabel, "runner", location);
    const os = profile.osFamily ?? profile.hostOsFamily;
    if (os) add(identities, "os:" + os, "os", location);
  }
  cursor = text.indexOf('"contextGrammarPins"');
  for (const pin of data.contextGrammarPins) {
    const found = lineOfToken(text, "commit", pin.commit, cursor);
    cursor = found.next;
    add(
      identities,
      gitKey(pin.repository, pin.commit),
      "git",
      file + ":" + found.line,
    );
  }
}

// A matrix value or a runner label becomes the identity its key selects.
function workflowValue(identities, key, value, location) {
  if (value === "" || value.startsWith("$")) return;
  if (key === "os" || key === "runs-on")
    add(identities, "runner:" + value, "runner", location);
  else if (/^[0-9]/u.test(value))
    add(identities, "setup:" + key + "-version=" + value, "setup", location);
}

function yamlScalars(flow) {
  return flow
    .split(",")
    .map((item) => item.trim().replace(/^["']|["']$/gu, ""))
    .filter((item) => item !== "");
}

function scanWorkflow(identities, file, text) {
  const listKey = new RegExp(
    "^(\\s*)(?:-\\s*)?(" +
      SETUP_LANGUAGES +
      "|os|runs-on):\\s*(.*?)\\s*(?:#.*)?$",
    "u",
  );
  let block = null;
  text.split("\n").forEach((line, index) => {
    const location = file + ":" + (index + 1);
    // An expression such as ${{ matrix.node }} names no identity itself; the
    // matrix values it selects are enumerated where the matrix lists them,
    // as a scalar, a flow sequence or a block sequence.
    if (block !== null) {
      const item = /^(\s*)-\s*["']?([^\s"'#]+)/u.exec(line);
      if (item && item[1].length > block.indent) {
        workflowValue(identities, block.key, item[2], location);
        return;
      }
      if (line.trim() !== "") block = null;
    }
    const uses = /^\s*(?:-\s*)?uses:\s*["']?([^\s"'#]+)/u.exec(line);
    if (uses) add(identities, "action:" + uses[1], "action", location);
    const setup = new RegExp(
      "^\\s*(?:-\\s*)?((?:" +
        SETUP_LANGUAGES +
        ")-version):\\s*[\"']?([^\\s\"'#$]+)",
      "u",
    ).exec(line);
    if (setup)
      add(identities, "setup:" + setup[1] + "=" + setup[2], "setup", location);
    const keyed = listKey.exec(line);
    if (!keyed) return;
    const [, indent, key, rest] = keyed;
    if (rest === "") block = { key, indent: indent.length };
    else if (rest.startsWith("["))
      for (const value of yamlScalars(rest.replace(/^\[|\]$/gu, "")))
        workflowValue(identities, key, value, location);
    else
      workflowValue(
        identities,
        key,
        rest.replace(/^["']|["']$/gu, ""),
        location,
      );
  });
}

function scanDockerfile(identities, file, text) {
  text.split("\n").forEach((line, index) => {
    const location = file + ":" + (index + 1);
    const from = /^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)/iu.exec(line);
    if (from && !from[1].includes("@sha256:"))
      add(identities, "image:" + from[1], "image", location);
    if (/\bapk\s+add\b/u.test(line))
      for (const match of line.matchAll(
        /(?<=\s)([a-z0-9][\w.+-]*)=([\w.+~-]+)/gu,
      ))
        add(identities, "apk:" + match[1] + "=" + match[2], "apk", location);
  });
}

export function enumerateIdentities(root, map) {
  const identities = new Map();
  const files = selectionSourceFiles(root, map.sources);
  for (const file of files) {
    const text = readFileSync(path.join(root, file), "utf8");
    scanText(identities, file, text);
    if (file.endsWith(".json")) scanJson(identities, file, text);
    else if (/^\.github\/workflows\/.*\.ya?ml$/u.test(file))
      scanWorkflow(identities, file, text);
    else if (/Dockerfile/u.test(path.posix.basename(file)))
      scanDockerfile(identities, file, text);
  }
  return {
    files,
    identities: [...identities.values()].sort((a, b) =>
      a.key < b.key ? -1 : a.key > b.key ? 1 : 0,
    ),
  };
}

// Row IDs are the first cell of every record table row whose header starts
// with "Row"; ruling IDs are the first cell of the rulings table.
export function recordIds(markdown) {
  const rows = new Set();
  const rulings = new Set();
  let table = null;
  for (const line of markdown.split("\n")) {
    if (!line.startsWith("|")) {
      table = null;
      continue;
    }
    const cells = line.split("|").map((cell) => cell.trim());
    const first = cells[1];
    if (table === null) {
      table = first === "Row" ? rows : first === "ID" ? rulings : undefined;
      continue;
    }
    if (table === undefined || /^-+$/u.test(first)) continue;
    table.add(first);
  }
  return { rows, rulings };
}

export function matchedDigest(keys) {
  return createHash("sha256")
    .update([...keys].sort().join("\n"))
    .digest("hex");
}

export function classify(identities, map, markdown) {
  const { rows, rulings } = recordIds(markdown);
  const rules = map.rules.map((rule) => ({
    ...rule,
    regex: new RegExp(rule.match, "u"),
    // Every source pattern must match at least one location of the identity.
    sourceRegexes: [rule.source ?? []]
      .flat()
      .map((source) => new RegExp(source, "u")),
    matched: [],
  }));
  const problems = [];
  for (const rule of rules) {
    const hasRow = Array.isArray(rule.row) && rule.row.length > 0;
    const hasExclusion =
      rule.exclusion !== null && typeof rule.exclusion === "object";
    if (hasRow === hasExclusion || ("row" in rule && !hasRow))
      problems.push(
        "Rule " +
          rule.match +
          " needs exactly one of a nonempty row list or an exclusion",
      );
    for (const row of [rule.row ?? []].flat())
      if (!rows.has(row))
        problems.push(
          "Rule " +
            rule.match +
            " names row " +
            row +
            ", which the record lacks",
        );
    if (rule.exclusion) {
      if (!rulings.has(rule.exclusion.ruling))
        problems.push(
          "Rule " +
            rule.match +
            " cites ruling " +
            rule.exclusion.ruling +
            ", which the record lacks",
        );
      if (!rule.exclusion.reason)
        problems.push("Exclusion " + rule.match + " has no reason");
    }
  }
  const unmapped = [];
  const mapped = [];
  for (const identity of identities) {
    // A pin is classified with the rule of the identity it pins; its key joins
    // that rule's reviewed set, so changed bytes change the rule's digest.
    const key =
      identity.kind === "pin"
        ? identity.key.slice(4).replace(/#[0-9a-f]{64}$/u, "")
        : identity.key;
    const rule = rules.find(
      (candidate) =>
        candidate.regex.test(key) &&
        candidate.sourceRegexes.every((source) =>
          identity.sources.some((location) => source.test(location)),
        ),
    );
    if (!rule) {
      unmapped.push(identity);
      continue;
    }
    rule.matched.push(identity.key);
    mapped.push({
      ...identity,
      row: rule.row,
      exclusion: rule.exclusion?.ruling,
    });
  }
  for (const identity of unmapped)
    problems.push(
      "Unmapped selected identity " +
        identity.key +
        " (" +
        identity.sources.slice(0, 3).join(", ") +
        ")",
    );
  for (const rule of rules) {
    if (rule.matched.length !== rule.count)
      problems.push(
        "Rule " +
          rule.match +
          " expects " +
          rule.count +
          " identities and matches " +
          rule.matched.length,
      );
    // The digest binds the rule to the identities it was reviewed with, so a
    // one-for-one replacement fails as an addition does.
    else if (matchedDigest(rule.matched) !== rule.keysSha256)
      problems.push(
        "Rule " + rule.match + " matches identities other than those reviewed",
      );
  }
  return { problems, mapped, unmapped };
}

export function check(root) {
  const map = JSON.parse(readFileSync(path.join(root, MAP_PATH), "utf8"));
  const markdown = readFileSync(path.join(root, RECORD_PATH), "utf8");
  const { files, identities } = enumerateIdentities(root, map);
  return { files, identities, ...classify(identities, map, markdown) };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const root = path.resolve(args.find((arg) => !arg.startsWith("--")) ?? ".");
  const result = check(root);
  if (args.includes("--list"))
    for (const identity of result.mapped.concat(result.unmapped))
      process.stdout.write(
        JSON.stringify({
          key: identity.key,
          row: identity.row ?? null,
          exclusion: identity.exclusion ?? null,
          sources: identity.sources,
        }) + "\n",
      );
  else
    process.stdout.write(
      JSON.stringify({
        files: result.files.length,
        identities: result.identities.length,
        problems: result.problems,
      }) + "\n",
    );
  process.exitCode = result.problems.length === 0 ? 0 : 1;
}
