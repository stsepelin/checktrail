import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  mkdir,
  mkdtemp,
  open,
  type FileHandle,
  readFile,
  realpath,
  rm,
  stat,
  symlink,
  writeFile,
} from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { performance } from "node:perf_hooks";
import { test } from "node:test";
import { setTimeout } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
const repository = fileURLToPath(new URL("../../", import.meta.url));
const {
  retainDownload,
  parallelDownloads,
  retainedTreeBytes,
  verifyExactBundle,
  requestPinned,
  retryAfterMs,
  transientDownloadFailure,
  TransientHttpStatus,
  downloadRetryPolicy,
  StorageFailure,
} = await import(
  pathToFileURL(path.join(repository, "scripts/acquire-binutils-inputs.mjs"))
    .href
);
const pin = (value: string) => ({
  bytes: Buffer.byteLength(value),
  sha256: createHash("sha256").update(value).digest("hex"),
});
const row = (index: number) => ({
  id: `data/${index}`,
  url:
    "https://snapshot.debian.org/file/" + index.toString(16).padStart(40, "0"),
  ...pin(`data-${index}`),
});
const context = async (run: (root: string) => Promise<void>) => {
  const root = await realpath(
    await mkdtemp(path.join(os.tmpdir(), "checktrail-binutils-download-")),
  );
  try {
    await run(root);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
};

test("download publication requires exact bytes and leaves existing destinations unchanged", async () =>
  context(async (root) => {
    const target = path.join(root, "exact"),
      raw = "synthetic original data";
    assert.deepEqual(
      await retainDownload(
        new Response(raw),
        target,
        pin(raw),
        new AbortController().signal,
      ),
      pin(raw),
    );
    assert.equal(await readFile(target, "utf8"), raw);
    assert.equal((await stat(target)).mode & 0o777, 0o600);
    await assert.rejects(
      retainDownload(
        new Response("replacement"),
        target,
        pin("replacement"),
        new AbortController().signal,
      ),
    );
    assert.equal(await readFile(target, "utf8"), raw);
  }));

test("wrong status encoding length hashes and short or oversized bodies never publish a file", async () =>
  context(async (root) => {
    const cases: [Response, { bytes: number; sha256: string }, RegExp][] = [
      [new Response("abc", { status: 404 }), pin("abc"), /HTTP200/],
      [
        new Response("abc", { headers: { "content-encoding": "gzip" } }),
        pin("abc"),
        /Encoded/,
      ],
      [
        new Response("abc", { headers: { "content-length": "04" } }),
        pin("abc"),
        /Content-Length/,
      ],
      [new Response("abc"), pin("abd"), /SHA256/],
      [new Response("ab"), pin("abc"), /ended before/],
      [new Response("abcd"), pin("abc"), /exceeds frozen/],
      [new Response(null), pin("abc"), /Missing or redirected/],
    ];
    for (const [index, [response, expected, message]] of cases.entries()) {
      const target = path.join(root, String(index));
      await assert.rejects(
        retainDownload(
          response,
          target,
          expected,
          new AbortController().signal,
        ),
        message,
      );
      await assert.rejects(stat(target), { code: "ENOENT" });
    }
  }));

test("partial-file admission collision preserves the prior bytes", async () =>
  context(async (root) => {
    const target = path.join(root, "candidate");
    await writeFile(target + ".part", "prior attempt");
    await assert.rejects(
      retainDownload(
        new Response("abc"),
        target,
        pin("abc"),
        new AbortController().signal,
      ),
      (error: Error & { cause?: { code?: string } }) =>
        error.name === "StorageFailure" && error.cause?.code === "EEXIST",
    );
    assert.equal(await readFile(target + ".part", "utf8"), "prior attempt");
    await assert.rejects(stat(target), { code: "ENOENT" });
  }));

test("four concurrent workers retain exact ordered results for a larger batch", async () =>
  context(async (root) => {
    let running = 0,
      peak = 0;
    const rows = Array.from({ length: 9 }, (_, index) => row(index));
    const request = async (
      selected: ReturnType<typeof row>,
      target: string,
      signal: AbortSignal,
    ) => {
      running++;
      peak = Math.max(peak, running);
      try {
        await setTimeout(15);
        return await retainDownload(
          new Response(`data-${Number.parseInt(selected.id.slice(5))}`),
          target,
          selected,
          signal,
        );
      } finally {
        running--;
      }
    };
    const result = await parallelDownloads(
      rows,
      root,
      { workers: 4, perFileMs: 1000 },
      new AbortController().signal,
      request,
    );
    assert.equal(result.complete, true);
    assert.equal(peak, 4);
    assert.equal(running, 0);
    assert.deepEqual(
      result.results.map((r: { id: string; state: string }) => [r.id, r.state]),
      rows.map((r) => [r.id, "matched"]),
    );
    for (const [index, selected] of rows.entries())
      assert.equal(
        await readFile(path.join(root, selected.id), "utf8"),
        `data-${index}`,
      );
  }));

test("every target is admitted before any request and a late collision starts none", async () =>
  context(async (root) => {
    const rows = [row(1), row(2), row(3)] as const;
    // Create the directory with an actual successful sibling file first.
    await parallelDownloads(
      [rows[0]],
      root,
      { workers: 1, perFileMs: 1000 },
      new AbortController().signal,
      async (_row: unknown, target: string, signal: AbortSignal) =>
        retainDownload(new Response("data-1"), target, pin("data-1"), signal),
    );
    let requests = 0;
    await assert.rejects(
      parallelDownloads(
        [rows[1], rows[2], rows[0]],
        root,
        { workers: 4, perFileMs: 1000 },
        new AbortController().signal,
        async () => {
          requests++;
        },
      ),
    );
    assert.equal(requests, 0);
    assert.equal(await readFile(path.join(root, rows[0].id), "utf8"), "data-1");
  }));

test("failed multi-worker batch waits for active requests and marks later work unrun", async () =>
  context(async (root) => {
    let active = 0;
    const rows = Array.from({ length: 9 }, (_, index) => row(index));
    const result = await parallelDownloads(
      rows,
      root,
      { workers: 2, perFileMs: 1000 },
      new AbortController().signal,
      async (
        selected: ReturnType<typeof row>,
        target: string,
        signal: AbortSignal,
      ) => {
        active++;
        try {
          if (selected.id === "data/0")
            return await retainDownload(
              new Response("wrong!"),
              target,
              selected,
              signal,
            );
          await setTimeout(20);
          signal.throwIfAborted();
          return await retainDownload(
            new Response("data-1"),
            target,
            selected,
            signal,
          );
        } finally {
          active--;
        }
      },
    );
    assert.equal(result.complete, false);
    assert.equal(active, 0);
    assert.equal(result.results.length, rows.length);
    assert.equal(result.results[0].state, "failed");
    assert.match(result.results[0].error, /SHA256/);
    assert.ok(
      result.results
        .slice(2)
        .every((r: { state: string }) => r.state === "unrun"),
    );
  }));

test("expired per-file deadline prevents publication and cannot count as a completed batch", async () =>
  context(async (root) => {
    const result = await parallelDownloads(
      [row(1), row(2)],
      root,
      { workers: 2, perFileMs: 5 },
      new AbortController().signal,
      async (
        selected: ReturnType<typeof row>,
        target: string,
        signal: AbortSignal,
      ) => {
        await setTimeout(20);
        return retainDownload(new Response("data-1"), target, selected, signal);
      },
    );
    assert.equal(result.complete, false);
    assert.ok(
      result.results.every(
        (r: { state: string; error: string }) =>
          r.state === "failed" && /TimeoutError/.test(r.error),
      ),
    );
  }));

test("invalid batch origins duplicate paths and unsafe worker limits fail before requests", async () =>
  context(async (root) => {
    for (const rows of [
      [row(1), row(1)],
      [{ ...row(1), id: "../escape" }],
      [{ ...row(1), url: row(1).url + ".evil" }],
    ]) {
      let requests = 0;
      await assert.rejects(
        parallelDownloads(
          rows,
          root,
          { workers: 4, perFileMs: 1000 },
          new AbortController().signal,
          async () => {
            requests++;
          },
        ),
      );
      assert.equal(requests, 0);
    }
    for (const workers of [0, 5, 1.5])
      await assert.rejects(
        parallelDownloads(
          [row(1)],
          root,
          { workers, perFileMs: 1000 },
          new AbortController().signal,
        ),
      );
  }));

test("retention inventory counts the complete tree and rejects byte growth", async () =>
  context(async (root) => {
    await writeFile(path.join(root, "a"), "abc");
    await writeFile(path.join(root, "b"), "de");
    assert.equal(await retainedTreeBytes(root, 5), 5);
    await assert.rejects(retainedTreeBytes(root, 4), /exceeded bound/);
  }));
test(
  "retention inventory refuses linked paths",
  {
    skip:
      process.platform === "win32"
        ? "POSIX symlink control requires symbolic-link privileges"
        : false,
  },
  async () =>
    context(async (root) => {
      await writeFile(path.join(root, "a"), "abc");
      await symlink(path.join(root, "a"), path.join(root, "linked"));
      await assert.rejects(retainedTreeBytes(root, 10), /linked path/);
    }),
);

test("bundle publication requires all frozen files and rejects additional files or directories", async () =>
  context(async (root) => {
    await mkdir(path.join(root, "source"));
    await writeFile(path.join(root, "source/a"), "first");
    await writeFile(path.join(root, "source/b"), "second");
    const rows = [
      { file: "source/a", ...pin("first") },
      { file: "source/b", ...pin("second") },
    ];
    assert.deepEqual(await verifyExactBundle(root, rows), {
      files: 2,
      bytes: 11,
    });
    await writeFile(path.join(root, "source/b"), "corrupt");
    await assert.rejects(verifyExactBundle(root, rows));
    await writeFile(path.join(root, "source/b"), "second");
    await writeFile(path.join(root, "extra"), "not selected");
    await assert.rejects(
      verifyExactBundle(root, rows),
      /Physical bundle files differ/,
    );
    await rm(path.join(root, "extra"));
    await mkdir(path.join(root, "empty-extra"));
    await assert.rejects(
      verifyExactBundle(root, rows),
      /Physical bundle directories differ/,
    );
    await rm(path.join(root, "empty-extra"), { recursive: true });
    assert.deepEqual(await verifyExactBundle(root, rows), {
      files: 2,
      bytes: 11,
    });
  }));

test("missing or contradictory downloader results cannot complete a batch", async () => {
  for (const bad of [
    undefined,
    { bytes: 0, sha256: row(1).sha256 },
    { bytes: row(1).bytes, sha256: "0".repeat(64) },
  ]) {
    await context(async (root) => {
      let requests = 0;
      const rows = [row(1), row(2), row(3)];
      const result = await parallelDownloads(
        rows,
        root,
        { workers: 1, perFileMs: 1000 },
        new AbortController().signal,
        async () => {
          requests++;
          return bad;
        },
      );
      assert.equal(result.complete, false);
      assert.equal(requests, 1);
      assert.equal(result.results[0].state, "failed");
      assert.match(result.results[0].error, /Downloader result differs/);
      assert.deepEqual(
        result.results.slice(1).map((value: { state: string }) => value.state),
        ["unrun", "unrun"],
      );
    });
  }
});

// Real undici transport against a loopback server. Each path follows its own
// script of responses, one per request, and repeats the last one.
type Reply =
  | { kind: "full"; body: Buffer }
  | { kind: "ranges"; body: Buffer; wrongOffset?: boolean; corrupt?: boolean }
  | { kind: "cut"; body: Buffer; after: number; alongside?: string }
  | { kind: "hold"; body: Buffer; until: { id: string; bytes: number } }
  | { kind: "short"; body: Buffer; send: number }
  | {
      kind: "status";
      status: number;
      headers?: Record<string, string>;
    }
  | { kind: "headers"; body: Buffer; headers: Record<string, string> };
const waitForStoredPrefix = async (
  file: string,
  bytes: number,
  signal: AbortSignal,
) => {
  while (!signal.aborted) {
    try {
      if ((await stat(file)).size >= bytes) return;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
    await setTimeout(5, undefined, { signal });
  }
  signal.throwIfAborted();
};
const loopback = async (
  root: string,
  scripts: Record<string, Reply[]>,
  run: (
    address: (id: string) => string,
    requests: Record<string, number[]>,
    ranges: Record<string, (string | undefined)[]>,
  ) => Promise<void>,
) => {
  const requests: Record<string, number[]> = {};
  const ranges: Record<string, (string | undefined)[]> = {};
  const transferErrors: unknown[] = [];
  const afterStored = (
    response: ServerResponse,
    files: { name: string; bytes: number }[],
    finish: () => void,
  ) => {
    const closed = new AbortController();
    response.once("close", () => closed.abort());
    void Promise.all(
      files.map(({ name, bytes }) =>
        waitForStoredPrefix(path.join(root, name), bytes, closed.signal),
      ),
    ).then(
      () => {
        if (!closed.signal.aborted) finish();
      },
      (error: unknown) => {
        if (closed.signal.aborted) return;
        transferErrors.push(error);
        response.destroy();
      },
    );
  };
  const server = createServer((request, response) => {
    const id = decodeURIComponent((request.url ?? "/").slice(1));
    const seen = (requests[id] ??= []);
    seen.push(performance.now());
    (ranges[id] ??= []).push(request.headers.range);
    const script = scripts[id] ?? [];
    const reply = script[Math.min(seen.length, script.length) - 1];
    if (!reply) {
      response.writeHead(404).end();
      return;
    }
    if (reply.kind === "ranges") {
      const match = /^bytes=(\d+)-(\d+)$/u.exec(request.headers.range ?? "");
      if (!match) {
        response.writeHead(400).end();
        return;
      }
      const start = Number(match[1]),
        end = Number(match[2]);
      if (start > end || end >= reply.body.length) {
        response.writeHead(416).end();
        return;
      }
      const bytes = Buffer.from(reply.body.subarray(start, end + 1));
      if (reply.corrupt && start > 0) bytes[0] = (bytes[0] ?? 0) ^ 1;
      response.writeHead(206, {
        "content-range": `bytes ${reply.wrongOffset ? start + 1 : start}-${end}/${reply.body.length}`,
        "content-length": bytes.length,
      });
      response.end(bytes);
    } else if (reply.kind === "full") {
      response.writeHead(200, { "content-length": reply.body.length });
      response.end(reply.body);
    } else if (reply.kind === "cut") {
      response.writeHead(200, { "content-length": reply.body.length });
      response.write(reply.body.subarray(0, reply.after));
      // Close once the downloader has written the prefix into its partial file.
      const files = [{ name: id + ".part", bytes: reply.after }];
      if (reply.alongside)
        files.push({ name: reply.alongside + ".part", bytes: 1 });
      afterStored(response, files, () => response.destroy());
    } else if (reply.kind === "hold") {
      response.writeHead(200, { "content-length": reply.body.length });
      const midpoint = Math.ceil(reply.body.length / 2);
      response.write(reply.body.subarray(0, midpoint));
      // Leave this transfer in flight until the other download publishes.
      afterStored(
        response,
        [{ name: reply.until.id, bytes: reply.until.bytes }],
        () => response.end(reply.body.subarray(midpoint)),
      );
    } else if (reply.kind === "short") {
      // No Content-Length: a clean end with fewer bytes is a size mismatch.
      response.writeHead(200);
      response.end(reply.body.subarray(0, reply.send));
    } else if (reply.kind === "status") {
      response.writeHead(reply.status, reply.headers ?? {});
      response.end("synthetic refusal");
    } else {
      response.writeHead(200, reply.headers);
      response.end(reply.body);
    }
  });
  await new Promise<void>((resolve) =>
    server.listen(0, "127.0.0.1", () => resolve()),
  );
  const { port } = server.address() as AddressInfo;
  try {
    await run(
      (id) => `http://127.0.0.1:${port}/${encodeURIComponent(id)}`,
      requests,
      ranges,
    );
    assert.deepEqual(transferErrors, []);
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
};
// Distinctive bytes, so a prefix or a wrong body cannot pass for the pinned one.
const synthetic = (label: string, size: number) =>
  Buffer.from(
    `checktrail-${label}-137.75;`.repeat(Math.ceil(size / 20)).slice(0, size),
  );
const bytesRow = (index: number, body: Buffer) => ({
  id: `data/${index}`,
  url:
    "https://snapshot.debian.org/file/" + index.toString(16).padStart(40, "0"),
  bytes: body.length,
  sha256: createHash("sha256").update(body).digest("hex"),
});
const testRetry = {
  attempts: 3,
  baseDelayMs: 25,
  multiplier: 2,
  maximumDelayMs: 100,
  maximumRetryAfterMs: 2000,
};
type Attempt = {
  attempt: number;
  requestedByteRanges?: boolean;
  outcome: string;
  error?: string;
  retryDelayMs?: number;
  httpStatus?: number;
  partial?: string;
  finishedAt: string;
};
type Result = {
  id: string;
  state: string;
  error?: string;
  reason?: string;
  finishedAt: string;
  attempts: Attempt[];
};
const viaLoopback =
  (address: (id: string) => string) =>
  (
    selected: { id: string },
    target: string,
    signal: AbortSignal,
    ranges = false,
  ) =>
    requestPinned(address(selected.id), selected, target, signal, ranges);

test("repeated interrupted whole transfers recover using exact same-address ranges and the original whole-file digest", async () =>
  context(async (root) => {
    const body = Buffer.alloc(699_137);
    for (let i = 0; i < body.length; i++)
      body[i] = (i * 197 + Math.floor(i / 257)) % 251;
    const cases = [
      { id: 61, reply: { kind: "ranges", body }, outcome: "matched" },
      {
        id: 62,
        reply: { kind: "ranges", body, wrongOffset: true },
        outcome: "range",
      },
      {
        id: 63,
        reply: { kind: "ranges", body, corrupt: true },
        outcome: "SHA256",
      },
      { id: 64, reply: { kind: "full", body }, outcome: "matched" },
      { id: 65, reply: { kind: "full", body }, outcome: "partial response" },
    ] as const;
    for (const { id, reply, outcome } of cases) {
      const selected = bytesRow(id, body);
      const cut: Reply = { kind: "cut", body, after: 67_137 };
      await loopback(
        root,
        {
          [selected.id]:
            id === 65
              ? [cut, cut, { kind: "ranges", body }, reply]
              : [cut, cut, reply],
        },
        async (address, requests) => {
          const batch = await parallelDownloads(
            [selected],
            root,
            {
              workers: 1,
              perFileMs: 15000,
              retry: { ...testRetry, attempts: 4 },
            },
            new AbortController().signal,
            viaLoopback(address),
          );
          const [result] = batch.results as Result[];
          assert.deepEqual(
            result?.attempts.map((item) => item.outcome),
            [
              "retrying",
              "retrying",
              outcome === "matched" ? "matched" : "failed",
            ],
          );
          assert.deepEqual(
            result?.attempts.map((item) => item.requestedByteRanges),
            [undefined, undefined, true],
          );
          assert.equal(batch.complete, outcome === "matched");
          const destination = path.join(root, selected.id);
          for (const n of [1, 2])
            assert.deepEqual(
              await readFile(destination + `.attempt-${n}.part`),
              body.subarray(0, cut.after),
            );
          if (outcome === "matched") {
            assert.deepEqual(await readFile(destination), body);
            assert.equal(
              requests[selected.id]?.length,
              reply.kind === "full" ? 3 : 5,
            );
          } else {
            assert.equal(
              result?.attempts.at(-1)?.httpStatus,
              id === 65 ? 200 : 206,
            );
            assert.match(result?.error ?? "", new RegExp(outcome, "iu"));
            await assert.rejects(stat(destination), { code: "ENOENT" });
          }
        },
      );
    }
  }));

test("a later range 503 records the delay and the fourth attempt restarts at byte zero", async () =>
  context(async (root) => {
    const body = synthetic("fourth-attempt-with-pinned-bytes", 679_133);
    const selected = bytesRow(66, body);
    const cut: Reply = { kind: "cut", body, after: 67_137 };
    const part: Reply = { kind: "ranges", body };
    await loopback(
      root,
      {
        [selected.id]: [cut, cut, part, { kind: "status", status: 503 }, part],
      },
      async (address, requests, ranges) => {
        const batch = await parallelDownloads(
          [selected],
          root,
          {
            workers: 1,
            perFileMs: 15000,
            retry: { ...testRetry, attempts: 4 },
          },
          new AbortController().signal,
          viaLoopback(address),
        );
        assert.equal(batch.complete, true);
        const [result] = batch.results as Result[];
        assert.deepEqual(
          result?.attempts.map((a) => [
            a.outcome,
            a.httpStatus,
            a.retryDelayMs,
            a.requestedByteRanges,
          ]),
          [
            ["retrying", 200, 25, undefined],
            ["retrying", 200, 50, undefined],
            ["retrying", 503, 100, true],
            ["matched", undefined, undefined, true],
          ],
        );
        assert.equal(requests[selected.id]?.length, 7);
        assert.deepEqual(ranges[selected.id], [
          undefined,
          undefined,
          "bytes=0-262143",
          "bytes=262144-524287",
          "bytes=0-262143",
          "bytes=262144-524287",
          "bytes=524288-679132",
        ]);
        const target = path.join(root, selected.id);
        assert.deepEqual(
          await readFile(target + ".attempt-3.part"),
          body.subarray(0, 262144),
        );
        assert.deepEqual(await readFile(target), body);
      },
    );
  }));

test("cancellation and attempt expiry during file sync leave only the verified partial", async (t) =>
  context(async (root) => {
    const probe = await open(path.join(root, "probe"), "wx");
    const proto: FileHandle = Object.getPrototypeOf(probe);
    const sync = proto.sync;
    await probe.close();
    for (const kind of ["caller", "deadline"] as const) {
      const caller = new AbortController();
      const body = Buffer.from("unique verification boundary " + kind);
      const selected = bytesRow(kind === "caller" ? 67 : 68, body);
      let activeSignal: AbortSignal | undefined;
      let syncReached = false;
      const hook = t.mock.method(
        proto,
        "sync",
        async function (this: FileHandle) {
          await sync.call(this);
          assert.ok(activeSignal);
          assert.equal(activeSignal.aborted, false);
          syncReached = true;
          if (kind === "caller") caller.abort(new Error("cancel during sync"));
          else
            await assert.rejects(
              setTimeout(30000, undefined, { signal: activeSignal }),
              { name: "AbortError" },
            );
        },
      );
      try {
        const batch = await parallelDownloads(
          [selected],
          root,
          {
            workers: 1,
            perFileMs: kind === "deadline" ? 2500 : 15000,
            retry: testRetry,
          },
          caller.signal,
          (_: unknown, target: string, signal: AbortSignal) => {
            activeSignal = signal;
            return retainDownload(
              new Response(new Uint8Array(body)),
              target,
              selected,
              signal,
            );
          },
        );
        assert.equal(syncReached, true);
        assert.equal(batch.complete, false);
        const [result] = batch.results as Result[];
        const outcome = kind === "caller" ? "cancelled" : "failed";
        assert.equal(result?.state, outcome);
        assert.deepEqual(
          result?.attempts.map((a) => a.outcome),
          [outcome],
        );
        const target = path.join(root, selected.id);
        await assert.rejects(stat(target), { code: "ENOENT" });
        assert.deepEqual(await readFile(target + ".part"), body);
      } finally {
        hook.mock.restore();
      }
    }
  }));

test("two cancelled downloads retain their own last response status when one is still awaiting headers", async (t) =>
  context(async (root) => {
    const caller = new AbortController();
    const reason = new Error("shared cancellation");
    const small = Buffer.from("one complete original");
    const large = synthetic("two-part-pending-headers", 363_909);
    const rows = [bytesRow(69, small), bytesRow(70, large)];
    let notifyHeaders!: () => void;
    let releaseHeaders!: () => void;
    const pendingHeaders = new Promise<void>((resolve) => {
      notifyHeaders = resolve;
    });
    const firstSettled = new Promise<void>((resolve) => {
      releaseHeaders = resolve;
    });
    const watchdog = setTimeout(20000, undefined, { ref: false }).then(() => {
      throw new Error("cancel race did not reach both request boundaries");
    });
    t.mock.method(
      globalThis,
      "fetch",
      async (address: string, init: RequestInit) => {
        const range = new Headers(init.headers).get("range");
        if (range === "bytes=262144-363908") {
          notifyHeaders();
          await Promise.race([firstSettled, watchdog]);
          init.signal?.throwIfAborted();
          throw new Error("expected cancellation before second response");
        }
        const firstRange = range === "bytes=0-262143";
        const r = new Response(
          new Uint8Array(firstRange ? large.subarray(0, 262144) : small),
          {
            status: firstRange ? 206 : 200,
            headers: firstRange
              ? { "content-range": "bytes 0-262143/363909" }
              : {},
          },
        );
        Object.defineProperty(r, "url", { value: address });
        return r;
      },
    );
    const handle = await open(path.join(root, "probe"), "wx");
    const proto: FileHandle = Object.getPrototypeOf(handle);
    await handle.close();
    const sync = proto.sync;
    t.mock.method(proto, "sync", async function (this: FileHandle) {
      await sync.call(this);
      await Promise.race([pendingHeaders, watchdog]);
      caller.abort(reason);
    });
    const result = await parallelDownloads(
      rows,
      root,
      { workers: 2, perFileMs: 15000, retry: testRetry },
      caller.signal,
      async (
        row: ReturnType<typeof bytesRow>,
        target: string,
        signal: AbortSignal,
      ) => {
        const ranges = row.bytes === large.length;
        try {
          return await requestPinned(row.url, row, target, signal, ranges);
        } finally {
          if (!ranges) releaseHeaders();
        }
      },
    );
    assert.equal(result.complete, false);
    const captures = result.results as Result[];
    assert.deepEqual(
      captures.map((r) => [
        r.state,
        r.attempts.length,
        r.attempts[0]?.httpStatus,
      ]),
      [
        ["cancelled", 1, 200],
        ["cancelled", 1, undefined],
      ],
    );
    assert.equal(Object.hasOwn(reason, "httpStatus"), false);
    for (const row of rows)
      await assert.rejects(stat(path.join(root, row.id)), { code: "ENOENT" });
  }));

test("a body cut mid-transfer is retried and the retried bytes are verified and published", async () =>
  context(async (root) => {
    const body = synthetic("cut-then-whole", 96 * 1024);
    const selected = bytesRow(1, body);
    const prefixBytes = 40000;
    await loopback(
      root,
      {
        [selected.id]: [
          { kind: "cut", body, after: prefixBytes },
          { kind: "full", body },
        ],
      },
      async (address, requests) => {
        const batch = await parallelDownloads(
          [selected],
          root,
          { workers: 1, perFileMs: 5000, retry: testRetry },
          new AbortController().signal,
          viaLoopback(address),
        );
        assert.equal(requests[selected.id]?.length, 2);
        assert.equal(batch.complete, true);
        assert.equal(batch.retriedFiles, 1);
        assert.deepEqual(batch.retryPolicy, testRetry);
        const [result] = batch.results as Result[];
        assert.equal(result?.state, "matched");
        assert.deepEqual(
          result?.attempts.map((row) => [row.attempt, row.outcome]),
          [
            [1, "retrying"],
            [2, "matched"],
          ],
        );
        const first = result?.attempts[0];
        assert.match(
          first?.error ?? "",
          /^TypeError: terminated <- .*\[(UND_ERR_SOCKET|ECONNRESET)\]/,
        );
        assert.equal(first?.retryDelayMs, 25);
        assert.equal(first?.httpStatus, 200);
        assert.equal(first?.partial, `${selected.id}.attempt-1.part`);
        const target = path.join(root, selected.id);
        assert.ok((await readFile(target)).equals(body));
        // The cut attempt's bytes stay aside as a strict prefix of the pin.
        const partial = await readFile(target + ".attempt-1.part");
        assert.equal(partial.length, prefixBytes);
        assert.ok(partial.equals(body.subarray(0, prefixBytes)));
        await assert.rejects(stat(target + ".part"), { code: "ENOENT" });
      },
    );
  }));

test("a connection cut on every attempt fails after the bounded number of attempts", async () =>
  context(async (root) => {
    const body = synthetic("always-cut", 64 * 1024);
    const selected = bytesRow(2, body);
    await loopback(
      root,
      { [selected.id]: [{ kind: "cut", body, after: 1000 }] },
      async (address, requests) => {
        const batch = await parallelDownloads(
          [selected],
          root,
          { workers: 1, perFileMs: 5000, retry: testRetry },
          new AbortController().signal,
          viaLoopback(address),
        );
        assert.equal(requests[selected.id]?.length, 3);
        assert.equal(batch.complete, false);
        const [result] = batch.results as Result[];
        assert.equal(result?.state, "failed");
        assert.match(
          result?.error ?? "",
          /^Transient failure persisted after 3 attempts: TypeError: terminated/,
        );
        assert.deepEqual(
          result?.attempts.map((row) => [row.outcome, row.retryDelayMs]),
          [
            ["retrying", 25],
            ["retrying", 50],
            ["failed", undefined],
          ],
        );
        await assert.rejects(stat(path.join(root, selected.id)), {
          code: "ENOENT",
        });
      },
    );
  }));

test("refused bytes, sizes, encodings and statuses are never retried", async () => {
  const body = synthetic("refusal", 8 * 1024);
  const wrong = Buffer.from(body);
  wrong[4097] = wrong[4097]! ^ 0x01;
  const cases: [string, Reply, RegExp][] = [
    ["hash", { kind: "full", body: wrong }, /SHA256 differs/],
    ["short", { kind: "short", body, send: 5000 }, /ended before/],
    [
      "oversized",
      { kind: "full", body: Buffer.concat([body, body]) },
      /Content-Length/,
    ],
    ["not-found", { kind: "status", status: 404 }, /HTTP200/],
    [
      "redirect",
      {
        kind: "status",
        status: 302,
        headers: { location: "/elsewhere-137" },
      },
      /HTTP200/,
    ],
    [
      "encoded",
      { kind: "headers", body, headers: { "content-encoding": "br" } },
      /Encoded/,
    ],
    [
      "retry-after-too-long",
      { kind: "status", status: 503, headers: { "retry-after": "3" } },
      /Transient HTTP 503/,
    ],
    [
      "retry-after-ten-digits",
      { kind: "status", status: 429, headers: { "retry-after": "1000000000" } },
      /^Retry-After exceeds the retry bound: TransientHttpStatus: Transient HTTP 429/,
    ],
  ];
  for (const [name, reply, message] of cases)
    await context(async (root) => {
      const selected = bytesRow(3, body);
      await loopback(
        root,
        { [selected.id]: [reply] },
        async (address, requests) => {
          const batch = await parallelDownloads(
            [selected],
            root,
            { workers: 1, perFileMs: 5000, retry: testRetry },
            new AbortController().signal,
            viaLoopback(address),
          );
          assert.equal(requests[selected.id]?.length, 1, name);
          assert.equal(requests["elsewhere-137"], undefined, name);
          assert.equal(batch.complete, false, name);
          const [result] = batch.results as Result[];
          assert.equal(result?.state, "failed", name);
          assert.match(result?.error ?? "", message, name);
          assert.doesNotMatch(result?.error ?? "", /persisted/, name);
          assert.equal(
            result?.attempts[0]?.httpStatus,
            reply.kind === "status" ? reply.status : 200,
            name,
          );
          assert.deepEqual(
            result?.attempts.map((row) => row.outcome),
            ["failed"],
            name,
          );
          await assert.rejects(stat(path.join(root, selected.id)), {
            code: "ENOENT",
          });
        },
      );
    });
});

test("a sibling's cut connection and retry leave a healthy transfer running to completion", async () =>
  context(async (root) => {
    const healthy = synthetic("healthy-sibling", 48 * 1024),
      flaky = synthetic("flaky-sibling", 32 * 1024);
    const steady = bytesRow(4, healthy),
      cut = bytesRow(5, flaky);
    await loopback(
      root,
      {
        [steady.id]: [
          {
            kind: "hold",
            body: healthy,
            until: { id: cut.id, bytes: flaky.length },
          },
        ],
        [cut.id]: [
          { kind: "cut", body: flaky, after: 2000, alongside: steady.id },
          { kind: "full", body: flaky },
        ],
      },
      async (address, requests) => {
        const batch = await parallelDownloads(
          [steady, cut],
          root,
          { workers: 2, perFileMs: 5000, retry: testRetry },
          new AbortController().signal,
          viaLoopback(address),
        );
        const [first, second] = batch.results as Result[];
        assert.equal(batch.complete, true);
        assert.equal(first?.state, "matched");
        assert.deepEqual(
          first?.attempts.map((row) => row.outcome),
          ["matched"],
        );
        assert.equal(requests[steady.id]?.length, 1);
        assert.deepEqual(
          second?.attempts.map((row) => row.outcome),
          ["retrying", "matched"],
        );
        // The cut happened while the healthy transfer was still in flight.
        assert.ok(
          Date.parse(second!.attempts[0]!.finishedAt) <
            Date.parse(first!.finishedAt),
        );
        assert.ok((await readFile(path.join(root, steady.id))).equals(healthy));
        assert.ok((await readFile(path.join(root, cut.id))).equals(flaky));
      },
    );
  }));

test("HTTP 503 waits for Retry-After and HTTP 429 without one uses the backoff", async () =>
  context(async (root) => {
    const busy = synthetic("busy", 4096),
      limited = synthetic("limited", 4096);
    const first = bytesRow(6, busy),
      second = bytesRow(7, limited);
    await loopback(
      root,
      {
        [first.id]: [
          { kind: "status", status: 503, headers: { "retry-after": "1" } },
          { kind: "full", body: busy },
        ],
        [second.id]: [
          { kind: "status", status: 429 },
          { kind: "full", body: limited },
        ],
      },
      async (address, requests) => {
        const batch = await parallelDownloads(
          [first, second],
          root,
          { workers: 2, perFileMs: 5000, retry: testRetry },
          new AbortController().signal,
          viaLoopback(address),
        );
        assert.equal(batch.complete, true);
        const [waited, backedOff] = batch.results as Result[];
        assert.deepEqual(
          waited?.attempts.map((row) => [
            row.outcome,
            row.httpStatus,
            row.retryDelayMs,
          ]),
          [
            ["retrying", 503, 1000],
            ["matched", undefined, undefined],
          ],
        );
        assert.deepEqual(
          backedOff?.attempts.map((row) => [row.httpStatus, row.retryDelayMs]),
          [
            [429, 25],
            [undefined, undefined],
          ],
        );
        const [sent, resent] = requests[first.id]!;
        assert.ok(resent! - sent! >= 950, `waited ${resent! - sent!} ms`);
      },
    );
  }));

test("a caller abort during the backoff starts no further attempt", async () =>
  context(async (root) => {
    const body = synthetic("abort-in-backoff", 16 * 1024);
    const selected = bytesRow(8, body);
    const controller = new AbortController();
    await loopback(
      root,
      { [selected.id]: [{ kind: "cut", body, after: 500 }] },
      async (address, requests) => {
        const pending = parallelDownloads(
          [selected],
          root,
          {
            workers: 1,
            perFileMs: 5000,
            retry: { ...testRetry, baseDelayMs: 1500, maximumDelayMs: 1500 },
          },
          controller.signal,
          viaLoopback(address),
        );
        // The set-aside partial exists only once the worker is in its backoff.
        const aside = path.join(root, selected.id + ".attempt-1.part");
        const settled = pending.then(() => "settled");
        const deadline = performance.now() + 3000;
        for (;;) {
          const state = await Promise.race([
            settled,
            stat(aside).then(
              () => "backing-off",
              () => "waiting",
            ),
          ]);
          assert.notEqual(state, "settled", "Batch ended before its backoff");
          if (state === "backing-off") break;
          assert.ok(performance.now() < deadline, "No backoff began");
          await setTimeout(5);
        }
        const aborted = performance.now();
        controller.abort("operator-interrupt-137");
        const batch = await pending;
        // The 1.5 s backoff is interrupted rather than slept through.
        assert.ok(performance.now() - aborted < 1000);
        assert.equal(requests[selected.id]?.length, 1);
        assert.equal(batch.complete, false);
        const [result] = batch.results as Result[];
        assert.equal(result?.state, "cancelled");
        assert.equal(result?.reason, "operator-interrupt-137");
        // A scheduled retry that never started is not a retried file.
        assert.equal(batch.retriedFiles, 0);
      },
    );
  }));

test("only interrupted transport and HTTP 429/5xx classify as transient", () => {
  const coded = (code: string) =>
    new TypeError("fetch failed", {
      cause: Object.assign(new Error("socket"), { code }),
    });
  const terminated = (cause: unknown) => new TypeError("terminated", { cause });
  for (const error of [
    terminated(
      Object.assign(new Error("other side closed"), { code: "UND_ERR_SOCKET" }),
    ),
    coded("ECONNRESET"),
    coded("ETIMEDOUT"),
    coded("UND_ERR_SOCKET"),
    new TransientHttpStatus(502, null),
    new TransientHttpStatus(429, 2000),
  ])
    assert.equal(transientDownloadFailure(error), true, String(error));
  for (const error of [
    new assert.AssertionError({ message: "Download SHA256 differs" }),
    new TypeError("fetch failed"),
    // Undici also reports a failed decoder as a terminated body.
    terminated(
      Object.assign(new Error("Decompression failed"), {
        code: "ERR__ERROR_FORMAT_PADDING_1",
      }),
    ),
    new TypeError("terminated"),
    coded("ENOSPC"),
    coded("EEXIST"),
    // A storage timeout on a network mount shares the socket errno.
    new StorageFailure(
      Object.assign(new Error("write"), { code: "ETIMEDOUT" }),
    ),
    new DOMException("deadline", "TimeoutError"),
    new DOMException("stopped", "AbortError"),
    "download-failed",
    undefined,
  ])
    assert.equal(transientDownloadFailure(error), false, String(error));
  assert.equal(retryAfterMs("17"), 17000);
  assert.equal(retryAfterMs("0000000060"), 60000);
  assert.equal(retryAfterMs("1000000000"), 1e12);
  assert.equal(retryAfterMs("9".repeat(400)), Infinity);
  assert.equal(retryAfterMs(null), null);
  assert.equal(retryAfterMs("soon"), null);
  assert.equal(retryAfterMs("-3"), null);
  const now = Date.parse("2026-12-04T08:30:47Z");
  assert.equal(retryAfterMs("Fri, 04 Dec 2026 08:31:00 GMT", now), 13000);
  assert.equal(retryAfterMs("Fri, 04 Dec 2026 08:30:00 GMT", now), 0);
});

test("the production retry policy is bounded and unsafe policies fail before requests", async () => {
  assert.deepEqual(downloadRetryPolicy, {
    attempts: 4,
    baseDelayMs: 2000,
    multiplier: 3,
    maximumDelayMs: 30000,
    maximumRetryAfterMs: 60000,
  });
  assert.ok(Object.isFrozen(downloadRetryPolicy));
  for (const retry of [
    { ...testRetry, attempts: 0 },
    { ...testRetry, attempts: 7 },
    { ...testRetry, attempts: 2.5 },
    { ...testRetry, baseDelayMs: -1 },
    { ...testRetry, multiplier: 5 },
    { ...testRetry, maximumDelayMs: 10 },
    { ...testRetry, maximumRetryAfterMs: 120001 },
  ])
    await context(async (root) => {
      let requests = 0;
      await assert.rejects(
        parallelDownloads(
          [row(1)],
          root,
          { workers: 1, perFileMs: 1000, retry },
          new AbortController().signal,
          async () => {
            requests++;
          },
        ),
        /Unsafe download retry policy/,
      );
      assert.equal(requests, 0);
    });
});

test("a transient error that arrives after the attempt deadline is final", async () =>
  context(async (root) => {
    let requests = 0;
    const batch = await parallelDownloads(
      [row(9)],
      root,
      { workers: 1, perFileMs: 20, retry: testRetry },
      new AbortController().signal,
      async (_row: unknown, _target: string, signal: AbortSignal) => {
        requests++;
        while (!signal.aborted) await setTimeout(5);
        throw new TypeError("fetch failed", {
          cause: Object.assign(new Error("reset"), { code: "ECONNRESET" }),
        });
      },
    );
    assert.equal(requests, 1);
    assert.equal(batch.complete, false);
    assert.equal(batch.retriedFiles, 0);
    const [result] = batch.results as Result[];
    assert.equal(result?.state, "failed");
    assert.match(
      result?.error ?? "",
      /^Attempt deadline expired: TypeError: fetch failed/,
    );
  }));

test("an existing attempt-numbered partial name stops the batch before any request", async () =>
  context(async (root) => {
    const rows = [row(10), row(11)];
    await mkdir(path.join(root, "data"));
    await writeFile(path.join(root, rows[1]!.id + ".attempt-2.part"), "prior");
    let requests = 0;
    await assert.rejects(
      parallelDownloads(
        rows,
        root,
        { workers: 2, perFileMs: 1000, retry: testRetry },
        new AbortController().signal,
        async () => {
          requests++;
        },
      ),
      /Destination already exists/,
    );
    assert.equal(requests, 0);
    assert.equal(
      await readFile(path.join(root, rows[1]!.id + ".attempt-2.part"), "utf8"),
      "prior",
    );
  }));

test("a row named like another row's partial or set-aside name is refused before requests", async () =>
  context(async (root) => {
    for (const suffix of [".part", ".attempt-1.part", ".attempt-2.part"]) {
      let requests = 0;
      const first = row(12);
      await assert.rejects(
        parallelDownloads(
          [first, { ...row(13), id: first.id + suffix }],
          root,
          { workers: 2, perFileMs: 1000, retry: testRetry },
          new AbortController().signal,
          async () => {
            requests++;
          },
        ),
        /Duplicate download target/,
        suffix,
      );
      assert.equal(requests, 0, suffix);
    }
  }));
