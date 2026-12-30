"""
T0 门控管理模块
===============
任务书 §0 / §8.1 / §8.2 G0：凡标【仍待核】的数值、配置键、编号与软件源可用性，
必须在 T0 以目标机实测或官方站复核后方可落定，不得写入默认配置；
T0 未通过项默认 disabled + fail-closed。

门控状态不随工具默认配置写入「示例值」，仅记录实测通过与否及证据引用。
"""
from __future__ import annotations

import os
from typing import Any

from .utils import load_json, save_json

# 任务书 §8.1 中 16 项【仍待核】与 A 档优化项的对应关系
T0_GATE_MAP: dict[str, dict[str, str]] = {
    "A1": {"refs": "#15 #16", "topic": "ukui-kwinrc 实际节名与 FAQ_9080 正文命令"},
    "A2": {"refs": "#16", "topic": "faq_13312.md 逐字核对与 500M/250M/1G 示例值核定"},
    "A3": {"refs": "#17", "topic": "FAQ_9080 命令行隐藏正文命令"},
    "A4": {"refs": "#18", "topic": "桌面版 org.ukui.screensaver 键与 dconf 锁状态"},
    "A5": {"refs": "#19", "topic": "V10 fstrim.timer 默认启用状态与真实 unit 内容"},
    "A7": {"refs": "#19 #20", "topic": "zram-generator 软件源收录与各架构压缩/CPU 开销"},
    "A8": {"refs": "#19", "topic": "earlyoom 软件源收录与 /etc/default/earlyoom"},
    "A9": {"refs": "#8", "topic": "脏页写回 3×60s 采样基线与 UKUI 实测基线"},
    "A10": {"refs": "#9", "topic": "目标机 CONFIG_IOSCHED_BFQ 与逐设备调度器"},
    "A11": {"refs": "kernel.org/sysctl/vm", "topic": "dentry/inode 回收瓶颈与 vfs_cache_pressure 实测值"},
    "A12": {"refs": "kernel.org/sysctl/vm", "topic": "buddyinfo 高阶碎片化与 compaction_proactiveness 实测值"},
    "A13": {"refs": "kernel.org/sysctl/vm", "topic": "allocstall/kswapd 回收滞后与 watermark_scale_factor 实测值"},
    "A14": {"refs": "kernel.org/ip-sysctl", "topic": "PMTU 黑洞可观测性与 tcp_mtu_probing 实测"},
    "A15": {"refs": "kernel.org/sysctl/fs", "topic": "watch 耗尽报错与 fs.epoll.max_user_watches 实测"},
    "A16": {"refs": "kernel.org/sysctl/fs+kernel", "topic": "file-max / threads-max 上限与当前占用核对"},
    "A17": {"refs": "Arch Wiki/Improving_performance", "topic": "THP enabled/defrag 当前模式核对"},
    "A18": {"refs": "freedesktop/systemd-system.conf", "topic": "DefaultTimeoutStopSec 与关机等待归因"},
}

ALL_T0_ITEMS: list[str] = sorted(T0_GATE_MAP.keys())


class T0GateManager:
    """T0 实测门控管理器（默认全部未通过 → disabled + fail-closed）"""

    def __init__(self, config_dir: str | None = None):
        if config_dir is None:
            config_dir = (
                os.environ.get("KYLIN_OPT_CONFIG_DIR")
                or os.path.expanduser("~/.config/kylin-optimizer")
            )
        self.config_dir = config_dir
        self.gate_path = os.path.join(config_dir, "t0-gates.json")
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        data = load_json(self.gate_path)
        if not isinstance(data, dict):
            return {"version": "1.0", "gates": {}}
        gates = data.get("gates")
        if not isinstance(gates, dict):
            data["gates"] = {}
        return data

    def _env_passed(self) -> set:
        """受控测试/现场核验临时放行（不写入默认配置）"""
        raw = os.environ.get("KYLIN_OPT_T0_PASSED", "")
        return {x.strip() for x in raw.split(",") if x.strip()}

    def is_passed(self, item_id: str) -> bool:
        """判断某项 T0 门控是否通过（默认 False）"""
        if item_id not in T0_GATE_MAP:
            return True
        if item_id in self._env_passed():
            return True
        gates = self._data.get("gates", {})
        entry = gates.get(item_id, {})
        return bool(isinstance(entry, dict) and entry.get("passed"))

    def reason(self, item_id: str) -> str:
        """返回未通过门控的 fail-closed 说明"""
        info = T0_GATE_MAP.get(item_id, {})
        return (
            f"T0 门控未通过（§8.1 {info.get('refs', '')}："
            f"{info.get('topic', '')}），默认 disabled＋fail-closed"
        )

    def status(self, item_id: str) -> dict[str, Any]:
        """返回门控状态明细，供 check/diff 输出"""
        info = T0_GATE_MAP.get(item_id, {})
        gates = self._data.get("gates", {})
        entry = gates.get(item_id, {}) if isinstance(gates.get(item_id), dict) else {}
        return {
            "item_id": item_id,
            "t0_required": item_id in T0_GATE_MAP,
            "t0_passed": self.is_passed(item_id),
            "t0_refs": info.get("refs", ""),
            "t0_topic": info.get("topic", ""),
            "evidence": entry.get("evidence", ""),
            "verified_at": entry.get("verified_at", ""),
            "no_pending_values_in_defaults": True,
        }

    def set_passed(self, item_id: str, evidence: str = "") -> bool:
        """T0 实测通过后登记门控状态（须附证据引用）"""
        if item_id not in T0_GATE_MAP:
            return False
        if not evidence.strip():
            return False
        from .utils import timestamp_iso
        gates = self._data.setdefault("gates", {})
        gates[item_id] = {
            "passed": True,
            "evidence": evidence.strip(),
            "verified_at": timestamp_iso(),
        }
        return save_json(self.gate_path, self._data)

    def all_status(self) -> dict[str, dict[str, Any]]:
        """返回全部项的门控状态"""
        return {item_id: self.status(item_id) for item_id in ALL_T0_ITEMS}
