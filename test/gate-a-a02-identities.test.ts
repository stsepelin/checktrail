import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath, URL } from "node:url";
import { promisify } from "node:util";
const exec = promisify(execFile);
const root = fileURLToPath(new URL("../../", import.meta.url));
const script = path.join(root, "scripts/gate-a-a02-identities.mjs");

interface Summary {
  files: number;
  identities: number;
  problems: string[];
}

async function run(
  directory: string,
  extra: string[] = [],
): Promise<{ code: number; stdout: string; stderr: string }> {
  try {
    const result = await exec(process.execPath, [script, directory, ...extra], {
      timeout: 120000,
      maxBuffer: 64 * 1024 * 1024,
    });
    return { code: 0, ...result };
  } catch (error) {
    const failed = error as { code?: number; stdout: string; stderr: string };
    return {
      code: typeof failed.code === "number" ? failed.code : -1,
      stdout: failed.stdout,
      stderr: failed.stderr,
    };
  }
}

test("every identity the Gate A selection sources name maps to an A02 row or a cited exclusion", async () => {
  const result = await run(root);
  const summary = JSON.parse(result.stdout) as Summary;
  assert.deepEqual(summary.problems, []);
  assert.equal(result.code, 0);
  // A vacuous enumeration would also report no problems.
  assert.ok(summary.files >= 141, "selection source files: " + summary.files);
  assert.ok(summary.identities >= 4096, "identities: " + summary.identities);
  const listed = await run(root, ["--list"]);
  const rows = new Map<string, unknown>();
  for (const line of listed.stdout.trim().split("\n")) {
    const entry = JSON.parse(line) as { key: string; row: unknown };
    rows.set(entry.key, entry.row);
  }
  // One identity of each extraction kind, with the row the record gives it.
  assert.deepEqual(
    rows.get("git:ocaml/ocaml@9803cf37ac52bbfa5130fde0f228dc51c4590c2d"),
    ["O1"],
  );
  assert.deepEqual(rows.get("xcode:Xcode_16.4"), ["T9"]);
  assert.deepEqual(rows.get("component:owner:libisl23@0.25-1.1"), ["G9"]);
  assert.deepEqual(
    rows.get(
      "url:https://github.com/bytecodealliance/wasmtime/releases/download/v48.0.1/wasmtime-v48.0.1-aarch64-macos-c-api.tar.xz",
    ),
    ["W6", "T1"],
  );
});

const record = `# Synthetic record

| Row | Producer |
| --- | --- |
| Q7 | widget 137.75 |
| Q8 | gadget 4.2.9 |

Prose that names Q9 is not a row.

| ID | Question | Ruling |
| --- | --- | --- |
| R-QA1 | Reference links? | Excluded. |
| R-QA2 | Controller runtime? | Excluded. |
`;

// The reviewed identities of each rule, bound by the digest of their keys.
const widgetSha256 =
  "1375000000000000000000000000000000000000000000000000000000008a2c";
const cargoCommit = "1357999999999999999999999999999999992468";
const reviewed: [string, string[], Record<string, unknown>][] = [
  [
    "^url:https://docs\\.example\\.test/",
    ["url:https://docs.example.test/widget"],
    { exclusion: { ruling: "R-QA1", reason: "Reference link." } },
  ],
  [
    "^(url:https://dist\\.example\\.test/|archive:)widget-",
    [
      "archive:widget-137.75.tar.xz",
      "url:https://dist.example.test/widget-137.75.tar.gz",
      "pin:url:https://dist.example.test/widget-137.75.tar.gz#" + widgetSha256,
    ],
    { row: ["Q7"] },
  ],
  [
    "^component:(inputs:gadget|npm:left-pad)@",
    ["component:inputs:gadget@4.2.9", "component:npm:left-pad@1.3.0"],
    { row: ["Q8"] },
  ],
  [
    "^setup:",
    [
      "setup:go-version=1.28.7",
      "setup:node-version=24.21.0",
      "setup:python-version=3.13.5",
    ],
    { exclusion: { ruling: "R-QA2", reason: "Controller runtime." } },
  ],
  [
    "^url:https://dist\\.example\\.test/tool_",
    ["url:https://dist.example.test/tool_${ARCH}.tar.gz"],
    { row: ["Q7"] },
  ],
  [
    "^commit:cargoCommit@",
    ["commit:cargoCommit@" + cargoCommit],
    { row: ["Q8"] },
  ],
  ["^archive:gizmo_", ["archive:gizmo_1%3a2.0-3_amd64.deb"], { row: ["Q8"] }],
];

interface Rule {
  match: string;
  row?: string[] | null;
  exclusion?: { ruling: string; reason: string } | null;
  count: number;
  keysSha256: string;
}

const map = {
  schemaVersion: 1,
  sources: [
    { directory: "selection", include: ["**.json"] },
    { directory: ".github/workflows", include: ["*.yml"] },
  ],
  rules: reviewed.map(([match, keys, target]): Rule => ({
    match,
    ...target,
    count: keys.length,
    keysSha256: createHash("sha256")
      .update([...keys].sort().join("\n"))
      .digest("hex"),
  })),
};

const selection = {
  url: "https://dist.example.test/widget-137.75.tar.gz",
  sha256: widgetSha256,
  file: "source/widget-137.75.tar.xz",
  inputs: [{ name: "gadget", version: "4.2.9" }],
  npm: [
    { expectedName: "left-pad", version: "1.3.0" },
    { expectedName: "unversioned" },
  ],
  cargoCommit,
  treeHash: "2468" + "1".repeat(32) + "1357",
  archives: [{ file: "apt/gizmo_1%3a2.0-3_amd64.deb" }],
  members: [{ file: "src/main.c", sha256: "9".repeat(64) }],
  template: "https://dist.example.test/tool_${ARCH}.tar.gz",
  see: "https://docs.example.test/widget",
};

const workflow = `jobs:
  build:
    strategy:
      matrix:
        go: ['1.28.7']
        lane: [primary, secondary]
        python:
          - "3.13.5"
        include:
          - node: "24.21.0"
    steps:
      - with:
          go-version: \${{ matrix.go }}
          node-version: \${{ matrix.node }}
`;

async function fixture(
  change: (files: Record<string, unknown>) => void = () => {},
): Promise<string> {
  const directory = await mkdtemp(path.join(tmpdir(), "a02-identities-"));
  const files: Record<string, unknown> = {
    "docs/GATE-A-A02-RECONCILIATION.md": record,
    "docs/gate-a-a02-identity-map.v1.json": structuredClone(map),
    "selection/producer.json": structuredClone(selection),
    ".github/workflows/ci.yml": workflow,
  };
  change(files);
  for (const [name, body] of Object.entries(files)) {
    if (body === undefined) continue;
    await mkdir(path.dirname(path.join(directory, name)), { recursive: true });
    await writeFile(
      path.join(directory, name),
      typeof body === "string" ? body : JSON.stringify(body, null, 2) + "\n",
    );
  }
  return directory;
}

async function problems(
  change?: (files: Record<string, unknown>) => void,
  extra: string[] = [],
): Promise<{
  code: number;
  problems: string[];
  stderr: string;
  stdout: string;
}> {
  const directory = await fixture(change);
  try {
    const result = await run(directory, extra);
    const problems =
      result.stdout === "" || extra.length > 0
        ? []
        : (JSON.parse(result.stdout) as Summary).problems;
    return {
      code: result.code,
      problems,
      stderr: result.stderr,
      stdout: result.stdout,
    };
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

const passing = { code: 0, problems: [], stderr: "" };
const outcome = (result: Awaited<ReturnType<typeof problems>>) => ({
  code: result.code,
  problems: result.problems,
  stderr: result.stderr,
});
const mapOf = (files: Record<string, unknown>) =>
  files["docs/gate-a-a02-identity-map.v1.json"] as typeof map;

test("the A02 identity guard accepts a complete synthetic mapping and its valid near misses", async () => {
  assert.deepEqual(outcome(await problems()), passing);
  // A file outside the selection sources names no selected identity.
  assert.deepEqual(
    outcome(
      await problems((files) => {
        files["notes/elsewhere.json"] = {
          url: "https://dist.example.test/unselected-0.31.tar.gz",
        };
      }),
    ),
    passing,
  );
  // The same identity in a second source file is one identity, not two.
  assert.deepEqual(
    outcome(
      await problems((files) => {
        files["selection/nested/copy.json"] = structuredClone(selection);
      }),
    ),
    passing,
  );
  // Near misses of each selection shape: a 40-hex value under a field that
  // names no commit, a member hashed without an archive name, an npm name
  // without a version, a version-free matrix axis, and a changed byte count
  // beside an unchanged content pin.
  assert.deepEqual(
    outcome(
      await problems((files) => {
        files["selection/producer.json"] = {
          ...selection,
          treeHash: "8642" + "3".repeat(32) + "7531",
          members: [{ file: "src/other.c", sha256: "7".repeat(64) }],
          npm: [...selection.npm, { expectedName: "still-unversioned" }],
          bytes: 137750,
        };
        files[".github/workflows/ci.yml"] = workflow.replace(
          "[primary, secondary]",
          "[primary, tertiary]",
        );
      }),
    ),
    passing,
  );
  // Compact JSON names the same identities, located on their real line.
  const compact = await problems(
    (files) => {
      files["selection/producer.json"] = JSON.stringify(selection);
    },
    ["--list"],
  );
  assert.equal(compact.code, 0);
  const gadget = compact.stdout
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line) as { key: string; sources: string[] })
    .find((entry) => entry.key === "component:inputs:gadget@4.2.9");
  assert.deepEqual(gadget?.sources, ["selection/producer.json:1"]);
});

test("the A02 identity guard refuses new, replaced and dangling selections", async () => {
  const added = await problems((files) => {
    files["selection/nested/later.json"] = {
      url: "https://cdn.example.test/sprocket-8.0.11.zip",
    };
  });
  assert.equal(added.code, 1);
  assert.deepEqual(added.problems, [
    "Unmapped selected identity url:https://cdn.example.test/sprocket-8.0.11.zip (selection/nested/later.json:2)",
  ]);

  // An archive named only by a relative path is a selected identity too.
  const relative = await problems((files) => {
    files["selection/nested/later.json"] = {
      file: "inputs/sprocket-8.0.11.zip",
    };
  });
  assert.deepEqual(relative.problems, [
    "Unmapped selected identity archive:sprocket-8.0.11.zip (selection/nested/later.json:2)",
  ]);

  // An identity that an existing pattern covers still changes that rule's count.
  const recounted = await problems((files) => {
    files["selection/nested/later.json"] = {
      url: "https://dist.example.test/widget-138.0.tar.gz",
    };
  });
  assert.equal(recounted.code, 1);
  assert.deepEqual(recounted.problems, [
    "Rule ^(url:https://dist\\.example\\.test/|archive:)widget- expects 3 identities and matches 4",
  ]);

  // A one-for-one replacement keeps the count but not the reviewed set.
  const replaced = await problems((files) => {
    files["selection/producer.json"] = {
      ...selection,
      url: "https://dist.example.test/widget-137.80.tar.gz",
    };
  });
  assert.deepEqual(replaced.problems, [
    "Rule ^(url:https://dist\\.example\\.test/|archive:)widget- matches identities other than those reviewed",
  ]);

  // A version that only a workflow matrix supplies is a selection as well.
  const matrix = await problems((files) => {
    files[".github/workflows/ci.yml"] = workflow.replace("24.21.0", "24.99.0");
  });
  assert.deepEqual(matrix.problems, [
    "Rule ^setup: matches identities other than those reviewed",
  ]);

  const dangling = await problems((files) => {
    mapOf(files).rules[1]!.row = ["Q9"];
    mapOf(files).rules[0]!.exclusion!.ruling = "R-QA9";
  });
  assert.equal(dangling.code, 1);
  assert.deepEqual(dangling.problems, [
    "Rule ^url:https://docs\\.example\\.test/ cites ruling R-QA9, which the record lacks",
    "Rule ^(url:https://dist\\.example\\.test/|archive:)widget- names row Q9, which the record lacks",
  ]);

  // A rule must send its identities somewhere.
  const empty = await problems((files) => {
    mapOf(files).rules[2]!.row = [];
    mapOf(files).rules[3]!.exclusion = null;
  });
  assert.deepEqual(empty.problems, [
    "Rule ^component:(inputs:gadget|npm:left-pad)@ needs exactly one of a nonempty row list or an exclusion",
    "Rule ^setup: needs exactly one of a nonempty row list or an exclusion",
  ]);

  const missing = await problems((files) => {
    mapOf(files).sources.push({ directory: "absent", include: ["**.json"] });
  });
  assert.notEqual(missing.code, 0);
  assert.match(
    missing.stderr,
    /Selection source directory is missing: absent/u,
  );
});

test("the A02 identity guard refuses changed pins, commits, epochs, npm names, matrix sequences and URL templates", async () => {
  const replacedRule = (match: string) =>
    "Rule " + match + " matches identities other than those reviewed";
  const cases: [
    string,
    (files: Record<string, unknown>) => void,
    string | string[],
  ][] = [
    [
      "content pin",
      (files) => {
        files["selection/producer.json"] = {
          ...selection,
          sha256: "8".repeat(64),
        };
      },
      "^(url:https://dist\\.example\\.test/|archive:)widget-",
    ],
    [
      "unpaired commit",
      (files) => {
        files["selection/producer.json"] = {
          ...selection,
          cargoCommit: "2468" + "5".repeat(32) + "1357",
        };
      },
      "^commit:cargoCommit@",
    ],
    [
      "encoded epoch",
      (files) => {
        files["selection/producer.json"] = {
          ...selection,
          archives: [{ file: "apt/gizmo_1%3a2.1-1_amd64.deb" }],
        };
      },
      "^archive:gizmo_",
    ],
    [
      "npm expected name",
      (files) => {
        files["selection/producer.json"] = {
          ...selection,
          npm: [{ expectedName: "right-pad", version: "1.3.0" }],
        };
      },
      [
        "Unmapped selected identity component:npm:right-pad@1.3.0 (selection/producer.json:14)",
        "Rule ^component:(inputs:gadget|npm:left-pad)@ expects 2 identities and matches 1",
      ],
    ],
    [
      "flow sequence",
      (files) => {
        files[".github/workflows/ci.yml"] = workflow.replace(
          "'1.28.7'",
          "'1.28.9'",
        );
      },
      "^setup:",
    ],
    [
      "block sequence",
      (files) => {
        files[".github/workflows/ci.yml"] = workflow.replace(
          '"3.13.5"',
          '"3.13.9"',
        );
      },
      "^setup:",
    ],
    [
      "URL template suffix",
      (files) => {
        files["selection/producer.json"] = {
          ...selection,
          template: "https://dist.example.test/tool_${ARCH}-alternate.tgz",
        };
      },
      "^url:https://dist\\.example\\.test/tool_",
    ],
  ];
  for (const [name, change, match] of cases) {
    const result = await problems(change);
    assert.equal(result.code, 1, name);
    assert.deepEqual(
      result.problems,
      Array.isArray(match) ? match : [replacedRule(match)],
      name,
    );
  }
});
