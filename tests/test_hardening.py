"""第一档 17 条加固范式单元测试（N13/N15/N16/N17/N18/N20-N22/N26/N27/N31/N34/N35/N40/N41/N46/N49）"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

from kylin_optimizer import hardening


class TestN13N15N16N18Paths(unittest.TestCase):
    def test_safe_path_within(self):
        with tempfile.TemporaryDirectory() as d:
            ok, _ = hardening.safe_path_within(os.path.join(d, "a.conf"), [d])
            self.assertTrue(ok)
            self.assertFalse(hardening.safe_path_within("relative/path", [d])[0])
            self.assertFalse(hardening.safe_path_within("/etc/passwd", [d])[0])

    def test_trusted_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.conf")
            with open(p, "w", encoding="utf-8") as f:
                f.write("k=v\n")
            os.chmod(p, 0o600)
            self.assertTrue(hardening.trusted_path(p, require_root=False)[0])
            os.chmod(p, 0o666)
            self.assertFalse(hardening.trusted_path(p, require_root=False)[0])

    def test_n16_mount_kill_switch_sandbox(self):
        ok, _ = hardening.verify_mount_point("/etc/sysctl.d/99.conf")
        self.assertTrue(ok)
        self.assertFalse(hardening.verify_mount_point("/etc/../etc/passwd")[0])
        self.assertTrue(hardening.global_kill_switch("quiet systemd.zram=0"))
        # 末参生效：最后出现的值决定开关
        self.assertFalse(hardening.global_kill_switch("quiet systemd.zram=0 systemd.zram=1"))
        self.assertTrue(hardening.global_kill_switch("quiet systemd.zram=1 systemd.zram=0"))
        self.assertEqual(hardening.sandbox_root({"KYLIN_OPT_ROOT": "/tmp/box"}), "/tmp/box")
        self.assertTrue(hardening.verify_mount_point("/etc/a.conf", root="/etc")[0])
        self.assertFalse(hardening.verify_mount_point("/etc/a.conf", root="/tmp")[0])

    def test_n18_hard_forbidden_and_pin(self):
        self.assertTrue(hardening.is_hard_forbidden("/proc"))
        self.assertTrue(hardening.is_hard_forbidden("/"))
        self.assertFalse(hardening.is_hard_forbidden("/etc/sysctl.d"))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.conf")
            with open(p, "w", encoding="utf-8") as f:
                f.write("x\n")
            with hardening.pin_top(p) as pinned:
                self.assertEqual(hardening.check_below(pinned, "a.conf"), p)


class TestN17N20N21N22N31(unittest.TestCase):
    def test_n17_sanitized_env(self):
        env = {"LD_PRELOAD": "/tmp/x.so", "PYTHONPATH": "/tmp", "BASH_ENV": "/tmp/b",
               "PATH": "/tmp/userbin:" + os.pathsep.join(hardening.STANDARD_PATH_DIRS),
               "KEEP": "1"}
        out = hardening.sanitized_env(env)
        self.assertNotIn("LD_PRELOAD", out)
        self.assertNotIn("PYTHONPATH", out)
        self.assertNotIn("BASH_ENV", out)
        self.assertEqual(out["KEEP"], "1")
        self.assertNotIn("/tmp/userbin", out["PATH"])
        resolved = hardening.safe_which("sh", env)
        self.assertTrue(resolved.endswith("/sh") and os.path.isfile(resolved))

    def test_n20_exclusions(self):
        picked, err = hardening.validate_exclusions(["A6", "A9"], ["A1", "A6", "A9"])
        self.assertEqual(picked, ["A6", "A9"])
        self.assertEqual(err, "")
        self.assertEqual(hardening.validate_exclusions(["A6*"], ["A1", "A6"])[1], "排除项禁止通配符: A6*")
        self.assertIn("不存在", hardening.validate_exclusions(["A99"], ["A1", "A6"])[1])

    def test_n21_atomic_snapshot_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"k": 1}, f)
            data, err = hardening.atomic_snapshot_read(p)
            self.assertEqual(data, {"k": 1})
            self.assertEqual(err, "")
            self.assertIsNone(hardening.atomic_snapshot_read(os.path.join(d, "none"))[0])

    def test_n22_atomic_save_and_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "state.json")
            ok, _ = hardening.atomic_save_json(p, {"a": 1})
            self.assertTrue(ok)
            with open(p, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"a": 1})
            self.assertFalse(hardening.preserve_corrupt_json(p))
            with open(p, "w", encoding="utf-8") as f:
                f.write("{bad json")
            self.assertTrue(hardening.preserve_corrupt_json(p))
            self.assertTrue(os.path.isfile(p + ".bad"))

    def test_n31_write_if_changed(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.conf")
            ok1, ch1, _ = hardening.write_if_changed(p, "same")
            ok2, ch2, _ = hardening.write_if_changed(p, "same")
            self.assertTrue(ok1 and ch1)
            self.assertTrue(ok2 and not ch2)
            import errno
            with mock.patch("os.makedirs", side_effect=OSError(errno.ENOENT, "no dir")):
                ok3, ch3, _ = hardening.write_if_changed(
                    "/nonexistent-dir/x", "v", no_error=(errno.ENOENT,)
                )
            self.assertTrue(ok3 and not ch3)


class TestN26N27N34N35N40N41N46N49(unittest.TestCase):
    def test_n26_reverse_rollback(self):
        cmds = [["sysctl", "--system"], ["swapoff", "/dev/zram0"], ["echo", "done"]]
        ordered = hardening.reverse_rollback_order(cmds)
        self.assertEqual(ordered[0], ["swapoff", "/dev/zram0"])
        self.assertEqual(ordered[1:], [["echo", "done"], ["sysctl", "--system"]])

    def test_n27_restore_on_failure(self):
        calls: list[str] = []
        ok, _, msg = hardening.restore_on_failure(
            lambda: {"success": False}, lambda: calls.append("restored") or True
        )
        self.assertFalse(ok)
        self.assertIn("已回退旧档", msg)
        self.assertEqual(calls, ["restored"])
        ok2, res, _ = hardening.restore_on_failure(lambda: {"success": True}, lambda: False)
        self.assertTrue(ok2 and res["success"])

    def test_n34_pairing(self):
        ok, missing = hardening.assert_command_pairing({"A1": {"set": 1, "get": 2}})
        self.assertTrue(ok and not missing)
        ok, missing = hardening.assert_command_pairing({"A1": {"set": 1}})
        self.assertFalse(ok)
        self.assertIn("A1", missing[0])

    def test_n35_match_rules(self):
        self.assertTrue(hardening.match_rules("sda", [], ["zram*"]))
        self.assertFalse(hardening.match_rules("zram0", ["*"], ["zram*"]))
        self.assertFalse(hardening.match_rules("sda", ["nvme*"], []))

    def test_n40_startup_selftests(self):
        rep = hardening.startup_selftests({"ok": lambda: True, "bad": lambda: False,
                                           "err": lambda: 1 / 0})
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["passed"], ["ok"])
        self.assertEqual(len(rep["degraded"]), 2)

    def test_n41_parse_term_kill(self):
        r, err = hardening.parse_term_kill_tuple("10", 0, 100)
        self.assertEqual(err, "")
        self.assertEqual(r, {"term": 10.0, "kill": 5.0})
        r, err = hardening.parse_term_kill_tuple("10:5", 0, 100)
        self.assertEqual(r, {"term": 10.0, "kill": 5.0})
        self.assertIn("NaN", hardening.parse_term_kill_tuple("nan", 0, 100)[1])
        self.assertIn("0", hardening.parse_term_kill_tuple("0:0", 0, 100)[1])
        self.assertIn("越界", hardening.parse_term_kill_tuple("200", 0, 100)[1])

    def test_n46_running_processes(self):
        with mock.patch("os.listdir", return_value=["1", "self", "abc"]), \
             mock.patch("builtins.open", mock.mock_open(read_data="init\n")):
            self.assertEqual(hardening.running_processes(["init"]), ["init"])
            self.assertEqual(hardening.running_processes(["other"]), [])

    def test_n49_risk_gate_and_impact(self):
        ok, _ = hardening.risk_gate("A6", ["A7", "A8"], ["/etc/sysctl.d/99.conf"])
        self.assertTrue(ok)
        ok, msg = hardening.risk_gate("A7", ["A7", "A8"], [])
        self.assertFalse(ok)
        self.assertIn("高风险", msg)
        ok, msg = hardening.risk_gate("A6", [], ["/etc/fstab"])
        self.assertFalse(ok)
        self.assertIn("受保护路径", msg)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f")
            with open(p, "w", encoding="utf-8") as f:
                f.write("123")
            self.assertEqual(hardening.impact_estimate([p])["bytes"], 3)

    def test_tier1_status(self):
        st = hardening.tier1_status("/tmp/nonexistent-kylin-cfg")
        self.assertEqual(len(st["implemented"]), 17)
        self.assertEqual(st["active"], [])


if __name__ == "__main__":
    unittest.main()
