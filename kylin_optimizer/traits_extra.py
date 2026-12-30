"""
A11–A18 补充优化项（全网深度调研落地）
=====================================
依据 docs/深度调研报告（~/.workbuddy/deep_research/kylin-opt-items/report.md）：
- A11–A15：kernel.org 官方 sysctl 一手依据、可原值栈回滚的条件化调优项；
  不写死推荐数值，须经 T0 实测打标 + 显式合法 value 方可写入，默认 fail-closed。
- A16–A18：只读诊断提示项（manual_only=true），仅核对与解释，不写系统。

统一契约与 A1–A10 一致（七要素 + detect/apply/verify/rollback）；
由 traits.py 的 TRAIT_REGISTRY 注册，engine 通用调度，无需特殊分支。
"""
from __future__ import annotations

from typing import Any, ClassVar

from . import safeguards
from .traits import _apply_t0_blocked, _restore_files, _t0_blocked, _with_meta
from .utils import (
    read_file,
    read_sysctl,
    run_cmd,
    write_file,
    write_sysctl,
)

# 独立 sysctl.d 配置文件（每项一文件，便于单文件备份与回滚）
SYSCTL_A11_CONF = "/etc/sysctl.d/99-kylin-opt-vfs-cache.conf"
SYSCTL_A12_CONF = "/etc/sysctl.d/99-kylin-opt-compaction.conf"
SYSCTL_A13_CONF = "/etc/sysctl.d/99-kylin-opt-watermark.conf"
SYSCTL_A14_CONF = "/etc/sysctl.d/99-kylin-opt-mtu-probe.conf"
SYSCTL_A15_CONF = "/etc/sysctl.d/99-kylin-opt-epoll-watches.conf"

SYSCTL_CONF_MAP: dict[str, str] = {
    "A11": SYSCTL_A11_CONF,
    "A12": SYSCTL_A12_CONF,
    "A13": SYSCTL_A13_CONF,
    "A14": SYSCTL_A14_CONF,
    "A15": SYSCTL_A15_CONF,
}


class _SysctlTrait:
    """sysctl 条件化调优统一基类：读原值 → 显式合法值 → 写独立文件 → 可回滚"""

    id: str = ""
    title: str = ""
    description: str = ""
    source_ref: str = ""
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "official"
    threshold_label = "official"
    evidence_level = "L1"
    prerequisites: ClassVar[list[str]] = []
    verify_cmd: str = ""
    rollback_boundary = "完整"
    confirm_restart = False
    manual_only = False
    risk_level = "中"

    SYSCTL_KEY: str = ""
    CONF: str = ""
    MIN_VAL: int = 0
    MAX_VAL: int = 0
    # 诊断证据钩子（子类可覆写，返回 dict；含 evidence_ok 布尔）
    evidence: ClassVar[dict[str, Any]] = {}

    @classmethod
    def _evidence(cls) -> dict[str, Any]:
        return dict(cls.evidence)

    @classmethod
    def detect(cls) -> dict[str, Any]:
        blocked = _t0_blocked(cls.id)
        if blocked:
            return blocked
        current = read_sysctl(cls.SYSCTL_KEY)
        ev = cls._evidence()
        detail = _with_meta(cls.id, {
            "current_value": current,
            "sysctl_key": cls.SYSCTL_KEY,
            "verify_cmd": cls.verify_cmd,
            "evidence": ev,
            "reason": (
                "未观测到对应瓶颈证据，仅只读记录当前值；"
                "须 T0 实测核定后由用户显式传入合法目标值方可调整"
            ),
        }, cls.threshold_label, cls.evidence_level)
        return {"id": cls.id, "status": "disabled", "detail": detail}

    @classmethod
    def apply(cls, gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, value: int | str | None = None,
              **_kwargs: Any) -> dict[str, Any]:
        blocked = _apply_t0_blocked(cls.id)
        if blocked:
            return blocked
        before = read_sysctl(cls.SYSCTL_KEY)
        result: dict[str, Any] = {
            "id": cls.id, "success": False, "message": "", "actions": [],
            "before": {cls.SYSCTL_KEY: before}, "after": None,
        }
        # 不写死推荐值：必须显式提供合法 value，否则 fail-closed
        if value is None:
            result["message"] = (
                f"{cls.id} 不设默认推荐值；须经 T0 实测后显式传入合法 value "
                f"（范围 {cls.MIN_VAL}-{cls.MAX_VAL}）"
            )
            result["code"] = 3
            return result
        try:
            v = int(value)
        except (TypeError, ValueError):
            result["message"] = f"{cls.id} 非法整数值: {value}"
            result["code"] = 3
            return result
        if not cls.MIN_VAL <= v <= cls.MAX_VAL:
            result["message"] = (
                f"{cls.id} 目标值 {v} 超出官方合法范围 {cls.MIN_VAL}-{cls.MAX_VAL}"
            )
            result["code"] = 3
            return result
        # N1 条件赋值护栏：拒绝放宽管理员手改值（如 vfs_cache_pressure 严禁置 0）
        if safeguards.is_active("N1") and v == 0 and cls.MIN_VAL == 0 and cls.SYSCTL_KEY.endswith("vfs_cache_pressure"):
            result["message"] = "N1 拒绝：vfs_cache_pressure=0 会导致永不回收并触发 OOM"
            result["code"] = 3
            return result
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将设置 {cls.SYSCTL_KEY}={v}（原值 {before}）"
            return result
        if gate == "live":
            ok = write_sysctl(cls.SYSCTL_KEY, str(v))
            result["success"] = ok
            result["message"] = f"已临时设置 {cls.SYSCTL_KEY}={v}" if ok else "sysctl 写入失败"
            result["actions"].append({"type": "sysctl", "key": cls.SYSCTL_KEY, "to": str(v)})
        elif gate == "persist":
            content = f"# kylin-optimizer: {cls.id} (T0 verified)\n{cls.SYSCTL_KEY}={v}\n"
            if write_file(cls.CONF, content):
                run_cmd(["sysctl", "-p", cls.CONF], timeout=10)
                result["success"] = True
                result["message"] = f"已持久化 {cls.SYSCTL_KEY}={v}"
                result["actions"].append({"type": "write", "path": cls.CONF})
            else:
                result["message"] = "无法写入 sysctl 配置"
        else:
            result["success"] = True
            result["message"] = "monitor 模式无写入"
        if result["success"] and gate != "monitor":
            result["after"] = {cls.SYSCTL_KEY: str(v)}
        return result

    @classmethod
    def verify(cls, expected_value: str | None = None) -> dict[str, Any]:
        current = read_sysctl(cls.SYSCTL_KEY)
        target = expected_value
        ok = (target is not None and current == str(target))
        return {"id": cls.id, "compliant": ok,
                "detail": {"current_value": current, "expected": target,
                           "verify_cmd": cls.verify_cmd}}

    @classmethod
    def rollback(cls, manifest: dict[str, Any]) -> dict[str, Any]:
        res = _restore_files(manifest)
        if res["success"]:
            run_cmd(["sysctl", "--system"], timeout=15)
        return res


class _DiagnosticTrait:
    """只读诊断提示基类：仅核对与解释，apply 恒 no-op，不写系统"""

    id: str = ""
    title: str = ""
    description: str = ""
    source_ref: str = ""
    gates: ClassVar[list[str]] = ["monitor"]
    threshold = "official"
    threshold_label = "official"
    evidence_level = "L1"
    prerequisites: ClassVar[list[str]] = ["只读核对，无需前置改动"]
    verify_cmd: str = ""
    rollback_boundary = "完整"
    confirm_restart = False
    manual_only = True
    risk_level = "低"

    @classmethod
    def detect(cls) -> dict[str, Any]:
        detail = _with_meta(cls.id, cls._probe(), cls.threshold_label, cls.evidence_level)
        detail["reason"] = cls.description
        return {"id": cls.id, "status": "compliant", "detail": detail}

    @classmethod
    def _probe(cls) -> dict[str, Any]:
        return {}

    @classmethod
    def apply(cls, **_kwargs: Any) -> dict[str, Any]:
        return {"id": cls.id, "success": True, "message": f"{cls.id} 只读诊断项，不写系统",
                "actions": [], "before": None, "after": None}

    @classmethod
    def verify(cls, **_kwargs: Any) -> dict[str, Any]:
        return {"id": cls.id, "compliant": True,
                "detail": {"manual_only": True, "verify_cmd": cls.verify_cmd}}

    @classmethod
    def rollback(cls, manifest: dict[str, Any]) -> dict[str, Any]:
        return {"success": True, "message": f"{cls.id} 只读诊断项，无需回滚", "details": []}


# ============================================================
# A11｜目录项/inode 缓存回收倾向（vfs_cache_pressure）
# ============================================================
class TraitA11(_SysctlTrait):
    id = "A11"
    title = "目录项缓存回收倾向（vfs_cache_pressure）"
    description = "仅在 slab 中 dentry/inode 缓存占主导且观测到元数据回收抖动时适度下调 vm.vfs_cache_pressure（配合 *_denom）；严禁置 0（易触发 OOM），不写死推荐值。"
    source_ref = "L1 kernel.org docs/admin-guide/sysctl/vm.html"
    prerequisites: ClassVar[list[str]] = ["dentry/inode 回收成为可观测瓶颈", "T0 实测核定并显式传入合法值"]
    verify_cmd = "sysctl -n vm.vfs_cache_pressure"
    SYSCTL_KEY = "vm.vfs_cache_pressure"
    CONF = SYSCTL_A11_CONF
    MIN_VAL = 1
    MAX_VAL = 10000
    evidence_level = "L1"

    @classmethod
    def _evidence(cls) -> dict[str, Any]:
        denom = read_sysctl("vm.vfs_cache_pressure_denom")
        return {"vfs_cache_pressure_denom": denom,
                "note": "默认与 denom 相等为公平回收；严禁置 0"}


# ============================================================
# A12｜后台内存碎片整理激进度（compaction_proactiveness）
# ============================================================
class TraitA12(_SysctlTrait):
    id = "A12"
    title = "后台内存碎片整理（compaction_proactiveness）"
    description = "仅当 /proc/buddyinfo 证实高阶页碎片化且伴随 kcompactd 停顿时调整 vm.compaction_proactiveness；范围 [0,100] 默认 20，避开 0/100 极端；写非零值会立即触发一次整理。"
    source_ref = "L1 kernel.org docs/admin-guide/sysctl/vm.html"
    prerequisites: ClassVar[list[str]] = ["buddyinfo 高阶碎片化", "kcompactd/分配停顿可观测", "T0 实测核定"]
    verify_cmd = "sysctl -n vm.compaction_proactiveness"
    SYSCTL_KEY = "vm.compaction_proactiveness"
    CONF = SYSCTL_A12_CONF
    MIN_VAL = 1
    MAX_VAL = 99
    risk_level = "中"

    @classmethod
    def _evidence(cls) -> dict[str, Any]:
        code, out, _ = run_cmd(["cat", "/proc/buddyinfo"], timeout=5)
        return {"buddyinfo": out.strip()[:400] if code == 0 else "",
                "note": "范围 [0,100] 默认 20；写非零值立即触发整理，避开极端值"}


# ============================================================
# A13｜内存水位线间距（watermark_scale_factor）
# ============================================================
class TraitA13(_SysctlTrait):
    id = "A13"
    title = "内存水位线间距（watermark_scale_factor）"
    description = "以 1/10000 内存为单位调整水位线间距，提早唤醒 kswapd 回收以避免同步脏页写回与内存回收叠加；麒麟官网金融案例佐证该方向；不得写死数值。"
    source_ref = "L1 kernel.org sysctl/vm.html + L1 麒麟官网金融案例（水位线提早回收）"
    prerequisites: ClassVar[list[str]] = ["allocstall/kswapd 回收滞后可观测", "T0 实测核定"]
    verify_cmd = "sysctl -n vm.watermark_scale_factor"
    SYSCTL_KEY = "vm.watermark_scale_factor"
    CONF = SYSCTL_A13_CONF
    MIN_VAL = 1
    MAX_VAL = 3000
    risk_level = "中"


# ============================================================
# A14｜路径 MTU 探测（tcp_mtu_probing）
# ============================================================
class TraitA14(_SysctlTrait):
    id = "A14"
    title = "路径 MTU 探测（tcp_mtu_probing）"
    description = "0/1/2 三值；仅当观测到 ICMP 被屏蔽导致的 PMTU 黑洞/VPN 卡死时启用探测；须先读当前值，不写死默认值。"
    source_ref = "L1 kernel.org docs/networking/ip-sysctl.html"
    prerequisites: ClassVar[list[str]] = ["PMTU 黑洞可观测", "T0 实测核定"]
    verify_cmd = "sysctl -n net.ipv4.tcp_mtu_probing"
    SYSCTL_KEY = "net.ipv4.tcp_mtu_probing"
    CONF = SYSCTL_A14_CONF
    MIN_VAL = 0
    MAX_VAL = 2
    risk_level = "低"


# ============================================================
# A15｜epoll 监听上限（fs.epoll.max_user_watches）
# ============================================================
class TraitA15(_SysctlTrait):
    id = "A15"
    title = "epoll 监听上限（fs.epoll.max_user_watches）"
    description = "仅当文件管理器/IDE 报 watch 耗尽时按原值估算上浮；不是社区流传的 fs.inotify.max_user_watches 魔法数，不写死 524288。"
    source_ref = "L1 kernel.org docs/admin-guide/sysctl/fs.html"
    prerequisites: ClassVar[list[str]] = ["watch 耗尽报错可观测", "T0 实测核定"]
    verify_cmd = "sysctl -n fs.epoll.max_user_watches"
    SYSCTL_KEY = "fs.epoll.max_user_watches"
    CONF = SYSCTL_A15_CONF
    MIN_VAL = 1
    MAX_VAL = 100000000
    risk_level = "低"


# ============================================================
# A16｜文件描述符与线程上限核对（只读诊断）
# ============================================================
class TraitA16(_DiagnosticTrait):
    id = "A16"
    title = "文件描述符与线程上限核对"
    description = "只读核对 fs.file-max、kernel.threads-max 与当前占用；仅当内核日志报 VFS file-max limit reached 或 fork 失败时，按原值上浮，不自动修改。"
    source_ref = "L1 kernel.org sysctl/fs.html + sysctl/kernel.html"
    verify_cmd = "sysctl -n fs.file-max"

    @classmethod
    def _probe(cls) -> dict[str, Any]:
        code, out, _ = run_cmd(["cat", "/proc/sys/fs/file-nr"], timeout=5)
        return {
            "fs.file-max": read_sysctl("fs.file-max"),
            "kernel.threads-max": read_sysctl("kernel.threads-max"),
            "file-nr": out.strip() if code == 0 else "",
            "verify_cmd": "sysctl -n fs.file-max",
        }


# ============================================================
# A17｜透明大页模式核对（只读诊断）
# ============================================================
class TraitA17(_DiagnosticTrait):
    id = "A17"
    title = "透明大页（THP）模式核对"
    description = "只读核对透明大页是否为 madvise；always 模式下后台整理可能引发周期性 CPU 尖刺；改全局 THP 需 T0 实测与显式确认，工具不自动改写。"
    source_ref = "L1 Arch Wiki Improving performance（THP madvise）"
    verify_cmd = "cat /sys/kernel/mm/transparent_hugepage/enabled"

    @classmethod
    def _probe(cls) -> dict[str, Any]:
        enabled = read_file("/sys/kernel/mm/transparent_hugepage/enabled").strip()
        defrag = read_file("/sys/kernel/mm/transparent_hugepage/defrag").strip()
        return {"enabled": enabled, "defrag": defrag,
                "verify_cmd": "cat /sys/kernel/mm/transparent_hugepage/enabled"}


# ============================================================
# A18｜关机等待超时核对（只读诊断）
# ============================================================
class TraitA18(_DiagnosticTrait):
    id = "A18"
    title = "关机等待超时核对"
    description = "只读核对 systemd DefaultTimeoutStopSec；注销/关机约 15 秒等待常源于会话管理器等待某进程退出；改全局超时需按单元覆盖并留痕，工具不自动修改。"
    source_ref = "L1 freedesktop systemd-system.conf(5) + L1 麒麟官网关机等待说明"
    verify_cmd = "systemctl show -p DefaultTimeoutStopSec"

    @classmethod
    def _probe(cls) -> dict[str, Any]:
        code, out, _ = run_cmd(["systemctl", "show", "-p", "DefaultTimeoutStopSec"], timeout=5)
        return {"DefaultTimeoutStopSec": out.strip() if code == 0 else "unknown",
                "verify_cmd": "systemctl show -p DefaultTimeoutStopSec"}


TRAIT_EXTRA_REGISTRY: dict[str, Any] = {
    "A11": TraitA11, "A12": TraitA12, "A13": TraitA13, "A14": TraitA14, "A15": TraitA15,
    "A16": TraitA16, "A17": TraitA17, "A18": TraitA18,
}
