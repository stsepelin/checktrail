import assert from "node:assert/strict";
import { test } from "node:test";
const { pullPinnedImage } = await import(
  new URL("../../scripts/pull-pinned-image.mjs", import.meta.url).href
);
const reference = "public.ecr.aws/docker/library/node@sha256:" + "a".repeat(64);
test("pinned image delivery admits only the frozen Microsoft SDK reference and rejects adjacent Microsoft images", async () => {
  const sdk =
    "mcr.microsoft.com/dotnet/sdk@sha256:3cc3bbbbf93d82104892f42aa9106b6be4d120346dea0649643a97c801525256";
  const calls: string[] = [];
  const result = await pullPinnedImage(sdk, {
    runImpl: async (image: string) => {
      calls.push(image);
    },
    onRetry: async () => {},
  });
  assert.deepEqual(calls, [sdk]);
  assert.deepEqual(result, {
    reference: sdk,
    attempts: 1,
    deliveryComplete: true,
  });
  for (const image of [
    sdk + "\n",
    sdk + "x",
    " " + sdk,
    sdk.replace("mcr.microsoft.com", "mcr.microsoft.com.attacker.invalid"),
    sdk.replace("/dotnet/sdk@", "/dotnet/runtime@"),
    sdk.replace("@sha256:", ":sha256:"),
    sdk.slice(0, -1) + "0",
    "mcr.microsoft.com/dotnet/sdk:10.0.401",
    sdk.toUpperCase(),
  ]) {
    calls.length = 0;
    await assert.rejects(
      pullPinnedImage(image, {
        runImpl: async (actual: string) => {
          calls.push(actual);
        },
        onRetry: async () => {},
      }),
      /exact pinned/,
    );
    assert.deepEqual(calls, []);
  }
});
const failure = (stderr: string) =>
  Object.assign(new Error("Synthetic pinned image failure"), {
    status: 1,
    stderr: Buffer.from(stderr),
  });
test("pinned image delivery retries only explicit throttling and temporary server responses while keeping every reference identical", async () => {
  for (const stderr of [
    "toomanyrequests: Rate exceeded\n",
    "Error response from daemon: toomanyrequests: Rate exceeded\n",
    "unexpected HTTP status: 503 Service Unavailable\n",
    "unexpected status code 429 Too Many Requests\n",
  ]) {
    const calls: string[] = [],
      waits: number[] = [],
      events: { attempt: number; waitMs: number }[] = [];
    const result = await pullPinnedImage(reference, {
      runImpl: async (image: string) => {
        calls.push(image);
        if (calls.length < 3) throw failure(stderr);
      },
      delayImpl: async (ms: number) => {
        waits.push(ms);
      },
      onRetry: async (event: { attempt: number; waitMs: number }) => {
        events.push(event);
      },
    });
    assert.deepEqual(calls, [reference, reference, reference]);
    assert.deepEqual(waits, [2000, 5000]);
    assert.deepEqual(events, [
      { attempt: 1, waitMs: 2000 },
      { attempt: 2, waitMs: 5000 },
    ]);
    assert.deepEqual(result, {
      reference,
      attempts: 3,
      deliveryComplete: true,
    });
  }
});
test("pinned image delivery propagates permanent errors and exhausted attempts instead of reporting successful preparation", async () => {
  for (const error of [
    failure("manifest unknown"),
    failure("denied: unauthenticated"),
    failure("authentication token expired"),
    failure("pull access denied for toomanyrequests:example"),
    Object.assign(failure("toomanyrequests: Rate exceeded"), {
      signal: "SIGTERM",
    }),
    Object.assign(failure("toomanyrequests: Rate exceeded"), {
      code: "ETIMEDOUT",
    }),
  ]) {
    let calls = 0,
      waits = 0;
    await assert.rejects(
      pullPinnedImage(reference, {
        runImpl: async () => {
          calls++;
          throw error;
        },
        delayImpl: async () => {
          waits++;
        },
        onRetry: async () => {},
      }),
      (actual: unknown) => actual === error,
    );
    assert.equal(calls, 1);
    assert.equal(waits, 0);
  }
  const error = failure("toomanyrequests: Rate exceeded\n");
  let calls = 0;
  const waits: number[] = [];
  await assert.rejects(
    pullPinnedImage(reference, {
      runImpl: async () => {
        calls++;
        throw error;
      },
      delayImpl: async (ms: number) => {
        waits.push(ms);
      },
      onRetry: async () => {},
    }),
    (actual: unknown) => actual === error,
  );
  assert.equal(calls, 5);
  assert.deepEqual(waits, [2000, 5000, 15000, 30000]);
});
test("pinned image delivery rejects unpinned adjacent references and cancellation before any Docker request", async () => {
  for (const image of [
    reference + "\n",
    reference + "x",
    reference.replace("public.ecr.aws", "public.ecr.aws.attacker.invalid"),
    reference.replace("/docker/library/", "/other/library/"),
    reference.replace("@sha256:", ":sha256:"),
    "public.ecr.aws/docker/library/node:latest",
    reference.toUpperCase(),
  ]) {
    let calls = 0;
    await assert.rejects(
      pullPinnedImage(image, {
        runImpl: async () => {
          calls++;
        },
        delayImpl: async () => {},
        onRetry: async () => {},
      }),
      /exact pinned/,
    );
    assert.equal(calls, 0);
  }
  let calls = 0;
  const cancelled = new Error("Synthetic cancellation");
  await assert.rejects(
    pullPinnedImage(reference, {
      signal: AbortSignal.abort(cancelled),
      runImpl: async () => {
        calls++;
      },
      onRetry: async () => {},
    }),
    (actual: unknown) => actual === cancelled,
  );
  assert.equal(calls, 0);
  const controller = new AbortController();
  calls = 0;
  await assert.rejects(
    pullPinnedImage(reference, {
      signal: controller.signal,
      runImpl: async () => {
        calls++;
        throw failure("toomanyrequests: Rate exceeded");
      },
      delayImpl: async () => {
        controller.abort(cancelled);
      },
      onRetry: async () => {},
    }),
    (actual: unknown) => actual === cancelled,
  );
  assert.equal(calls, 1);
});
test("pinned image delivery checks monotonic elapsed time even when a synchronous Docker command blocks the abort timer", async () => {
  let clock = 0,
    calls = 0;
  await assert.rejects(
    pullPinnedImage(reference, {
      timeoutMs: 10,
      nowImpl: () => clock,
      runImpl: async () => {
        calls++;
        clock = 11;
      },
      onRetry: async () => {},
    }),
    /wall limit exhausted/,
  );
  assert.equal(calls, 1);
  clock = 0;
  calls = 0;
  const result = await pullPinnedImage(reference, {
    timeoutMs: 10,
    nowImpl: () => clock,
    runImpl: async (_image: string, remaining: number) => {
      assert.equal(remaining, 10);
      calls++;
      clock = 10;
    },
    onRetry: async () => {},
  });
  assert.equal(result.deliveryComplete, true);
  assert.equal(calls, 1);
  clock = 0;
  calls = 0;
  let waits = 0;
  await assert.rejects(
    pullPinnedImage(reference, {
      timeoutMs: 2000,
      nowImpl: () => clock,
      runImpl: async () => {
        calls++;
        throw failure("toomanyrequests: Rate exceeded");
      },
      delayImpl: async () => {
        waits++;
      },
      onRetry: async () => {},
    }),
    /wall limit exhausted/,
  );
  assert.equal(calls, 1);
  assert.equal(waits, 0);
  for (const timeoutMs of [0, -1, 0.5, 180001, NaN]) {
    calls = 0;
    await assert.rejects(
      pullPinnedImage(reference, {
        timeoutMs,
        runImpl: async () => {
          calls++;
        },
        onRetry: async () => {},
      }),
      /wall limit is invalid/,
    );
    assert.equal(calls, 0);
  }
});

test("pinned image delivery retries the exact daemon public ECR header timeout and rejects adjacent errors", async () => {
  const observed =
    'Error response from daemon: Get "https://public.ecr.aws/v2/": net/http: request canceled while waiting for connection (Client.Timeout exceeded while awaiting headers)';
  const calls: string[] = [],
    waits: number[] = [];
  const result = await pullPinnedImage(reference, {
    runImpl: async (image: string) => {
      calls.push(image);
      if (calls.length === 1) throw failure(observed + "\n");
    },
    delayImpl: async (ms: number) => {
      waits.push(ms);
    },
    onRetry: async () => {},
  });
  assert.deepEqual(calls, [reference, reference]);
  assert.deepEqual(waits, [2000]);
  assert.deepEqual(result, { reference, attempts: 2, deliveryComplete: true });
  for (const error of [
    failure(
      observed.replace(
        "public.ecr.aws/v2/",
        "public.ecr.aws.attacker.invalid/v2/",
      ),
    ),
    failure(observed.replace("/v2/", "/v2/not-the-registry/")),
    failure(observed + " authentication token expired"),
    failure("manifest unknown\n" + observed),
    Object.assign(failure(observed), { signal: "SIGTERM" }),
    Object.assign(failure(observed), { code: "ETIMEDOUT" }),
    Object.assign(failure(observed), { code: "ABORT_ERR" }),
  ]) {
    let attempts = 0,
      delays = 0;
    await assert.rejects(
      pullPinnedImage(reference, {
        runImpl: async () => {
          attempts++;
          throw error;
        },
        delayImpl: async () => {
          delays++;
        },
        onRetry: async () => {},
      }),
      (actual: unknown) => actual === error,
    );
    assert.equal(attempts, 1);
    assert.equal(delays, 0);
  }
});

test("pinned image delivery retries the exact daemon registry deadline within existing quotas and preserves adjacent permanent cancellation and process deadline failures", async () => {
  const observed =
    'Error response from daemon: Get "https://public.ecr.aws/v2/": context deadline exceeded';
  const images: string[] = [],
    waits: number[] = [];
  const value = await pullPinnedImage(reference, {
    runImpl: async (image: string) => {
      images.push(image);
      if (images.length < 3) throw failure(observed + "\n");
    },
    delayImpl: async (ms: number) => {
      waits.push(ms);
    },
    onRetry: async () => {},
  });
  assert.deepEqual(images, [reference, reference, reference]);
  assert.deepEqual(waits, [2000, 5000]);
  assert.deepEqual(value, { reference, attempts: 3, deliveryComplete: true });
  for (const error of [
    failure(
      observed.replace("public.ecr.aws", "public.ecr.aws.attacker.invalid"),
    ),
    failure(observed.replace("/v2/", "/v2/other/")),
    failure(observed + " authentication token expired"),
    failure("manifest unknown\n" + observed),
    Object.assign(failure(observed), { signal: "SIGTERM" }),
    Object.assign(failure(observed), { code: "ETIMEDOUT" }),
    Object.assign(failure(observed), { code: "ABORT_ERR" }),
  ]) {
    let attempts = 0,
      delays = 0;
    await assert.rejects(
      pullPinnedImage(reference, {
        runImpl: async () => {
          attempts++;
          throw error;
        },
        delayImpl: async () => {
          delays++;
        },
        onRetry: async () => {},
      }),
      (actual: unknown) => actual === error,
    );
    assert.equal(attempts, 1);
    assert.equal(delays, 0);
  }
  let attempts = 0;
  const exhausted = failure(observed);
  const backoffs: number[] = [];
  await assert.rejects(
    pullPinnedImage(reference, {
      runImpl: async () => {
        attempts++;
        throw exhausted;
      },
      delayImpl: async (ms: number) => {
        backoffs.push(ms);
      },
      onRetry: async () => {},
    }),
    (actual: unknown) => actual === exhausted,
  );
  assert.equal(attempts, 5);
  assert.deepEqual(backoffs, [2000, 5000, 15000, 30000]);
  attempts = 0;
  let delayed = 0;
  await assert.rejects(
    pullPinnedImage(reference, {
      timeoutMs: 2000,
      nowImpl: () => 0,
      runImpl: async () => {
        attempts++;
        throw exhausted;
      },
      delayImpl: async () => {
        delayed++;
      },
      onRetry: async () => {},
    }),
    /wall limit exhausted/,
  );
  assert.equal(attempts, 1);
  assert.equal(delayed, 0);
});

test("pinned image delivery admits the verified official mirror indexes and refuses adjacent digests registries and families", async () => {
  const mirrors = [
    "docker.io/library/composer@sha256:b09bccd91a78fe8a9ab4b33d707b862e8fe54fec17782e32683ad2a69c46867d",
    "docker.io/library/golang@sha256:ae5a2316d12f3e78fd99177dad452e6ad4f240af2d71d57b480c3477f250fec6",
    "docker.io/library/node@sha256:1b3abbc0bf2421c8733f58c6fd7bbb961a960f37e05ed7369eccd1fbb0edcc84",
    "docker.io/library/node@sha256:48e4b67d85f87bd551df43704e24d252f56cc5f8e9718841aace50f19948f0f9",
    "docker.io/library/php@sha256:5992f8b7433fe7fa96dfbf67746c86d6c41bc91e686eac38fe531c72a02e40e4",
    "docker.io/library/python@sha256:6d43704baacd1bfbe7c295d7f13079d5d8104ed33568873133f8fc69980419df",
    "docker.io/library/rust@sha256:c913be57168b9240b86f373f94060152a2e09ea16a72e0801a02ee3a262ca446",
    "docker.io/library/swift@sha256:471acf16d3ce9b270d2f15ea177b0e150bdf1595ae2acfcc4932d1a03f43c3fd",
    "docker.io/library/swift@sha256:6dd90eb2359663a2cde8f03e9951f488b23134b3b8fce20e9dcb6cada75dd803",
    "docker.io/library/ruby@sha256:79bf10b28c9d98b7b3cffda01aba8190aa1c1c48513d205ec93372a0e2f010e3",
    "docker.io/library/eclipse-temurin@sha256:541729c21f9308a68cebbe5a0627e4cd465dfe8980fc03bac0b2feaee57daafd",
    "docker.io/library/node@sha256:c610fcdfb1d5b4740dd70c284ed3cb16bb857e0f7166196e36a5501df7a3aa32",
  ];
  for (const mirror of mirrors) {
    const calls: string[] = [];
    const result = await pullPinnedImage(mirror, {
      runImpl: async (image: string) => {
        calls.push(image);
      },
      onRetry: async () => {},
    });
    assert.deepEqual(calls, [mirror]);
    assert.deepEqual(result, {
      reference: mirror,
      attempts: 1,
      deliveryComplete: true,
    });
    for (const adjacent of [
      mirror + "\n",
      mirror + "x",
      mirror.toUpperCase(),
      mirror.replace("docker.io/", "docker.io.attacker.invalid/"),
      mirror.replace("/library/", "/other/"),
      mirror.replace("@sha256:", ":sha256:"),
      mirror.slice(0, -1) + "0",
      mirror.replace(/\/[^/@]+@/, "/unselected@"),
    ]) {
      calls.length = 0;
      await assert.rejects(
        pullPinnedImage(adjacent, {
          runImpl: async (image: string) => {
            calls.push(image);
          },
          onRetry: async () => {},
        }),
        /exact pinned/,
      );
      assert.deepEqual(calls, []);
    }
  }
});

const completedLayerTimeout = () =>
  Object.assign(new Error("Synthetic reaped Docker pull timeout"), {
    code: "ETIMEDOUT",
    syscall: "spawnSync docker",
    path: "docker",
    spawnargs: ["pull", reference],
    pid: 12345,
    status: 143,
    signal: null,
    stderr: "",
    stdout:
      `${reference}: Pulling from docker/library/node\n` +
      "012345abcdef: Pulling fs layer\n" +
      "012345abcdef: Verifying Checksum\n" +
      "012345abcdef: Download complete\n",
  });

test("pinned image delivery resumes a reaped pull timeout using the same digest and the remaining original wall budget", async () => {
  let clock = 0;
  const calls: { image: string; remaining: number }[] = [],
    waits: number[] = [],
    events: { attempt: number; waitMs: number }[] = [];
  const result = await pullPinnedImage(reference, {
    nowImpl: () => clock,
    runImpl: async (image: string, remaining: number) => {
      calls.push({ image, remaining });
      if (calls.length === 1) {
        clock = 120000;
        throw completedLayerTimeout();
      }
      clock = 180000;
    },
    delayImpl: async (ms: number) => {
      waits.push(ms);
      clock += ms;
    },
    onRetry: async (event: { attempt: number; waitMs: number }) => {
      events.push(event);
    },
  });
  assert.deepEqual(calls, [
    { image: reference, remaining: 180000 },
    { image: reference, remaining: 58000 },
  ]);
  assert.deepEqual(waits, [2000]);
  assert.deepEqual(events, [{ attempt: 1, waitMs: 2000 }]);
  assert.deepEqual(result, { reference, attempts: 2, deliveryComplete: true });
});

test("pinned image pull timeout continuation cannot reset its deadline or survive cancellation", async () => {
  for (const elapsed of [178000, 180000]) {
    let clock = 0,
      calls = 0,
      waits = 0;
    await assert.rejects(
      pullPinnedImage(reference, {
        nowImpl: () => clock,
        runImpl: async () => {
          calls++;
          clock = elapsed;
          throw completedLayerTimeout();
        },
        delayImpl: async () => {
          waits++;
        },
        onRetry: async () => {},
      }),
      /wall limit exhausted/,
    );
    assert.equal(calls, 1);
    assert.equal(waits, 0);
  }
  let clock = 0;
  const remaining: number[] = [];
  await assert.rejects(
    pullPinnedImage(reference, {
      nowImpl: () => clock,
      runImpl: async (_image: string, budget: number) => {
        remaining.push(budget);
        if (remaining.length === 1) {
          clock = 120000;
          throw completedLayerTimeout();
        }
        clock = 180001;
      },
      delayImpl: async (ms: number) => {
        clock += ms;
      },
      onRetry: async () => {},
    }),
    /wall limit exhausted/,
  );
  assert.deepEqual(remaining, [180000, 58000]);
  const controller = new AbortController(),
    cancelled = Error("Synthetic pull cancellation");
  let calls = 0,
    waits = 0;
  await assert.rejects(
    pullPinnedImage(reference, {
      signal: controller.signal,
      runImpl: async () => {
        calls++;
        controller.abort(cancelled);
        throw completedLayerTimeout();
      },
      delayImpl: async () => {
        waits++;
      },
      onRetry: async () => {},
    }),
    (error: unknown) => error === cancelled,
  );
  assert.equal(calls, 1);
  assert.equal(waits, 0);
});

test("pinned image pull timeout continuation refuses unproven cleanup malformed transport and adjacent hard failures", async () => {
  const valid = completedLayerTimeout();
  for (const change of [
    { syscall: "spawnSync other" },
    { path: "other" },
    { spawnargs: ["pull", reference + "0"] },
    { spawnargs: ["pull", reference, "other"] },
    { spawnargs: null },
    { pid: 0 },
    { pid: null },
    { pid: 0.5 },
    { status: null },
    { status: 1 },
    { signal: "SIGTERM" },
    { code: "ABORT_ERR" },
    { stderr: "manifest unknown" },
    { stderr: "failed to verify checksum" },
    { stdout: valid.stdout.replace(reference, reference + "0") },
    {
      stdout: valid.stdout.replace("docker/library/node", "other/library/node"),
    },
    { stdout: valid.stdout.replace("Download complete", "Waiting") },
    { stdout: valid.stdout + "012345abcdef: failed to verify checksum\n" },
    { stdout: valid.stdout + "manifest unknown\n" },
    { stdout: valid.stdout.replaceAll("012345abcdef", "012345abcdef0") },
    { stdout: Buffer.from(valid.stdout) },
  ]) {
    const failure = Object.assign(completedLayerTimeout(), change);
    let calls = 0,
      waits = 0;
    await assert.rejects(
      pullPinnedImage(reference, {
        runImpl: async () => {
          calls++;
          throw failure;
        },
        delayImpl: async () => {
          waits++;
        },
        onRetry: async () => {},
      }),
      (error: unknown) => error === failure,
    );
    assert.equal(calls, 1, JSON.stringify(change));
    assert.equal(waits, 0, JSON.stringify(change));
  }
});
test("pinned image delivery retries a registry TLS handshake timeout and keeps handshake failures and other hosts final", async () => {
  const mirror =
    "docker.io/library/node@sha256:c610fcdfb1d5b4740dd70c284ed3cb16bb857e0f7166196e36a5501df7a3aa32";
  // The daemon's answer when the Docker Hub token endpoint stalls mid-handshake.
  const observed = `Error response from daemon: failed to resolve reference "${mirror}": failed to authorize: failed to fetch oauth token: Post "https://auth.docker.io/token": net/http: TLS handshake timeout`;
  for (const [image, stderr] of [
    [mirror, observed],
    [
      mirror,
      'Error response from daemon: Get "https://registry-1.docker.io/v2/": net/http: TLS handshake timeout',
    ],
    [
      mirror,
      observed.replace(
        "auth.docker.io/token",
        "auth.docker.io/token?scope=repository%3Alibrary%2Fnode%3Apull&service=registry.docker.io",
      ),
    ],
    [
      mirror,
      `Error response from daemon: failed to resolve reference "${mirror}": failed to do request: Head "https://registry-1.docker.io/v2/library/node/manifests/sha256:c610fcdfb1d5b4740dd70c284ed3cb16bb857e0f7166196e36a5501df7a3aa32": net/http: TLS handshake timeout`,
    ],
    [
      reference,
      'Error response from daemon: Get "https://public.ecr.aws/v2/": net/http: TLS handshake timeout',
    ],
  ] as const) {
    const calls: string[] = [],
      waits: number[] = [];
    const result = await pullPinnedImage(image, {
      runImpl: async (pulled: string) => {
        calls.push(pulled);
        if (calls.length < 3) throw failure(stderr + "\n");
      },
      delayImpl: async (ms: number) => {
        waits.push(ms);
      },
      onRetry: async () => {},
    });
    assert.deepEqual(calls, [image, image, image], stderr);
    assert.deepEqual(waits, [2000, 5000], stderr);
    assert.deepEqual(result, {
      reference: image,
      attempts: 3,
      deliveryComplete: true,
    });
  }
  // The same bounded schedule still ends in the original error.
  const persistent = failure(observed);
  let attempts = 0;
  await assert.rejects(
    pullPinnedImage(mirror, {
      runImpl: async () => {
        attempts++;
        throw persistent;
      },
      delayImpl: async () => {},
      onRetry: async () => {},
    }),
    (actual: unknown) => actual === persistent,
  );
  assert.equal(attempts, 5);
  for (const error of [
    failure(observed.replace("TLS handshake timeout", "TLS handshake failure")),
    failure(
      observed.replace(
        "net/http: TLS handshake timeout",
        "tls: failed to verify certificate: x509: certificate signed by unknown authority",
      ),
    ),
    failure(
      observed.replace("auth.docker.io/token", "auth.docker.io.invalid/token"),
    ),
    failure(observed.replace("https://", "http://")),
    failure(
      observed.replace("auth.docker.io/token", "auth.docker.io/tokenize"),
    ),
    failure(
      observed.replace(
        `failed to resolve reference "${mirror}"`,
        'access denied for "unrelated"',
      ),
    ),
    failure(
      observed.replace(
        "failed to authorize: failed to fetch oauth token",
        "failed to do anything",
      ),
    ),
    failure(observed + " after manifest digest mismatch"),
    failure("manifest unknown\n" + observed),
    Object.assign(failure(observed), { signal: "SIGTERM" }),
    Object.assign(failure(observed), { code: "ABORT_ERR" }),
  ]) {
    let attempts = 0,
      delays = 0;
    await assert.rejects(
      pullPinnedImage(mirror, {
        runImpl: async () => {
          attempts++;
          throw error;
        },
        delayImpl: async () => {
          delays++;
        },
        onRetry: async () => {},
      }),
      (actual: unknown) => actual === error,
    );
    assert.equal(attempts, 1, String(error.stderr));
    assert.equal(delays, 0);
  }
});
