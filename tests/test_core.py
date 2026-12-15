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

    def test_jsonc_path_preserves_comments_and_nesting(self):
        raw = (
            '{\n'
            '  // top switch\n'
            '  "enabled": true,\n'
            '  "turnProtection": {\n'
            '    "enabled": true, // protected\n'
            '    "turns": 3\n'
            '  },\n'
            '  "compress": {\n'
            '    // iterations\n'
            '    "iterationNudgeThreshold": 4,\n'
            '    "modelMaxLimits": {"m": 55000}\n'
            '  }\n'
            '}\n'
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dcp.jsonc"
            p.write_text(raw, encoding="utf-8")
            self.assertTrue(adapters.set_jsonc_path(p, ["compress", "iterationNudgeThreshold"], 3))
            self.assertTrue(adapters.set_jsonc_path(p, ["turnProtection", "turns"], 2))
            self.assertTrue(adapters.set_jsonc_path(p, ["enabled"], False))
            self.assertFalse(adapters.set_jsonc_path(p, ["turnProtection", "turns"], 2))
            out = p.read_text(encoding="utf-8")
            self.assertIn("// iterations", out)
            self.assertIn("// protected", out)
            doc = adapters.read_jsonc(p)
            self.assertEqual(doc["enabled"], False)
            self.assertEqual(doc["turnProtection"]["enabled"], True)
            self.assertEqual(doc["turnProtection"]["turns"], 2)
            self.assertEqual(doc["compress"]["iterationNudgeThreshold"], 3)

    def test_dcp_levers_roundtrip(self):
        from unittest import mock
        from oc_opt import engine as E
        raw = (
            '{\n'
            '  "enabled": true,\n'
            '  "turnProtection": {\n'
            '    "enabled": true,\n'
            '    "turns": 3\n'
            '  },\n'
            '  "compress": {\n'
            '    "iterationNudgeThreshold": 4,\n'
            '    "modelMinLimits": {"opencode-go/deepseek-v4.1-flash": 30000},\n'
            '    "modelMaxLimits": {"opencode-go/deepseek-v4.1-flash": 55000}\n'
            '  }\n'
            '}\n'
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dcp.jsonc"
            p.write_text(raw, encoding="utf-8")
            with mock.patch.object(C, "DCP_FILE", p), mock.patch.object(adapters, "backup", lambda *a, **k: None):
                cfg = C.load()
                self.assertIs(E.get_value("dcp.enabled", cfg), True)
                self.assertEqual(E.get_value("dcp.nudge_iterations", cfg), 4)
                self.assertEqual(E.get_value("dcp.turn_protection", cfg), 3)
                r = E.set_value("dcp.enabled", "false", cfg)
                self.assertTrue(r["changed"])
                self.assertIs(E.get_value("dcp.enabled", cfg), False)
                E.set_value("dcp.turn_protection", 2, cfg)
                E.set_value("dcp.nudge_iterations", 3, cfg)
                doc = adapters.read_jsonc(p)
                self.assertEqual(doc["turnProtection"]["turns"], 2)
                self.assertEqual(doc["compress"]["iterationNudgeThreshold"], 3)
                # eco profile no longer raises on any DCP lever
                res = E.profile_apply("eco", cfg, apply_now=False, dry=True, only_layers={"context"})
                self.assertTrue(all(x["id"] for x in res))

    def test_logs_parse_and_delta(self):
        from unittest import mock
        from oc_opt import logs as L
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "opencode.log"
            state = Path(td) / "logs.json"
            log.write_text(
                'timestamp=2026-12-15T10:00:00.000Z level=ERROR run=x message="Failed to drain Session" cause="x"\n'
                'timestamp=2026-12-15T10:01:00.000Z level=WARN run=x message="Failed to fetch models.dev" cause="y"\n'
                'timestamp=2026-12-15T10:02:00.000Z level=INFO run=x message="ok"\n',
                encoding="utf-8",
            )
            with mock.patch.object(C, "OPENCODE_LOG", log), mock.patch.object(C, "LOG_STATE_FILE", state), \
                    mock.patch.object(C, "STATE_DIR", Path(td)):
                r1 = L.scan(update=True)
                self.assertEqual(r1["total"], {"ERROR": 1, "WARN": 1})
                self.assertEqual(r1["actionable"], 1)
                self.assertIn("Failed to drain Session", r1["actionable_counts"])
                r2 = L.scan(update=True)
                self.assertEqual(r2["total"], {"ERROR": 0, "WARN": 0})
                self.assertEqual(r2["actionable"], 0)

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
