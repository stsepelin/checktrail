import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { execFileSync } from "node:child_process";
import { log } from "node:console";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join } from "node:path";
import { argv } from "node:process";

// Use the Sigstore verifier shipped with the installed npm, entirely offline.
const npmRoot = execFileSync("npm", ["root", "--global"], {
  encoding: "utf8",
}).trim();
const fromNpm = createRequire(join(npmRoot, "npm", "package.json"));
const { Bundle, TrustedRoot } = fromNpm("@sigstore/protobuf-specs");
const { Verifier, toTrustMaterial, toSignedEntity } =
  fromNpm("@sigstore/verify");

const [archive, bundlePath, rootPath] = argv.slice(2);
const sha256 = (bytes) => createHash("sha256").update(bytes).digest("hex");
const roots = readFileSync(rootPath, "utf8");
assert.equal(
  sha256(roots),
  "65ca537f6ed8a47fd0e560c421baa1f6c1efb8b25fc200d8c5c02c0e92eb2b9c",
  "retained trust root differs",
);
const githubRoots = roots
  .trim()
  .split("\n")
  .map(JSON.parse)
  .filter((root) =>
    root.certificateAuthorities.some((ca) => ca.uri === "fulcio.githubapp.com"),
  );
assert.equal(githubRoots.length, 1, "expected one GitHub trust root");

const bundle = Bundle.fromJSON(JSON.parse(readFileSync(bundlePath, "utf8")));
const entity = toSignedEntity(bundle);
// GitHub's release service supplies an RFC 3161 timestamp and no log entries.
assert.ok(
  entity.timestamps.some((ts) => ts.$case === "timestamp-authority"),
  "release timestamp required",
);
const verifier = new Verifier(
  toTrustMaterial(TrustedRoot.fromJSON(githubRoots[0])),
  {
    ctlogThreshold: 0,
    tlogThreshold: 0,
    timestampThreshold: 1,
  },
);
verifier.verify(entity, {
  subjectAlternativeName: /^https:\/\/dotcom\.releases\.github\.com$/,
});

assert.equal(bundle.content.$case, "dsseEnvelope");
const envelope = bundle.content.dsseEnvelope;
assert.equal(envelope.payloadType, "application/vnd.in-toto+json");
const statement = JSON.parse(Buffer.from(envelope.payload).toString("utf8"));
assert.equal(statement._type, "https://in-toto.io/Statement/v1");
assert.equal(
  statement.predicateType,
  "https://in-toto.io/attestation/release/v0.2",
);
assert.equal(statement.predicate.repository, "bytecodealliance/wasmtime");
assert.equal(statement.predicate.tag, "v48.0.1");
assert.equal(statement.predicate.databaseId, "375958097");

const name = "wasmtime-v48.0.1-aarch64-macos-c-api.tar.xz";
assert.equal(basename(archive), name);
const subjects = statement.subject.filter((subject) => subject.name === name);
assert.equal(subjects.length, 1, "expected one named archive");
const digest = sha256(readFileSync(archive));
assert.equal(
  digest,
  subjects[0].digest.sha256,
  "archive differs from signed release subject",
);
log(
  `Verified ${statement.predicate.repository} ${statement.predicate.tag} ${name} sha256:${digest}`,
);
