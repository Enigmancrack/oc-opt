import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from oc_opt import adapters, config as C, model as M, train as T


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


    def test_int8_quantization_roundtrip(self):
        import numpy as np
        w = np.array([0.5, -0.25, 0.125, -1.0], dtype=np.float32)
        q, scale, zero = T._quantize_int8(w)
        back = T._dequantize_int8(q, scale, zero)
        self.assertTrue(np.allclose(w, back, atol=scale))
        self.assertTrue(all(-127 <= v <= 127 for v in q))

    def test_predict_in_unit_interval(self):
        policy = {"model": {"features": T.FEATURES, "mean": [0, 0, 0, 0, 0], "std": [1, 1, 1, 1, 1],
                            "weights_q": [10, -5, 20, 0, 3], "weight_scale": 0.01, "weight_zero": 0.0,
                            "bias_q": 0, "bias_scale": 0.01, "bias_zero": 0.0}}
        p = T.predict(policy, [1.0, 2.0, 0.1, 0.5, 0.0])
        self.assertGreaterEqual(p, 0.0)
        self.assertLessEqual(p, 1.0)

    def test_graph_mermaid(self):
        import io, contextlib
        from oc_opt import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["graph"])
        out = buf.getvalue()
        self.assertIn("```mermaid", out)
        self.assertIn("flowchart TD", out)

    def test_auto_profile_dry_run_current(self):
        from oc_opt import cli
        import io, contextlib, json
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["auto", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertIn(data["target"], ("eco", "balance"))
        self.assertIn("peak", data)


if __name__ == "__main__":
    unittest.main()
