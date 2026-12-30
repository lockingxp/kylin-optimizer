"""
A 档可自动化优化项定义（统一七要素 + 统一 trait 契约）
=====================================================
统一字段：id / title / source_ref(含 L1-L4) / gates / threshold /
prerequisites / detect() / apply() / verify() / verify_cmd / rollback() /
rollback_boundary / confirm_restart / manual_only / risk_level /
threshold_label / evidence_level / t0_gate

【仍待核】项默认 disabled＋fail-closed（由 gates.T0GateManager 统一门控）；
C 档与 B 档 manual_only=true。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any, ClassVar

from . import safeguards
from .gates import T0GateManager
from .labels import FeatureLabelManager
from .utils import (
    file_exists,
    get_available_memory_kb,
    get_block_devices,
    get_device_discard_info,
    get_device_rotational,
    get_device_scheduler,
    get_device_schedulers,
    get_disk_usage,
    get_mounts_for_device,
    get_paging_rate_kb_per_s,
    get_session_type,
    get_total_memory_bytes,
    get_zswap_enabled,
    has_command,
    is_service_active,
    is_service_enabled,
    journal_disk_usage,
    kernel_config_enabled,
    parse_journal_disk_usage_bytes,
    parse_size_to_bytes,
    read_file,
    read_file_lines,
    read_key_from_file,
    read_proc_meminfo,
    read_proc_swaps,
    read_sysctl,
    run_cmd,
    write_file,
    write_sysctl,
    write_sysfs,
)

# 输出模板统一标签与「知识库示例值」声明
KB_EXAMPLE_NOTICE = "知识库示例值（容量示例，非推荐配置）：500M/250M/1G，不得写死为默认配置"

SYSCTL_SWAPPINESS_CONF = "/etc/sysctl.d/99-kylin-opt-swappiness.conf"
SYSCTL_DIRTY_CONF = "/etc/sysctl.d/99-kylin-opt-dirty.conf"


# ============================================================
# 公共辅助
# ============================================================
def _t0_gate(item_id: str) -> dict[str, Any]:
    """返回 T0 门控状态（默认未通过）"""
    return T0GateManager().status(item_id)


def _label_mgr() -> FeatureLabelManager:
    """返回实测打标管理器"""
    return FeatureLabelManager()


def _t0_blocked(item_id: str) -> dict[str, Any] | None:
    """若 T0 门控未通过或实测打标为默认关闭态，返回 disabled/fail-closed 结果"""
    gate = _t0_gate(item_id)
    label_reason = _label_mgr().blocked_reason(item_id)
    t0_failed = gate["t0_required"] and not gate["t0_passed"]
    if t0_failed or label_reason:
        trait = TRAIT_REGISTRY.get(item_id)
        reasons = []
        if t0_failed:
            reasons.append(T0GateManager().reason(item_id))
        if label_reason:
            reasons.append(label_reason)
        return {
            "id": item_id,
            "status": "disabled",
            "detail": {
                "reason": "；".join(reasons),
                "t0_gate": gate,
                "feature_label": _label_mgr().label(item_id),
                "threshold_label": getattr(trait, "threshold_label", "engineering"),
                "evidence_level": getattr(trait, "evidence_level", "L4"),
            },
        }
    return None


def _apply_t0_blocked(item_id: str) -> dict[str, Any] | None:
    gate = _t0_gate(item_id)
    label_reason = _label_mgr().blocked_reason(item_id)
    if (gate["t0_required"] and not gate["t0_passed"]) or label_reason:
        return {
            "id": item_id,
            "success": False,
            "code": 3,
            "message": label_reason or T0GateManager().reason(item_id),
            "actions": [],
        }
    return None


def _with_meta(item_id: str, detail: dict[str, Any], threshold_label: str,
               evidence_level: str) -> dict[str, Any]:
    """向 detect detail 注入依据分级与阈值标签（§2.3 输出模板）"""
    detail.setdefault("threshold_label", threshold_label)
    detail.setdefault("evidence_level", evidence_level)
    detail.setdefault("t0_gate", _t0_gate(item_id))
    return detail


def _restore_files(manifest: dict[str, Any],
                   post_cmds: list[list[str]] | None = None) -> dict[str, Any]:
    """按备份清单逐文件还原并校验 SHA256"""
    result: dict[str, Any] = {
        "success": False, "message": "", "details": []
    }
    all_ok = True
    for target in manifest.get("targets", []):
        backup_path = target.get("backup_path", "")
        original_path = target.get("path", "")
        if backup_path and file_exists(backup_path) and original_path:
            try:
                shutil.copy2(backup_path, original_path)
                if sha256_file(original_path) == target.get("backup_sha256", ""):
                    result["details"].append(f"已还原并校验 SHA256: {original_path}")
                else:
                    all_ok = False
                    result["details"].append(f"还原后 SHA256 不一致: {original_path}")
            except OSError as e:
                all_ok = False
                result["details"].append(f"还原失败: {original_path} -> {e}")
    for cmd in post_cmds or []:
        code, _, err = run_cmd(cmd, timeout=15)
        result["details"].append(
            f"{'成功' if code == 0 else '失败'}: {' '.join(cmd)} {err}".strip()
        )
    result["success"] = all_ok
    result["message"] = "还原完成" if all_ok else "还原完整性校验失败"
    return result


def sha256_file(path: str) -> str:
    """局部便捷封装（避免循环导入干扰）"""
    from .utils import sha256_file as _sha256_file
    return _sha256_file(path)


def _restart_action(service: str, manual_hint: str,
                    confirm_restart: bool) -> list[dict[str, Any]]:
    """服务中断动作：仅输出手动指引，倒计时确认由引擎统一接线"""
    return [{
        "type": "restart_service",
        "service": service,
        "manual": manual_hint,
        "confirm_restart_required": confirm_restart,
    }]


# ============================================================
# A1｜ukui-kwin-x11 高 CPU／拖动窗口卡顿修复
# ============================================================
class TraitA1:
    id = "A1"
    title = "ukui-kwin-x11 高 CPU／拖动窗口卡顿修复"
    description = "针对 UKUI 合成器高 CPU 与拖动窗口卡顿，按官方 FAQ 与知识库镜像修正 ukui-kwinrc 配置；需 --confirm-restart 倒计时重启显示服务，属可回滚修复。"
    source_ref = "L3 镜像 faq_10413.md/faq_7231.md + 19-ukui-kwin-x11占用高.pdf（机制无官方说明）"
    gates: ClassVar[list[str]] = ["monitor", "persist"]  # §2.2：live 不适用，禁止把持久写盘伪装成 live
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L3"
    prerequisites: ClassVar[list[str]] = ["X11 会话", "ukui-kwin 进程运行中", "T0 核定实际节名"]
    verify_cmd = "grep -nE '^\\[|OpenGLIsUnsafe' ~/.config/ukui-kwinrc /etc/xdg/ukui-kwinrc"
    rollback_boundary = "完整"
    confirm_restart = True
    manual_only = False
    risk_level = "中"

    CONFIG_PATHS: ClassVar[list[str]] = [os.path.expanduser("~/.config/ukui-kwinrc"), "/etc/xdg/ukui-kwinrc"]

    @staticmethod
    def _locate() -> dict[str, Any]:
        """按实际键所在节定位，不硬编码 [Compositing]"""
        info: dict[str, Any] = {"path": "", "section": "", "line": -1, "value": None}
        for cfg in TraitA1.CONFIG_PATHS:
            if not file_exists(cfg):
                continue
            section = ""
            for i, line in enumerate(read_file_lines(cfg)):
                stripped = line.strip()
                if stripped.startswith("[") and stripped.endswith("]"):
                    section = stripped[1:-1]
                if "OpenGLIsUnsafe" in stripped and "=" in stripped:
                    info = {
                        "path": cfg,
                        "section": section,
                        "line": i + 1,
                        "value": stripped.split("=", 1)[1].strip(),
                    }
                    return info
            if not info["path"]:
                info["path"] = cfg
        return info

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A1")
        if blocked:
            return blocked
        result: dict[str, Any] = {"id": "A1", "status": "disabled", "detail": {}}
        session_type = get_session_type()
        loc = TraitA1._locate()
        detail = _with_meta("A1", {
            "session_type": session_type,
            "config_file": loc["path"],
            "actual_section": loc["section"],
            "current_value": loc["value"],
            "line_number": loc["line"] if loc["line"] >= 0 else None,
            "reproduce_hint": (
                "打开「计算机」→ 终端 top 边拖窗边观察；拖窗持续 >80%＋卡顿"
                "（>80% 为非官方工程阈值，机制无官方说明，界面禁解释）"
            ),
        }, "engineering", "L3")
        result["detail"] = detail

        if session_type != "x11":
            detail["reason"] = "非 X11 会话，不适用"
        elif not loc["path"]:
            detail["reason"] = "未找到 ukui-kwinrc 配置文件"
        elif loc["value"] == "true":
            result["status"] = "compliant"
            detail["reason"] = "OpenGLIsUnsafe 已为 true"
        else:
            result["status"] = "actionable"
            detail["reason"] = "OpenGLIsUnsafe 非 true，可按 T0 核定节名改为 true"
            detail["recommended_value"] = "true"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A1", "success": False, "message": "", "actions": [],
            "before": None, "after": None,
        }
        if blocked := _apply_t0_blocked("A1"):
            return blocked
        if gate != "persist":
            result["message"] = f"闸门 {gate} 不适用于 A1（等价 monitor+diff，禁止伪装 live）"
            return result

        loc = TraitA1._locate()
        config_path = loc["path"]
        if not config_path:
            result["message"] = "未找到 ukui-kwinrc 配置文件"
            return result
        result["before"] = {"path": config_path, "OpenGLIsUnsafe": loc["value"],
                            "section": loc["section"]}
        if dry_run:
            result["success"] = True
            result["message"] = "DRY-RUN: 将修改 " + config_path
            return result

        lines = read_file_lines(config_path)
        new_lines: list[str] = []
        found = False
        for line in lines:
            if "OpenGLIsUnsafe" in line and "=" in line:
                new_lines.append("OpenGLIsUnsafe=true")
                found = True
            else:
                new_lines.append(line)
        if not found:
            # 按 detect 定位的实际节名插入，不硬编码
            section = loc["section"] or "Compositing"
            idx = -1
            for i, line in enumerate(new_lines):
                if line.strip() == f"[{section}]":
                    idx = i
                    break
            if idx >= 0:
                new_lines.insert(idx + 1, "OpenGLIsUnsafe=true")
            else:
                new_lines.extend(["", f"[{section}]", "OpenGLIsUnsafe=true"])

        if not write_file(config_path, "\n".join(new_lines) + "\n"):
            result["message"] = "无法写入配置文件"
            return result
        result["success"] = True
        result["message"] = "已设置 OpenGLIsUnsafe=true（按实际节定位）"
        result["after"] = {"path": config_path, "OpenGLIsUnsafe": "true",
                           "section": loc["section"] or "Compositing"}
        result["actions"].append({
            "type": "modify", "path": config_path, "key": "OpenGLIsUnsafe", "to": "true",
            "threshold_label": "engineering",
        })
        result["actions"].extend(_restart_action(
            "lightdm", "需要重启 lightdm 服务生效，请保存工作后手动执行: systemctl restart lightdm",
            confirm_restart,
        ))
        return result

    @staticmethod
    def verify() -> dict[str, Any]:
        loc = TraitA1._locate()
        return {
            "id": "A1",
            "compliant": loc["value"] == "true",
            "detail": {"current_value": loc["value"], "actual_section": loc["section"],
                       "verify_cmd": TraitA1.verify_cmd},
        }

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        return _restore_files(manifest)


# ============================================================
# A2｜journald 日志限额（不写死知识库示例值，按 df -h 核定）
# ============================================================
class TraitA2:
    id = "A2"
    title = "journald 日志限额"
    description = "限制 systemd-journald 日志磁盘占用以防 /var/log 膨胀；知识库示例值 500M/250M/1G 仅作容量示例，不写死为默认配置，须 T0 核定。"
    source_ref = "L3 镜像 faq_13312.md（示例值未独立复核）+ L2 journald.conf(5)"
    gates: ClassVar[list[str]] = ["monitor", "persist"]
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L3"
    prerequisites: ClassVar[list[str]] = ["systemd 系统", "T0 核定日志限额", "df -h 核定磁盘容量"]
    verify_cmd = "grep -nE 'SystemMaxUse|RuntimeMaxUse|SystemKeepFree|RuntimeKeepFree' /etc/systemd/journald.conf"
    rollback_boundary = "部分"
    confirm_restart = True
    manual_only = False
    risk_level = "中"
    CONF = "/etc/systemd/journald.conf"
    KEYS: ClassVar[list[str]] = ["SystemMaxUse", "RuntimeMaxUse", "SystemKeepFree", "RuntimeKeepFree"]
    KB_EXAMPLE_NOTICE = KB_EXAMPLE_NOTICE

    @staticmethod
    def _compute_limits_by_df() -> dict[str, str]:
        """按 df -h 核定容量，按工程比例推导，不写死示例值"""
        disk = get_disk_usage("/var/log") or get_disk_usage("/")
        size_str = disk.get("size", "")
        total = parse_size_to_bytes(size_str)
        if total <= 0:
            return {}
        # 工程比例（非官方数值）：上限 5%/2%，保留 10%/10%；待 T0 核定
        return {
            "SystemMaxUse": f"{max(1, int(total * 0.05 / (1024 ** 2)))}M",
            "RuntimeMaxUse": f"{max(1, int(total * 0.02 / (1024 ** 2)))}M",
            "SystemKeepFree": f"{max(1, int(total * 0.10 / (1024 ** 2)))}M",
            "RuntimeKeepFree": f"{max(1, int(total * 0.10 / (1024 ** 2)))}M",
        }

    @staticmethod
    def _read_keys() -> dict[str, str]:
        current: dict[str, str] = {}
        if file_exists(TraitA2.CONF):
            for key in TraitA2.KEYS:
                val = read_key_from_file(TraitA2.CONF, key, "Journal")
                if val:
                    current[key] = val
        return current

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A2")
        if blocked:
            return blocked
        usage = journal_disk_usage()
        usage_bytes = parse_journal_disk_usage_bytes(usage)
        disk = get_disk_usage("/var/log") or get_disk_usage("/")
        use_pct = float(disk.get("use_percent", "0%").rstrip("%") or 0) if disk else 0.0
        gb = 1024 ** 3
        hit = usage_bytes >= gb or (disk and (100.0 - use_pct) < 10.0)
        detail = _with_meta("A2", {
            "disk_usage": usage,
            "disk_usage_bytes": usage_bytes,
            "disk": disk,
            "current_values": TraitA2._read_keys(),
            "kb_example_notice": KB_EXAMPLE_NOTICE,
            "kb_example_values_not_used": {"SystemMaxUse": "500M", "RuntimeMaxUse": "250M",
                                           "SystemKeepFree": "1G", "RuntimeKeepFree": "1G"},
            "derived_limits_by_df": TraitA2._compute_limits_by_df(),
            "hit": hit,
            "reason": "日志 ≥1GB 或可用磁盘 <10%（工程阈值，非官方数值）" if hit
                      else "未达到日志限额触发阈值",
        }, "engineering", "L3")
        return {"id": "A2", "status": "actionable" if hit else "compliant", "detail": detail}

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, values: dict[str, str] | None = None,
              rotate: bool = False, vacuum_size: str = "",
              user_confirmed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A2", "success": False, "message": "", "actions": [],
            "before": None, "after": None,
        }
        if blocked := _apply_t0_blocked("A2"):
            return blocked
        if gate != "persist":
            result["message"] = f"闸门 {gate} 不适用于 A2（等价 monitor+diff，禁止伪装 live）"
            return result
        if not file_exists(TraitA2.CONF):
            result["message"] = "journald.conf 不存在"
            return result

        # 不可逆动作二次确认护栏：--vacuum-* 仅作用 archived，须先 --rotate + 用户确认
        if vacuum_size or rotate:
            if not user_confirmed:
                result["message"] = "不可逆动作须用户二次确认：--rotate 后 --vacuum-* 仅作用 archived 日志，不可经 rollback 恢复"
                result["code"] = 8
                return result
            if vacuum_size and not rotate:
                result["message"] = "--vacuum-* 前必须先执行 --rotate（仅作用 archived 日志）"
                return result
        result["before"] = {"path": TraitA2.CONF, "values": TraitA2._read_keys()}

        if dry_run:
            result["success"] = True
            result["message"] = "DRY-RUN: 将按 df -h 核定写入 [Journal] 三键"
            return result

        # 核定写入值：显式 values > df -h 推导；绝不写死 500M/250M/1G
        keys_set = dict(values) if values else TraitA2._compute_limits_by_df()
        if not keys_set:
            result["message"] = "df -h 无法核定容量且未给定 T0 核定值，拒绝写入（fail-closed）"
            return result
        unknown = set(keys_set) - set(TraitA2.KEYS)
        if unknown:
            result["message"] = f"非法 journald 配置键: {sorted(unknown)}"
            return result

        lines = read_file_lines(TraitA2.CONF)
        new_lines: list[str] = []
        in_journal = False
        for line in lines:
            stripped = line.strip()
            if stripped == "[Journal]":
                in_journal = True
                new_lines.append(line)
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                in_journal = False
                new_lines.append(line)
                continue
            if in_journal and "=" in stripped:
                key = stripped.split("=", 1)[0].strip()
                if key in keys_set:
                    new_lines.append(f"{key}={keys_set.pop(key)}")
                    continue
            new_lines.append(line)
        if keys_set:
            if not in_journal:
                new_lines.extend(["", "[Journal]"])
            for k, v in keys_set.items():
                new_lines.append(f"{k}={v}")

        if not write_file(TraitA2.CONF, "\n".join(new_lines) + "\n"):
            result["message"] = "无法写入 journald.conf"
            return result

        if rotate:
            code, _, err = run_cmd(["journalctl", "--rotate"], timeout=30)
            result["actions"].append({
                "type": "rotate", "success": code == 0, "detail": err,
                "notice": "rotate 后 archived 日志可被 vacuum 清除（不可逆）",
            })
        if vacuum_size:
            code, _, err = run_cmd(["journalctl", f"--vacuum-size={vacuum_size}"], timeout=60)
            result["actions"].append({
                "type": "vacuum_archived", "only_archived": True,
                "irreversible": True, "success": code == 0, "detail": err,
            })

        result["success"] = True
        result["message"] = "已按 df -h 核定写入 journald 日志限额（未使用知识库示例值）"
        result["after"] = {"path": TraitA2.CONF, "values": TraitA2._read_keys()}
        result["actions"].append({
            "type": "modify", "path": TraitA2.CONF,
            "kb_example_notice": KB_EXAMPLE_NOTICE,
            "threshold_label": "engineering",
        })
        result["actions"].extend(_restart_action(
            "systemd-journald", "需要重启 journald 服务生效: systemctl restart systemd-journald",
            confirm_restart,
        ))
        return result

    @staticmethod
    def verify() -> dict[str, Any]:
        current = TraitA2._read_keys()
        return {
            "id": "A2",
            "compliant": all(k in current for k in TraitA2.KEYS),
            "detail": {"current_values": current, "verify_cmd": TraitA2.verify_cmd,
                       "kb_example_notice": KB_EXAMPLE_NOTICE},
        }

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        return _restore_files(manifest)


# ============================================================
# A3｜任务栏隐藏／恢复（悬停自动隐藏，正反双动作）
# ============================================================
class TraitA3:
    id = "A3"
    title = "任务栏隐藏／恢复（悬停自动隐藏）"
    description = "按 UKUI 面板机制设置任务栏悬停自动隐藏或恢复，通过 ukui-panel 配置实现；不替换桌面组件，重启面板须倒计时确认。"
    source_ref = "L2 ukui-panel.md + L3 镜像 faq_6990.md"
    gates: ClassVar[list[str]] = ["monitor", "persist"]
    threshold = "official"
    threshold_label = "official"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["UKUI 桌面", "ukui-panel 运行中", "lockPanel=false", "T0 核定 FAQ_9080"]
    verify_cmd = "grep -nE '^\\[|hidable|lockPanel' ~/.config/ukui/panel.conf"
    rollback_boundary = "完整"
    confirm_restart = True
    manual_only = False
    risk_level = "低"
    CONF = os.path.expanduser("~/.config/ukui/panel.conf")
    BUG_VERSION = "3.0.1-28"
    FIX_VERSION = "3.1.0-31update5+"

    @staticmethod
    def _panel_version() -> str:
        code, out, _ = run_cmd(
            ["dpkg-query", "-W", "-f=${Version}", "ukui-panel"], timeout=10
        )
        return out.strip() if code == 0 else ""

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A3")
        if blocked:
            return blocked
        result: dict[str, Any] = {"id": "A3", "status": "disabled", "detail": {}}
        if not file_exists(TraitA3.CONF):
            return {"id": "A3", "status": "disabled",
                    "detail": _with_meta("A3", {"reason": "panel.conf 不存在"}, "official", "L2")}
        hidable = read_key_from_file(TraitA3.CONF, "hidable", "config")
        lock_panel = read_key_from_file(TraitA3.CONF, "lockPanel", "config")
        version = TraitA3._panel_version()
        detail = _with_meta("A3", {
            "hidable": hidable,
            "lockPanel": lock_panel,
            "panel_version": version,
        }, "official", "L2")
        result["detail"] = detail

        if lock_panel == "true":
            detail["reason"] = "lockPanel=true，须先在任务栏右键菜单解锁，否则改了不生效"
        elif version == TraitA3.BUG_VERSION:
            detail["reason"] = (
                f"命中 ukui-panel {TraitA3.BUG_VERSION} 版本 bug，"
                f"须升级至 {TraitA3.FIX_VERSION}（禁止自动升级组件）"
            )
        else:
            result["status"] = "actionable"
            target = "false" if hidable in ("true", "1") else "true"
            detail["recommended_action"] = "restore" if target == "false" else "hide"
            detail["target_value"] = target
            detail["reason"] = f"可切换 hidable: {hidable} → {target}（正反双动作）"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, target_value: str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A3", "success": False, "message": "", "actions": [],
            "before": None, "after": None,
        }
        if blocked := _apply_t0_blocked("A3"):
            return blocked
        if gate != "persist":
            result["message"] = f"闸门 {gate} 不适用于 A3（等价 monitor+diff，禁止伪装 live）"
            return result
        if not file_exists(TraitA3.CONF):
            result["message"] = "panel.conf 不存在"
            return result
        if read_key_from_file(TraitA3.CONF, "lockPanel", "config") == "true":
            result["message"] = "lockPanel=true 前置拦截：请先解锁任务栏，避免改了不生效"
            return result
        if target_value is None:
            current = read_key_from_file(TraitA3.CONF, "hidable", "config")
            target_value = "false" if current in ("true", "1") else "true"
        if target_value not in ("true", "false"):
            result["message"] = "target_value 仅允许 true/false（正反双动作）"
            return result
        result["before"] = {"path": TraitA3.CONF,
                            "hidable": read_key_from_file(TraitA3.CONF, "hidable", "config")}
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将设置 hidable={target_value}"
            return result

        lines = read_file_lines(TraitA3.CONF)
        new_lines: list[str] = []
        found = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("hidable") and "=" in stripped:
                new_lines.append(f"hidable={target_value}")
                found = True
            else:
                new_lines.append(line)
        if not found:
            new_lines.append(f"hidable={target_value}")
        if not write_file(TraitA3.CONF, "\n".join(new_lines) + "\n"):
            result["message"] = "无法写入 panel.conf"
            return result
        result["success"] = True
        result["message"] = f"已设置 hidable={target_value}"
        result["after"] = {"path": TraitA3.CONF, "hidable": target_value}
        result["actions"].append({"type": "modify", "path": TraitA3.CONF,
                                  "key": "hidable", "to": target_value})
        result["actions"].append({
            "type": "restart_process", "process": "ukui-panel",
            "manual": "需要重启 ukui-panel: pkill -x ukui-panel（保存工作后手动执行）",
            "confirm_restart_required": confirm_restart,
        })
        return result

    @staticmethod
    def verify(expected_value: str | None = None) -> dict[str, Any]:
        val = read_key_from_file(TraitA3.CONF, "hidable", "config") if file_exists(TraitA3.CONF) else None
        return {
            "id": "A3",
            "compliant": (val is not None) and (expected_value is None or val == expected_value),
            "detail": {"hidable": val, "expected": expected_value,
                       "verify_cmd": TraitA3.verify_cmd},
        }

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        return _restore_files(manifest)


# ============================================================
# A4｜空闲自动注销／锁屏用户级开关（含 dconf 锁只读检测与安全二次确认）
# ============================================================
class TraitA4:
    id = "A4"
    title = "空闲自动注销／锁屏用户级开关"
    description = "在用户级 dconf/gsettings 中开关空闲自动注销与锁屏；桌面版键名与 dconf 锁状态【仍待核·T0】，须先探测登记再应用。"
    source_ref = "L1 官方 PDF + L3 镜像 14398.pdf/faq_7871.md（桌面键与 dconf 锁【仍待核·T0】）"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "official"
    threshold_label = "official"
    evidence_level = "L1"
    prerequisites: ClassVar[list[str]] = ["图形会话用户", "gsettings 可用", "无 dconf 锁覆盖", "T0 确认键与锁"]
    verify_cmd = "gsettings get org.ukui.screensaver lock-enabled"
    rollback_boundary = "完整"
    confirm_restart = True
    manual_only = False
    risk_level = "中（安全权衡）"
    BACKUP_PATH = os.path.expanduser("~/.dconf-screensaver-backup")
    DCONF_PATH = "/org/ukui/screensaver/"

    @staticmethod
    def _dconf_locks() -> list[str]:
        """只读检测 dconf 锁（不写任何解锁/覆盖脚本）"""
        locks: list[str] = []
        for base in ("/etc/dconf/db", os.path.expanduser("~/.config/dconf/db")):
            if not os.path.isdir(base):
                continue
            for root, _, files in os.walk(os.path.join(base, "locks")):
                for name in files:
                    locks.append(os.path.join(root, name))
        return locks

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A4")
        if blocked:
            return blocked
        result: dict[str, Any] = {"id": "A4", "status": "disabled", "detail": {}}
        code, out, _ = run_cmd(["gsettings", "describe", "org.ukui.screensaver",
                                 "logout-delay"], timeout=10)
        if code != 0:
            return {"id": "A4", "status": "disabled",
                    "detail": _with_meta("A4", {"reason": "org.ukui.screensaver 键不存在或不可用"},
                                         "official", "L1")}
        locks = TraitA4._dconf_locks()
        detail = _with_meta("A4", {
            "describe": out,
            "dconf_locks": locks,
            "security_warning": "关闭锁屏会降低物理未授权访问防护，须二次确认",
        }, "official", "L1")
        code, out, _ = run_cmd(["gsettings", "get", "org.ukui.screensaver", "logout-delay"], timeout=10)
        if code == 0:
            detail["current_logout_delay"] = out.strip()
        code, out, _ = run_cmd(["gsettings", "get", "org.ukui.screensaver", "lock-enabled"], timeout=10)
        if code == 0:
            detail["current_lock_enabled"] = out.strip()
        result["detail"] = detail
        if locks:
            detail["reason"] = "检测到 dconf 锁，仅只读检测，禁止自动覆盖"
        else:
            result["status"] = "actionable"
            detail["reason"] = "键存在且无 dconf 锁，可修改用户级开关（须二次确认安全权衡）"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, disable_lock: bool = True,
              user_confirmed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A4", "success": False, "message": "", "actions": [],
            "before": None, "after": None,
        }
        if blocked := _apply_t0_blocked("A4"):
            return blocked
        if TraitA4._dconf_locks():
            result["message"] = "检测到 dconf 锁，禁止自动覆盖"
            return result
        code, out, _ = run_cmd(["gsettings", "get", "org.ukui.screensaver", "lock-enabled"], timeout=10)
        result["before"] = {"lock-enabled": out.strip() if code == 0 else ""}
        if dry_run:
            result["success"] = True
            result["message"] = "DRY-RUN: 将修改 screensaver 设置（须二次确认安全权衡）"
            return result
        if disable_lock and not user_confirmed:
            result["message"] = "关闭锁屏降低物理未授权访问防护，须用户二次确认"
            result["code"] = 8
            return result
        code, out, _ = run_cmd(["dconf", "dump", TraitA4.DCONF_PATH], timeout=10)
        if code == 0 and write_file(TraitA4.BACKUP_PATH, out):
            result["actions"].append({"type": "backup", "path": TraitA4.BACKUP_PATH})
        if disable_lock:
            code, _, err = run_cmd(["gsettings", "set", "org.ukui.screensaver",
                                    "lock-enabled", "false"], timeout=10)
            if code != 0:
                result["message"] = f"写入失败: {err}"
                return result
            result["actions"].append({"type": "gsettings", "key": "lock-enabled", "to": "false"})
        result["success"] = True
        result["message"] = "已修改 screensaver 设置"
        result["after"] = {"lock-enabled": "false"}
        result["actions"].append({
            "type": "warning",
            "message": "关闭锁屏会降低物理未授权访问防护（安全权衡已确认）",
        })
        return result

    @staticmethod
    def verify() -> dict[str, Any]:
        code, out, _ = run_cmd(["gsettings", "get", "org.ukui.screensaver",
                                 "lock-enabled"], timeout=10)
        ok = code == 0 and "false" in out.lower()
        return {"id": "A4", "compliant": ok,
                "detail": {"lock_enabled": out.strip() if code == 0 else "",
                           "verify_cmd": TraitA4.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        """通过 stdin 将备份内容传给 dconf load，真正还原"""
        result: dict[str, Any] = {"id": "A4", "success": False, "message": ""}
        backup = None
        for target in manifest.get("targets", []):
            bp = target.get("backup_path", "")
            if bp and file_exists(bp):
                backup = bp
                break
        if not backup and file_exists(TraitA4.BACKUP_PATH):
            backup = TraitA4.BACKUP_PATH
        if backup:
            content = read_file(backup)
            code, _, err = run_cmd(["dconf", "load", TraitA4.DCONF_PATH],
                                   timeout=10, stdin=content)
            if code == 0:
                result["success"] = True
                result["message"] = "已从 dconf 备份还原（stdin 传入）"
                return result
            result["message"] = f"dconf load 失败: {err}"
        code, _, _ = run_cmd(["gsettings", "set", "org.ukui.screensaver",
                              "lock-enabled", "true"], timeout=10)
        result["success"] = code == 0
        result["message"] = "已恢复默认值 lock-enabled=true" if code == 0 else "恢复默认值失败"
        return result


# ============================================================
# A5｜SSD TRIM 状态启用（核实 DISC-GRAN/DISC-MAX，逐挂载点 fstrim）
# ============================================================
class TraitA5:
    id = "A5"
    title = "SSD TRIM 状态启用"
    description = "确认并启用 fstrim.timer 周期性 TRIM，避免 SSD 长期写入放大与性能衰退；先只读检查 unit 内容与默认启用状态。"
    source_ref = "L2 fstrim(8) man page"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "official"
    threshold_label = "official"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["SSD 设备", "DISC-GRAN/DISC-MAX 非 0", "fstrim 工具"]
    verify_cmd = "systemctl is-enabled fstrim.timer"
    rollback_boundary = "完整"
    confirm_restart = False
    manual_only = False
    risk_level = "低"

    @staticmethod
    def _ssd_mounts() -> list[dict[str, Any]]:
        mounts: list[dict[str, Any]] = []
        for dev in get_block_devices():
            if dev.get("type") != "disk" or dev.get("rotational") != "0":
                continue
            name = dev["name"]
            discard = get_device_discard_info(name)
            gran = int(discard.get("discard-granularity", "0") or "0")
            dmax = int(discard.get("discard-max", "0") or "0")
            if gran <= 0 or dmax <= 0:
                continue
            for m in get_mounts_for_device(name):
                mounts.append({"device": name, "discard": discard, **m})
        return mounts

    @staticmethod
    def detect() -> dict[str, Any]:
        result: dict[str, Any] = {"id": "A5", "status": "disabled", "detail": {}}
        devices = []
        for dev in get_block_devices():
            if dev.get("type") != "disk":
                continue
            name = dev["name"]
            discard = get_device_discard_info(name)
            devices.append({"name": name, "is_ssd": dev.get("rotational") == "0",
                            "rotational": dev.get("rotational", "1"), "discard": discard})
        mounts = TraitA5._ssd_mounts()
        enabled = is_service_enabled("fstrim.timer")
        fstab = read_file_lines("/etc/fstab")
        has_discard = any("discard" in line for line in fstab
                          if not line.strip().startswith("#"))
        detail = _with_meta("A5", {
            "devices": devices,
            "ssd_trim_mounts": mounts,
            "fstrim_timer_enabled": enabled,
            "fstab_has_discard": has_discard,
        }, "official", "L2")
        result["detail"] = detail
        if has_discard:
            detail["reason"] = "fstab 已有 discard，跳过 fstrim.timer（互斥约束5）"
            result["status"] = "compliant"
        elif enabled:
            detail["reason"] = "fstrim.timer 已启用"
            result["status"] = "compliant"
        elif mounts:
            detail["reason"] = "检测到支持 DISC-GRAN/DISC-MAX 的 SSD 挂载点，建议启用 fstrim.timer"
            result["status"] = "actionable"
        else:
            detail["reason"] = "未检测到 DISC-GRAN/DISC-MAX 非 0 的 SSD 设备，跳过"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A5", "success": False, "message": "", "actions": [],
            "before": {"fstrim_timer_enabled": is_service_enabled("fstrim.timer")},
            "after": None,
        }
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 闸门 {gate} 将执行 fstrim 相关动作"
            return result
        if gate == "live":
            mounts = TraitA5._ssd_mounts()
            if not mounts:
                result["message"] = "无支持 TRIM 的 SSD 挂载点，跳过"
                return result
            outputs = []
            all_ok = True
            for m in mounts:
                code, out, err = run_cmd(["fstrim", "-v", m["target"]], timeout=120)
                all_ok = all_ok and code == 0
                outputs.append({"mountpoint": m["target"], "output": out or err})
                result["actions"].append({"type": "fstrim", "mountpoint": m["target"], "output": out})
            result["success"] = all_ok
            result["message"] = "已逐挂载点执行 fstrim" if all_ok else "部分挂载点 fstrim 失败"
            result["after"] = {"outputs": outputs}
        elif gate == "persist":
            code, _, err = run_cmd(["systemctl", "enable", "--now", "fstrim.timer"], timeout=30)
            result["success"] = code == 0
            result["message"] = "已启用 fstrim.timer" if code == 0 else f"启用失败: {err}"
            result["actions"].append({"type": "enable", "service": "fstrim.timer"})
            result["after"] = {"fstrim_timer_enabled": result["success"]}
        else:
            result["message"] = "monitor 模式无写入"
            result["success"] = True
        return result

    @staticmethod
    def verify() -> dict[str, Any]:
        enabled = is_service_enabled("fstrim.timer")
        return {"id": "A5", "compliant": enabled,
                "detail": {"fstrim_timer_enabled": enabled,
                           "verify_cmd": TraitA5.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        code, _, err = run_cmd(["systemctl", "disable", "--now", "fstrim.timer"], timeout=30)
        return {"id": "A5", "success": code == 0,
                "message": "已禁用 fstrim.timer" if code == 0 else f"禁用失败: {err}"}


# ============================================================
# A6｜swappiness 按瓶颈条件调整（独立 sysctl 文件，避免与 A9 互相覆盖）
# ============================================================
class TraitA6:
    id = "A6"
    title = "swappiness 按瓶颈条件调整"
    description = "仅在确认换页型瓶颈（si/so 持续非零且 available 低）时按工程建议值调整 vm.swappiness；10 为工程值非官方数值，快 SSD 上盲目压低可能更差。"
    source_ref = "L2 kernel.org sysctl/vm.html + 内核提交 c843966c"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["swap 存在", "换页型瓶颈确认（si/so 持续非零且 available 低）"]
    verify_cmd = "sysctl -n vm.swappiness"
    rollback_boundary = "完整"
    confirm_restart = False
    manual_only = False
    risk_level = "低"

    RECOMMENDED_VALUE = 10  # 工程建议值，非官方数值（UI 标注 engineering）

    @staticmethod
    def detect() -> dict[str, Any]:
        result: dict[str, Any] = {"id": "A6", "status": "disabled", "detail": {}}
        current = read_sysctl("vm.swappiness")
        swaps = read_proc_swaps()
        meminfo = read_proc_meminfo()
        avail_kb = get_available_memory_kb()
        total_kb = meminfo.get("MemTotal", "0 kB").split()[0] if meminfo.get("MemTotal") else "0"
        try:
            total_kb_int = int(total_kb)
        except ValueError:
            total_kb_int = 0
        avail_ratio = (avail_kb / total_kb_int) if total_kb_int > 0 else 1.0

        si_sustained = so_sustained = False
        si_val = so_val = 0
        code, out, _ = run_cmd(["vmstat", "1", "10"], timeout=30)
        if code == 0:
            lines = out.strip().splitlines()
            sample = lines[3:] if len(lines) >= 3 else lines  # 跳过首行均值
            if sample:
                cols = [ln.split() for ln in sample if len(ln.split()) >= 8]
                if cols:
                    si_val = sum(int(c[6]) for c in cols if c[6].isdigit())
                    so_val = sum(int(c[7]) for c in cols if c[7].isdigit())
                    si_sustained = si_val > 0
                    so_sustained = so_val > 0

        detail = _with_meta("A6", {
            "current_value": current,
            "swaps": swaps,
            "vmstat_si_total": si_val,
            "vmstat_so_total": so_val,
            "available_kb": avail_kb,
            "available_ratio": round(avail_ratio, 3),
            "recommended_value": TraitA6.RECOMMENDED_VALUE,
            "threshold_label": "engineering",
            "threshold_notice": "10 为工程建议值，非官方数值；快 SSD 上盲目压低可能更差",
        }, "engineering", "L2")
        if safeguards.is_active("N4"):
            detail["sysctl_dropin_scan"] = safeguards.sysctl_dropin_report()
        result["detail"] = detail

        if not swaps:
            detail["reason"] = "无 swap，不调整 swappiness（禁止禁用 swap）"
        elif (si_sustained or so_sustained) and avail_ratio < 0.20:
            result["status"] = "actionable"
            detail["reason"] = "换页型瓶颈确认：si/so 持续非零且 available <20%（工程判据）"
        else:
            detail["reason"] = "未确认换页型瓶颈（si/so 非零且 available 低），不无条件降低"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, value: int | str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A6", "success": False, "message": "", "actions": [],
            "before": {"vm.swappiness": read_sysctl("vm.swappiness")}, "after": None,
        }
        current = str(result["before"]["vm.swappiness"])
        if value is None:
            value = TraitA6.RECOMMENDED_VALUE

        # N1 条件赋值：仅当目标值比当前值更严格才写入，避免放宽管理员手改阈值
        if safeguards.is_active("N1"):
            requested = str(value)
            if not requested.startswith((">", "<")):
                # 无显式操作符时按 A6「降低 swappiness」语义采用 < 严格化方向
                requested = "<" + requested
            resolved, decision = safeguards.process_conditional_assignment(requested, current)
            result["actions"].append({
                "type": "n1_decision", "key": "vm.swappiness",
                "requested": requested, "current": current,
                "resolved": resolved or "", "decision": decision,
            })
            if resolved is None:
                result["success"] = True
                result["skipped_by_n1"] = True
                result["after"] = {"vm.swappiness": current}
                result["message"] = (
                    f"N1 条件赋值跳过：当前值 {current} 已比目标更严格或字面非法，"
                    "拒绝放宽管理员手改阈值"
                    if decision != "invalid_literal" and decision != "incomparable_current" else
                    f"N1 条件赋值 fail-closed：{decision}，拒绝写入非法字面"
                )
                return result
            value = int(resolved)
        else:
            try:
                value = int(value)
            except ValueError:
                result["message"] = f"非法 vm.swappiness 值: {value}"
                return result

        if not 0 <= value <= 200:
            result["message"] = "vm.swappiness 超出内核范围 0-200"
            return result
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将设置 vm.swappiness={value}"
            return result
        if gate == "live":
            ok = write_sysctl("vm.swappiness", str(value))
            result["success"] = ok
            result["message"] = f"已临时设置 vm.swappiness={value}" if ok else "sysctl 写入失败"
            result["actions"].append({"type": "sysctl", "key": "vm.swappiness", "to": str(value),
                                      "threshold_label": "engineering"})
        elif gate == "persist":
            content = f"# kylin-optimizer: swappiness (engineering value, non-official)\nvm.swappiness={value}\n"
            if write_file(SYSCTL_SWAPPINESS_CONF, content):
                run_cmd(["sysctl", "-p", SYSCTL_SWAPPINESS_CONF], timeout=10)
                result["success"] = True
                result["message"] = f"已持久化 vm.swappiness={value}"
                result["actions"].append({"type": "write", "path": SYSCTL_SWAPPINESS_CONF})
            else:
                result["message"] = "无法写入 sysctl 配置"
        else:
            result["message"] = "monitor 模式无写入"
            result["success"] = True
        if result["success"]:
            result["after"] = {"vm.swappiness": str(value)}
        return result

    @staticmethod
    def verify(expected_value: str | None = None) -> dict[str, Any]:
        current = read_sysctl("vm.swappiness")
        target = expected_value or str(TraitA6.RECOMMENDED_VALUE)
        try:
            ok = int(current) == int(target)
        except ValueError:
            ok = False
        return {"id": "A6", "compliant": ok,
                "detail": {"current_value": current, "expected": target,
                           "verify_cmd": TraitA6.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        res = _restore_files(manifest)
        if res["success"]:
            run_cmd(["sysctl", "--system"], timeout=15)
        return res


# ============================================================
# A7｜zram 压缩交换（zswap 互斥 + 动态容量 + 完整回滚链）
# ============================================================
class TraitA7:
    id = "A7"
    title = "zram 压缩交换（条件启用）"
    description = "与 zswap 互斥，按动态容量 min(MemTotal×0.25, 换页峰值×1.5) 夹逼 [512MB,4GB] 启用 zram；swapoff 会丢失压缩页，须二次确认与完整回滚链。"
    source_ref = "L2 docs.kernel.org zram.html + L4 互斥最佳实践（禁止项 7）"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["CONFIG_ZRAM", "zram-generator 可用", "zswap 未启用", "T0 软件源核验"]
    verify_cmd = "zramctl && cat /proc/swaps"
    rollback_boundary = "部分"
    confirm_restart = True
    manual_only = False
    risk_level = "高"
    CONF = "/etc/zram-generator/zram.conf"
    MIN_MB = 512
    MAX_MB = 4096

    @staticmethod
    def _zswap_active() -> bool:
        return get_zswap_enabled() is True

    @staticmethod
    def compute_size_mb() -> int:
        """动态容量：min(MemTotal×0.25, 换页峰值×1.5)，下限 512MB、上限 4GB（工程值）"""
        total_bytes = get_total_memory_bytes()
        mem_part_mb = total_bytes * 0.25 / (1024 ** 2)
        pin_kb, pout_kb = get_paging_rate_kb_per_s()
        peak_mb = (pin_kb + pout_kb) * 1.5 / 1024
        raw = min(mem_part_mb, peak_mb) if peak_mb > 0 else mem_part_mb
        return int(max(TraitA7.MIN_MB, min(TraitA7.MAX_MB, raw)))

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A7")
        if blocked:
            return blocked
        result: dict[str, Any] = {"id": "A7", "status": "disabled", "detail": {}}
        cfg = kernel_config_enabled("ZRAM")
        zswap = TraitA7._zswap_active()
        zram_devs = [d["name"] for d in get_block_devices() if d["name"].startswith("zram")]
        pin, pout = get_paging_rate_kb_per_s()
        ratio_check = safeguards.check_zram_size_ratio(
            TraitA7.compute_size_mb(), get_total_memory_bytes()
        )
        detail = _with_meta("A7", {
            "compression_ratio_check": ratio_check,
            "CONFIG_ZRAM": cfg,
            "zswap_enabled": zswap,
            "zram_devices": zram_devs,
            "zram_generator_installed": has_command("zram-generator"),
            "swaps": read_proc_swaps(),
            "paging_rate_kb_s": {"pswpin": pin, "pswout": pout},
            "computed_size_mb": TraitA7.compute_size_mb(),
            "size_bounds_mb": [TraitA7.MIN_MB, TraitA7.MAX_MB],
            "irreversible_warning": "swapoff /dev/zram* 时未写回压缩页丢失，不可逆，须二次确认",
        }, "engineering", "L2")
        if safeguards.is_active("N9"):
            detail["compression_algorithm_chain"] = safeguards.zram_compression_algorithms()
        result["detail"] = detail
        if zswap:
            detail["reason"] = "zswap 已启用，禁止与 zram 叠加（禁止项 7，L4）"
        elif cfg is not True:
            detail["reason"] = "内核未启用 CONFIG_ZRAM"
        elif not has_command("zram-generator"):
            detail["reason"] = "zram-generator 未安装（软件源【仍待核·T0】）"
        elif (pin + pout) <= 0:
            detail["reason"] = "未检测到换页压力，不启用 zram"
        else:
            result["status"] = "actionable"
            detail["reason"] = "换页压力确认且 zswap 未启用，可按动态容量保守启用 zram"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, user_confirmed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A7", "success": False, "message": "", "actions": [],
            "before": {"conf_exists": file_exists(TraitA7.CONF)}, "after": None,
        }
        if blocked := _apply_t0_blocked("A7"):
            return blocked
        if TraitA7._zswap_active():
            result["message"] = "zswap 已启用，禁止与 zram 叠加（禁止项 7）"
            return result
        size_mb = TraitA7.compute_size_mb()
        ratio_check = safeguards.check_zram_size_ratio(size_mb, get_total_memory_bytes())
        result["compression_ratio_check"] = ratio_check
        if safeguards.is_active("N8") and not ratio_check["ok"]:
            result["message"] = "N8 压缩比校验未通过：" + ratio_check["warning"]
            result["code"] = 7
            return result
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将写入 zram 配置（{size_mb}MB）"
            return result
        if not user_confirmed:
            result["message"] = "zram 启停致交换失效、压缩页丢失不可逆，须用户二次确认"
            result["code"] = 8
            return result
        if gate == "persist":
            if not os.path.isdir("/etc/zram-generator"):
                try:
                    os.makedirs("/etc/zram-generator", exist_ok=True)
                except OSError:
                    result["message"] = "无法创建 zram-generator 配置目录"
                    return result
            content = f"[zram0]\nzram-size = {size_mb}M\n"
            if write_file(TraitA7.CONF, content):
                result["success"] = True
                result["message"] = f"已写入 zram-generator 配置（{size_mb}M，工程上下限 512M-4G）"
                result["after"] = {"zram_size_mb": size_mb, "path": TraitA7.CONF}
                result["actions"].append({"type": "write", "path": TraitA7.CONF,
                                          "threshold_label": "engineering"})
                if confirm_restart:
                    result["actions"].append({
                        "type": "warning",
                        "message": "zram 启停会导致交换失效与压缩页丢失，须确认后重启",
                        "confirm_restart_required": True,
                    })
            else:
                result["message"] = "无法写入 zram 配置"
        else:
            result["message"] = "live 模式依赖 T0 软件源核验；未通过则 disabled"
        return result

    @staticmethod
    def verify() -> dict[str, Any]:
        swaps = read_proc_swaps()
        zram_swaps = [s for s in swaps if "zram" in s.get("type", "").lower()]
        return {"id": "A7", "compliant": len(zram_swaps) > 0,
                "detail": {"zram_swaps": zram_swaps, "verify_cmd": TraitA7.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        """完整回滚链：swapoff zram* → 删 generator 配置与 unit → 恢复 fstab/swap 优先级 → verify SHA256"""
        details: list[str] = []
        all_ok = True
        for dev in get_block_devices():
            if dev["name"].startswith("zram"):
                code, _, err = run_cmd(["swapoff", f"/dev/{dev['name']}"], timeout=30)
                details.append(f"swapoff /dev/{dev['name']}: {'OK' if code == 0 else err}")
                all_ok = all_ok and code == 0
        if file_exists(TraitA7.CONF):
            try:
                os.remove(TraitA7.CONF)
                details.append("已删除 zram-generator 配置")
            except OSError as e:
                all_ok = False
                details.append(f"删除配置失败: {e}")
        code, _, _ = run_cmd(["systemctl", "disable", "--now",
                              "systemd-zram-setup@zram0.service"], timeout=20)
        details.append(f"停用生成 unit: {'OK' if code == 0 else '无需停用'}")
        restored = _restore_files(manifest, post_cmds=[["swapon", "-a"]])
        details.extend(restored["details"])
        all_ok = all_ok and restored["success"]
        return {
            "id": "A7", "success": all_ok, "details": details,
            "message": ("zram 完整回滚完成（注意：swapoff 后压缩页丢失，不可逆）"
                        if all_ok else "zram 回滚存在失败项，请人工核验"),
            "verify_cmd": TraitA7.verify_cmd,
        }


# ============================================================
# A8｜earlyoom 救急（systemd-oomd 互斥 + 反复 OOM 门控 + 正确 live）
# ============================================================
class TraitA8:
    id = "A8"
    title = "earlyoom 救急（可选，默认关闭）"
    description = "与 systemd-oomd 互斥，仅在反复 OOM 记录下可选启用 earlyoom；可能提前终止进程导致未保存数据丢失，默认关闭且须显式二次确认。"
    source_ref = "L2 earlyoom man (GitHub rfjakob/earlyoom) + L2 systemd-oomd.service(8)"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["earlyoom 已安装", "systemd-oomd 未启用", "反复 OOM 记录", "显式二次确认"]
    verify_cmd = "systemctl is-active earlyoom && journalctl -u earlyoom -b -n 5"
    rollback_boundary = "部分"
    confirm_restart = True
    manual_only = False
    risk_level = "高（杀进程护栏）"
    DROPIN = "/etc/systemd/system/earlyoom.service.d/kylin-opt.conf"
    PID_FILE = os.path.expanduser("~/.local/share/kylin-optimizer/earlyoom-live.pid")

    @staticmethod
    def _oomd_active() -> bool:
        """禁止项 8：systemd-oomd 与 earlyoom 不得同时启用"""
        return is_service_active("systemd-oomd") or is_service_enabled("systemd-oomd")

    @staticmethod
    def _recent_oom() -> str:
        code, out, _ = run_cmd(["journalctl", "-k", "-b", "--grep",
                                 "out of memory|oom-kill", "-n", "5"], timeout=15)
        return out.strip() if code == 0 else ""

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A8")
        if blocked:
            return blocked
        result: dict[str, Any] = {"id": "A8", "status": "disabled", "detail": {}}
        installed = has_command("earlyoom")
        oomd = TraitA8._oomd_active()
        oom_logs = TraitA8._recent_oom()
        active = is_service_active("earlyoom")
        enabled = is_service_enabled("earlyoom")
        detail = _with_meta("A8", {
            "installed": installed,
            "systemd_oomd_active": oomd,
            "oom_logs": oom_logs[:500],
            "service_active": active,
            "service_enabled": enabled,
            "default_off": True,
            "kill_warning": "可能提前终止进程导致未保存数据丢失（zram 会抬高 SwapFree 掩盖压力）",
        }, "engineering", "L2")
        if safeguards.is_active("N6"):
            detail["dual_track_policy"] = (
                "百分比轨与绝对值轨统一换算 KiB 后取 min（更严格者）；总量为 0 时除零保护"
            )
        if safeguards.is_active("N7"):
            detail["victim_criteria_policy"] = (
                "VmRSSkiB + oom_score 复合判据；rss=0 僵尸主线程边界态改用 oom_score；"
                "本工具不引入常驻 killer，仅作判据审查"
            )
        result["detail"] = detail
        if oomd:
            detail["reason"] = "systemd-oomd 已启用，禁止同时启用 earlyoom（禁止项 8，L4）"
        elif not installed:
            detail["reason"] = "earlyoom 未安装（软件源【仍待核·T0】）"
        elif active:
            result["status"] = "compliant"
            detail["reason"] = "earlyoom 已运行"
        elif not oom_logs:
            detail["reason"] = "无反复 OOM 记录的桌面主机不应启用（默认关闭）"
        else:
            result["status"] = "actionable"
            detail["reason"] = "检测到反复 OOM，可显式启用 earlyoom（须二次确认杀进程风险）"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, user_confirmed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A8", "success": False, "message": "", "actions": [],
            "before": {"service_active": is_service_active("earlyoom")}, "after": None,
        }
        if blocked := _apply_t0_blocked("A8"):
            return blocked
        if TraitA8._oomd_active():
            result["message"] = "systemd-oomd 已启用，禁止同时启用 earlyoom（禁止项 8）"
            return result
        if not user_confirmed:
            result["message"] = "earlyoom 可能提前终止进程导致未保存数据丢失，须显式二次确认"
            result["code"] = 8
            return result
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 闸门 {gate} 将启用 earlyoom"
            return result
        if safeguards.is_active("N41"):
            from .hardening import parse_term_kill_tuple
            parsed, err = parse_term_kill_tuple("10:5", 0, 100)
            if err or not parsed:
                result["message"] = f"N41 阈值解析拒绝: {err}"
                return result
            result["n41_threshold"] = parsed
        if gate == "live":
            # 后台常驻启动（不阻塞、不因 timeout 误判失败），停止即失效
            try:
                proc = subprocess.Popen(
                    ["earlyoom", "-m", "10", "-s", "10"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                os.makedirs(os.path.dirname(TraitA8.PID_FILE), exist_ok=True)
                write_file(TraitA8.PID_FILE, str(proc.pid))
                result["success"] = True
                result["message"] = f"已临时启动 earlyoom（PID {proc.pid}，停止即失效）"
                result["after"] = {"pid": proc.pid, "args": "-m 10 -s 10"}
                result["actions"].append({"type": "run", "command": "earlyoom -m 10 -s 10",
                                          "pid": proc.pid})
            except OSError as e:
                result["message"] = f"启动 earlyoom 失败: {e}"
        elif gate == "persist":
            code, _, err = run_cmd(["systemctl", "enable", "--now", "earlyoom"], timeout=30)
            if code == 0:
                dropin_dir = os.path.dirname(TraitA8.DROPIN)
                os.makedirs(dropin_dir, exist_ok=True)
                write_file(TraitA8.DROPIN,
                           "[Service]\nOOMScoreAdjust=-100\nNice=-20\n")
                result["success"] = True
                result["message"] = "已启用 earlyoom 服务并写入自保护 drop-in"
                result["after"] = {"service_active": True, "dropin": TraitA8.DROPIN}
                result["actions"].extend([
                    {"type": "enable", "service": "earlyoom"},
                    {"type": "dropin", "path": TraitA8.DROPIN},
                ])
                if confirm_restart:
                    result["actions"].append({
                        "type": "warning",
                        "message": "earlyoom 可能提前终止进程导致未保存数据丢失（已确认）",
                    })
            else:
                result["message"] = f"启用 earlyoom 失败: {err}"
        else:
            result["message"] = "monitor 模式无写入"
            result["success"] = True
        return result

    @staticmethod
    def verify() -> dict[str, Any]:
        active = is_service_active("earlyoom")
        return {"id": "A8", "compliant": active,
                "detail": {"service_active": active, "oomd_active": TraitA8._oomd_active(),
                           "verify_cmd": TraitA8.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        details: list[str] = []
        if file_exists(TraitA8.PID_FILE):
            try:
                pid = int(read_file(TraitA8.PID_FILE).strip())
                os.kill(pid, 15)
                os.remove(TraitA8.PID_FILE)
                details.append(f"已停止 live earlyoom (PID {pid})")
            except (ValueError, OSError):
                details.append("live PID 已失效")
        code, _, _ = run_cmd(["systemctl", "disable", "--now", "earlyoom"], timeout=30)
        details.append(f"disable earlyoom: {'OK' if code == 0 else '失败'}")
        run_cmd(["systemctl", "revert", "earlyoom"], timeout=15)
        if file_exists(TraitA8.DROPIN):
            try:
                os.remove(TraitA8.DROPIN)
                details.append("已删除 drop-in")
            except OSError:
                pass
        return {"id": "A8", "success": code == 0, "details": details,
                "message": "已禁用 earlyoom（已杀进程不可恢复）"}


# ============================================================
# A9｜脏页写回节流（T0 门控 + 成对互斥 + 禁 0 + 独立 sysctl 文件）
# ============================================================
class TraitA9:
    id = "A9"
    title = "脏页写回节流"
    description = "须经 3×60s 采样确认脏页写回型瓶颈并核定基线后，按 total available memory 逐档试调；禁止写固定绝对值与 dirty_writeback_centisecs=0。"
    source_ref = "L2 kernel.org sysctl/vm.html + L2 SUSE 文档（官方无桌面推荐绝对值）"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["脏页写回型瓶颈 3×60s T0 采样确认", "数值与 UKUI 基线 T0 核定"]
    verify_cmd = "sysctl vm.dirty_ratio vm.dirty_background_ratio vm.dirty_bytes vm.dirty_background_bytes vm.dirty_writeback_centisecs"
    rollback_boundary = "完整"
    confirm_restart = False
    manual_only = False
    risk_level = "中"
    KEYS: ClassVar[list[str]] = ["vm.dirty_ratio", "vm.dirty_background_ratio",
            "vm.dirty_bytes", "vm.dirty_background_bytes",
            "vm.dirty_writeback_centisecs"]
    PAIRS: ClassVar[list[tuple[str, str]]] = [("vm.dirty_ratio", "vm.dirty_bytes"),
             ("vm.dirty_background_ratio", "vm.dirty_background_bytes")]

    @staticmethod
    def _read_keys() -> dict[str, str]:
        return {k: read_sysctl(k) for k in TraitA9.KEYS}

    @staticmethod
    def _validate_values(values: dict[str, str]) -> str | None:
        """成对互斥校验 + 禁止 dirty_writeback_centisecs=0 + 非法键校验"""
        unknown = set(values) - set(TraitA9.KEYS)
        if unknown:
            return f"非法 sysctl 键: {sorted(unknown)}"
        for a, b in TraitA9.PAIRS:
            if a in values and b in values:
                return f"成对互斥违反：{a} 与 {b} 只能指定一个"
        if values.get("vm.dirty_writeback_centisecs") in ("0", 0):
            return "禁止 vm.dirty_writeback_centisecs=0（会关闭周期写回，掉电丢数据风险）"
        return None

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A9")
        if blocked:
            return blocked
        meminfo = read_proc_meminfo()
        result: dict[str, Any] = {"id": "A9", "status": "disabled", "detail": {}}
        code, out, _ = run_cmd(["iostat", "-x", "1"], timeout=10)
        detail = _with_meta("A9", {
            "current_values": TraitA9._read_keys(),
            "Dirty": meminfo.get("Dirty", "N/A"),
            "Writeback": meminfo.get("Writeback", "N/A"),
            "iostat": out[:500] if code == 0 else "",
            "t0_sampling_plan": "连续采集 3 次、每次 ≥60s，同步记录 Dirty/Writeback、iostat await/aqu-sz 与 UI 卡顿时刻",
            "hit_criteria": "Dirty 逼近当前上限后骤降且 Writeback 尖峰与 GUI 冻结时间窗重合（工程判据）",
            "baseline_algorithm": "按 total available memory 计算、从保守档逐次试调，不写固定绝对值",
            "no_fixed_values": True,
        }, "engineering", "L2")
        if safeguards.is_active("N4"):
            detail["sysctl_dropin_scan"] = safeguards.sysctl_dropin_report()
        result["detail"] = detail
        dirty = int((meminfo.get("Dirty", "0 kB").split() or ["0"])[0] or 0)
        wb = int((meminfo.get("Writeback", "0 kB").split() or ["0"])[0] or 0)
        if dirty > 0 or wb > 0:
            detail["reason"] = "需按 T0 3×60s 采样确认脏页写回型瓶颈并核定基线→目标值，方可启用"
            result["status"] = "actionable"
        else:
            detail["reason"] = "未观察到 Dirty/Writeback 活动，且数值【仍待核·T0】"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False, values: dict[str, str] | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A9", "success": False, "message": "", "actions": [],
            "before": TraitA9._read_keys(), "after": None,
        }
        if blocked := _apply_t0_blocked("A9"):
            return blocked
        if not values:
            result["message"] = "缺少 T0 核定的 sysctl 键值，拒绝空操作假成功（fail-closed）"
            return result
        if err := TraitA9._validate_values(values):
            result["message"] = err
            return result

        # N1 条件赋值：仅当目标比当前更严格才写入，防止放宽管理员手改的脏页阈值
        if safeguards.is_active("N1"):
            current_values = TraitA9._read_keys()
            conditional = {
                k: (str(v) if str(v).startswith((">", "<")) else "<" + str(v))
                for k, v in values.items()
            }
            plan, decisions = safeguards.resolve_conditional_values(conditional, current_values)
            result["actions"].extend({
                "type": "n1_decision", **d
            } for d in decisions)
            if not plan:
                result["success"] = True
                result["skipped_by_n1"] = True
                result["after"] = current_values
                result["message"] = "N1 条件赋值跳过：全部目标未比当前值更严格，不放宽管理员手改阈值"
                return result
            values = plan

        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将逐对设置 {values}"
            return result
        if gate in ("live", "persist"):
            # 先清被覆盖的对端，再逐对设置；全部目标预校验通过才写
            write_plan: dict[str, str] = {}
            for a, b in TraitA9.PAIRS:
                if a in values:
                    write_plan[b] = "0"
                    write_plan[a] = str(values[a])
                elif b in values:
                    write_plan[a] = "0"
                    write_plan[b] = str(values[b])
            pair_keys = {k for pair in TraitA9.PAIRS for k in pair}
            for key in values:
                if key not in pair_keys:
                    write_plan[key] = str(values[key])
            for key, val in write_plan.items():
                if not write_sysctl(key, val):
                    result["message"] = f"sysctl 写入失败: {key}={val}（整体中止）"
                    return result
                result["actions"].append({"type": "sysctl", "key": key, "to": val})
            if gate == "persist":
                lines = ["# kylin-optimizer: dirty page writeback (T0 derived)"]
                lines.extend(f"{k}={v}" for k, v in values.items())
                if not write_file(SYSCTL_DIRTY_CONF, "\n".join(lines) + "\n"):
                    result["message"] = "无法写入 sysctl 持久化配置（整体中止）"
                    return result
                run_cmd(["sysctl", "-p", SYSCTL_DIRTY_CONF], timeout=10)
                result["actions"].append({"type": "write", "path": SYSCTL_DIRTY_CONF})
            result["success"] = True
            result["message"] = "已按 T0 核定值调整脏页写回参数"
            result["after"] = TraitA9._read_keys()
        else:
            result["message"] = "monitor 模式无写入"
            result["success"] = True
        return result

    @staticmethod
    def verify(expected_values: dict[str, str] | None = None) -> dict[str, Any]:
        current = TraitA9._read_keys()
        if not expected_values:
            return {"id": "A9", "compliant": False,
                    "detail": {"current_values": current,
                               "reason": "无期望台账，fail-closed（禁止恒 compliant）",
                               "verify_cmd": TraitA9.verify_cmd}}
        mismatches = {k: {"current": current.get(k), "expected": v}
                      for k, v in expected_values.items() if current.get(k) != str(v)}
        return {"id": "A9", "compliant": not mismatches,
                "detail": {"current_values": current, "expected": expected_values,
                           "mismatches": mismatches, "verify_cmd": TraitA9.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        """原值栈回滚：逐项 sysctl -w 恢复原值（先 ratio/bytes 配对顺序），再还原 sysctl.d 文件"""
        details: list[str] = []
        all_ok = True
        originals = manifest.get("original_sysctl", {})
        for pair in TraitA9.PAIRS:
            for key in pair:
                if originals.get(key):
                    code, _, err = run_cmd(["sysctl", "-w", f"{key}={originals[key]}"], timeout=10)
                    all_ok = all_ok and code == 0
                    details.append(f"{key}={originals[key]}: {'OK' if code == 0 else err}")
        res = _restore_files(manifest)
        details.extend(res["details"])
        return {"id": "A9", "success": all_ok and res["success"], "details": details,
                "message": "A9 原值栈回滚完成" if all_ok and res["success"] else "A9 回滚存在失败项"}


# ============================================================
# A10｜按介质选 I/O 调度器（真查 CONFIG_IOSCHED_BFQ + udev 按 ID_SERIAL/rotational）
# ============================================================
class TraitA10:
    id = "A10"
    title = "按介质选 I/O 调度器"
    description = "真查 CONFIG_IOSCHED_BFQ 与逐设备调度器，按旋转介质与 udev 规则（ID_SERIAL/rotational）选择调度器；不硬编码机型支持表。"
    source_ref = "L2 kernel.org switching-sched.html + L2 Red Hat udev 规则（中文意译）"
    gates: ClassVar[list[str]] = ["monitor", "live", "persist"]
    threshold = "engineering"
    threshold_label = "engineering"
    evidence_level = "L2"
    prerequisites: ClassVar[list[str]] = ["逐设备 A/B 验证通过", "CONFIG_IOSCHED_BFQ【仍待核·仅 T0】"]
    verify_cmd = "grep -H '' /sys/block/*/queue/scheduler"
    rollback_boundary = "完整"
    confirm_restart = True
    manual_only = False
    risk_level = "中"
    RULES_FILE = "/etc/udev/rules.d/99-scheduler.rules"

    @staticmethod
    def _bfq_support() -> dict[str, Any]:
        cfg = kernel_config_enabled("IOSCHED_BFQ")
        modinfo = run_cmd(["modinfo", "bfq"], timeout=10)[0] == 0
        return {"CONFIG_IOSCHED_BFQ": cfg, "modinfo_bfq": modinfo,
                "available": bool(cfg) or modinfo}

    @staticmethod
    def _device_serial(dev: str) -> str:
        code, out, _ = run_cmd(["udevadm", "info", "--query=property", f"--name={dev}"], timeout=10)
        if code != 0:
            return ""
        for line in out.splitlines():
            if line.startswith("ID_SERIAL="):
                return line.split("=", 1)[1].strip()
        return ""

    @staticmethod
    def detect() -> dict[str, Any]:
        blocked = _t0_blocked("A10")
        if blocked:
            return blocked
        result: dict[str, Any] = {"id": "A10", "status": "disabled", "detail": {"devices": []}}
        devices = []
        for dev in get_block_devices():
            if dev.get("type") != "disk":
                continue
            name = dev["name"]
            devices.append({
                "name": name,
                "current_scheduler": get_device_scheduler(name),
                "available_schedulers": get_device_schedulers(name),
                "rotational": get_device_rotational(name),
                "is_ssd": dev.get("rotational") == "0",
                "id_serial": TraitA10._device_serial(name),
            })
        bfq = TraitA10._bfq_support()
        detail = _with_meta("A10", {
            "devices": devices, "bfq_support": bfq,
            "no_grub_change": True,
            "ab_verification_required": "须逐设备 A/B 实测证明有改善后方可持久化",
        }, "engineering", "L2")
        result["detail"] = detail
        if not devices:
            detail["reason"] = "未检测到磁盘设备"
        else:
            detail["reason"] = "目标机 CONFIG_IOSCHED_BFQ 与逐设备 A/B 验证【仍待核·T0】"
            result["status"] = "actionable"
        return result

    @staticmethod
    def apply(gate: str = "persist", confirm_restart: bool = False,
              dry_run: bool = False,
              device_map: dict[str, str] | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": "A10", "success": False, "message": "", "actions": [],
            "before": {}, "after": {},
        }
        if blocked := _apply_t0_blocked("A10"):
            return blocked
        if not device_map:
            result["message"] = "缺少逐设备 A/B 核定的 device_map，拒绝空操作假成功（fail-closed）"
            return result
        available = {d["name"]: get_device_schedulers(d["name"])
                     for d in get_block_devices() if d.get("type") == "disk"}
        for dev, sched in device_map.items():
            if dev not in available or sched not in available[dev]:
                result["message"] = f"非法设备或调度器: {dev}={sched}（可用: {available.get(dev, [])}）"
                return result
        result["before"] = {d: get_device_scheduler(d) for d in device_map}
        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将设置调度器 {device_map}"
            return result
        if gate == "live":
            for dev, sched in device_map.items():
                if not write_sysfs(f"/sys/block/{dev}/queue/scheduler", sched):
                    result["message"] = f"sysfs 写入失败: {dev}"
                    return result
                result["actions"].append({"type": "sysfs", "device": dev, "scheduler": sched})
            result["success"] = True
            result["message"] = "已临时设置调度器"
            result["after"] = {d: get_device_scheduler(d) for d in device_map}
        elif gate == "persist":
            lines = ["# kylin-optimizer: IO scheduler rules (udev, no GRUB change)"]
            for dev, sched in device_map.items():
                serial = TraitA10._device_serial(dev)
                rotational = get_device_rotational(dev)
                if serial:
                    lines.append(
                        f'ACTION=="add", ENV{{ID_SERIAL}}=="{serial}", '
                        f'ATTR{{rotational}}=="{rotational}", '
                        f'ATTR{{queue/scheduler}}="{sched}"'
                    )
                else:
                    # 无 ID_SERIAL 时按 rotational 匹配并注明仍需 T0 核定
                    lines.append(
                        f'ACTION=="add", ATTR{{rotational}}=="{rotational}", '
                        f'ATTR{{queue/scheduler}}="{sched}"'
                    )
            if not write_file(TraitA10.RULES_FILE, "\n".join(lines) + "\n"):
                result["message"] = "无法写入 udev 规则"
                return result
            run_cmd(["udevadm", "control", "--reload-rules"], timeout=10)
            run_cmd(["udevadm", "trigger"], timeout=30)
            result["success"] = True
            result["message"] = "已按 ENV{ID_SERIAL}/ATTR{rotational} 写入 udev 调度器规则"
            result["actions"].append({"type": "write", "path": TraitA10.RULES_FILE})
            result["after"] = {"rules": lines[1:]}
            if confirm_restart:
                result["actions"].append({
                    "type": "warning", "message": "部分设备需重启后生效（不改 GRUB）",
                    "confirm_restart_required": True,
                })
        else:
            result["message"] = "monitor 模式无写入"
            result["success"] = True
        return result

    @staticmethod
    def verify(expected_map: dict[str, str] | None = None) -> dict[str, Any]:
        devices = []
        for dev in get_block_devices():
            if dev.get("type") != "disk":
                continue
            name = dev["name"]
            devices.append({"name": name, "current_scheduler": get_device_scheduler(name)})
        if not expected_map:
            return {"id": "A10", "compliant": False,
                    "detail": {"devices": devices,
                               "reason": "无期望台账，fail-closed（禁止恒 compliant）",
                               "verify_cmd": TraitA10.verify_cmd}}
        cur = {d["name"]: d["current_scheduler"] for d in devices}
        mismatches = {k: {"current": cur.get(k), "expected": v}
                      for k, v in expected_map.items() if cur.get(k) != v}
        return {"id": "A10", "compliant": not mismatches,
                "detail": {"devices": devices, "expected": expected_map,
                           "mismatches": mismatches, "verify_cmd": TraitA10.verify_cmd}}

    @staticmethod
    def rollback(manifest: dict[str, Any]) -> dict[str, Any]:
        """完整链：按备份还原 udev 规则 → reload → 逐设备写回原调度器 → 读回验证"""
        details: list[str] = []
        res = _restore_files(manifest)
        details.extend(res["details"])
        run_cmd(["udevadm", "control", "--reload-rules"], timeout=10)
        run_cmd(["udevadm", "trigger"], timeout=30)
        orig = manifest.get("original_schedulers", {})
        for dev, sched in orig.items():
            try:
                write_sysfs(f"/sys/block/{dev}/queue/scheduler", sched)
                details.append(f"还原调度器 {dev}={sched}")
            except OSError:
                pass
        verified = all(get_device_scheduler(d) == s for d, s in orig.items())
        return {"id": "A10", "success": res["success"] and verified, "details": details,
                "message": "A10 回滚完成并读回验证" if res["success"] and verified
                           else "A10 回滚读回验证失败"}


# ============================================================
# Trait 注册表与 CI 契约校验
# ============================================================
TRAIT_REGISTRY: dict[str, Any] = {
    "A1": TraitA1,
    "A2": TraitA2,
    "A3": TraitA3,
    "A4": TraitA4,
    "A5": TraitA5,
    "A6": TraitA6,
    "A7": TraitA7,
    "A8": TraitA8,
    "A9": TraitA9,
    "A10": TraitA10,
}
from .traits_extra import TRAIT_EXTRA_REGISTRY

TRAIT_REGISTRY.update(TRAIT_EXTRA_REGISTRY)

REQUIRED_FIELDS = [
    "id", "title", "description", "source_ref", "gates", "threshold", "prerequisites",
    "verify_cmd", "rollback_boundary", "confirm_restart", "manual_only",
    "risk_level", "threshold_label", "evidence_level",
]


def validate_trait_contract() -> list[str]:
    """CI 校验所有 trait 必填字段非空、取值合法（任务书 §2.3）"""
    errors: list[str] = []
    for item_id, trait in TRAIT_REGISTRY.items():
        for field in REQUIRED_FIELDS:
            val = getattr(trait, field, None)
            if val is None or val == "" or val == []:
                errors.append(f"{item_id}.{field} 为空")
        if trait.threshold not in ("official", "engineering"):
            errors.append(f"{item_id}.threshold 非法: {trait.threshold}")
        if trait.threshold_label not in ("official", "engineering"):
            errors.append(f"{item_id}.threshold_label 非法")
        if trait.rollback_boundary not in ("完整", "部分", "不可逆"):
            errors.append(f"{item_id}.rollback_boundary 非法")
        if not any(g in trait.gates for g in ("monitor", "live", "persist")):
            errors.append(f"{item_id}.gates 为空")
        for method in ("detect", "apply", "verify", "rollback"):
            if not callable(getattr(trait, method, None)):
                errors.append(f"{item_id}.{method} 缺失")
    if safeguards.is_active("N34"):
        from .hardening import assert_command_pairing
        specs = {
            item_id: {"apply": trait.apply, "verify": trait.verify}
            for item_id, trait in TRAIT_REGISTRY.items()
        }
        _, missing = assert_command_pairing(specs)
        errors.extend(missing)
    return errors


def get_trait(item_id: str):
    """获取 trait 定义"""
    return TRAIT_REGISTRY.get(item_id)


def list_traits() -> list[str]:
    """列出所有 trait ID"""
    return list(TRAIT_REGISTRY.keys())
