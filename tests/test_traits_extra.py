"""A11–A18 补充优化项测试"""
import os
import tempfile
import unittest
from unittest import mock

from kylin_optimizer import traits, traits_extra


class TestTraitsExtra(unittest.TestCase):
    def test_registered(self):
        for i in range(11, 19):
            self.assertIn(f"A{i}", traits.list_traits())
            self.assertIsNotNone(traits.get_trait(f"A{i}"))

    def test_contract_clean(self):
        self.assertEqual(traits.validate_trait_contract(), [])

    def test_a11_a15_default_disabled(self):
        """A11–A15 未过 T0 门控时默认 disabled + fail-closed（隔离空配置目录）"""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"KYLIN_OPT_CONFIG_DIR": tmp}, clear=True
        ):
            for i in range(11, 16):
                t = traits.get_trait(f"A{i}")
                self.assertEqual(t.detect()["status"], "disabled")
                r = t.apply(gate="persist", value=1)
                self.assertFalse(r["success"])
                self.assertEqual(r.get("code"), 3)

    def test_a11_a15_no_hardcoded_value(self):
        """即使 T0 通过，未显式传 value 也拒绝（不写死推荐值）"""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"KYLIN_OPT_CONFIG_DIR": tmp, "KYLIN_OPT_T0_PASSED": ",".join(f"A{i}" for i in range(11, 16))}, clear=True
        ):
            for i in range(11, 16):
                t = traits.get_trait(f"A{i}")
                r = t.apply(gate="persist")
                self.assertFalse(r["success"])
                self.assertEqual(r.get("code"), 3)

    def test_a11_range_and_zero_guard(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"KYLIN_OPT_CONFIG_DIR": tmp, "KYLIN_OPT_T0_PASSED": "A11"}, clear=True
        ):
            self.assertFalse(traits_extra.TraitA11.apply(gate="persist", value=0)["success"])
            self.assertFalse(traits_extra.TraitA11.apply(gate="persist", value=999999)["success"])
            self.assertFalse(traits_extra.TraitA11.apply(gate="persist", value="abc")["success"])
            dry = traits_extra.TraitA11.apply(gate="persist", value=80, dry_run=True)
            self.assertTrue(dry["success"])

    def test_a16_a18_readonly(self):
        """A16–A18 只读诊断：manual_only=True、apply 恒 no-op"""
        for i in range(16, 19):
            t = traits.get_trait(f"A{i}")
            self.assertTrue(t.manual_only)
            self.assertEqual(t.detect()["status"], "compliant")
            r = t.apply(gate="monitor")
            self.assertTrue(r["success"])
            self.assertEqual(r["actions"], [])
            self.assertTrue(t.verify()["compliant"])
            self.assertTrue(t.rollback({})["success"])

    def test_sysctl_conf_map(self):
        self.assertEqual(len(traits_extra.SYSCTL_CONF_MAP), 5)
        for i in range(11, 16):
            self.assertIn(f"A{i}", traits_extra.SYSCTL_CONF_MAP)
            self.assertTrue(traits_extra.SYSCTL_CONF_MAP[f"A{i}"].startswith("/etc/sysctl.d/"))


if __name__ == "__main__":
    unittest.main()
