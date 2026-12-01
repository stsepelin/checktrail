import assert from "node:assert/strict";
import test from "node:test";
import {
  main05FailureOutput,
  runGccMain05Group,
} from "./gcc-main05-controls.js";

test("GCC original main05 synthetic capture, failure, and service controls", (t) => {
  runGccMain05Group(t, "core");
});

test("GCC main05 failure output names the failing case within the retained message prefix", () => {
  const receipt = JSON.stringify({ tests: 147, padding: "r".repeat(1500) });
  const stderr =
    "x".repeat(1200) + "\nFAIL: test_synthetic_1063 (cases.Main)\n";
  const output = main05FailureOutput(receipt, stderr);
  assert.match(output.slice(0, 1000), /FAIL: test_synthetic_1063/u);
  assert.match(
    main05FailureOutput(
      receipt,
      "y".repeat(1200) + "\nERROR: test_e_1063 (c)",
    ).slice(0, 1000),
    /ERROR: test_e_1063/u,
  );
  // Without a case section both tails are kept rather than an empty message.
  const fallback = JSON.parse(main05FailureOutput("receipt-1063", "tail-1063"));
  assert.deepEqual(fallback, {
    stdoutTail: "receipt-1063",
    stderrTail: "tail-1063",
  });
});
