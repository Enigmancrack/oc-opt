import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from oc_opt import adapters, config as C, model as M


class TestCore(unittest.TestCase):
    def test_jsonc_roundtrip(self):
        raw = '{\n  // comment\n  "compress": {\n    "max": 5\n  }\n}'
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dcp.jsonc"
            p.write_text(raw, encoding="utf-8")
            self.assertTrue(adapters.set_jsonc_value(p, "max", 7))
            out = p.read_text(encoding="utf-8")
            self.assertIn('"max": 7', out)
            self.assertIn("// comment", out)
            self.assertEqual(adapters.read_jsonc(p)["compress"]["max"], 7)

    def test_peak_windows(self):
        cfg = C.load()
        # 03:00 UTC weekday = inside 60..240
        dt = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)
        self.assertTrue(C.is_peak(dt, cfg))
        dt = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(C.is_peak(dt, cfg))

    def test_price_multiplier(self):
        cfg = C.load()
        # same tokens at peak cost twice off-peak for output
        self.assertAlmostEqual(C.price_per_million("output", True, cfg), 2 * C.price_per_million("output", False, cfg))

    def test_levers_unique_and_complete(self):
        ids = [lv["id"] for lv in M.LEVERS]
        self.assertEqual(len(ids), len(set(ids)))
        for lv in M.LEVERS:
            for field in ("id", "layer", "what", "profiles", "saving", "risk", "metrics", "rules"):
                self.assertIn(field, lv, lv["id"])
            self.assertIn("balance", lv["profiles"], lv["id"])

    def test_profiles_present(self):
        self.assertEqual(set(M.profile_names()) >= {"eco", "balance", "turbo"}, True)


if __name__ == "__main__":
    unittest.main()
