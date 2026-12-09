import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { TextDecoder } from "node:util";
import { gunzipSync } from "node:zlib";
import { createHash } from "node:crypto";
import {
  closeSync,
  constants,
  fstatSync,
  lstatSync,
  openSync,
  readSync,
  readdirSync,
  realpathSync,
} from "node:fs";
import path from "node:path";
import process from "node:process";

import { inspectPangoCompleteTextBinding } from "./pango-complete-text-binding.mjs";
const directory = "docs/measurements/artifact-identities-2026-10-21";
const indexName = "artifact-evidence-index.v1.json";
const records = {
  "scala2.json": "scala2",
  "fantomas.json": "fantomas",
  "random-provider.json": "random-provider",
  "wasm-toolchain.json": "wasm-toolchain",
};
const referenceKeys = new Set([
  "retainedDistributionNotices",
  "retainedSignatureAndNoticeInputs",
  "retainedNoticeInputs",
  "retainedNotices",
  "retainedInputs",
  "retainedInput",
  "publicKey",
  "signature",
]);
const maximumFile = 2 * 1024 * 1024;
const maximumTotal = 8 * 1024 * 1024;
const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");
function relative(value) {
  assert.ok(
    typeof value === "string" &&
      value.length > 0 &&
      value.length <= 512 &&
      !/[\\\0:]/u.test(value) &&
      !path.posix.isAbsolute(value) &&
      !path.win32.isAbsolute(value) &&
      value.split("/").every((part) => part && part !== "." && part !== ".."),
    "Noncanonical relative evidence path",
  );
  return value;
}
function entries(values, label) {
  assert.ok(Array.isArray(values) && values.length > 0 && values.length <= 256);
  const result = new Map();
  for (const entry of values) {
    const name = relative(entry.file);
    assert.ok(!result.has(name), label + " contains a duplicate path: " + name);
    assert.ok(
      Number.isSafeInteger(entry.bytes) &&
        entry.bytes > 0 &&
        entry.bytes <= maximumFile,
      "Invalid declared byte count: " + name,
    );
    assert.match(entry.sha256, /^[a-f0-9]{64}$/u, "Invalid SHA-256: " + name);
    result.set(name, entry);
  }
  return result;
}
try {
  assert.equal(
    process.argv.length,
    3,
    "Usage: audit-selected-artifact-evidence.mjs ROOT",
  );
  const root = realpathSync(process.argv[2]);
  const evidence = path.join(root, directory);
  let totalBytes = 0;
  function read(base, name, expected) {
    relative(name);
    const file = path.join(base, ...name.split("/"));
    assert.equal(
      realpathSync(file),
      file,
      "Evidence crosses a symlink: " + name,
    );
    const fd = openSync(
      file,
      constants.O_RDONLY |
        (constants.O_NOFOLLOW ?? 0) |
        (constants.O_NONBLOCK ?? 0),
    );
    try {
      const stat = fstatSync(fd);
      assert.ok(
        stat.isFile() && stat.size > 0 && stat.size <= maximumFile,
        "File bound or type violated: " + name,
      );
      assert.ok(
        totalBytes + stat.size <= maximumTotal,
        "Total evidence byte bound exceeded",
      );
      const buffer = Buffer.alloc(stat.size + 1);
      let length = 0;
      while (length < buffer.length) {
        const count = readSync(
          fd,
          buffer,
          length,
          buffer.length - length,
          length,
        );
        if (count === 0) break;
        length += count;
      }
      assert.equal(
        length,
        stat.size,
        "Evidence changed during reading: " + name,
      );
      totalBytes += length;
      const bytes = buffer.subarray(0, length);
      if (expected) {
        assert.equal(
          length,
          expected.bytes,
          "Evidence byte count mismatch: " + name,
        );
        assert.equal(
          digest(bytes),
          expected.sha256,
          "Evidence digest mismatch: " + name,
        );
      }
      return bytes;
    } finally {
      closeSync(fd);
    }
  }
  const parse = (bytes) =>
    JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  assert.equal(
    realpathSync(evidence),
    evidence,
    "Evidence directory crosses a symlink",
  );
  const index = parse(read(evidence, indexName));
  assert.equal(index.schemaVersion, 1);
  assert.equal(index.observationsOnly, true);
  assert.ok(
    Number.isSafeInteger(index.retainedReferences) &&
      index.retainedReferences > 0 &&
      index.retainedReferences <= 4096,
    "Invalid retained-reference count",
  );
  const files = entries(index.files, "Artifact index");
  assert.ok(!files.has(indexName), "The index cannot hash itself");
  const sources = entries(index.repositoryInputs, "Repository input index");
  for (const name of sources.keys()) {
    assert.ok(
      name.startsWith("src/") ||
        name.startsWith("scripts/") ||
        name === "assets/context-grammars/manifest.json" ||
        name === "docs/measurements/context-grammar-build-2026-10-08.json",
      "Unsupported source input path",
    );
  }
  const actual = [];
  let directoryEntries = 0;
  function inventory(folder, prefix = "", depth = 0) {
    assert.ok(depth <= 8, "Evidence directory depth exceeded");
    for (const name of readdirSync(folder)) {
      assert.ok(
        ++directoryEntries <= 512,
        "Evidence directory entry bound exceeded",
      );
      const local = prefix + name;
      relative(local);
      const file = path.join(folder, name);
      const stat = lstatSync(file);
      assert.ok(!stat.isSymbolicLink(), "Evidence crosses a symlink: " + local);
      if (stat.isDirectory()) inventory(file, local + "/", depth + 1);
      else {
        assert.ok(stat.isFile(), "Evidence must be regular files: " + local);
        actual.push(local);
      }
    }
  }
  inventory(evidence);
  assert.deepEqual(
    actual.sort(),
    [...files.keys(), indexName].sort(),
    "Unindexed or missing evidence files",
  );
  const documents = new Map();
  for (const [name, entry] of files) {
    const bytes = read(evidence, name, entry);
    if (name.endsWith(".json")) documents.set(name, parse(bytes));
  }
  const sourceNames = new Set();
  for (const [name, scope] of Object.entries(records)) {
    const record = documents.get(name);
    assert.ok(record, "Missing required artifact record: " + name);
    assert.equal(record.schemaVersion, 1);
    assert.equal(record.scope, scope);
    for (const flag of [
      "gateAComplete",
      "completeArtifactAndNoticeClosureVerified",
      "preparationAndReceiptIntegrationVerified",
    ]) {
      assert.equal(
        record[flag],
        false,
        "Static artifact observations cannot promote " + flag,
      );
    }
    assert.ok(
      Array.isArray(record.repositoryInputs) &&
        record.repositoryInputs.length > 0,
      "Missing record source bindings",
    );
    for (const input of record.repositoryInputs) {
      const declared = sources.get(relative(input.file));
      assert.ok(declared, "Unindexed repository input: " + input.file);
      assert.equal(
        input.sha256,
        declared.sha256,
        "Stale record source binding: " + input.file,
      );
      sourceNames.add(input.file);
    }
  }
  assert.deepEqual(
    [...sourceNames].sort(),
    [...sources.keys()].sort(),
    "Unreferenced repository inputs",
  );
  for (const [name, entry] of sources) read(root, name, entry);
  let references = 0;
  let nodes = 0;
  let compressedOriginalNoticeObjects = 0;
  let uncompressedOriginalNoticeObjects = 0;
  let decompressedOriginalNoticeBytes = 0;
  let originalNoticeBytes = 0;
  const originalNotices = new Map();
  function originalNotice(value) {
    const compressedEncoding = Object.hasOwn(value, "originalBytesGzipBase64");
    const plainEncoding = Object.hasOwn(value, "originalBytesBase64");
    if (!compressedEncoding && !plainEncoding) return;
    assert.ok(
      !(compressedEncoding && plainEncoding),
      "Original notice has ambiguous encodings",
    );
    assert.ok(
      Number.isSafeInteger(value.bytes) &&
        value.bytes > 0 &&
        value.bytes <= maximumFile,
      "Invalid original notice expansion bound",
    );
    assert.ok(
      originalNoticeBytes + value.bytes <= maximumTotal,
      "Total original notice byte bound exceeded",
    );
    const encoded = compressedEncoding
      ? value.originalBytesGzipBase64
      : value.originalBytesBase64;
    assert.ok(
      typeof encoded === "string" &&
        encoded.length > 0 &&
        encoded.length <= 4 * Math.ceil(maximumFile / 3),
      "Invalid original notice encoding bound",
    );
    const encodedBytes = Buffer.from(encoded, "base64");
    assert.equal(
      encodedBytes.toString("base64"),
      encoded,
      "Noncanonical original notice encoding",
    );
    assert.ok(
      encodedBytes.length > 0 && encodedBytes.length <= maximumFile,
      "Invalid encoded original notice byte bound",
    );
    let bytes = encodedBytes;
    if (compressedEncoding) {
      assert.equal(
        encodedBytes.length,
        value.gzipBytes,
        "Compressed original notice byte count mismatch",
      );
      assert.match(value.gzipSha256, /^[a-f0-9]{64}$/u);
      assert.equal(
        digest(encodedBytes),
        value.gzipSha256,
        "Compressed original notice digest mismatch",
      );
      try {
        bytes = gunzipSync(encodedBytes, { maxOutputLength: value.bytes });
      } catch (error) {
        throw new Error(
          error.code === "ERR_BUFFER_TOO_LARGE"
            ? "Compressed original notice exceeds its declared expansion bound"
            : "Invalid compressed original notice stream",
          { cause: error },
        );
      }
    }
    assert.equal(
      bytes.length,
      value.bytes,
      "Original notice byte count mismatch",
    );
    assert.match(value.sha256, /^[a-f0-9]{64}$/u);
    assert.equal(
      digest(bytes),
      value.sha256,
      "Original notice digest mismatch",
    );
    originalNoticeBytes += bytes.length;
    originalNotices.set(value.sha256, bytes);
    if (compressedEncoding) {
      compressedOriginalNoticeObjects += 1;
      decompressedOriginalNoticeBytes += bytes.length;
    } else uncompressedOriginalNoticeObjects += 1;
  }
  function walk(value, label, retained = false, depth = 0) {
    assert.ok(
      ++nodes <= 100000 && depth <= 64,
      "Evidence JSON structural bound exceeded",
    );
    if (!value || typeof value !== "object") return;
    originalNotice(value);
    for (const flag of [
      "gateAComplete",
      "qualityAssessed",
      "inferenceInvoked",
      "fieldEvaluationExecuted",
    ]) {
      if (Object.hasOwn(value, flag))
        assert.equal(
          value[flag],
          false,
          "Static evidence cannot promote " + flag + " at " + label,
        );
    }
    if (retained && !Array.isArray(value) && Object.hasOwn(value, "file")) {
      const name = relative(value.file);
      const entry = files.get(name);
      assert.ok(entry, "Missing retained input: " + name);
      assert.equal(
        value.bytes,
        entry.bytes,
        "Retained input byte count mismatch: " + label,
      );
      assert.equal(
        value.sha256,
        entry.sha256,
        "Retained input digest mismatch: " + label,
      );
      references += 1;
    }
    for (const [key, child] of Object.entries(value)) {
      walk(
        child,
        label + "/" + key,
        retained || referenceKeys.has(key),
        depth + 1,
      );
    }
  }
  for (const [name, document] of documents) walk(document, name);
  const wasm = documents.get("wasm-toolchain.json");
  const browser = wasm.browserLibc20261209;
  let browserLibc = null;
  // Sparse synthetic inventories can omit this selection. The retained real
  // musl notice or historical release members require the associated proof.
  if (
    browser ||
    files.has("tree-sitter-conditional-musl-LICENSE.txt") ||
    wasm.observations?.runtimeMembers
  ) {
    assert.ok(browser, "Missing browser libc association");
    const release = wasm.observations.runtimeMembers.filter(
      (row) => row.file === "web-tree-sitter.wasm",
    );
    assert.equal(release.length, 1, "Unknown selected release Wasm");
    assert.equal(
      release[0].sha256,
      browser.outputs[0].sha256,
      "Release Wasm digest differs",
    );
    assert.equal(
      release[0].bytes,
      browser.outputs[0].bytes,
      "Release Wasm size differs",
    );
    assert.equal(
      browser.outputs[2].embeddedReleaseSHA256,
      release[0].sha256,
      "CLI embedding identifies another Wasm",
    );
    // The local capture/source replay derives this fixed run's semantic
    // projection. Reindexing a changed claim cannot give it that identity.
    // The generic walker above independently authenticates notice encodings.
    const noticeHashes = Object.fromEntries(
      Object.entries(browser.originalNotices).map(([member, notice]) => {
        assert.ok(
          Object.hasOwn(notice, "originalBytesBase64") ||
            Object.hasOwn(notice, "originalBytesGzipBase64"),
          "Missing browser libc notice body",
        );
        assert.ok(
          originalNotices.has(notice.sha256),
          "Unverified browser libc notice",
        );
        return [member, notice.sha256];
      }),
    );
    const projection = { ...browser, originalNotices: noticeHashes };
    assert.equal(
      digest(JSON.stringify(projection)),
      "5b93b32cc17025a6ef1d88e4a578a0b75efec2281d2673653e8d15017c981f74",
      "Browser libc replay projection differs",
    );
    browserLibc = {
      run: browser.run,
      attempt: browser.attempt,
      outputs: browser.outputs.length,
      installedLibcFiles: browser.installed.libcFiles,
      releaseMemberMapObserved: false,
    };
  }
  const cRoot = documents.get("provider-c-root-sdk-and-generator-replays.json");
  let literalCommonLicenseReferences = null;
  let explicitAlternativeCompleteTextBindings = null;
  if (cRoot?.cBuildDependencyNotices) {
    const notices = cRoot.cBuildDependencyNotices;
    const declared = notices.literalCommonLicenseReferences;
    const pattern = "/usr/share/common-licenses/[A-Za-z0-9][A-Za-z0-9.+_-]*";
    assert.equal(declared.schemaVersion, 1);
    assert.equal(
      declared.bytePattern,
      pattern,
      "Changed literal license pattern",
    );
    const shared = new Map();
    const selected = new Set();
    function select(input) {
      const bytes = originalNotices.get(input.sha256);
      assert.ok(bytes, "Missing original license or notice bytes");
      assert.equal(
        bytes.length,
        input.bytes,
        "Original license or notice size mismatch",
      );
      selected.add(input.sha256);
      return bytes;
    }
    for (const input of notices.pinnedBaselineSharedLicenseFiles) {
      assert.match(
        input.imagePath,
        /^\/usr\/share\/common-licenses\/[A-Za-z0-9][A-Za-z0-9.+_-]*$/u,
      );
      assert.ok(
        !shared.has(input.imagePath),
        "Duplicate captured shared license path",
      );
      select(input);
      shared.set(input.imagePath, input);
    }
    for (const input of notices.pinnedBaselineCopyrightDocuments) select(input);
    for (const archive of notices.uniqueArchives) {
      for (const input of archive[7]) select(input);
    }
    const derived = [];
    const counts = {};
    for (const sha256 of [...selected].sort()) {
      const text = originalNotices.get(sha256).toString("latin1");
      for (const match of text.matchAll(new RegExp(pattern, "gu"))) {
        const token = match[0];
        const punctuation = !shared.has(token) && token.endsWith(".");
        const candidate = punctuation ? token.slice(0, -1) : token;
        const found = shared.get(candidate);
        const status = found
          ? "resolved-captured-shared-license-bytes"
          : "unresolved-literal-reference";
        counts[status] = (counts[status] ?? 0) + 1;
        derived.push([
          sha256,
          match.index,
          token,
          candidate,
          punctuation,
          status,
          found?.sha256 ?? null,
          found?.bytes ?? null,
        ]);
      }
    }
    assert.deepEqual(
      declared.references,
      derived,
      "Literal license references differ from original notice bytes",
    );
    assert.deepEqual(
      declared.counts,
      counts,
      "Literal license reference counts differ",
    );
    assert.equal(
      declared.noticeObjectsScanned,
      selected.size,
      "Literal license notice denominator differs",
    );
    assert.equal(
      declared.sharedLicenseNamesCaptured,
      shared.size,
      "Literal shared license denominator differs",
    );
    explicitAlternativeCompleteTextBindings = inspectPangoCompleteTextBinding(
      notices,
      originalNotices,
      derived,
    );
    literalCommonLicenseReferences = {
      noticeObjectsScanned: selected.size,
      sharedLicenseNamesCaptured: shared.size,
      references: derived.length,
      counts,
    };
  }
  assert.equal(
    references,
    index.retainedReferences,
    "Retained-reference graph changed",
  );
  process.stdout.write(
    JSON.stringify({
      schemaVersion: 1,
      evidenceConsistent: true,
      files: files.size,
      retainedReferences: references,
      repositoryInputs: sources.size,
      observedBytes: totalBytes,
      compressedOriginalNoticeObjects,
      uncompressedOriginalNoticeObjects,
      decompressedOriginalNoticeBytes,
      originalNoticeBytes,
      literalCommonLicenseReferences,
      explicitAlternativeCompleteTextBindings,
      browserLibc,
      cryptographicVerificationPerformedByAudit: false,
      nativeAcceptanceAssessed: false,
      gateAComplete: false,
      qualityAssessed: false,
    }) + "\n",
  );
} catch (error) {
  const message =
    error.code && error.code !== "ERR_ASSERTION"
      ? error.code + " while reading declared evidence"
      : error.message;
  process.stderr.write("Artifact evidence audit failed: " + message + "\n");
  process.exitCode = 2;
}
