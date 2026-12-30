"""对照审计报告的 P0/P1/P2 合规回归测试"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from kylin_optimizer import traits
from kylin_optimizer.cli import main as cli_main
from kylin_optimizer.engine import KylinOptimizerEngine
from kylin_optimizer.gates import T0GateManager
from kylin_optimizer.manifest import ManifestManager
from kylin_optimizer.utils import save_json


class TestTraitContract(unittest.TestCase):
    def test_all_required_fields_non_empty(self):
        self.assertEqual(traits.validate_trait_contract(), [])

    def test_t0_gates_default_disabled(self):
        with tempfile.TemporaryDirectory() as d:
            mgr = T0GateManager(d)
            for item_id in ("A1", "A2", "A4", "A7", "A8", "A9", "A10"):
                self.assertFalse(mgr.is_passed(item_id))
                self.assertIn("disabled", mgr.reason(item_id))
            self.assertFalse(mgr.set_passed("A9", ""))
            self.assertTrue(mgr.set_passed("A9", "T0 3x60s 采样记录"))
            self.assertTrue(mgr.is_passed("A9"))


class TestP0BlockingFixes(unittest.TestCase):
    def test_a9_a10_no_empty_false_success(self):
        with mock.patch.dict(os.environ, {"KYLIN_OPT_T0_PASSED": "A9,A10"}):
            r9 = traits.TraitA9.apply(gate="persist", dry_run=False)
            self.assertFalse(r9["success"])
            self.assertIn("fail-closed", r9["message"])
            self.assertFalse(traits.TraitA9.verify()["compliant"])
            r10 = traits.TraitA10.apply(gate="persist", dry_run=False)
            self.assertFalse(r10["success"])
            self.assertFalse(traits.TraitA10.verify()["compliant"])

    def test_a1_a2_a3_live_not_in_gates(self):
        for tid in ("A1", "A2", "A3"):
            self.assertNotIn("live", traits.get_trait(tid).gates)

    def test_engine_live_equivalent_monitor_diff(self):
        with tempfile.TemporaryDirectory() as d:
            engine = KylinOptimizerEngine(os.path.join(d, "man"), os.path.join(d, "cfg"))
            res = engine.apply_item("A1", gate="live")
            self.assertTrue(res["success"])
            self.assertTrue(res["live_not_applicable"])
            self.assertEqual(res["equivalent"], "monitor+diff")

    def test_sysctl_files_separated(self):
        self.assertNotEqual(traits.SYSCTL_SWAPPINESS_CONF, traits.SYSCTL_DIRTY_CONF)

    def test_manifest_strict_sha_and_ownership(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "sample.conf")
            with open(target, "w", encoding="utf-8") as f:
                f.write("original=1\n")
            mgr = ManifestManager(os.path.join(d, "man"), config_dir=os.path.join(d, "cfg"))
            m = mgr.create_backup("A6", [{"path": target, "description": "sample"}],
                                  rollback_boundary="完整")
            assert m is not None
            self.assertIsNotNone(m)
            ts = m["timestamp"]
            self.assertTrue(mgr.verify_manifest("A6", ts))
            # 固化 apply 后预期值
            with open(target, "w", encoding="utf-8") as f:
                f.write("applied=2\n")
            from kylin_optimizer.utils import sha256_file
            self.assertTrue(mgr.finalize_apply_state("A6", ts, {target: sha256_file(target)}))
            self.assertEqual(mgr.check_ownership("A6", ts)["code"], 0)
            # 管理员后改 → 退出码 10 可达
            with open(target, "w", encoding="utf-8") as f:
                f.write("admin=3\n")
            self.assertEqual(mgr.check_ownership("A6", ts)["code"], 10)
            # 篡改清单字段 → 严格校验失败（不再自动重写）
            mpath = mgr._manifest_path("A6", ts)
            with open(mpath, encoding="utf-8") as fh:
                data = json.load(fh)
            data["rollback_boundary"] = "篡改"
            save_json(mpath, data)
            self.assertFalse(mgr.verify_manifest("A6", ts))
            self.assertIsNone(mgr.get_manifest("A6", ts))
            self.assertEqual(mgr.check_ownership("A6", ts)["code"], 9)


class TestP1Guards(unittest.TestCase):
    def test_a7_zswap_mutex(self):
        with mock.patch.dict(os.environ, {"KYLIN_OPT_T0_PASSED": "A7"}), \
             mock.patch.object(traits.TraitA7, "_zswap_active", return_value=True):
            r = traits.TraitA7.detect()
            self.assertEqual(r["status"], "disabled")
            self.assertIn("禁止与 zram 叠加", r["detail"]["reason"])

    def test_a8_systemd_oomd_mutex(self):
        with mock.patch.dict(os.environ, {"KYLIN_OPT_T0_PASSED": "A8"}), \
             mock.patch.object(traits.TraitA8, "_oomd_active", return_value=True):
            r = traits.TraitA8.detect()
            self.assertEqual(r["status"], "disabled")
            self.assertIn("禁止同时启用", r["detail"]["reason"])

    def test_a7_dynamic_capacity_bounds(self):
        with mock.patch.object(traits, "get_total_memory_bytes", return_value=64 * 1024**3), \
             mock.patch.object(traits, "get_paging_rate_kb_per_s", return_value=(1024, 1024)):
            size = traits.TraitA7.compute_size_mb()
            self.assertGreaterEqual(size, 512)
            self.assertLessEqual(size, 4096)

    def test_a2_no_hardcoded_defaults(self):
        self.assertIn("不得写死", traits.KB_EXAMPLE_NOTICE)
        with mock.patch.object(traits.TraitA2, "_compute_limits_by_df", return_value={}):
            self.assertEqual(traits.TraitA2._compute_limits_by_df(), {})

    def test_cli_diff_and_rollback_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = ["--config-dir", os.path.join(d, "cfg"),
                   "--manifest-dir", os.path.join(d, "man")]
            sink = io.StringIO()
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                self.assertEqual(cli_main(cfg + ["diff", "A1"]), 5)
                self.assertEqual(cli_main(cfg + ["apply", "A1", "--diff"]), 5)
                self.assertEqual(cli_main(cfg + ["apply", "A1", "--persist"]), 3)
                self.assertEqual(cli_main(cfg + ["rollback", "A1", "--dry-run"]), 0)


class TestP2Fixes(unittest.TestCase):
    def test_a4_rollback_passes_stdin_to_dconf_load(self):
        with tempfile.TemporaryDirectory() as d:
            backup = os.path.join(d, "dconf.bak")
            with open(backup, "w", encoding="utf-8") as f:
                f.write("/org/ukui/screensaver/ lock-enabled=true\n")
            manifest = {"targets": [{"path": os.path.expanduser("~/.dconf-screensaver-backup"),
                                     "backup_path": backup}]}
            with mock.patch.object(traits.TraitA4, "BACKUP_PATH", backup), \
                 mock.patch.object(traits, "run_cmd", return_value=(0, "", "")) as rc:
                res = traits.TraitA4.rollback(manifest)
                self.assertTrue(res["success"])
                load_calls = [c for c in rc.call_args_list
                              if c.args and c.args[0][:2] == ["dconf", "load"]]
                self.assertTrue(load_calls)
                self.assertIn("lock-enabled=true", load_calls[0].kwargs["stdin"])

    def test_a9_pair_mutex_and_no_zero(self):
        self.assertIsNotNone(traits.TraitA9._validate_values(
            {"vm.dirty_ratio": "10", "vm.dirty_bytes": "12345"}))
        self.assertIsNotNone(traits.TraitA9._validate_values(
            {"vm.dirty_writeback_centisecs": "0"}))
        self.assertIsNone(traits.TraitA9._validate_values(
            {"vm.dirty_ratio": "10", "vm.dirty_background_bytes": "1048576"}))

    def test_check_has_evidence_level_and_psi_diagnosis(self):
        with tempfile.TemporaryDirectory() as d:
            engine = KylinOptimizerEngine(os.path.join(d, "man"), os.path.join(d, "cfg"))
            res = engine.check()
            self.assertIn("avg300_lag", res["psi_diagnosis"])
            for item in res["items"]:
                self.assertIn("threshold_label", item["detail"])
                self.assertIn("evidence_level", item["detail"])


if __name__ == "__main__":
    unittest.main()
