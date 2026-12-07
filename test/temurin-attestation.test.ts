import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import { test } from "node:test";
import { fileURLToPath, URL } from "node:url";
import { promisify } from "node:util";
const exec = promisify(execFile);
const root = fileURLToPath(new URL("../../", import.meta.url));
const verifier = path.join(
  root,
  "scripts/producer-qualification/temurin-attestation.py",
);
const record = path.join(
  root,
  "scripts/producer-qualification/temurin-publisher-attestation.v1.json",
);

test(
  "Temurin consumed-binary join refuses overclaims, other keys, tampered pins and early joins on synthetic data",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        path.join(root, "test/temurin-attestation-cases.py"),
        path.join(root, "scripts/producer-qualification"),
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Ran 82 tests/u);
    assert.match(result.stderr, /\nOK\s*$/u);
  },
);

test(
  "Committed Temurin record keeps the source-built classification and is bound to the records it reuses",
  { skip: process.platform === "win32" },
  async () => {
    const result = await exec(
      "python3",
      [
        "-I",
        "-S",
        "-B",
        verifier,
        "check-record",
        record,
        "--repository",
        root,
      ],
      { cwd: root, timeout: 60000, maxBuffer: 65536 },
    );
    const summary = JSON.parse(result.stdout) as Record<string, unknown>;
    assert.equal(summary.repositoryCrossCheck, true);
    assert.equal(summary.archivesSigned, 3);
    assert.equal(summary.consumedBinaryEdgesJoined, true);
    assert.equal(summary.unresolved, 0);
    const value = JSON.parse(await readFile(record, "utf8")) as Record<
      string,
      unknown
    >;
    assert.equal(value.classification, "source-built");
    assert.equal(value.consumedBinaryJoin, "publisher-signature");
    assert.equal(value.publisherAttestedClassificationClaimed, false);
    assert.equal(value.newSourceBuildClaimed, false);
    assert.equal(value.gateAComplete, false);
  },
);

test(
  "Temurin attestation operator steps refuse to run without explicit operator trust",
  { skip: process.platform === "win32" },
  async () => {
    await assert.rejects(
      exec(
        "python3",
        ["-I", "-S", "-B", verifier, "acquire", "--output", "/nonexistent"],
        { cwd: root, timeout: 10000 },
      ),
      (error: { code?: number; stderr?: string }) =>
        error.code === 2 &&
        /need --operator-trust-execution/u.test(error.stderr ?? ""),
    );
  },
);

interface NoticeBody {
  member: string;
  bytes: number;
  sha256: string;
}

type NoticeMember = NoticeBody | { member: string; symlink: string };

interface NoticeJoin {
  archives: {
    id: string;
    row: string;
    inventoryEntries: number;
    exactNoticeFiles: number;
    resolvedNoticeLinks: number;
    unmatchedNoticeFilesOrLinks: number;
    releaseMetadata: NoticeBody;
  }[];
  noticeFiles: Record<
    string,
    (NoticeBody & {
      exactSourceMatches: {
        path: string;
        bytes: number;
        sha256: string;
        gitBlob: string;
        repositoryScope: string;
      }[];
    })[]
  >;
}

function checkNoticeJoin(
  join: NoticeJoin,
  inventories: { archive: string; members: NoticeMember[] }[],
) {
  assert.deepEqual(
    join.archives.map(({ id }) => id).sort(),
    inventories.map(({ archive }) => archive).sort(),
  );
  for (const archive of join.archives) {
    const inventory = inventories.find(({ archive: id }) => id === archive.id);
    assert.ok(inventory);
    const files = join.noticeFiles[archive.row];
    assert.ok(files);
    const joinedFiles = new Map(
      files.map((row) => [row.member, [row.bytes, row.sha256]] as const),
    );
    assert.equal(
      joinedFiles.size,
      files.length,
      "Duplicate shipped notice file",
    );
    for (const file of files) {
      assert.ok(
        file.exactSourceMatches.length > 0,
        "Missing source notice join",
      );
      for (const match of file.exactSourceMatches) {
        assert.match(match.gitBlob, /^[a-f0-9]{40}$/u);
        assert.ok([archive.row, "recipe"].includes(match.repositoryScope));
        assert.deepEqual(
          [match.bytes, match.sha256],
          [file.bytes, file.sha256],
          "Source notice identity differs from shipped notice",
        );
      }
    }
    const bodies = inventory.members.filter(
      (row): row is NoticeBody => "bytes" in row,
    );
    const metadata = bodies.find(({ member }) => member === "release");
    assert.ok(metadata);
    const { member, bytes, sha256 } = archive.releaseMetadata;
    assert.deepEqual({ member, bytes, sha256 }, metadata);
    assert.deepEqual(
      joinedFiles,
      new Map(
        bodies
          .filter(({ member }) => member !== "release")
          .map(({ member, bytes, sha256 }) => [member, [bytes, sha256]]),
      ),
      "Joined notice members differ from publisher inventory",
    );
    const links = inventory.members.filter((row) => "symlink" in row);
    for (const link of links) {
      assert.ok(!path.posix.isAbsolute(link.symlink));
      assert.ok(
        joinedFiles.has(
          path.posix.normalize(
            path.posix.join(path.posix.dirname(link.member), link.symlink),
          ),
        ),
        "Shipped notice link misses a joined file",
      );
    }
    assert.equal(archive.inventoryEntries, inventory.members.length);
    assert.equal(archive.exactNoticeFiles, files.length);
    assert.equal(archive.resolvedNoticeLinks, links.length);
    assert.equal(archive.unmatchedNoticeFilesOrLinks, 0);
  }
}

test("Temurin shipped notices cover every signed archive inventory member", async () => {
  const { notices } = JSON.parse(await readFile(record, "utf8")) as {
    notices: { archive: string; members: NoticeMember[] }[];
  };
  const joined = JSON.parse(
    await readFile(
      path.join(
        root,
        "docs/measurements/temurin-shipped-notices-2026-12-07.json",
      ),
      "utf8",
    ),
  ) as NoticeJoin;
  checkNoticeJoin(joined, notices);

  const omitted = structuredClone(joined);
  const jdk8Files = omitted.noticeFiles.J7;
  assert.ok(jdk8Files?.length);
  jdk8Files.pop();
  assert.throws(
    () => checkNoticeJoin(omitted, notices),
    /Joined notice members differ from publisher inventory/u,
  );
  const altered = structuredClone(joined);
  const jdk25Source = altered.noticeFiles.J8?.[0]?.exactSourceMatches[0];
  assert.ok(jdk25Source);
  jdk25Source.sha256 = "0".repeat(64);
  assert.throws(
    () => checkNoticeJoin(altered, notices),
    /Source notice identity differs from shipped notice/u,
  );
  const escaped = structuredClone(notices);
  const links = escaped
    .flatMap((inventory) => inventory.members)
    .filter((row) => "symlink" in row);
  const escapedLink = links[0];
  assert.ok(escapedLink);
  escapedLink.symlink = "../../../outside";
  assert.throws(
    () => checkNoticeJoin(joined, escaped),
    /Shipped notice link misses a joined file/u,
  );
});
