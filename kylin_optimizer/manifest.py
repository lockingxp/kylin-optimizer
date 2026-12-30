"""
备份清单（manifest.json）管理模块
================================
负责备份的创建、严格 SHA256 完整性校验、所有权校验、查询和清理。

硬门控（任务书 §2.3）：
- 备份写入并校验原文件与副本 SHA256 一致后才允许 apply；
- 清单自身 SHA256 严格比对（禁止自动重写），篡改即 fail-closed；
- apply 成功后固化预期值（目标文件 SHA256），rollback 时当前值不一致即中止（退出码 10），
  防止还原覆盖管理员后改；
- 备份保留策略与容量上限由配置文件定义。
"""
from __future__ import annotations

import json
import os
import shutil
from typing import Any

from . import safeguards
from .utils import (
    copy_file,
    ensure_dir,
    file_exists,
    file_owner,
    file_permissions,
    load_json,
    run_cmd,
    save_json,
    sha256_content,
    sha256_file,
    timestamp_iso,
    timestamp_str,
)


def serialize_manifest(manifest: dict[str, Any]) -> str:
    """与 save_json 完全一致的序列化，用于清单自身 SHA256 计算"""
    return json.dumps(manifest, ensure_ascii=False, indent=2, default=str)


class ManifestManager:
    """备份清单管理器"""

    def __init__(self, manifest_dir: str, config_dir: str | None = None,
                 max_backups_per_item: int | None = None):
        self.manifest_dir = manifest_dir
        if config_dir is None:
            config_dir = os.path.expanduser("~/.config/kylin-optimizer")
        self.config_dir = config_dir
        self.settings = self._load_settings()
        if max_backups_per_item is None:
            max_backups_per_item = int(self.settings.get("max_backups_per_item", 5))
        self.max_backups_per_item = max_backups_per_item
        self.max_backup_bytes = int(self.settings.get("max_backup_bytes", 100 * 1024 * 1024))
        ensure_dir(manifest_dir)

    def _load_settings(self) -> dict[str, Any]:
        """从配置文件读取备份保留策略（不硬编码容量上限）"""
        path = os.path.join(self.config_dir, "backup-policy.json")
        data = load_json(path)
        return data if isinstance(data, dict) else {}

    def _manifest_path(self, item_id: str, ts: str) -> str:
        return os.path.join(self.manifest_dir, f"{item_id}-{ts}.manifest.json")

    def _backup_dir(self, item_id: str, ts: str) -> str:
        return os.path.join(self.manifest_dir, f"{item_id}-{ts}.bak")

    def _compute_manifest_sha(self, manifest: dict[str, Any]) -> str:
        """计算清单自身 SHA256（仅排除 manifest_sha256 字段，序列化与 save_json 一致）"""
        m = dict(manifest)
        m.pop("manifest_sha256", None)
        return sha256_content(serialize_manifest(m))

    def create_backup(self, item_id: str, targets: list[dict[str, Any]],
                      expected_values: dict[str, Any] | None = None,
                      rollback_commands: list[list[str]] | None = None,
                      prerequisites: list[str] | None = None,
                      rollback_boundary: str = "",
                      check_ref: str = "") -> dict[str, Any] | None:
        """
        创建备份清单。
        targets: [{"path": "/path", "description": "..."}]
        返回 manifest 字典，校验失败返回 None。
        """
        ts = timestamp_str()
        backup_dir = self._backup_dir(item_id, ts)
        ensure_dir(backup_dir)

        manifest: dict[str, Any] = {
            "version": "1.0",
            "item_id": item_id,
            "timestamp": ts,
            "timestamp_iso": timestamp_iso(),
            # N2：备份完成即 pending，apply 成功固化后才 committed；异常残留用于崩溃恢复提示
            "apply_state": "pending",
            "tool_version": "1.0.0",
            "targets": [],
            "expected_values": dict(expected_values or {}),
            "rollback_commands": list(rollback_commands or []),
            "prerequisites": list(prerequisites or []),
            "rollback_boundary": rollback_boundary,
            "check_ref": check_ref,
            "backup_dir": backup_dir,
            "user_confirmations": [],
        }

        all_ok = True
        for target in targets:
            path = target.get("path", "")
            entry: dict[str, Any] = {
                "path": path,
                "description": target.get("description", ""),
                "original_sha256": "",
                "backup_path": "",
                "backup_sha256": "",
                "owner": "",
                "permissions": "",
            }
            if file_exists(path):
                entry["original_sha256"] = sha256_file(path)
                entry["owner"] = file_owner(path)
                entry["permissions"] = file_permissions(path)
                backup_path = os.path.join(backup_dir, os.path.basename(path))
                if copy_file(path, backup_path):
                    entry["backup_path"] = backup_path
                    entry["backup_sha256"] = sha256_file(backup_path)
                    if entry["original_sha256"] != entry["backup_sha256"]:
                        all_ok = False
                else:
                    all_ok = False
            else:
                entry["original_sha256"] = "(file not found)"
                entry["owner"] = "(not found)"
                entry["permissions"] = "(not found)"
            manifest["targets"].append(entry)

        if not all_ok:
            return None

        # 写入前清理旧备份
        self._cleanup_old_backups(item_id)

        manifest["manifest_sha256"] = self._compute_manifest_sha(manifest)
        mpath = self._manifest_path(item_id, ts)
        if not save_json(mpath, manifest):
            return None

        # 落盘后立即回读并严格校验
        if not self.verify_manifest(item_id, ts):
            return None

        return manifest

    def finalize_apply_state(self, item_id: str, ts: str,
                             expected_values: dict[str, Any]) -> bool:
        """
        apply 成功后固化「apply 后预期 SHA256」并重算清单签名。
        仅本工具在合法 apply 成功后调用；rollback 与读取路径一律严格比对。
        """
        mpath = self._manifest_path(item_id, ts)
        manifest = load_json(mpath)
        if not manifest or not self.verify_manifest(item_id, ts):
            return False
        manifest["expected_values"] = dict(expected_values)
        manifest["apply_state"] = "committed"
        manifest["manifest_sha256"] = self._compute_manifest_sha(manifest)
        return save_json(mpath, manifest)

    def detect_pending(self, item_id: str | None = None) -> list[dict[str, Any]]:
        """
        N2 崩溃残留检测：返回 apply 中断/掉电后未固化的 pending 清单。
        仅纳入严格 SHA256 校验通过的清单；绝不自动还原（避免覆盖管理员后改）。
        """
        pending: list[dict[str, Any]] = []
        for manifest in self.list_manifests(item_id):
            mid = str(manifest.get("item_id", ""))
            ts = str(manifest.get("timestamp", ""))
            if not mid or not ts:
                continue
            if not self.verify_manifest(mid, ts):
                continue
            if manifest.get("apply_state") != "pending":
                continue
            pending.append({
                "item_id": mid,
                "timestamp": ts,
                "targets": [t.get("path", "") for t in manifest.get("targets", [])],
                "rollback_hint": f"kylin-opt rollback {mid} {ts}",
                "notice": (
                    "检测到上次 apply 未完成（崩溃/中断残留的原值栈）；"
                    "本工具不自动回滚以免覆盖管理员后改，请先人工核对后执行提示的回滚命令"
                ),
            })
        return pending

    def verify_manifest(self, item_id: str, ts: str) -> bool:
        """严格校验 manifest 完整性：比对存储的 manifest_sha256，绝不自动重写"""
        mpath = self._manifest_path(item_id, ts)
        manifest = load_json(mpath)
        if not isinstance(manifest, dict):
            return False
        stored = manifest.get("manifest_sha256", "")
        if not stored or not isinstance(stored, str):
            return False
        computed = self._compute_manifest_sha(manifest)
        return stored == computed

    def get_manifest(self, item_id: str, ts: str) -> dict[str, Any] | None:
        """获取指定备份清单（完整性校验失败返回 None）"""
        mpath = self._manifest_path(item_id, ts)
        manifest = load_json(mpath)
        if not isinstance(manifest, dict):
            return None
        if not self.verify_manifest(item_id, ts):
            return None
        return manifest

    def list_manifests(self, item_id: str | None = None) -> list[dict[str, Any]]:
        """列出所有备份清单"""
        result: list[dict[str, Any]] = []
        if not os.path.isdir(self.manifest_dir):
            return result
        for fname in os.listdir(self.manifest_dir):
            if not fname.endswith(".manifest.json"):
                continue
            if item_id and not fname.startswith(f"{item_id}-"):
                continue
            mpath = os.path.join(self.manifest_dir, fname)
            manifest = load_json(mpath)
            if manifest:
                result.append(manifest)
        result.sort(key=lambda m: m.get("timestamp", ""), reverse=True)
        return result

    def list_rollbackable(self) -> list[dict[str, Any]]:
        """列出可回滚项"""
        return self.list_manifests()

    def _dir_size(self, path: str) -> int:
        total = 0
        if not os.path.isdir(path):
            return 0
        for root, _, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    continue
        return total

    def _cleanup_old_backups(self, item_id: str) -> None:
        """按数量与容量上限清理旧备份"""
        manifests = self.list_manifests(item_id)
        manifests.sort(key=lambda m: m.get("timestamp", ""))
        remove = []
        if len(manifests) > self.max_backups_per_item:
            remove.extend(manifests[:-self.max_backups_per_item])
        total = sum(self._dir_size(self._backup_dir(item_id, m.get("timestamp", "")))
                    for m in manifests)
        for m in manifests:
            if total <= self.max_backup_bytes:
                break
            if m in remove:
                continue
            total -= self._dir_size(self._backup_dir(item_id, m.get("timestamp", "")))
            remove.append(m)
        for m in remove:
            ts = m.get("timestamp", "")
            backup_dir = self._backup_dir(item_id, ts)
            mpath = self._manifest_path(item_id, ts)
            try:
                if os.path.isdir(backup_dir):
                    shutil.rmtree(backup_dir)
                if os.path.isfile(mpath):
                    os.remove(mpath)
            except OSError:
                pass

    def check_ownership(self, item_id: str, ts: str) -> dict[str, Any]:
        """
        所有权校验：当前文件 SHA256 与 apply 后预期值逐项比对。
        返回 {"ok": bool, "conflicts": [str], "code": int}
        """
        manifest = self.get_manifest(item_id, ts)
        if not manifest:
            return {"ok": False, "conflicts": ["清单不存在或完整性校验失败"], "code": 9}
        expected = manifest.get("expected_values", {})
        conflicts: list[str] = []
        for target in manifest.get("targets", []):
            path = target.get("path", "")
            exp_val = expected.get(path, "")
            if not file_exists(path) or not exp_val:
                continue
            current_sha = sha256_file(path)
            if exp_val != current_sha:
                conflicts.append(f"{path}（预期 {exp_val[:12]}，当前 {current_sha[:12]}）")
        return {"ok": not conflicts, "conflicts": conflicts,
                "code": 10 if conflicts else 0}

    def rollback_item(self, item_id: str, ts: str,
                      dry_run: bool = False,
                      scope: int | None = None) -> dict[str, Any]:
        """执行回滚（先严格所有权校验，冲突则退出码 10 中止，不覆盖管理员后改）"""
        result: dict[str, Any] = {"success": False, "message": "", "details": [], "code": 0}
        if scope == safeguards.ROLLBACK_NONE:
            result["success"] = True
            result["message"] = "N5 分级回滚 none：未执行任何还原"
            result["rollback_scope"] = "none"
            return result

        manifest = self.get_manifest(item_id, ts)
        if not manifest:
            result["message"] = f"未找到备份清单或清单校验失败: {item_id}/{ts}"
            result["code"] = 9
            return result

        ownership = self.check_ownership(item_id, ts)
        if not ownership["ok"]:
            result["message"] = (
                "所有权冲突中止：当前文件与 apply 后预期值不一致，可能已被管理员手动修改；"
                "请人工确认后再回滚：" + "; ".join(ownership["conflicts"])
            )
            result["code"] = 10
            return result

        if dry_run:
            result["success"] = True
            result["message"] = f"DRY-RUN: 将回滚 {item_id}/{ts}（所有权校验通过）"
            result["details"] = [
                f"还原: {t.get('path', '')} <- {t.get('backup_path', '')}"
                for t in manifest.get("targets", [])
            ]
            return result

        # 先执行回滚命令（N5 soft 分级跳过系统级命令，仅还原文件备份）
        commands = ([] if scope == safeguards.ROLLBACK_SOFT
                    else list(manifest.get("rollback_commands", [])))
        if safeguards.is_active("N26", self.config_dir):
            from .hardening import reverse_rollback_order
            commands = reverse_rollback_order(commands)
        for cmd in commands:
            if not isinstance(cmd, list):
                continue
            code, _, err = run_cmd(cmd, timeout=30)
            if code != 0:
                result["details"].append(f"回滚命令失败: {' '.join(cmd)} -> {err}")
            else:
                result["details"].append(f"回滚命令成功: {' '.join(cmd)}")

        # 还原备份文件并校验 SHA256
        all_ok = True
        for target in manifest.get("targets", []):
            backup_path = target.get("backup_path", "")
            original_path = target.get("path", "")
            if backup_path and file_exists(backup_path) and original_path:
                try:
                    shutil.copy2(backup_path, original_path)
                    if sha256_file(original_path) != target.get("backup_sha256", ""):
                        all_ok = False
                        result["details"].append(f"还原后 SHA256 不一致: {original_path}")
                    else:
                        result["details"].append(f"已还原并校验 SHA256: {original_path}")
                except OSError as e:
                    all_ok = False
                    result["details"].append(f"还原失败: {original_path} -> {e}")

        result["success"] = all_ok
        result["message"] = (
            f"回滚完成: {item_id}/{ts}" if all_ok else f"回滚完整性校验失败: {item_id}/{ts}"
        )
        if scope is not None:
            result["rollback_scope"] = {
                safeguards.ROLLBACK_SOFT: "soft",
                safeguards.ROLLBACK_FULL: "full",
                safeguards.ROLLBACK_NONE: "none",
            }.get(scope, "auto")
        if safeguards.is_active("N10", self.config_dir):
            result["error_summary"] = safeguards.count_action_errors([
                {"type": "rollback_step", "success": "失败" not in d and "不一致" not in d,
                 "detail": d} for d in result["details"]
            ])
        return result

    def record_confirmation(self, item_id: str, ts: str, item_desc: str,
                             user_response: bool) -> bool:
        """记录用户确认（合法追加后重算清单签名）"""
        mpath = self._manifest_path(item_id, ts)
        manifest = load_json(mpath)
        if not isinstance(manifest, dict) or not self.verify_manifest(item_id, ts):
            return False
        confirmations = manifest.setdefault("user_confirmations", [])
        if not isinstance(confirmations, list):
            return False
        confirmations.append({
            "item": item_desc,
            "response": user_response,
            "timestamp": timestamp_iso(),
        })
        manifest["manifest_sha256"] = self._compute_manifest_sha(manifest)
        return save_json(mpath, manifest)

    def remove_backup(self, item_id: str, ts: str) -> bool:
        """删除指定备份"""
        backup_dir = self._backup_dir(item_id, ts)
        mpath = self._manifest_path(item_id, ts)
        try:
            if os.path.isdir(backup_dir):
                shutil.rmtree(backup_dir)
            if os.path.isfile(mpath):
                os.remove(mpath)
            return True
        except OSError:
            return False
