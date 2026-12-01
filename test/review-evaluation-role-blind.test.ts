import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import { readFile, readdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { encodeReviewEvaluationArtifact } from "../src/review-evaluation-artifacts.js";
import type { ReviewEvaluationCaptureInput } from "../src/review-evaluation-captures.js";
import {
  byReviewEvaluationBlindId,
  reviewEvaluationJudgingSlots,
  reviewEvaluationJudgmentPacket,
} from "../src/review-evaluation-judging.js";
import {
  inspectSealedReviewEvaluationMappings,
  prepareReviewEvaluationMatching,
  reviewEvaluationMatchingPacket,
  scoreReviewEvaluationArtifacts,
  sealReviewEvaluationMappings,
} from "../src/review-evaluation-matching.js";
import {
  judgingFixture,
  originalCitation,
} from "./review-evaluation-judging-fixture.js";
import { matchingFixture } from "./review-evaluation-matching-fixture.js";
import {
  protocolFixture,
  protocolHex,
} from "./review-evaluation-protocol-fixture.js";

const sha = (b: Uint8Array | string) =>
  createHash("sha256").update(b).digest("hex");
type Slot = {
  caseId: string;
  repetition: number;
  role: string;
  blindId: string;
};
const roles = ["baseline", "verifier", "reference"];
const blindOrder = <T extends { blindId: string }>(rows: T[]) =>
  [...rows].sort(byReviewEvaluationBlindId);
// Expected orders sort the ID strings alone, so a comparator that consulted
// any other field would disagree with them.
const idOrder = (rows: { blindId: string }[]) =>
  rows.map((r) => r.blindId).sort();

// One claim per slot, every claim the same byte length so the declared output
// accounting holds, but with an ID and statement no other slot shares.
const slotReview = (index: number) => ({
  schemaVersion: 1,
  profile: "independent-review-output-v1",
  claims: [
    {
      id: "claim-" + protocolHex(0xa14000 + index),
      family: "types-numeric-semantics",
      statement:
        "RoleBlindSlotCanary" +
        index.toString(16).padStart(4, "0") +
        " predicate excludes the boundary value.",
      citations: [structuredClone(originalCitation)],
      probability: 0.73,
    },
  ],
});
const slotKey = (r: { caseId: string; repetition: number; role: string }) =>
  JSON.stringify([r.caseId, r.repetition, r.role]);

/** Gives every capture its own review output and capture record before sealing. */
async function distinctReviews(
  f: { input: ReviewEvaluationCaptureInput },
  store: string,
) {
  const expected = new Map<string, ReturnType<typeof slotReview>>();
  const write = async (bytes: Buffer) => {
    const id = sha(bytes);
    await writeFile(path.join(store, "blobs", id + ".blob"), bytes, {
      mode: 0o600,
      flag: "wx",
    });
    return id;
  };
  for (const [index, capture] of f.input.captures.entries()) {
    const review = slotReview(index + 1),
      bytes = encodeReviewEvaluationArtifact(review);
    capture.output = { sha256: await write(bytes), bytes: bytes.length };
    const { captureSha256: _, ...metadata } = capture;
    void _;
    capture.captureSha256 = await write(
      encodeReviewEvaluationArtifact({
        schemaVersion: 1,
        profile: "external-review-capture-artifact-v1",
        ...metadata,
      }),
    );
    expected.set(slotKey(capture), review);
  }
  return expected;
}
const withoutProbability = (r: ReturnType<typeof slotReview>) =>
  r.claims.map(({ probability, ...c }) => {
    void probability;
    return c;
  });

test("salted judge ordering is not a function of role across salts and cohorts", () => {
  const salts = Array.from({ length: 64 }, (_, i) =>
    sha("checktrail-role-blind-salt-" + (1373 + i * 17)),
  );
  // judgePositions[p][role]: how often position p of a judge list holds role.
  const judgePositions = new Map<number, Map<string, number>>(),
    reviewPositions = Array.from(
      { length: 6 },
      () => new Map<string, number>(),
    );
  const bump = (m: Map<string, number>, role: string) =>
    m.set(role, (m.get(role) ?? 0) + 1);
  let judgeLists = 0,
    roleOrderedJudgeLists = 0,
    reviewLists = 0,
    roleOrderedReviewLists = 0,
    alignedJudgeSlots = 0,
    judgeSlots = 0;
  for (const cases of [2, 3, 5]) {
    const declaration = protocolFixture(cases);
    const distinct = new Set<string>();
    for (const salt of salts) {
      const slots: Slot[] = reviewEvaluationJudgingSlots(declaration, salt),
        assigned = slots.map((s) => s.role),
        listed = blindOrder(slots);
      assert.equal(slots.length, cases * 2 * 3);
      assert.deepEqual(
        listed.map((s) => s.blindId),
        idOrder(slots),
      );
      // The fixture's assignment order really is role-ordered, so a list
      // that kept it would be caught below.
      assert.deepEqual(
        assigned,
        Array.from({ length: slots.length }, (_, i) => roles[i % 3]),
      );
      const sequence = listed.map((s) => s.role);
      judgeLists++;
      if (sequence.join() === assigned.join()) roleOrderedJudgeLists++;
      distinct.add(sequence.join());
      for (const [p, s] of listed.entries()) {
        if (!judgePositions.has(p)) judgePositions.set(p, new Map());
        bump(judgePositions.get(p)!, s.role);
        judgeSlots++;
        if (s.role === roles[p % 3]) alignedJudgeSlots++;
      }
      for (const c of declaration.cohort.cases) {
        const own = slots.filter((s) => s.caseId === c.id),
          reviews = blindOrder(own);
        assert.equal(reviews.length, 6);
        assert.deepEqual(
          reviews.map((s) => s.blindId),
          idOrder(own),
        );
        reviewLists++;
        if (reviews.map((s) => s.role).join() === assigned.slice(0, 6).join())
          roleOrderedReviewLists++;
        for (const [p, s] of reviews.entries())
          bump(reviewPositions[p]!, s.role);
      }
    }
    // Different salts give different role sequences for the same cohort.
    assert.ok(distinct.size > salts.length / 2, String(distinct.size));
  }
  assert.equal(judgeLists, 192);
  assert.equal(roleOrderedJudgeLists, 0);
  assert.equal(reviewLists, 640);
  assert.ok(
    roleOrderedReviewLists < reviewLists / 20,
    String(roleOrderedReviewLists),
  );
  // Role order puts roles[p % 3] at every position p; a role-blind order
  // matches it about a third of the time.
  const aligned = alignedJudgeSlots / judgeSlots;
  assert.ok(aligned > 0.28 && aligned < 0.39, String(aligned));
  for (const [p, counts] of [
    ...judgePositions.entries(),
    ...reviewPositions.map((m, p) => [p, m] as const),
  ]) {
    // Role order gives each position a single role (share 1 or 0). Without
    // it, each role's share stays within 4.5 standard deviations of a third.
    const total = [...counts.values()].reduce((n, x) => n + x, 0),
      tolerance = 4.5 * Math.sqrt(2 / 9 / total);
    assert.ok(total >= 64, String(total));
    for (const role of roles) {
      const share = (counts.get(role) ?? 0) / total;
      assert.ok(
        Math.abs(share - 1 / 3) < tolerance,
        `position ${p} ${role} ${share} of ${total}`,
      );
    }
  }
});

test("judging preparation lists salted judge IDs and each judge packet carries only its own slot", async (t) => {
  let expected = new Map<string, ReturnType<typeof slotReview>>();
  const f = await judgingFixture(t, {
    review: slotReview(0),
    beforeSeal: async (g, store) => {
      expected = await distinctReviews(g, store);
    },
  });
  const book = JSON.parse(
    await readFile(path.join(f.store, "judging.book.json"), "utf8"),
  ) as { slots: Slot[] };
  assert.equal(book.slots.length, 18);
  assert.equal(expected.size, 18);
  assert.deepEqual(f.book.blindIds, idOrder(book.slots));
  const sources = new Map(
    f.sources.map((s) => [
      s.caseId,
      JSON.parse(Buffer.from(s.base64, "base64").toString("utf8")),
    ]),
  );
  for (const slot of book.slots) {
    const p = reviewEvaluationJudgmentPacket(
        f.project,
        f.store,
        f.book.bookSha256,
        slot.blindId,
        true,
      ),
      text = JSON.stringify(p),
      own = expected.get(slotKey(slot))!;
    assert.equal(p.reviewStatus, "completed");
    assert.equal(p.blindId, slot.blindId);
    assert.deepEqual(p.claims, withoutProbability(own));
    assert.deepEqual(p.source, sources.get(slot.caseId));
    for (const other of book.slots) {
      if (other.blindId === slot.blindId) continue;
      assert.equal(text.includes(other.blindId), false);
      const theirs = expected.get(slotKey(other))!.claims[0]!;
      assert.equal(text.includes(theirs.id), false);
      assert.equal(text.includes(theirs.statement), false);
    }
    for (const c of sources.keys()) assert.equal(text.includes(c), false);
    for (const r of roles) assert.equal(text.includes('"' + r + '"'), false);
    assert.equal(text.includes('"repetition"'), false);
  }
});

test("each matching packet lists only its case's reviews by salted judge ID", async (t) => {
  let expected = new Map<string, ReturnType<typeof slotReview>>();
  const f = await matchingFixture(t, {
    review: slotReview(0),
    beforeSeal: async (g, store) => {
      expected = await distinctReviews(g, store);
    },
  });
  const judging = JSON.parse(
      await readFile(path.join(f.store, "judging.book.json"), "utf8"),
    ) as { slots: Slot[] },
    matching = JSON.parse(
      await readFile(path.join(f.store, "matching.book.json"), "utf8"),
    ) as { cases: { caseId: string; blindId: string }[] };
  assert.equal(matching.cases.length, 3);
  for (const row of matching.cases) {
    const p = reviewEvaluationMatchingPacket(
        f.project,
        f.store,
        f.matching.bookSha256,
        row.blindId,
        true,
      ),
      text = JSON.stringify(p),
      own = judging.slots.filter((s) => s.caseId === row.caseId);
    assert.equal(own.length, 6);
    assert.deepEqual(
      p.reviews.map((r) => r.reviewId),
      idOrder(own),
    );
    for (const r of p.reviews) {
      const slot = own.find((s) => s.blindId === r.reviewId)!;
      assert.equal(r.status, "completed");
      assert.deepEqual(
        r.claims,
        withoutProbability(expected.get(slotKey(slot))!),
      );
    }
    for (const other of judging.slots.filter((s) => s.caseId !== row.caseId)) {
      assert.equal(text.includes(other.blindId), false);
      assert.equal(
        text.includes(expected.get(slotKey(other))!.claims[0]!.statement),
        false,
      );
    }
    for (const r of roles) assert.equal(text.includes('"' + r + '"'), false);
    assert.equal(text.includes('"role"'), false);
    assert.equal(text.includes('"probability"'), false);
  }
});

test("sealed scoring recovers each review's role from the private book whatever order the packets list", async (t) => {
  // Distinct supported counts per role: verifier 6, reference 4, baseline 2.
  const refuted = (slot: { role: string; caseId: string }) =>
    (slot.role === "baseline" && !slot.caseId.endsWith("3")) ||
    (slot.role === "reference" && slot.caseId.endsWith("3"));
  const f = await matchingFixture(t, {
      review: slotReview(0),
      beforeSeal: async (g, store) => {
        await distinctReviews(g, store);
      },
      judge: (slot, v) => {
        if (refuted(slot))
          for (const c of v.claims as { judgement: string }[])
            c.judgement = "refuted";
      },
    }),
    mappings = await Promise.all(
      f.matching.blindIds.map((id) => f.mappingResponse(id)),
    ),
    sealed = sealReviewEvaluationMappings(
      f.project,
      f.store,
      f.matching.bookSha256,
      mappings,
    );
  assert.equal(sealed.mappingsComplete, true);
  assert.equal(sealed.counts.mappedClaims, 18);
  const s = scoreReviewEvaluationArtifacts(
    f.project,
    f.store,
    sealed.mappingsSha256,
  );
  assert.equal(s.scoringBindingsComplete, true);
  type Arm = {
    supportedClaims: number;
    retainedClaims: number;
    materialDefectRecall: { value: number | null };
  };
  const arms = (which: "baseline" | "reference") =>
    (s.comparisons[which].aggregate as { arms: { a: Arm; b: Arm } }).arms;
  const baseline = arms("baseline"),
    reference = arms("reference");
  for (const arm of [baseline.a, baseline.b, reference.a, reference.b])
    assert.equal(arm.retainedClaims, 6);
  assert.equal(baseline.b.supportedClaims, 6);
  assert.equal(reference.b.supportedClaims, 6);
  assert.equal(baseline.a.supportedClaims, 2);
  assert.equal(reference.a.supportedClaims, 4);
  assert.ok(Math.abs(baseline.a.materialDefectRecall.value! - 1 / 3) < 1e-12);
  assert.ok(Math.abs(reference.a.materialDefectRecall.value! - 2 / 3) < 1e-12);
  assert.equal(baseline.b.materialDefectRecall.value, 1);
});

test("judgments sealed under a judging book without keyed packet order cannot be matched or scored", async (t) => {
  const f = await matchingFixture(t),
    sealed = sealReviewEvaluationMappings(
      f.project,
      f.store,
      f.matching.bookSha256,
      await Promise.all(f.matching.blindIds.map((id) => f.mappingResponse(id))),
    );
  const file = (name: string) => path.join(f.store, name),
    names = [
      "judging.book.json",
      "judgments.sealed.json",
      "matching.book.json",
      "mappings.sealed.json",
    ],
    original = new Map<string, Buffer>();
  for (const name of names) original.set(name, await readFile(file(name)));
  const parsed = (name: string) =>
    JSON.parse(original.get(name)!.toString("utf8")) as Record<string, unknown>;
  const rewrite = async (name: string, value: unknown) => {
    const bytes = encodeReviewEvaluationArtifact(value);
    await writeFile(file(name), bytes, { mode: 0o600 });
    return sha(bytes);
  };
  const book = parsed("judging.book.json");
  assert.equal(book.packetOrder, "keyed-id-v1");
  const score = (id: string) =>
      scoreReviewEvaluationArtifacts(f.project, f.store, id),
    cliScore = (id: string) =>
      spawnSync(
        process.execPath,
        [
          fileURLToPath(
            new URL("../../scripts/evaluation-matching.mjs", import.meta.url),
          ),
          "score",
          f.project,
          f.store,
          id,
        ],
        { encoding: "utf8", timeout: 30000 },
      );
  assert.equal(score(sealed.mappingsSha256).scoringBindingsComplete, true);
  // Each variant rewrites the whole digest chain, as earlier code would have
  // written it, so only the judging book's order marker differs.
  const { packetOrder: _, ...legacy } = book;
  void _;
  for (const variant of [legacy, { ...book, packetOrder: "assignment-v0" }]) {
    const judgingSha = await rewrite("judging.book.json", variant),
      judgmentsSha = await rewrite("judgments.sealed.json", {
        ...parsed("judgments.sealed.json"),
        bookSha256: judgingSha,
      }),
      matchingSha = await rewrite("matching.book.json", {
        ...parsed("matching.book.json"),
        judgmentsSha256: judgmentsSha,
      }),
      mappingsSha = await rewrite("mappings.sealed.json", {
        ...parsed("mappings.sealed.json"),
        bookSha256: matchingSha,
      });
    assert.throws(() => score(mappingsSha), /packet order/);
    assert.throws(
      () =>
        inspectSealedReviewEvaluationMappings(f.project, f.store, mappingsSha),
      /packet order/,
    );
    assert.throws(
      () =>
        reviewEvaluationMatchingPacket(
          f.project,
          f.store,
          matchingSha,
          f.matching.blindIds[0]!,
          true,
        ),
      /packet order/,
    );
    const cli = cliScore(mappingsSha);
    assert.equal(cli.status, 1);
    assert.equal(cli.stdout, "");
    assert.equal(
      cli.stderr,
      "Independent matching input or artifacts invalid or unavailable\n",
    );
    await rm(file("matching.book.json"));
    assert.throws(
      () =>
        prepareReviewEvaluationMatching(
          f.project,
          f.store,
          judgmentsSha,
          f.inventory.inventorySha256,
        ),
      /packet order/,
    );
    assert.equal(
      (await readdir(f.store)).includes("matching.book.json"),
      false,
    );
  }
  for (const name of names)
    await writeFile(file(name), original.get(name)!, { mode: 0o600 });
  assert.equal(score(sealed.mappingsSha256).scoringBindingsComplete, true);
  const valid = cliScore(sealed.mappingsSha256);
  assert.equal(valid.status, 0, valid.stderr);
  assert.equal(JSON.parse(valid.stdout).scoringBindingsComplete, true);
});
