"""实测打标与实验性功能分组回归测试"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from kylin_optimizer.gates import T0GateManager
from kylin_optimizer.labels import (
    LABEL_DISCARDED,
    LABEL_EXPERIMENTAL,
    LABEL_UNLABELED,
    LABEL_VERIFIED,
    FeatureLabelManager,
)


class TestFeatureLabels(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.mgr = FeatureLabelManager(self.tmp)
        self.t0 = T0GateManager(self.tmp)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_closedExperimental(self):
        self.assertEqual(self.mgr.label("A2"), LABEL_EXPERIMENTAL)
        self.assertFalse(self.mgr.is_enabled("A2"))
        self.assertIsNotNone(self.mgr.blocked_reason("A2"))
        self.assertIn("实验性功能", self.mgr.blocked_reason("A2") or "")

    def test_verified_requires_t0_evidence_and_measured(self):
        ok, msg = self.mgr.set_label("A2", LABEL_VERIFIED, "实测证据", measured=True)
        self.assertFalse(ok)
        self.assertIn("T0", msg)
        self.assertTrue(self.t0.set_passed("A2", "T0 实测通过"))
        ok, msg = self.mgr.set_label("A2", LABEL_VERIFIED, "", measured=True)
        self.assertFalse(ok)
        self.assertIn("证据", msg)
        ok, msg = self.mgr.set_label("A2", LABEL_VERIFIED, "实测证据", measured=False)
        self.assertFalse(ok)
        self.assertIn("实测记录", msg)
        ok, _ = self.mgr.set_label("A2", LABEL_VERIFIED, "实测证据", measured=True)
        self.assertTrue(ok)
        self.assertTrue(self.mgr.is_enabled("A2"))
        self.assertIsNone(self.mgr.blocked_reason("A2"))

    def test_candidate_starts_unlabeled_and_closed(self):
        self.assertTrue(self.mgr.register_candidate("X1", "借鉴自某开源项目", "测试候选"))
        self.assertEqual(self.mgr.label("X1"), LABEL_UNLABELED)
        self.assertFalse(self.mgr.is_enabled("X1"))
        self.assertIn("未实测打标", self.mgr.blocked_reason("X1") or "")
        self.assertFalse(self.mgr.register_candidate("X1", "重复登记"))

    def test_discarded_blocks_apply(self):
        self.assertTrue(self.mgr.register_candidate("X2", "社区借鉴"))
        ok, _ = self.mgr.set_label("X2", LABEL_DISCARDED, "实测性能回退 20%")
        self.assertTrue(ok)
        self.assertIn("已丢弃", self.mgr.blocked_reason("X2") or "")

    def test_invalid_label_rejected(self):
        ok, msg = self.mgr.set_label("A2", "bogus", "证据")
        self.assertFalse(ok)
        self.assertIn("非法标签", msg)

    def test_groups_include_candidates(self):
        self.mgr.register_candidate("X3", "新增")
        g = self.mgr.groups(["A1", "A2", "X3"])
        self.assertIn("X3", g[LABEL_UNLABELED])
        self.assertIn("A2", g[LABEL_EXPERIMENTAL])
        # 隔离目录中 A1 的 T0 门控默认未通过，故属实验性功能；通过后升 verified
        self.assertIn("A1", g[LABEL_EXPERIMENTAL])
        self.t0.set_passed("A1", "T0 实测通过")
        ok, _ = self.mgr.set_label("A1", LABEL_VERIFIED, "实测证据", measured=True)
        self.assertTrue(ok)
        self.assertIn("A1", self.mgr.groups(["A1", "A2", "X3"])[LABEL_VERIFIED])

    def test_trait_guard_respects_label(self):
        from kylin_optimizer import traits
        with mock.patch.dict(os.environ,
                             {"KYLIN_OPT_CONFIG_DIR": os.path.join(self.tmp, "cfg")},
                             clear=True):
            r = traits.TraitA2.detect()
            self.assertEqual(r["status"], "disabled")
            self.assertIn("实验性功能", r["detail"]["reason"])
            a = traits.TraitA2.apply(gate="persist")
            self.assertFalse(a["success"])
            self.assertEqual(a["code"], 3)
            self.assertIn("实验性功能", a["message"])


if __name__ == "__main__":
    unittest.main()
