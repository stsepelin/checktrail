import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));

test(
  "Fantomas direct assembly notices preserve the original bytes and source comparisons",
  { skip: process.platform === "win32" },
  () => {
    const cases = spawnSync(
      "python3",
      ["-I", "-S", "-B", "test/fantomas-bundled-assembly-notices-cases.py"],
      {
        cwd: root,
        encoding: "utf8",
        timeout: 60_000,
      },
    );
    assert.equal(cases.status, 0, cases.stderr);
    assert.match(cases.stderr, /Ran 3 tests in [^\n]+\n\nOK\s*$/u);
  },
);
