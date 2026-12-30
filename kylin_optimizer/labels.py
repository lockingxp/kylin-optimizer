"""
实测打标与实验性功能分组模块
============================
任务书 §0 / §8.1 / §8.2 G0 的扩展治理：

所有优化项（含内置 A1-A10 与日后新增／借鉴的优化点）必须经过实机实测打标，
标签分为四态：
  - verified      实测达标 → 正式功能，可进入 T1-T6 实施
  - experimental  实测未达标但可保留 → 实验性功能，默认关闭（disabled＋fail-closed）
  - discarded     实测未达标且丢弃 → 不进入实施与交付
  - unlabeled     新增／借鉴但未打标 → 默认关闭（fail-closed），禁止写入默认配置

硬性护栏：
  1. 任何项未经 verified 打标不得 apply；experimental / discarded / unlabeled 一律默认关闭。
  2. 升级为 verified 必须同时满足「T0 门控通过」＋「非空实测证据」＋「实测记录」。
  3. 新增／借鉴候选经 register_candidate 登记后恒为 unlabeled，须实测后才可改标。
  4. 打标台账仅记录状态与证据引用，不写入任何未复核的系统配置数值。
"""
from __future__ import annotations

import os
from typing import Any, ClassVar

from .gates import T0GateManager
from .utils import load_json, save_json, timestamp_iso

LABEL_VERIFIED = "verified"
LABEL_EXPERIMENTAL = "experimental"
LABEL_DISCARDED = "discarded"
LABEL_UNLABELED = "unlabeled"

VALID_LABELS: frozenset[str] = frozenset(
    {LABEL_VERIFIED, LABEL_EXPERIMENTAL, LABEL_DISCARDED, LABEL_UNLABELED}
)
DEFAULT_CLOSED_LABELS: frozenset[str] = frozenset(
    {LABEL_EXPERIMENTAL, LABEL_DISCARDED, LABEL_UNLABELED}
)

LABEL_MEANING: dict[str, str] = {
    LABEL_VERIFIED: "实测达标：正式功能，可进入 T1-T6 实施",
    LABEL_EXPERIMENTAL: "实测未达标但可保留：实验性功能，默认关闭",
    LABEL_DISCARDED: "实测未达标且丢弃：禁止实施与交付",
    LABEL_UNLABELED: "新增／借鉴未实测打标：默认关闭",
}


class FeatureLabelManager:
    """优化项实测打标与实验性功能分组管理器（默认全关闭，fail-closed）"""

    SCHEMA_VERSION: ClassVar[str] = "1.0"

    def __init__(self, config_dir: str | None = None):
        if config_dir is None:
            config_dir = (
                os.environ.get("KYLIN_OPT_CONFIG_DIR")
                or os.path.expanduser("~/.config/kylin-optimizer")
            )
        self.config_dir = config_dir
        self.label_path = os.path.join(config_dir, "feature-labels.json")
        self._data = self._load()

    @property
    def t0_gates(self) -> T0GateManager:
        """实时构造门控管理器，避免同进程内外部登记后缓存过期"""
        return T0GateManager(self.config_dir)

    def _load(self) -> dict[str, Any]:
        data = load_json(self.label_path)
        if not isinstance(data, dict):
            data = {}
        data.setdefault("version", self.SCHEMA_VERSION)
        data.setdefault("policy", {
            "default_closed": True,
            "require_measurement": True,
            "experimental_is_default_off": True,
            "labels": LABEL_MEANING,
        })
        items = data.get("items")
        if not isinstance(items, dict):
            items = {}
            data["items"] = items
        return data

    @staticmethod
    def _normalize_entry(raw: Any) -> dict[str, Any]:
        entry = raw if isinstance(raw, dict) else {}
        label = entry.get("label", LABEL_UNLABELED)
        return {
            "label": label if label in VALID_LABELS else LABEL_UNLABELED,
            "source": entry.get("source", "builtin"),
            "evidence": entry.get("evidence", ""),
            "rationale": entry.get("rationale", ""),
            "measured": bool(entry.get("measured", False)),
            "t0_passed": bool(entry.get("t0_passed", False)),
            "labeled_at": entry.get("labeled_at", ""),
        }

    def entry(self, item_id: str) -> dict[str, Any]:
        """返回单项打标明细；未登记项按 unlabeled 处理"""
        raw = self._data["items"].get(item_id)
        if raw is None:
            # 内置项首次读取时按实测结果初始化打标（不写盘，保证幂等）
            from .gates import ALL_T0_ITEMS
            from .traits import list_traits
            if item_id in ALL_T0_ITEMS:
                passed = self.t0_gates.is_passed(item_id)
                return {
                    "label": LABEL_VERIFIED if passed else LABEL_EXPERIMENTAL,
                    "source": "builtin",
                    "evidence": self.t0_gates.status(item_id).get("evidence", ""),
                    "rationale": (
                        "T0 实测达标，进入正式功能"
                        if passed else
                        "T0 实测未达标但机制可保留，归入实验性功能，默认关闭"
                    ),
                    "measured": passed,
                    "t0_passed": passed,
                    "labeled_at": self.t0_gates.status(item_id).get("verified_at", ""),
                }
            if item_id in list_traits():
                return {
                    "label": LABEL_EXPERIMENTAL,
                    "source": "builtin",
                    "evidence": "实机体检：未命中启用判据（条件化优化）",
                    "rationale": "条件未达标但机制可保留，归入实验性功能，默认关闭",
                    "measured": True,
                    "t0_passed": False,
                    "labeled_at": "",
                }
            return self._normalize_entry(None)
        return self._normalize_entry(raw)

    def label(self, item_id: str) -> str:
        return str(self.entry(item_id)["label"])

    def _t0_live_passed(self, item_id: str) -> bool:
        """实时读取 T0 门控状态（避免同进程内外部登记后缓存过期）"""
        return T0GateManager(self.config_dir).is_passed(item_id)

    def is_enabled(self, item_id: str) -> bool:
        """唯一允许进入实施的条件：verified 且 T0 门控通过"""
        e = self.entry(item_id)
        return e["label"] == LABEL_VERIFIED and self._t0_live_passed(item_id)

    def is_experimental(self, item_id: str) -> bool:
        return self.label(item_id) == LABEL_EXPERIMENTAL

    def blocked_reason(self, item_id: str) -> str | None:
        """若被实验性功能/丢弃/未打标护栏阻断，返回说明；否则 None"""
        # 受控测试／现场核验临时放行与 T0GateManager 同源，不写入默认配置
        raw = os.environ.get("KYLIN_OPT_T0_PASSED", "")
        if item_id in {x.strip() for x in raw.split(",") if x.strip()}:
            return None
        e = self.entry(item_id)
        lbl = str(e["label"])
        if lbl == LABEL_VERIFIED:
            if not e["t0_passed"] and not self.t0_gates.is_passed(item_id):
                return self.t0_gates.reason(item_id)
            return None
        prefix = {
            LABEL_EXPERIMENTAL: "实验性功能（实测未达标、默认关闭）",
            LABEL_DISCARDED: "已丢弃（实测未达标，禁止实施）",
            LABEL_UNLABELED: "未实测打标（新增／借鉴项默认关闭）",
        }.get(lbl, "未实测打标（默认关闭）")
        t0_reason = self.t0_gates.reason(item_id) if self.t0_gates.status(item_id)["t0_required"] else ""
        parts = [prefix]
        if e["rationale"]:
            parts.append(str(e["rationale"]))
        if t0_reason:
            parts.append(t0_reason)
        return "；".join(parts) + "，fail-closed"

    def register_candidate(self, item_id: str, source: str,
                           description: str = "") -> bool:
        """登记新增／借鉴优化点：恒为 unlabeled，须实测打标后方可启用"""
        if not item_id.strip() or not source.strip():
            return False
        items: dict[str, Any] = self._data["items"]
        if item_id in items:
            return False
        items[item_id] = {
            "label": LABEL_UNLABELED,
            "source": source.strip(),
            "evidence": "",
            "rationale": description.strip() or "新增／借鉴优化点，待实测打标",
            "measured": False,
            "t0_passed": False,
            "labeled_at": timestamp_iso(),
        }
        return save_json(self.label_path, self._data)

    def set_label(self, item_id: str, label: str, evidence: str = "",
                  rationale: str = "", measured: bool = False) -> tuple[bool, str]:
        """设置打标；verified 须 T0 门控通过＋非空实测证据＋已实测"""
        if label not in VALID_LABELS:
            return False, f"非法标签: {label}（可选: {', '.join(sorted(VALID_LABELS))}）"
        if not evidence.strip():
            return False, "打标须附实测证据（evidence 非空），拒绝无证据打标"
        if label == LABEL_VERIFIED:
            if not self.t0_gates.is_passed(item_id):
                return False, f"拒绝升级为 verified：{self.t0_gates.reason(item_id)}"
            if not measured:
                return False, "拒绝升级为 verified：未提供实测记录（measured=True）"
        items: dict[str, Any] = self._data["items"]
        items[item_id] = {
            "label": label,
            "source": self.entry(item_id).get("source", "builtin"),
            "evidence": evidence.strip(),
            "rationale": rationale.strip(),
            "measured": bool(measured),
            "t0_passed": self.t0_gates.is_passed(item_id),
            "labeled_at": timestamp_iso(),
        }
        if not save_json(self.label_path, self._data):
            return False, "打标台账写入失败"
        return True, f"{item_id} 已打标为 {label}"

    def sync_builtin_labels(self) -> int:
        """按当前实测结果同步内置项打标，返回同步条数（不覆盖人工打标）"""
        from .gates import ALL_T0_ITEMS
        from .traits import list_traits
        count = 0
        for item_id in list_traits():
            if item_id in self._data["items"]:
                continue  # 保留人工实测打标结果
            desired_entry = self.entry(item_id)
            if item_id in ALL_T0_ITEMS:
                passed = self.t0_gates.is_passed(item_id)
                desired = LABEL_VERIFIED if passed else LABEL_EXPERIMENTAL
                evidence = self.t0_gates.status(item_id).get("evidence", "")
                rationale = (
                    "T0 实测达标，进入正式功能"
                    if passed else
                    "T0 实测未达标但机制可保留，归入实验性功能，默认关闭"
                )
            else:
                passed = False
                desired = LABEL_EXPERIMENTAL
                evidence = "实机体检：未命中启用判据（条件化优化）"
                rationale = "条件未达标但机制可保留，归入实验性功能，默认关闭"
            if desired_entry["label"] != desired or desired_entry["t0_passed"] != passed:
                items: dict[str, Any] = self._data["items"]
                items[item_id] = {
                    "label": desired,
                    "source": "builtin",
                    "evidence": evidence,
                    "rationale": rationale,
                    "measured": passed or item_id not in ALL_T0_ITEMS,
                    "t0_passed": passed,
                    "labeled_at": timestamp_iso(),
                }
                count += 1
        if count and not save_json(self.label_path, self._data):
            return 0
        return count

    def groups(self, item_ids: list[str] | None = None) -> dict[str, list[str]]:
        """按标签分组返回项 ID 列表"""
        if item_ids is None:
            from .traits import list_traits
            item_ids = list_traits()
        groups: dict[str, list[str]] = {k: [] for k in sorted(VALID_LABELS)}
        extra = set(self._data["items"]) - set(item_ids)
        for item_id in sorted(set(item_ids) | extra):
            groups[self.label(item_id)].append(item_id)
        return groups

    def summary(self, item_ids: list[str] | None = None) -> dict[str, Any]:
        """返回完整打标与实验性功能分组视图"""
        g = self.groups(item_ids)
        return {
            "default_closed": True,
            "policy": self._data["policy"],
            "groups": g,
            "experimental_features": g[LABEL_EXPERIMENTAL],
            "discarded_features": g[LABEL_DISCARDED],
            "unlabeled_features": g[LABEL_UNLABELED],
            "verified_features": g[LABEL_VERIFIED],
            "entries": {iid: self.entry(iid) for iid in sorted(
                set(item_ids or self.groups()["verified"]) | set(self._data["items"])
            )},
        }
