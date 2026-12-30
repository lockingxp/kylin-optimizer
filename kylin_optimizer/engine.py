"""
核心引擎模块
============
调度 check / diff / apply / apply all / rollback / verify 的完整流程。
实现三闸门（monitor/live/persist）、T0 fail-closed、参数所有权护栏与漂移分类。
"""
from __future__ import annotations

import os
from typing import Any

from . import hardening, safeguards, tier2, traits, traits_extra
from .gates import T0GateManager
from .labels import FeatureLabelManager
from .manifest import ManifestManager
from .utils import (
    confirm,
    countdown,
    file_exists,
    get_available_memory_kb,
    get_system_info,
    load_json,
    read_pressure,
    read_proc_meminfo,
    run_cmd,
    save_json,
    sha256_file,
    timestamp_iso,
    timestamp_str,
)

# 服务中断白名单（仅在 --confirm-restart + 倒计时确认后执行）
RESTART_COMMANDS: dict[str, list[str]] = {
    "A1": ["systemctl", "restart", "lightdm"],
    "A2": ["systemctl", "restart", "systemd-journald"],
    "A3": ["pkill", "-x", "ukui-panel"],
    "A8": ["systemctl", "restart", "earlyoom"],
}

# 平台缺失判定特征（用于 verify 分类）
PLATFORM_MISSING_MARKERS = (
    "不适用", "不存在", "未安装", "内核不支持", "未检测到",
    "T0 门控未通过", "无 swap", "不支持", "软件源",
)


class KylinOptimizerEngine:
    """核心优化引擎"""

    def __init__(self, manifest_dir: str | None = None,
                 config_dir: str | None = None):
        if manifest_dir is None:
            manifest_dir = os.path.expanduser(
                "~/.local/share/kylin-optimizer/manifests"
            )
        if config_dir is None:
            config_dir = os.path.expanduser("~/.config/kylin-optimizer")
        self.manifest_dir = manifest_dir
        self.config_dir = config_dir
        self.manifest_mgr = ManifestManager(manifest_dir, config_dir=config_dir)
        self.t0_gates = T0GateManager(config_dir)
        os.makedirs(manifest_dir, exist_ok=True)
        os.makedirs(config_dir, exist_ok=True)
        self.expected_config = self._load_expected_config()

    def _load_expected_config(self) -> dict[str, Any]:
        path = os.path.join(self.config_dir, "expected-config.json")
        data = load_json(path)
        return data if isinstance(data, dict) else {}

    def _save_expected_config(self) -> None:
        path = os.path.join(self.config_dir, "expected-config.json")
        save_json(path, self.expected_config)

    # ================================================================
    # check — 只读体检（stdout 纯 JSON，含依据分级与 T0 门控状态）
    # ================================================================
    def check(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": True,
            "timestamp": timestamp_iso(),
            "system_info": get_system_info(),
            "psi": {m: read_pressure(m) for m in ("cpu", "memory", "io")},
            "psi_diagnosis": self._psi_diagnosis(),
            "memory": {},
            "disk": {},
            "items": [],
            "t0_gates": self.t0_gates.all_status(),
            "feature_labels": FeatureLabelManager(self.config_dir).summary(
                traits.list_traits()
            ),
            "pending_recovery": (
                self.manifest_mgr.detect_pending()
                if safeguards.is_active("N2", self.config_dir) else []
            ),
            "safeguards": safeguards.status(self.config_dir),
            "hardening": {
                "tier1": hardening.tier1_status(self.config_dir),
                "tier2": tier2.tier2_status(self.config_dir),
            },
            "summary": {"total": 0, "actionable": 0, "compliant": 0, "disabled": 0},
        }
        if safeguards.is_active("N40", self.config_dir):
            from .hardening import startup_selftests
            from .utils import has_command
            from .utils import read_proc_meminfo as _rpm
            result["hardening"]["startup_selftests"] = startup_selftests({
                "meminfo": lambda: bool(_rpm()),
                "sysctl": lambda: has_command("sysctl"),
                "lsblk": lambda: has_command("lsblk"),
            })
        if safeguards.is_active("N16", self.config_dir):
            from .hardening import global_kill_switch, sandbox_root, verify_mount_point
            from .utils import read_file
            result["hardening"]["n16"] = {
                "zram_kill_switch": global_kill_switch(read_file("/proc/cmdline")),
                "sandbox_root": sandbox_root(),
                "conf_mount_point": verify_mount_point(traits.TraitA7.CONF),
            }
        if safeguards.is_active("N15", self.config_dir):
            from .hardening import trusted_path
            cfg_files = [
                os.path.join(self.config_dir, "t0-gates.json"),
                os.path.join(self.config_dir, "feature-labels.json"),
            ]
            result["hardening"]["n15_trusted"] = {
                p: trusted_path(p, require_root=False)[0]
                for p in cfg_files if file_exists(p)
            }
        if safeguards.is_active("N42", self.config_dir):
            from .utils import read_file_lines
            parsed = tier2.parse_meminfo_fallback(read_file_lines("/proc/meminfo"))
            result["hardening"]["n42_meminfo_fallback"] = {
                "MemAvailable": parsed.get("MemAvailable", 0),
                "SwapFree": parsed.get("SwapFree", 0),
                "UserMemTotal": parsed.get("UserMemTotal", 0),
            }
        if safeguards.is_active("N44", self.config_dir):
            from .utils import has_command
            result["hardening"]["n44_support_probe"] = tier2.probe_support_levels({
                "sysctl": lambda: has_command("sysctl"),
                "lsblk": lambda: has_command("lsblk"),
                "iostat": lambda: has_command("iostat"),
            })
        if safeguards.is_active("N54", self.config_dir):
            result["hardening"]["n54_lock_dir"] = tier2.validate_lock_dir("/run")[0]
        if safeguards.is_active("N37", self.config_dir):
            result["hardening"]["n37_policy_aggregation"] = tier2.aggregate_policy_values(
                ["cfq", "cfq", "cfq"]
            )[0]
        meminfo = read_proc_meminfo()
        result["memory"] = {k: v for k, v in list(meminfo.items())[:8]}
        result["memory"]["available_kb"] = get_available_memory_kb()
        code, out, _ = run_cmd(["df", "-h"], timeout=10)
        if code == 0:
            result["disk"]["df"] = out[:500]

        for item_id in traits.list_traits():
            trait = traits.get_trait(item_id)
            if not trait:
                continue
            try:
                detect_result = trait.detect()
                result["items"].append(detect_result)
                result["summary"]["total"] += 1
                status = detect_result.get("status", "disabled")
                if status in result["summary"]:
                    result["summary"][status] += 1
            except Exception as e:  # noqa: BLE001 - 单项采集失败不得中断全量体检
                result["items"].append({
                    "id": item_id, "status": "error",
                    "detail": {"error": str(e)},
                })

        report_path = os.path.join(self.config_dir, f"check-{timestamp_str()}.json")
        save_json(report_path, result)
        result["report_path"] = report_path
        return result

    @staticmethod
    def _psi_diagnosis() -> dict[str, Any]:
        """T1-D PSI 只读解释性诊断（some/full、avg300 滞后、Swap 预热态）"""
        mem = read_pressure("memory")
        io = read_pressure("io")
        swap_used = 0
        for line in read_proc_meminfo().get("SwapTotal", "0 kB").split():
            try:
                swap_used = int(line)
                break
            except ValueError:
                pass
        return {
            "some_meaning": "至少有一个任务在等待该资源（L2 kernel.org psi.html 逐字）",
            "full_meaning": "所有非空闲任务停滞（L2 kernel.org psi.html 逐字）",
            "cpu_full_constant_zero": "系统级 /proc/pressure/cpu 的 full 恒 0（内核 5.13+ 向后兼容置零）",
            "avg300_lag": "avg300 为 300 秒滑动窗口，存在滞后，不能解释瞬时卡顿",
            "swap_warmup_notice": (
                "Swap 使用率高但 si/so=0 属预热正常态，严禁据此 swapoff -a"
                if swap_used > 0 else "未观察到 swap 预热态"
            ),
            "memory_some": mem.get("some"),
            "io_some": io.get("some"),
        }

    # ================================================================
    # diff — 前后对照（无台账返回 code 5 fail-closed 标记）
    # ================================================================
    def diff_item(self, item_id: str) -> dict[str, Any]:
        trait = traits.get_trait(item_id)
        if not trait:
            return {"success": False, "message": f"非法 item id: {item_id}", "code": 4}

        detect_result = trait.detect()
        manifests = self.manifest_mgr.list_manifests(item_id)
        has_ledger = item_id in self.expected_config or bool(manifests)
        response: dict[str, Any] = {
            "success": True,
            "item_id": item_id,
            "title": trait.title,
            "description": trait.description,
            "source_ref": trait.source_ref,
            "threshold": trait.threshold,
            "threshold_label": trait.threshold_label,
            "evidence_level": trait.evidence_level,
            "rollback_boundary": trait.rollback_boundary,
            "risk_level": trait.risk_level,
            "confirm_restart": trait.confirm_restart,
            "gates": trait.gates,
            "t0_gate": self.t0_gates.status(item_id),
            "ledger_status": "present" if has_ledger else "missing",
            "current_state": detect_result,
            "gate_matrix": self._build_gate_matrix(trait),
            "previous_backups": [
                {"timestamp": m["timestamp"], "targets": len(m.get("targets", []))}
                for m in manifests
            ],
        }
        if safeguards.is_active("N38", self.config_dir):
            status = detect_result.get("status", "disabled")
            response["tier2_precheck"] = tier2.evaluate_precheck(
                status, "compliant", available=status != "disabled"
            )
        return response

    @staticmethod
    def _build_gate_matrix(trait: Any) -> dict[str, str]:
        labels = {
            "monitor": "可用（零写入）",
            "live": "可用（临时，重启失效）",
            "persist": "可用（持久化）",
        }
        matrix = {g: labels[g] for g in trait.gates if g in labels}
        for g in ("monitor", "live", "persist"):
            if g not in matrix:
                matrix[g] = "不适用（等价 monitor+diff，禁止把持久写盘伪装成 live）" if g == "live" else "不适用"
        return matrix

    # ================================================================
    # apply — 逐项应用
    # ================================================================
    def apply_item(self, item_id: str, gate: str = "persist",
                   confirm_restart: bool = False,
                   dry_run: bool = False,
                   user_confirmed: bool = False) -> dict[str, Any]:
        trait = traits.get_trait(item_id)
        if not trait:
            return {"success": False, "message": f"非法 item id: {item_id}", "code": 4}

        # §2.2：A1/A2/A3 的 --live 不适用 → 等价 monitor+diff，零写入
        if gate == "live" and "live" not in trait.gates:
            diff = self.diff_item(item_id)
            diff["success"] = True
            diff["live_not_applicable"] = True
            diff["equivalent"] = "monitor+diff"
            diff["message"] = f"{item_id} 的 --live 不适用，等价 monitor+diff（零写入）"
            return diff

        if gate not in trait.gates:
            return {"success": False,
                    "message": f"闸门 {gate} 不适用于 {item_id}", "code": 4}

        detect_result = trait.detect()
        if detect_result.get("status") == "compliant":
            return {"success": True, "message": f"{item_id} 已合规，no-op",
                    "already_compliant": True}
        if detect_result.get("status") == "disabled":
            return {"success": False,
                    "message": f"{item_id} 当前不可用: {detect_result.get('detail', {}).get('reason', '')}",
                    "code": 3}

        # 服务中断护栏：--confirm-restart + 倒计时确认（默认仅输出手动指引）
        restart_confirmed = False
        if trait.confirm_restart and confirm_restart and not dry_run:
            if not countdown(8, f"即将执行 {item_id} 的服务中断操作，确认继续？"):
                return {"success": False, "message": "用户取消服务中断（倒计时超时）", "code": 8}
            restart_confirmed = True

        # N2 崩溃残留护栏：存在未固化的 pending 原值栈时先提示回滚，禁止二次写入
        if (gate in ("live", "persist") and not dry_run
                and safeguards.is_active("N2", self.config_dir)):
            pending = self.manifest_mgr.detect_pending(item_id)
            if pending:
                hints = [p["rollback_hint"] for p in pending]
                return {
                    "success": False,
                    "message": (
                        "N2 崩溃残留护栏中止：检测到未完成的 apply 原值栈，"
                        "请先人工核对并执行回滚：" + "; ".join(hints)
                    ),
                    "code": 9,
                    "pending_recovery": pending,
                }

        # 备份硬门控
        manifest: dict[str, Any] | None = None
        if gate in ("live", "persist") and not dry_run:
            targets = self._get_item_targets(item_id, trait)
            # N13/N18 路径守卫：绝对路径、无 .. 逃逸、非硬禁区
            if safeguards.is_active("N13", self.config_dir) or safeguards.is_active("N18", self.config_dir):
                from .hardening import is_hard_forbidden, verify_mount_point
                for t in targets:
                    path = t["path"]
                    ok, reason = verify_mount_point(path)
                    if not ok or (safeguards.is_active("N18", self.config_dir)
                                  and is_hard_forbidden(path)):
                        return {"success": False,
                                "message": f"路径守卫拒绝: {path}（{reason or '硬禁区'}）",
                                "code": 6}
            # N46 进程存活闸门：服务中断类项执行前若目标进程仍在运行则拒绝
            if safeguards.is_active("N46", self.config_dir) and trait.confirm_restart:
                from .hardening import running_processes
                watch = {"A1": ["lightdm"], "A2": ["systemd-journald"],
                         "A3": ["ukui-panel"], "A8": ["earlyoom"]}.get(item_id, [])
                alive = running_processes(watch)
                if alive:
                    return {"success": False,
                            "message": f"N46 进程存活闸门拒绝：{', '.join(alive)} 仍在运行，"
                                       "须先停止相关服务后再执行",
                            "code": 7}
            # N49 风险分级与受保护路径：高风险项默认拒绝，受保护路径须专家确认
            if safeguards.is_active("N49", self.config_dir):
                from .hardening import risk_gate
                ok, reason = risk_gate(
                    item_id, ["A7", "A8"], [t["path"] for t in targets],
                    expert=bool(user_confirmed),
                )
                if not ok:
                    return {"success": False,
                            "message": f"N49 风险闸门拒绝: {reason}", "code": 10}
            manifest = self.manifest_mgr.create_backup(
                item_id=item_id,
                targets=targets,
                prerequisites=list(trait.prerequisites),
                rollback_boundary=trait.rollback_boundary,
                check_ref=f"check-{timestamp_str()}",
            )
            if not manifest:
                return {"success": False, "message": "备份校验失败，拒绝执行", "code": 6}
            if item_id == "A9":
                manifest["original_sysctl"] = {
                    k: v for k, v in detect_result.get("detail", {}).get("current_values", {}).items()
                }
            if item_id == "A10":
                manifest["original_schedulers"] = {
                    d["name"]: d["current_scheduler"]
                    for d in detect_result.get("detail", {}).get("devices", [])
                }

        # 执行 apply（透传用户确认等标志）
        apply_kwargs: dict[str, Any] = {}
        if user_confirmed:
            apply_kwargs["user_confirmed"] = True
        try:
            apply_result = trait.apply(
                gate=gate, confirm_restart=confirm_restart,
                dry_run=dry_run, **apply_kwargs
            )
        except Exception as e:  # noqa: BLE001 - apply 异常按 fail-closed 转为退出码 7
            return {"success": False, "message": f"apply 异常: {e}", "code": 7}

        if not apply_result.get("success"):
            # N27 失败必回旧档：apply 失败且已建备份时尝试还原旧档
            if (safeguards.is_active("N27", self.config_dir) and manifest
                    and not dry_run):
                from .hardening import restore_on_failure
                _, _, fallback_msg = restore_on_failure(
                    lambda: apply_result,
                    lambda: self.manifest_mgr.rollback_item(
                        item_id, manifest["timestamp"])["success"],
                )
                return {"success": False,
                        "message": apply_result.get("message", "apply 失败") + "；" + fallback_msg,
                        "code": apply_result.get("code", 7),
                        "n27_fallback": fallback_msg}
            return {"success": False,
                    "message": apply_result.get("message", "apply 失败"),
                    "code": apply_result.get("code", 7)}

        # 倒计时确认通过后执行白名单服务中断
        if restart_confirmed and item_id in RESTART_COMMANDS:
            code, _, err = run_cmd(RESTART_COMMANDS[item_id], timeout=30)
            apply_result.setdefault("actions", []).append({
                "type": "restart_executed", "command": RESTART_COMMANDS[item_id],
                "success": code == 0, "detail": err,
            })

        # verify（dry-run 时不校验）
        expected_verify: dict[str, Any] = {}
        after = apply_result.get("after") or {}
        if item_id == "A3" and isinstance(after, dict) and "hidable" in after:
            expected_verify["expected_value"] = after["hidable"]
        elif item_id == "A6" and isinstance(after, dict) and "vm.swappiness" in after:
            expected_verify["expected_value"] = after["vm.swappiness"]
        elif item_id == "A9" and isinstance(after, dict):
            expected_verify["expected_values"] = after
        elif item_id == "A10" and isinstance(after, dict) and "rules" in after:
            expected_verify["expected_map"] = {}

        if not dry_run:
            verify_result = trait.verify(**expected_verify)
            if not verify_result.get("compliant"):
                return {"success": False,
                        "message": "verify 失败：应用后状态不符合预期",
                        "code": 7, "verify_detail": verify_result}
        else:
            verify_result = {"compliant": True, "detail": {"dry_run": True}}

        # 固化 apply 后预期值（清单 SHA）与期望配置台账
        if gate == "persist" and not dry_run:
            targets = self._get_item_targets(item_id, trait)
            expected_files = {
                t["path"]: sha256_file(t["path"])
                for t in targets if file_exists(t["path"])
            }
            if manifest:
                self.manifest_mgr.finalize_apply_state(
                    item_id, manifest["timestamp"], expected_files
                )
            self._record_expected_config(item_id, trait, detect_result, after, expected_files)

        # 记录用户确认
        if manifest and user_confirmed:
            self.manifest_mgr.record_confirmation(
                item_id, manifest["timestamp"], trait.title, True
            )

        result: dict[str, Any] = {
            "success": True,
            "item_id": item_id,
            "gate": gate,
            "message": apply_result.get("message", "应用成功"),
            "before": apply_result.get("before"),
            "after": apply_result.get("after"),
            "actions": apply_result.get("actions", []),
            "verify": verify_result,
            "manifest": manifest["timestamp"] if manifest else None,
            "dry_run": dry_run,
            "threshold_label": trait.threshold_label,
            "evidence_level": trait.evidence_level,
        }
        if dry_run:
            result["message"] = "DRY-RUN: " + result["message"]
        return result

    def _get_item_targets(self, item_id: str, trait: Any) -> list[dict[str, str]]:
        targets: list[dict[str, str]] = []
        paths: dict[str, list[str]] = {
            "A1": [os.path.expanduser("~/.config/ukui-kwinrc"), "/etc/xdg/ukui-kwinrc"],
            "A2": ["/etc/systemd/journald.conf"],
            "A3": [os.path.expanduser("~/.config/ukui/panel.conf")],
            "A4": [os.path.expanduser("~/.dconf-screensaver-backup")],
            "A6": [traits.SYSCTL_SWAPPINESS_CONF],
            "A7": ["/etc/fstab", traits.TraitA7.CONF],
            "A8": [traits.TraitA8.DROPIN],
            "A9": [traits.SYSCTL_DIRTY_CONF],
            "A10": [traits.TraitA10.RULES_FILE],
            "A11": [traits_extra.SYSCTL_A11_CONF],
            "A12": [traits_extra.SYSCTL_A12_CONF],
            "A13": [traits_extra.SYSCTL_A13_CONF],
            "A14": [traits_extra.SYSCTL_A14_CONF],
            "A15": [traits_extra.SYSCTL_A15_CONF],
        }
        for path in paths.get(item_id, []):
            if file_exists(path):
                targets.append({"path": path, "description": trait.title})
        return targets

    def _record_expected_config(self, item_id: str, trait: Any,
                                 detect_result: dict[str, Any],
                                 after: Any,
                                 expected_files: dict[str, str]) -> None:
        """记录期望配置台账（期望值来源＝本台账，供 verify 真实比对）"""
        self.expected_config[item_id] = {
            "title": trait.title,
            "source_ref": trait.source_ref,
            "threshold": trait.threshold,
            "threshold_label": trait.threshold_label,
            "evidence_level": trait.evidence_level,
            "timestamp": timestamp_iso(),
            "detect_result": detect_result,
            "expected_state": after,
            "expected_files_sha256": expected_files,
        }
        self._save_expected_config()

    # ================================================================
    # apply all — 逐项交互确认批量应用（禁止无人值守 -y）
    # ================================================================
    def apply_all(self, gate: str = "persist",
                  confirm_restart: bool = False,
                  dry_run: bool = False,
                  exclude: list[str] | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": True, "items": [],
            "summary": {"applied": 0, "skipped": 0, "failed": 0, "no_op": 0},
            "message": "",
        }
        check_result = self.check()
        actionable = [item["id"] for item in check_result.get("items", [])
                      if item.get("status") == "actionable"]
        if exclude:
            if not safeguards.is_active("N20", self.config_dir):
                return {"success": False, "code": 3,
                        "message": "N20 排除项能力未实测打标启用，fail-closed", "items": []}
            # N20 --except fail-closed：禁通配符、非法项整块拒绝
            from .hardening import validate_exclusions
            picked, err = validate_exclusions(exclude, traits.list_traits())
            if err:
                return {"success": False, "code": 4,
                        "message": f"N20 排除项校验失败: {err}", "items": []}
            actionable = [i for i in actionable if i not in picked]
        elif safeguards.is_active("N35", self.config_dir):
            # N35 正负通配默认拒绝、排除优先（无负规则时默认全允许）
            from .hardening import match_rules
            actionable = [i for i in actionable if match_rules(i, ["*"], [])]
        if not actionable:
            result["message"] = "没有需要优化的项"
            return result
        result["message"] = f"共 {len(actionable)} 项待处理"

        for item_id in actionable:
            trait = traits.get_trait(item_id)
            if not trait:
                continue
            diff = self.diff_item(item_id)
            print(f"\n{'=' * 60}")
            print(f"项: {item_id} - {trait.title}")
            print(f"风险级别: {trait.risk_level}｜依据分级: {trait.evidence_level}｜阈值标签: {trait.threshold_label}")
            print(f"回滚边界: {trait.rollback_boundary}")
            print(f"来源: {trait.source_ref}")
            print(f"当前状态: {diff['current_state'].get('detail', {}).get('reason', '')}")
            print(f"{'=' * 60}")
            if not confirm("是否应用此项？", default=False):
                result["items"].append({"item_id": item_id, "status": "skipped",
                                        "reason": "用户取消"})
                result["summary"]["skipped"] += 1
                continue
            apply_result = self.apply_item(
                item_id, gate=gate, confirm_restart=confirm_restart,
                dry_run=dry_run, user_confirmed=True,
            )
            if apply_result.get("already_compliant"):
                result["summary"]["no_op"] += 1
            elif apply_result.get("success"):
                result["summary"]["applied"] += 1
            else:
                result["summary"]["failed"] += 1
                result["message"] += f"; {item_id} 失败，中止后续项"
                result["success"] = False
                break
            result["items"].append(apply_result)
        if safeguards.is_active("N10", self.config_dir):
            counter = safeguards.ErrorCounter()
            err_list: list[tuple[str, int]] = []
            for entry in result["items"]:
                if entry.get("status") == "skipped":
                    continue
                ok = bool(entry.get("success")) and not any(
                    a.get("success") is False for a in entry.get("actions", [])
                    if isinstance(a, dict)
                )
                counter.record(str(entry.get("item_id", "unknown")), ok,
                               str(entry.get("message", "")))
                if not ok:
                    err_list.append((str(entry.get("item_id", "unknown")),
                                     int(entry.get("code", 1))))
            result["error_summary"] = counter.summary()
            if safeguards.is_active("N48", self.config_dir):
                result["error_summary"]["classification"] = tier2.classify_errors(err_list)
        if safeguards.is_active("N47", self.config_dir):
            result["n47_phase_order"] = [
                op.get("phase", "normal")
                for op in tier2.order_operations(
                    [{"phase": "normal" if i.get("success") else "deep",
                      "item_id": i.get("item_id", "")} for i in result["items"]]
                )
            ]
        return result

    # ================================================================
    # rollback — 回滚（严格所有权校验 + dry-run）
    # ================================================================
    def rollback_item(self, item_id: str, ts: str | None = None,
                      dry_run: bool = False,
                      scope: str | None = None) -> dict[str, Any]:
        trait = traits.get_trait(item_id)
        if not trait:
            return {"success": False, "message": f"非法 item id: {item_id}", "code": 4}

        if ts is None:
            manifests = self.manifest_mgr.list_manifests(item_id)
            return {
                "success": True, "item_id": item_id,
                "rollbackable": [
                    {"timestamp": m["timestamp"],
                     "targets": [t["path"] for t in m.get("targets", [])],
                     "rollback_boundary": m.get("rollback_boundary", "")}
                    for m in manifests
                ],
                "message": "可回滚清单（未执行还原）",
            }

        manifest = self.manifest_mgr.get_manifest(item_id, ts)
        if not manifest:
            return {"success": False,
                    "message": f"未找到备份或清单完整性校验失败: {item_id}/{ts}",
                    "code": 9}

        ownership = self.manifest_mgr.check_ownership(item_id, ts)
        if not ownership["ok"]:
            return {"success": False,
                    "message": "所有权冲突中止：" + "; ".join(ownership["conflicts"]),
                    "code": 10}

        if dry_run:
            return {
                "success": True, "item_id": item_id, "timestamp": ts,
                "dry_run": True, "ownership_ok": True,
                "targets": [t["path"] for t in manifest.get("targets", [])],
                "message": "DRY-RUN: 所有权校验通过，将执行回滚（未改动系统）",
            }

        # N5 分级回滚：none 不还原；soft 仅还原文件备份；full/auto 走完整 trait 回滚
        scope_int: int | None = None
        if scope is not None or safeguards.is_active("N5", self.config_dir):
            mode = scope or "auto"
            scope_int = (
                safeguards.decide_rollback_scope(manifest, "auto")
                if mode == "auto" else safeguards.ROLLBACK_SCOPE_NAMES[mode]
            )
        if scope_int == safeguards.ROLLBACK_NONE:
            return {
                "success": True, "item_id": item_id, "timestamp": ts,
                "rollback_scope": "none",
                "message": "N5 分级回滚 none：未执行任何还原（未改动系统）",
            }
        if scope_int == safeguards.ROLLBACK_SOFT:
            res = self.manifest_mgr.rollback_item(
                item_id, ts, dry_run=False, scope=safeguards.ROLLBACK_SOFT
            )
            return {
                "success": res["success"], "item_id": item_id, "timestamp": ts,
                "rollback_scope": "soft", "details": res["details"],
                "message": ("N5 分级回滚 soft：仅还原文件备份（未执行系统级回滚命令）"
                            if res["success"] else res["message"]),
                "error_summary": res.get("error_summary"),
            }

        result = trait.rollback(manifest)
        if scope_int == safeguards.ROLLBACK_FULL:
            result["rollback_scope"] = "full"
        if safeguards.is_active("N10", self.config_dir):
            result["error_summary"] = safeguards.count_action_errors([
                {"type": "rollback_step", "success": "失败" not in str(d),
                 "detail": str(d)} for d in result.get("details", [])
            ])
        return result

    # ================================================================
    # verify — 期望配置台账 vs 实测值真实漂移分类
    # ================================================================
    def verify(self, ignore_missing: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": True, "drifts": [],
            "summary": {"compliant": 0, "admin_modified": 0,
                        "unauthorized": 0, "platform_missing": 0},
            "message": "",
        }
        for item_id, ledger in self.expected_config.items():
            trait = traits.get_trait(item_id)
            if not trait:
                continue
            try:
                detect_result = trait.detect()
            except Exception as e:  # noqa: BLE001 - 单台项检测异常登记为漂移 error
                result["drifts"].append({"item_id": item_id, "category": "error",
                                         "detail": str(e)})
                continue
            status = detect_result.get("status", "disabled")
            detail = detect_result.get("detail", {})
            reason = str(detail.get("reason", ""))
            expected_state = ledger.get("expected_state")
            category = self._classify_drift(status, reason, expected_state, detail)

            if category == "platform_missing" and ignore_missing:
                result["summary"]["platform_missing"] += 1
            elif category in result["summary"]:
                result["summary"][category] += 1
            drift: dict[str, Any] = {
                "item_id": item_id,
                "category": category,
                "skipped": category == "platform_missing" and ignore_missing,
                "expected_state": expected_state,
                "current_state": detail,
            }
            if safeguards.is_active("N12", self.config_dir):
                drift["attribution"] = safeguards.attribute_drift(
                    item_id, expected_state, detail, ledger
                )
            result["drifts"].append(drift)

        if result["summary"]["unauthorized"] > 0 and not ignore_missing:
            result["success"] = False
            result["message"] = "检测到未授权漂移"
            result["code"] = 11
        return result

    @staticmethod
    def _classify_drift(status: str, reason: str,
                        expected_state: Any, detail: dict[str, Any]) -> str:
        """按期望配置台账真实比对分类（非按 status 一刀切）"""
        if status == "disabled" or any(m in reason for m in PLATFORM_MISSING_MARKERS):
            return "platform_missing"
        if status == "compliant":
            # 管理员手改到另一个合规值：比对台账期望键值，仅提示不覆盖
            if isinstance(expected_state, dict) and expected_state:
                cur_vals = {k: v for k, v in detail.items()
                            if k in expected_state and expected_state[k] is not None}
                if cur_vals and any(str(v) != str(expected_state[k])
                                    for k, v in cur_vals.items()):
                    return "admin_modified"
            return "compliant"
        # actionable：与期望台账比对，偏离即未授权漂移
        return "unauthorized"

    # ================================================================
    # diagnose / guide
    # ================================================================
    def diagnose(self, topic: str) -> dict[str, Any]:
        from .diagnostics import diagnose as diag_fn
        return diag_fn(topic)

    def guide(self) -> dict[str, Any]:
        from .guide import show_guide
        return show_guide()

    # ================================================================
    # 实测打标与实验性功能分组
    # ================================================================
    def label_status(self) -> dict[str, Any]:
        """返回实测打标分组与台账明细（只读）"""
        mgr = FeatureLabelManager(self.config_dir)
        mgr.sync_builtin_labels()
        return {"success": True, **mgr.summary(traits.list_traits())}

    def label_set(self, item_id: str, label: str, evidence: str,
                  rationale: str = "", measured: bool = False) -> dict[str, Any]:
        """对优化项打标：verified 须 T0 通过＋实测证据＋measured"""
        mgr = FeatureLabelManager(self.config_dir)
        ok, message = mgr.set_label(item_id, label, evidence, rationale, measured)
        return {"success": ok, "item_id": item_id, "label": label,
                "message": message, "entry": mgr.entry(item_id) if ok else None}

    def label_register(self, item_id: str, source: str,
                       description: str = "") -> dict[str, Any]:
        """登记新增／借鉴优化点（默认 unlabeled，须实测打标后启用）"""
        mgr = FeatureLabelManager(self.config_dir)
        ok = mgr.register_candidate(item_id, source, description)
        return {"success": ok, "item_id": item_id, "source": source,
                "message": "已登记为未打标候选，默认关闭" if ok else
                "登记失败：ID 已存在或缺少来源",
                "entry": mgr.entry(item_id) if ok else None}
