"""借鉴护栏 N1/N2/N8/N12 与实测打标门禁单元测试"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

from kylin_optimizer import safeguards, traits
from kylin_optimizer.engine import KylinOptimizerEngine
from kylin_optimizer.labels import FeatureLabelManager
from kylin_optimizer.manifest import ManifestManager
from kylin_optimizer.utils import save_json


def _isolated(cfg: str) -> dict[str, str]:
    # 受控测试放行 T0/实验性门禁，仅进程内生效，不写默认配置
    return {
        "KYLIN_OPT_CONFIG_DIR": cfg,
        "KYLIN_OPT_SAFEGUARDS": "",
        "KYLIN_OPT_T0_PASSED": "A6,A7,A9,A10",
    }


class TestN1ConditionalAssignment(unittest.TestCase):
    def test_operators(self):
        cases = [
            ("<10", "20", "10", "strictly_decreased"),
            ("<10", "5", None, "skipped_not_stricter"),
            (">20", "10", "20", "strictly_increased"),
            (">10", "20", None, "skipped_not_stricter"),
            ("<10", None, "10", "no_current_value"),
            ("10", "20", "10", "direct"),
            ("<abc", "20", None, "invalid_literal"),
            ("<10", "abc", None, "incomparable_current"),
            (None, "20", None, "null"),
        ]
        for new_val, cur_val, expected, decision in cases:
            with self.subTest(new=new_val, cur=cur_val):
                resolved, why = safeguards.process_conditional_assignment(new_val, cur_val)
                self.assertEqual(resolved, expected)
                self.assertEqual(why, decision)

    def test_batch_resolution(self):
        plan, decisions = safeguards.resolve_conditional_values(
            {"vm.dirty_ratio": "<10", "vm.dirty_background_ratio": "<20"},
            {"vm.dirty_ratio": "5", "vm.dirty_background_ratio": "30"},
        )
        self.assertEqual(plan, {"vm.dirty_background_ratio": "20"})
        self.assertEqual(decisions[0]["decision"], "skipped_not_stricter")

    def test_default_closed_and_verified_activation(self):
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            with mock.patch.dict(os.environ, env):
                self.assertFalse(safeguards.is_active("N1", d))
                mgr = FeatureLabelManager(d)
                self.assertTrue(mgr.register_candidate("N1", safeguards.SAFEGUARD_SOURCES["N1"]))
                self.assertFalse(safeguards.is_active("N1", d))
                ok, _ = mgr.set_label(
                    "N1", "verified", "test: 条件赋值 9 分支全部命中", "实测达标",
                    measured=True,
                )
                self.assertTrue(ok)
                self.assertTrue(safeguards.is_active("N1", d))

    def test_a6_uses_n1_to_avoid_loosening(self):
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(traits, "read_sysctl", return_value="5"), \
                 mock.patch.object(traits, "write_sysctl") as write_mock:
                mgr = FeatureLabelManager(d)
                mgr.register_candidate("N1", safeguards.SAFEGUARD_SOURCES["N1"])
                mgr.set_label("N1", "verified", "test evidence", "ok", measured=True)
                res = traits.TraitA6.apply(gate="live")
                self.assertTrue(res["success"])
                self.assertTrue(res["skipped_by_n1"])
                write_mock.assert_not_called()

    def test_a9_uses_n1_plan(self):
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            current = {
                "vm.dirty_ratio": "5",
                "vm.dirty_background_ratio": "30",
                "vm.dirty_bytes": "0",
                "vm.dirty_background_bytes": "0",
                "vm.dirty_writeback_centisecs": "500",
            }
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(traits.TraitA9, "_read_keys", return_value=current), \
                 mock.patch.object(traits, "write_sysctl", return_value=True) as write_mock:
                mgr = FeatureLabelManager(d)
                mgr.register_candidate("N1", safeguards.SAFEGUARD_SOURCES["N1"])
                mgr.set_label("N1", "verified", "test evidence", "ok", measured=True)
                res = traits.TraitA9.apply(
                    gate="live",
                    values={"vm.dirty_ratio": "10", "vm.dirty_background_ratio": "15"},
                )
                self.assertTrue(res["success"])
                self.assertFalse(res.get("skipped_by_n1", False))
                calls = {c.args[0]: c.args[1] for c in write_mock.call_args_list}
                self.assertNotIn("vm.dirty_ratio", calls)
                self.assertEqual(calls["vm.dirty_background_ratio"], "15")


class TestN2PendingRecovery(unittest.TestCase):
    def test_pending_lifecycle_and_strict_sha(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "a.conf")
            with open(target, "w", encoding="utf-8") as f:
                f.write("v=1\n")
            mgr = ManifestManager(os.path.join(d, "man"), config_dir=os.path.join(d, "cfg"))
            m = mgr.create_backup("A6", [{"path": target, "description": "s"}])
            assert m is not None
            ts = m["timestamp"]
            pending = mgr.detect_pending("A6")
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["timestamp"], ts)
            self.assertIn("kylin-opt rollback A6", pending[0]["rollback_hint"])

            mpath = mgr._manifest_path("A6", ts)
            with open(mpath, encoding="utf-8") as f:
                tampered = json.load(f)
            tampered["rollback_boundary"] = "篡改"
            save_json(mpath, tampered)
            self.assertEqual(mgr.detect_pending("A6"), [])
            with open(mpath, "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=2)
            self.assertTrue(mgr.verify_manifest("A6", ts))
            from kylin_optimizer.utils import sha256_file
            self.assertTrue(mgr.finalize_apply_state("A6", ts, {target: sha256_file(target)}))
            self.assertEqual(mgr.detect_pending("A6"), [])

    def test_engine_fail_closed_on_pending(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "cfg")
            man = os.path.join(d, "man")
            target = os.path.join(d, "a.conf")
            with open(target, "w", encoding="utf-8") as f:
                f.write("v=1\n")
            env = _isolated(cfg)
            with mock.patch.dict(os.environ, env):
                mgr = FeatureLabelManager(cfg)
                mgr.register_candidate("N2", safeguards.SAFEGUARD_SOURCES["N2"])
                mgr.set_label("N2", "verified", "test evidence", "ok", measured=True)
                mm = ManifestManager(man, config_dir=cfg)
                assert mm.create_backup("A9", [{"path": target, "description": "s"}])
                engine = KylinOptimizerEngine(manifest_dir=man, config_dir=cfg)
                self.assertEqual(len(engine.check()["pending_recovery"]), 1)
                res = engine.apply_item("A9", gate="persist", dry_run=False)
                self.assertFalse(res["success"])
                self.assertEqual(res["code"], 9)
                self.assertIn("N2", res["message"])


class TestN8ZramRatio(unittest.TestCase):
    def test_ratio_boundary(self):
        mb = 1024 ** 2
        ok = safeguards.check_zram_size_ratio(4096, 256 * mb)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["ratio"], 16.0)
        bad = safeguards.check_zram_size_ratio(4096, 64 * mb)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["ratio"], 64.0)
        self.assertIn("单位可能错误", bad["warning"])
        fail = safeguards.check_zram_size_ratio(4096, 0)
        self.assertFalse(fail["ok"])

    def test_a7_apply_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(safeguards, "check_zram_size_ratio",
                                   return_value={"ok": False, "ratio": 64.0,
                                                 "warning": "单位可能错误"}), \
                 mock.patch.object(traits.TraitA7, "_zswap_active", return_value=False):
                mgr = FeatureLabelManager(d)
                mgr.register_candidate("N8", safeguards.SAFEGUARD_SOURCES["N8"])
                mgr.set_label("N8", "verified", "test evidence", "ok", measured=True)
                res = traits.TraitA7.apply(dry_run=True)
                self.assertFalse(res["success"])
                self.assertEqual(res["code"], 7)
                self.assertIn("N8", res["message"])


class TestN12Attribution(unittest.TestCase):
    def test_attribution_fields(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "a.conf")
            with open(target, "w", encoding="utf-8") as f:
                f.write("vm.swappiness=10\n")
            ledger = {"timestamp": "2020-01-01T00:00:00+00:00",
                      "expected_files_sha256": {target: "abc"}}
            attr = safeguards.attribute_drift(
                "A6", {"vm.swappiness": "10"}, {"current_value": "60"}, ledger
            )
            self.assertIn("60", attr["attribution"])
            self.assertIn("10", attr["attribution"])
            self.assertTrue(attr["modified_after_ledger"])
            self.assertEqual(attr["suspect_path"], target)
            self.assertIn("无 CAP_BPF", attr["limitation"])

    def test_verify_injects_attribution(self):
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            with mock.patch.dict(os.environ, env):
                mgr = FeatureLabelManager(d)
                mgr.register_candidate("N12", safeguards.SAFEGUARD_SOURCES["N12"])
                mgr.set_label("N12", "verified", "test evidence", "ok", measured=True)
                engine = KylinOptimizerEngine(manifest_dir=os.path.join(d, "man"), config_dir=d)
                engine.expected_config["A6"] = {
                    "title": "A6", "timestamp": "2020-01-01T00:00:00+00:00",
                    "expected_state": {"vm.swappiness": "10"}, "expected_files_sha256": {},
                }
                with mock.patch.object(traits.TraitA6, "detect", return_value={
                    "id": "A6", "status": "compliant",
                    "detail": {"current_value": "60", "vm.swappiness": "60"},
                }):
                    res = engine.verify()
                self.assertEqual(len(res["drifts"]), 1)
                self.assertEqual(res["drifts"][0]["category"], "admin_modified")
                self.assertIn("attribution", res["drifts"][0])
                self.assertIn("60", res["drifts"][0]["attribution"]["attribution"])


if __name__ == "__main__":
    unittest.main()


class TestN3SafeNameAndIncludes(unittest.TestCase):
    def test_safe_name(self):
        for ok in ("A1", "N12", "C-G6", "foo.bar_baz-1"):
            self.assertTrue(safeguards.safe_name(ok), ok)
        for bad in ("", "../etc/passwd", "A1;rm", "a b", "A1\n", "中文"):
            self.assertFalse(safeguards.safe_name(bad), bad)

    def test_include_chain_cycle(self):
        order, cycles = safeguards.load_include_chain(
            ["base"], {"base": ["common", "extra"], "extra": ["base", "common"]}
        )
        self.assertEqual(order, ["base", "common", "extra"])
        self.assertEqual(len(cycles), 2)
        self.assertTrue(all("循环" in c or "重复" in c for c in cycles))

    def test_cli_rejects_illegal_id(self):
        from kylin_optimizer.cli import main
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            with mock.patch.dict(os.environ, env):
                mgr = FeatureLabelManager(d)
                mgr.register_candidate("N3", safeguards.SAFEGUARD_SOURCES["N3"])
                mgr.set_label("N3", "verified", "test", "ok", measured=True)
                with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                    self.assertEqual(main(["--config-dir", d, "diff", "../etc/passwd"]), 4)


class TestN4SysctlDropins(unittest.TestCase):
    def test_merge_exclude_and_conflicts(self):
        with tempfile.TemporaryDirectory() as d:
            d1 = os.path.join(d, "d1")
            d2 = os.path.join(d, "d2")
            os.makedirs(d1)
            os.makedirs(d2)
            with open(os.path.join(d1, "10-a.conf"), "w", encoding="utf-8") as f:
                f.write("vm.swappiness = 60\nkernel.panic = 5 # comment\n")
            with open(os.path.join(d2, "20-b.conf"), "w", encoding="utf-8") as f:
                f.write("vm.swappiness = 10\nvm.dirty_ratio = 20\n")
            rep = safeguards.scan_sysctl_dropins(
                dirs=(d1, d2), main_conf=os.path.join(d, "missing.conf"),
                exclude_patterns=("vm.dirty_*",),
            )
            self.assertEqual(rep["merged"]["vm.swappiness"], "10")
            self.assertEqual(rep["merged"]["kernel.panic"], "5")
            self.assertEqual(len(rep["conflicts"]), 1)
            self.assertIn("Overriding sysctl parameter", rep["conflicts"][0]["log"])
            self.assertEqual(len(rep["excluded"]), 1)
            self.assertNotIn("vm.dirty_ratio", rep["merged"])

    def test_a6_detect_includes_dropin_scan(self):
        with tempfile.TemporaryDirectory() as d:
            env = _isolated(d)
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(traits, "read_sysctl", return_value="60"), \
                 mock.patch.object(traits, "read_proc_swaps", return_value=["/dev/sda2"]), \
                 mock.patch.object(traits, "get_available_memory_kb", return_value=100000), \
                 mock.patch.object(traits, "run_cmd", return_value=(0, "", "")):
                mgr = FeatureLabelManager(d)
                mgr.register_candidate("N4", safeguards.SAFEGUARD_SOURCES["N4"])
                mgr.set_label("N4", "verified", "test", "ok", measured=True)
                r = traits.TraitA6.detect()
                self.assertIn("sysctl_dropin_scan", r["detail"])


class TestN5RollbackScopes(unittest.TestCase):
    def test_decide_scope(self):
        self.assertEqual(safeguards.decide_rollback_scope({}, "none"), safeguards.ROLLBACK_NONE)
        self.assertEqual(safeguards.decide_rollback_scope({}, "soft"), safeguards.ROLLBACK_SOFT)
        self.assertEqual(safeguards.decide_rollback_scope({}, "full"), safeguards.ROLLBACK_FULL)
        self.assertEqual(safeguards.decide_rollback_scope({}, "auto"), safeguards.ROLLBACK_SOFT)
        self.assertEqual(safeguards.decide_rollback_scope(
            {"rollback_commands": [["sysctl", "--system"]]}, "auto"
        ), safeguards.ROLLBACK_FULL)

    def test_engine_soft_skips_commands(self):
        from kylin_optimizer.cli import main
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "cfg")
            man = os.path.join(d, "man")
            target = os.path.join(d, "a.conf")
            with open(target, "w", encoding="utf-8") as f:
                f.write("v=1\n")
            env = _isolated(cfg)
            with mock.patch.dict(os.environ, env):
                mgr = FeatureLabelManager(cfg)
                mgr.register_candidate("N5", safeguards.SAFEGUARD_SOURCES["N5"])
                mgr.set_label("N5", "verified", "test", "ok", measured=True)
                mm = ManifestManager(man, config_dir=cfg)
                m = mm.create_backup(
                    "A6", [{"path": target, "description": "s"}],
                    rollback_commands=[["false"]],
                )
                assert m is not None
                from kylin_optimizer.utils import sha256_file
                with open(target, "w", encoding="utf-8") as f:
                    f.write("v=2\n")
                mm.finalize_apply_state("A6", m["timestamp"], {target: sha256_file(target)})
                with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                    rc = main(["--config-dir", cfg, "--manifest-dir", man,
                               "rollback", "A6", m["timestamp"], "--scope", "soft"])
                self.assertEqual(rc, 0)
                with open(target, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "v=1\n")


class TestN6N7EarlyoomParadigms(unittest.TestCase):
    def test_dual_track_min_and_div_zero(self):
        r = safeguards.merge_threshold_tracks(10, 2000, 10000)
        self.assertTrue(r["ok"])
        self.assertEqual(r["effective_kib"], 1000)
        self.assertEqual(r["source"], "percent")
        self.assertEqual(safeguards.merge_threshold_tracks(10, 2000, 0)["ok"], False)
        self.assertEqual(safeguards.merge_threshold_tracks(None, None, 10000)["ok"], False)

    def test_victim_composite_and_zombie_edge(self):
        victim = {"pid": 100, "ppid": 1, "rss": 1000, "vmrss_kib": 1000, "oom_score": 500}
        cur = {"pid": 200, "ppid": 1, "rss": 0, "vmrss_kib": 0, "oom_score": 900}
        larger, notes = safeguards.compare_victim_candidate(cur, victim)
        self.assertTrue(larger)
        self.assertTrue(any("rss=0" in n for n in notes))
        kernel = {"pid": 2, "ppid": 0, "rss": 1, "vmrss_kib": 1, "oom_score": 999}
        self.assertFalse(safeguards.compare_victim_candidate(kernel, victim)[0])
        normal = {"pid": 300, "ppid": 1, "rss": 2000, "vmrss_kib": 2000, "oom_score": 10}
        self.assertTrue(safeguards.compare_victim_candidate(normal, victim)[0])


class TestN9N10N11(unittest.TestCase):
    def test_algorithm_chain(self):
        alg = safeguards.parse_compression_algorithms("lz4 then zstd (level=3)")
        self.assertEqual(alg.format(), "lz4 then zstd (level=3)")
        self.assertEqual(safeguards.parse_compression_algorithms("").format(), "<default>")
        self.assertIn("algorithm_chain", safeguards.zram_compression_algorithms())

    def test_error_counter(self):
        c = safeguards.ErrorCounter()
        c.record("a", True)
        c.record("b", False, "失败")
        s = c.summary()
        self.assertEqual(s["total"], 2)
        self.assertEqual(s["errors"], 1)
        self.assertFalse(s["ok"])
        self.assertEqual(safeguards.count_action_errors(
            [{"type": "x", "success": False, "detail": "err"}]
        )["errors"], 1)

    def test_interrupt_on_termination_restores_handlers(self):
        import signal
        before = signal.getsignal(signal.SIGTERM)
        with safeguards.interrupt_on_termination():
            during = signal.getsignal(signal.SIGTERM)
            self.assertIsNot(during, before)
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_all_56_safeguards_listed(self):
        self.assertEqual(len(safeguards.ALL_SAFEGUARDS), 56)
        self.assertEqual(len(safeguards.TIER1_IMPLEMENTED), 17)
        st = safeguards.status("/tmp/nonexistent-kylin-cfg")
        self.assertEqual(set(st["items"]), set(safeguards.ALL_SAFEGUARDS))
