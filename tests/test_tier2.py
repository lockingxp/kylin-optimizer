"""第二档 23 条加固范式单元测试"""
from __future__ import annotations

import errno
import os
import tempfile
import unittest
from unittest import mock

from kylin_optimizer import tier2


class TestTier2A(unittest.TestCase):
    def test_n14_sysfs_glob(self):
        _, err = tier2.check_sysfs_glob("/etc/passwd")
        self.assertIn("拒绝", err)
        self.assertIn("..", tier2.check_sysfs_glob("/sys/../etc")[1])
        with tempfile.TemporaryDirectory() as d, \
             mock.patch("glob.glob", return_value=[os.path.join(d, "escape")]):
            self.assertIn("越出", tier2.check_sysfs_glob("/sys/class/*")[1])

    def test_n19_trusted_rule(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write("<cleaner/>")
            os.chmod(p, 0o600)
            self.assertTrue(tier2.trusted_rule_source(p, "<cleaner/>")[0])
            self.assertFalse(tier2.trusted_rule_source(p, "<!ENTITY x 'y'>")[0])
            self.assertFalse(tier2.trusted_rule_source(p, "<process exec='x'/>")[0])
            os.chmod(p, 0o666)
            self.assertFalse(tier2.trusted_rule_source(p, "<cleaner/>")[0])
        self.assertEqual(tier2.first_wins_register([("a", 1), ("a", 2), ("b", 3)]),
                         {"a": 1, "b": 3})

    def test_n23_typed_config(self):
        parsed, errs = tier2.parse_typed_config(
            {"flag": "yes", "num": "42", "ratio": "1.5", "name": "abc"},
            {"flag": "bool", "num": "int", "ratio": "float", "name": "str"},
        )
        self.assertEqual(parsed, {"flag": True, "num": 42, "ratio": 1.5, "name": "abc"})
        self.assertFalse(errs)
        _, errs2 = tier2.parse_typed_config({"flag": "maybe"}, {"flag": "bool"})
        self.assertTrue(errs2)

    def test_n24_read_error_gate(self):
        g = tier2.ReadErrorGate()
        self.assertTrue(g.check()[0])
        g.set_error("损坏")
        self.assertFalse(g.check()[0])
        self.assertTrue(g.check(once_allowed=True)[0])
        g.clear()
        self.assertTrue(g.check()[0])

    def test_n25_active_state(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(tier2.save_active_state(d, "balanced", "manual"))
            self.assertEqual(tier2.load_active_state(d),
                             {"ok": True, "profile": "balanced", "mode": "manual"})
            self.assertFalse(tier2.save_active_state(d, "x", "invalid"))
            with open(os.path.join(d, "profile_mode"), "w", encoding="utf-8") as f:
                f.write("bogus\n")
            self.assertFalse(tier2.load_active_state(d)["ok"])

    def test_n28_baseline_store(self):
        st = tier2.BaselineStore(required=["a"], optional=["b"])
        ok, err = st.capture(lambda k: {"a": 10}[k])
        self.assertTrue(ok and not err)
        self.assertEqual(st.initial_values, {"a": 10})
        self.assertEqual(st.skipped_optional, ["b"])
        st2 = tier2.BaselineStore(required=["a", "b"])
        ok2, err2 = st2.capture(lambda k: {"a": 1}[k])
        self.assertFalse(ok2)
        self.assertIn("必选基线缺失: b", err2)

    def test_n29_log_only_rollback(self):
        cmds = tier2.format_log_only_rollback([["sysctl", "-w", "a=1"], []])
        self.assertEqual(cmds, ["sysctl -w a=1"])

    def test_n32_candidate_chain(self):
        self.assertEqual(tier2.select_first_available("powersave|balanced|performance",
                                                      ["balanced", "performance"])[0], "balanced")
        self.assertIsNone(tier2.select_first_available("a|b", ["c"])[0])

    def test_n33_write_bounds(self):
        ok, _, vals = tier2.validate_write_bounds(10, 20, 0, 100)
        self.assertTrue(ok and vals == {"low": 10, "high": 20})
        self.assertFalse(tier2.validate_write_bounds(30, 20, 0, 100)[0])
        self.assertFalse(tier2.validate_write_bounds(1, 2, 0, 100, choices_known=False)[0])
        _, _, capped = tier2.validate_write_bounds(200, None, 0, 100)
        self.assertEqual(capped["low"], 100)


class TestTier2B(unittest.TestCase):
    def test_n36_conditions_and_merge(self):
        items = {"low": {"enabled": True, "priority": 1},
                 "high": {"enabled": True, "priority": 10, "cpuinfo_regex": "Intel"},
                 "off": {"enabled": False}}
        sel = tier2.filter_by_conditions(items, cpuinfo="Intel")
        self.assertEqual([n for n, _ in sel], ["high", "low"])
        merged = tier2.merge_layers([{"a": 1, "b": 2}, {"a": 3, "c": {"action": "drop"}}])
        self.assertEqual(merged, {"a": 3, "b": 2})
        merged2 = tier2.merge_layers([{"l": [1]}, {"l": {"action": "prepend", "values": [0]}}])
        self.assertEqual(merged2["l"], [0, 1])

    def test_n37_aggregate_policy(self):
        self.assertEqual(tier2.aggregate_policy_values(["cfq", "cfq"])[0], "cfq")
        self.assertEqual(tier2.aggregate_policy_values(["cfq", "noop"])[0], "mixed")
        self.assertIsNone(tier2.aggregate_policy_values(["cfq", None])[0])

    def test_n38_precheck(self):
        self.assertEqual(tier2.evaluate_precheck("actionable", "compliant"), "CHANGE")
        self.assertEqual(tier2.evaluate_precheck("compliant", "compliant"), "NO_CHANGE")
        self.assertEqual(tier2.evaluate_precheck("x", "y", available=False), "UNAVAILABLE")
        self.assertEqual(tier2.evaluate_precheck(None, "y"), "INDETERMINATE")

    def test_n39_snapshot(self):
        s = tier2.ProfileSnapshot()
        s.record("a", "low", readable=False)
        self.assertFalse(s.is_empty())
        self.assertEqual(s.to_dict()["unreadable"], ["a"])
        self.assertTrue(tier2.ProfileSnapshot().is_empty())

    def test_n42_meminfo_fallback(self):
        out = tier2.parse_meminfo_fallback([
            "MemFree: 100 kB", "Cached: 50 kB", "Buffers: 10 kB",
            "Shmem: 20 kB", "AnonPages: 30 kB", "SwapFree: -5 kB",
        ])
        self.assertEqual(out["MemAvailable"], 140)
        self.assertEqual(out["SwapFree"], 0)
        self.assertEqual(out["UserMemTotal"], 170)

    def test_n43_reconfirm_and_parse(self):
        calls = iter([2])
        self.assertFalse(tier2.reconfirm_before_write(lambda: next(calls), 1)[0])
        self.assertTrue(tier2.reconfirm_before_write(lambda: 1, 1)[0])
        comm, rest = tier2.parse_proc_pid_stat("123 (my proc) S 1 2")
        self.assertEqual(comm, "my proc")
        self.assertTrue(rest.startswith("S"))
        self.assertEqual(tier2.fix_truncated_utf8(b"abc\xe4"), "abc\ufffd")

    def test_n44_support_probe(self):
        rep = tier2.probe_support_levels({"a": lambda: True, "b": lambda: False})
        self.assertEqual(rep["levels"], ["a"])
        self.assertTrue(rep["supported"])

    def test_n45_correlation_and_steps(self):
        c = tier2.OnlineCorrelation(min_samples=3, threshold=0.75)
        self.assertIsNone(c.add(1, 1))
        self.assertIsNone(c.add(2, 2))
        self.assertGreaterEqual(c.add(3, 3), 0.99)
        self.assertTrue(tier2.evidence_gate(1, 5))
        self.assertEqual(tier2.clamp_capacity(100, 32), 32)
        stepped = tier2.step_with_hysteresis(50, 1, 4, 0, 100)
        self.assertGreater(stepped, 50)
        self.assertLessEqual(stepped, 100)

    def test_n47_n48_n50(self):
        ordered = tier2.order_operations([{"phase": "free"}, {"phase": "normal"}])
        self.assertEqual(ordered[0]["phase"], "normal")
        cls = tier2.classify_errors([("a", errno.ENOENT), ("b", errno.EACCES), ("c", errno.EBUSY)])
        self.assertEqual(cls["counts"]["EACCES"], 1)
        self.assertIn("管理员权限", cls["hint"])
        self.assertFalse(tier2.check_mutual_exclusion({"a": True, "b": True})[0])
        self.assertTrue(tier2.check_mutual_exclusion({"a": True, "b": False})[0])
        self.assertFalse(tier2.danger_confirm(default_cancel=True))

    def test_n52_n53_n54(self):
        with tempfile.TemporaryDirectory() as d:
            app = os.path.join(d, ".local/share/applications")
            os.makedirs(app)
            p = os.path.join(app, "x.desktop")
            with open(p, "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\n")
            self.assertTrue(tier2.validate_xdg_desktop(p, d)[0])
            self.assertFalse(tier2.validate_xdg_desktop("/etc/x.desktop", d)[0])
            out, errs = tier2.expand_safe_functions("${f:lower:ABC} ${f:bad:X}")
            self.assertIn("abc", out)
            self.assertTrue(errs)
            self.assertEqual(tier2.conditional_include("-optional.conf"), (False, "optional.conf"))
            self.assertEqual(tier2.conditional_include("../evil.conf"), (True, "evil.conf"))
            tmp = os.path.join(d, "tmp")
            dst = os.path.join(d, "dst")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("v")
            self.assertTrue(tier2.atomic_link_publish(tmp, dst))
            self.assertTrue(os.path.isfile(dst))
        self.assertEqual(tier2.post_change_compare({"cpu": 100}, {"cpu": 80}), {"cpu": -20.0})
        ok, _ = tier2.validate_lock_dir("/run")
        self.assertIsInstance(ok, bool)

    def test_tier2_status(self):
        st = tier2.tier2_status("/tmp/nonexistent-kylin-cfg")
        self.assertEqual(len(st["implemented"]), 23)
        self.assertEqual(st["active"], [])


if __name__ == "__main__":
    unittest.main()
