"""Trait 定义测试"""
import os
import unittest
from unittest import mock

from kylin_optimizer.traits import (
    TraitA1,
    TraitA5,
    TraitA6,
    get_trait,
    list_traits,
    validate_trait_contract,
)


class TestTraitRegistry(unittest.TestCase):
    def test_all_traits_registered(self):
        expected = {f"A{i}" for i in range(1, 19)}
        actual = set(list_traits())
        self.assertEqual(expected, actual)

    def test_get_trait(self):
        trait = get_trait("A1")
        self.assertIsNotNone(trait)
        self.assertEqual(trait.id, "A1")

    def test_get_trait_invalid(self):
        self.assertIsNone(get_trait("X99"))

    def test_trait_fields(self):
        for item_id in list_traits():
            trait = get_trait(item_id)
            self.assertIsNotNone(trait.id)
            self.assertIsNotNone(trait.title)
            self.assertIsNotNone(trait.source_ref)
            self.assertIsNotNone(trait.gates)
            self.assertIsNotNone(trait.threshold)
            self.assertIsNotNone(trait.risk_level)
            self.assertTrue(hasattr(trait, 'detect'))
            self.assertTrue(hasattr(trait, 'apply'))
            self.assertTrue(hasattr(trait, 'verify'))
            self.assertTrue(hasattr(trait, 'rollback'))


class TestTraitA1(unittest.TestCase):
    def test_detect(self):
        result = TraitA1.detect()
        self.assertIn("status", result)
        self.assertEqual(result["id"], "A1")

    def test_apply_t0_blocked_by_default(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"KYLIN_OPT_CONFIG_DIR": os.path.join(d, "cfg")},
                                clear=True):
            result = TraitA1.apply(gate="persist", dry_run=True)
            self.assertFalse(result["success"])
            self.assertEqual(result["code"], 3)

    def test_apply_dry_run(self):
        with mock.patch.dict(os.environ, {"KYLIN_OPT_T0_PASSED": "A1"}):
            result = TraitA1.apply(gate="persist", dry_run=True)
            self.assertTrue(result["success"])

    def test_contract_check(self):
        self.assertEqual(validate_trait_contract(), [])


class TestTraitA5(unittest.TestCase):
    def test_detect(self):
        result = TraitA5.detect()
        self.assertIn("status", result)
        self.assertEqual(result["id"], "A5")


class TestTraitA6(unittest.TestCase):
    def test_recommended_value(self):
        self.assertEqual(TraitA6.RECOMMENDED_VALUE, 10)


if __name__ == "__main__":
    unittest.main()