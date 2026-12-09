"""Public controls for the fixed, authenticated A11 notice projection."""

import importlib.util
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts/producer-qualification/treesitter027-direct-notices.py"
)
SPEC = importlib.util.spec_from_file_location("direct_notices", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise ImportError("Direct notice verifier unavailable")
N = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(N)


class DirectNotices(unittest.TestCase):
    def setUp(self):
        self.record = N.read(N.RECORD)
        self.rows = {r["sourcePath"]: r for r in self.record["outputs"]}

    def rejects(self, message):
        with self.assertRaisesRegex(ValueError, message):
            N.check_record(self.record)

    def test_valid(self):
        N.check_record(self.record)

    def test_missing_output(self):
        self.record["outputs"].pop()
        self.rejects("Missing, duplicate or unexpected output")

    def test_duplicate_masks_missing(self):
        self.record["outputs"][1] = self.record["outputs"][0]
        self.rejects("Missing, duplicate or unexpected output")

    def test_swapped_output_digest(self):
        name = "libtree-sitter.a"
        self.rows[name]["sha256"] = self.rows["build/static/" + name]["sha256"]
        self.rejects("Captured output identity differs")

    def test_same_count_wrong_notice(self):
        self.rows["libtree-sitter.a"]["directNoticeSources"][-1] = N.MUSL
        self.rejects("Wrong direct notice association")

    def test_cmake_missing_generated_module_notice(self):
        self.rows["build/shared/libtree-sitter.dylib"]["directNoticeSources"].remove(
            N.MUSL
        )
        self.rejects("Wrong direct notice association")

    def test_common_musl_table_does_not_identify_tree_sitter_scanner(self):
        row = self.rows[N.WEB + "debug/web-tree-sitter.wasm"]
        self.assertIsNotNone(row["firstByteOffsets"]["muslAlphaTable"])
        self.assertIsNone(row["firstByteOffsets"]["scannerModule"])
        row["directNoticeSources"].append(N.MUSL)
        self.rejects("Wrong direct notice association")

    def test_wrapper_cannot_inherit_sibling_unicode(self):
        self.rows[N.WEB + "web-tree-sitter.cjs"]["directNoticeSources"].append(N.ICU)
        self.rejects("Wrong direct notice association")

    def test_wrong_final_wasm_writer(self):
        self.rows[N.WEB + "web-tree-sitter.wasm"]["phase"] = "original-cjs-release"
        self.rejects("Wrong build path or writer")

    def test_wrong_occurrence_within_binary(self):
        self.rows[N.CLI]["firstByteOffsets"]["scannerModule"] += 1
        self.rejects("Published byte witnesses differ")

    def test_substituted_original_notice(self):
        self.record["noticeBlobs"][N.ICU]["sha256"] = self.record["noticeBlobs"][N.MIT][
            "sha256"
        ]
        self.rejects("Original notice binding differs")

    def test_rebound_capture(self):
        self.record["capture"]["head"] = "0" * 40
        self.rejects("Original source or capture identity differs")


if __name__ == "__main__":
    unittest.main()
