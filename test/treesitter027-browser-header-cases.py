"""Line-table controls for the offline browser libc replay."""

import importlib.util
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts/producer-qualification/treesitter027-browser-libc.py"
)
SPEC = importlib.util.spec_from_file_location("browser_libc", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise ImportError("Browser libc verifier unavailable")
replay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(replay)


class DebugHeaderRows(unittest.TestCase):
    def test_only_positive_width_rows_from_selected_paths_in_the_unit_range(self):
        table = """
include_directories[  1] = "selected"
include_directories[  2] = "other"
file_names[  1]:
           name: "test.h"
      dir_index: 1
file_names[  2]:
           name: "test.h"
      dir_index: 2
0x0001 11 0 1 0 0 0
0x0010 12 0 2 0 0 0
0x0011 13 0 1 0 0 0
0x0011 14 2 1 0 0 0 is_stmt
0x0013 15 0 1 0 0 0 end_sequence
0x0015 16 1 1 0 0 0
0x0020 17 0 1 0 0 0
0x0022 18 0 1 0 0 0 end_sequence
"""
        selected = {"/emsdk/emscripten/selected/test.h": "selected/test.h"}
        rows = list(replay.live_header_rows(table, [(16, 24)], selected))
        self.assertEqual(
            rows,
            [
                ("selected/test.h", (17, 19, 14, 2, 16, 24)),
                ("selected/test.h", (21, 24, 16, 1, 16, 24)),
            ],
        )


if __name__ == "__main__":
    unittest.main()
