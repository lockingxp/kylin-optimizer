"""
借鉴护栏模块（N1 – N12）
=======================
按《参考项目源码借鉴面复核报告》补强的十二项范式，自研实现，不复制第三方代码（任务书 S9）：

优先四项（tuned / zram-generator / bpftune）：

- N1（tuned `plugins/base.py:495-518` `_process_assignment_modifiers`）：
  `>`/`<` 条件赋值，仅当新值比当前值更严格才写入，否则跳过，避免放宽管理员已设阈值。
  本实现较 tuned 加固：无法解析或无法比较时 fail-closed，绝不把带操作符字面写入系统。
- N2（tuned `plugins/plugin_sysctl.py:47-56` `_instance_init`）：
  崩溃残留原值栈恢复意图。本工具不自动回滚（避免覆盖管理员后改），
  改为「pending 清单检测 → 提示回滚 / apply 前 fail-closed」。
- N8（zram-generator `src/config.rs:148-156`）：
  `disksize / MemTotal > 32` 单位合理性告警，超经验压缩比拒绝写入。
- N12（bpftune `src/sysctl_tuner.c:106-114` `pid2cmd`）：
  漂移归因增强，附当前值、期望值、文件元数据与人工核对建议；
  诚实声明无 CAP_BPF/CAP_TRACING 事件权限，不虚构 PID/命令行。

其余八项（tuned / earlyoom / zram-generator / BleachBit）：
- N3（tuned `profiles/loader.py:33,74-86`）：`safe_name` 白名单正则＋`processed_files` 防 include 成环。
- N4（tuned `plugins/plugin_sysctl.py:118-180`）：sysctl drop-in 字典序合并、glob 排除表与冲突获胜日志。
- N5（tuned `daemon/daemon.py:265-285` + `consts.py:99-101`）：`ROLLBACK_NONE/SOFT/FULL` 分级回滚。
- N6（earlyoom `main.c:370-393`）：百分比与绝对值双轨取更严格者＋除零保护。
- N7（earlyoom `kill.c:412-522`）：`VmRSSkiB`＋`oom_score` 复合判据与 `rss=0` 僵尸主线程边界态。
- N9（zram-generator `src/config.rs:214-235`）：主压缩＋二次重压缩算法链结构化表达。
- N10（BleachBit `CLI.py:106-124`）：逐项错误计数汇总，不依赖单一布尔判定成功。
- N11（BleachBit `CLI.py:39-58`）：捕获 SIGTERM/SIGHUP 转 KeyboardInterrupt 并恢复原信号表。

护栏启用门禁：与 A1-A10 同源，须经实测打标为 verified 才默认生效；
unlabeled / experimental / discarded 一律默认关闭（fail-closed）。
"""
from __future__ import annotations

import contextlib
import datetime
import fnmatch
import os
import pwd
import re
import signal
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import catalog
from .labels import LABEL_VERIFIED, FeatureLabelManager

# 借鉴来源指纹（仅范式，不含第三方文本）
SAFEGUARD_SOURCES: dict[str, str] = {
    "N1": "tuned 7e72aef plugins/base.py:495-518 _process_assignment_modifiers (GPL-2.0, 仅范式)",
    "N2": "tuned 7e72aef plugins/plugin_sysctl.py:47-56 _instance_init (GPL-2.0, 仅范式)",
    "N3": "tuned 7e72aef profiles/loader.py:33,74-86 safe_name + processed_files (GPL-2.0, 仅范式)",
    "N4": "tuned 7e72aef plugins/plugin_sysctl.py:118-180 _apply_system_sysctl (GPL-2.0, 仅范式)",
    "N5": "tuned 7e72aef daemon/daemon.py:265-285 + consts.py:99-101 ROLLBACK (GPL-2.0, 仅范式)",
    "N6": "earlyoom 0a5559d main.c:370-393 双轨阈值取 min (MIT, 仅范式)",
    "N7": "earlyoom 0a5559d kill.c:412-522 is_larger 复合判据 (MIT, 仅范式)",
    "N8": "zram-generator 7855941 src/config.rs:148-156 ratio>32 (MIT, 仅范式)",
    "N9": "zram-generator 7855941 src/config.rs:214-235 Algorithms (MIT, 仅范式)",
    "N10": "BleachBit 61c139c CLI.py:106-124 total_errors (GPL-3.0, 仅范式)",
    "N11": "BleachBit 61c139c CLI.py:39-58 _interrupt_on_termination (GPL-3.0, 仅范式)",
    "N12": "bpftune d5d9f60 src/sysctl_tuner.c:106-114 pid2cmd (GPL-2.0, 仅范式)",
    "N13": "tuned 7e72aef plugins/base.py:217-234 _safe_script_path (GPL-2.0, 仅范式)",
    "N14": "tuned 7e72aef plugins/plugin_sysfs.py:52-60,77-78 _check_sysfs (GPL-2.0, 仅范式)",
    "N15": "bpftune d5d9f60 src/libbpftune.c:828-956 trusted_plugin_path (GPL-2.0, 仅范式)",
    "N16": "zram-generator 7855941 src/config.rs:436-448,581-614 verify_mount_point (MIT, 仅范式)",
    "N17": "BleachBit 61c139c bleachbit/General.py:107-156 提权环境净化 (GPL-3.0, 仅范式)",
    "N18": "BleachBit 61c139c bleachbit/FileUtilities.py:662-1021 路径锚定 (GPL-3.0, 仅范式)",
    "N19": "BleachBit 61c139c bleachbit/CleanerML.py:40-44,314-331 规则信任分级 (GPL-3.0, 仅范式)",
    "N20": "BleachBit 61c139c bleachbit/CLI.py:217-251 --except fail-closed (GPL-3.0, 仅范式)",
    "N21": "auto-cpufreq ae94279 config/config.py:97-141 三方 fstat/stat 校验 (GPL-3.0, 仅范式)",
    "N22": "BleachBit 61c139c bleachbit/Options.py:278-348 原子落盘 (GPL-3.0, 仅范式)",
    "N23": "tuned 7e72aef utils/global_config.py:20-62 强类型配置规格 (GPL-2.0, 仅范式)",
    "N24": "BleachBit 61c139c bleachbit/Options.py:854-860 配置读错 fail-closed (GPL-3.0, 仅范式)",
    "N25": "tuned 7e72aef utils/commands.py:484-525 active_profile 双文件 (GPL-2.0, 仅范式)",
    "N26": "tuned 7e72aef plugins/base.py:621-648 逆序回滚 (GPL-2.0, 仅范式)",
    "N27": "tuned 7e72aef daemon/controller.py:189-214 失败回退旧档 (GPL-2.0, 仅范式)",
    "N28": "bpftune d5d9f60 src/libbpftune.c:1522-1579 initial_values 基线 (GPL-2.0, 仅范式)",
    "N29": "bpftune d5d9f60 src/libbpftune.c:974-1035 rollback + log_only (GPL-2.0, 仅范式)",
    "N30": "auto-cpufreq ae94279 core.py:423-451 快照+失败回滚 (GPL-3.0, 仅范式)",
    "N31": "tuned 7e72aef utils/commands.py:93-132 ignore_same 写前去重 (GPL-2.0, 仅范式)",
    "N32": "tuned 7e72aef plugins/plugin_cpu.py:536-563 候选降级链 (GPL-2.0, 仅范式)",
    "N33": "auto-cpufreq ae94279 core.py:608-653 写入顺序与上下限预检 (GPL-3.0, 仅范式)",
    "N34": "tuned 7e72aef plugins/base.py:389-430 get/set 配对自检 (GPL-2.0, 仅范式)",
    "N35": "tuned 7e72aef hardware/device_matcher.py:14-42 正负通配默认拒绝 (GPL-2.0, 仅范式)",
    "N36": "tuned 7e72aef units/manager.py:63-117 三条件筛选+分层合并 (GPL-2.0, 仅范式)",
    "N37": "auto-cpufreq ae94279 core.py:512-526 mixed 一致性语义 (GPL-3.0, 仅范式)",
    "N38": "auto-cpufreq ae94279 modules/report_recommendations.py:11-35 四态预检 (GPL-3.0, 仅范式)",
    "N39": "auto-cpufreq ae94279 modules/platform_profile.py:119-132 不可读≠空集合 (GPL-3.0, 仅范式)",
    "N40": "earlyoom 0a5559d main.c:70-103,433 startup_selftests (MIT, 仅范式)",
    "N41": "earlyoom 0a5559d msg.c:137-223 parse_term_kill_tuple (MIT, 仅范式)",
    "N42": "earlyoom 0a5559d meminfo.c:53-61,96-126 parse_meminfo (MIT, 仅范式)",
    "N43": "earlyoom 0a5559d main.c:561-575 poll_loop 二次采样复核 (MIT, 仅范式)",
    "N44": "bpftune d5d9f60 src/bpftune.c:283-304 探测与执行分离 (GPL-2.0, 仅范式)",
    "N45": "bpftune d5d9f60 include/bpftune/corr.h:21-115 在线相关负反馈 (GPL-2.0, 仅范式)",
    "N46": "BleachBit 61c139c bleachbit/Worker.py:232-238 进程存活闸门 (GPL-3.0, 仅范式)",
    "N47": "BleachBit 61c139c bleachbit/Worker.py:36-37,348-356 延迟操作优先级 (GPL-3.0, 仅范式)",
    "N48": "BleachBit 61c139c bleachbit/Worker.py:151-180 错误分类统计 (GPL-3.0, 仅范式)",
    "N49": "BleachBit 61c139c bleachbit/CleanerML.py:279-283 + ProtectedPath.py:55-231 风险分级与受保护路径 (GPL-3.0, 仅范式)",
    "N50": "BleachBit 61c139c bleachbit/GuiBasic.py:186-238 危险操作二次确认 (GPL-3.0, 仅范式)",
    "N51": "BleachBit 61c139c bleachbit/FileUtilities.py:131-150 /proc fd 识别 (GPL-3.0, 仅范式)",
    "N52": "kylin-perf-optimizer e8e3727 install-desktop.sh:16-21 + optimize-kylin.sh:110-113 正面校验 (MIT, 仅范式)",
    "N53": "tuned 7e72aef profiles/functions/parser.py:40-86 白名单函数展开 (GPL-2.0, 仅范式)",
    "N54": "auto-cpufreq ae94279 auto-cpufreq-installer:171-197 flock 原子发布 (GPL-3.0, 仅范式)",
    "N55": "bpftune d5d9f60 include/bpftune/bpftune.bpf.h:303-324 自适应采样与去重 (GPL-2.0, 仅范式)",
    "N56": "bpftune d5d9f60 src/libbpftune.c:2279-2305 loopback 只读查询 (GPL-2.0, 仅范式)",
}

SAFEGUARD_NAMES: dict[str, str] = {
    sid: catalog.N_META[sid]["name"] for sid in (f"N{i}" for i in range(1, 57))
}
SAFEGUARD_DESCRIPTIONS: dict[str, str] = {
    sid: catalog.N_META[sid]["description"] for sid in (f"N{i}" for i in range(1, 57))
}

ALL_SAFEGUARDS: tuple[str, ...] = tuple(f"N{i}" for i in range(1, 57))

# 第一档已落地范式（其余仅登记来源指纹，未打标一律默认关闭）
TIER1_IMPLEMENTED: frozenset[str] = frozenset({
    "N13", "N15", "N16", "N17", "N18", "N20", "N21", "N22", "N26",
    "N27", "N31", "N34", "N35", "N40", "N41", "N46", "N49",
})

# 第二档已落地范式（按一次性模型裁剪）
TIER2_IMPLEMENTED: frozenset[str] = frozenset({
    "N14", "N19", "N23", "N24", "N25", "N28", "N29", "N32", "N33",
    "N36", "N37", "N38", "N39", "N42", "N43", "N44", "N45", "N47",
    "N48", "N50", "N52", "N53", "N54",
})

IMPLEMENTED_SAFEGUARDS: frozenset[str] = frozenset({
    "N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11", "N12"
}) | TIER1_IMPLEMENTED | TIER2_IMPLEMENTED

# zram-generator 经验压缩比上限：超过即提示单位可能错误
ZRAM_RATIO_WARN_THRESHOLD = 32


def is_active(safeguard_id: str, config_dir: str | None = None) -> bool:
    """判断护栏是否经实测打标并默认生效（未打标/实验性/丢弃一律关闭）"""
    if safeguard_id not in ALL_SAFEGUARDS:
        return False
    raw = os.environ.get("KYLIN_OPT_SAFEGUARDS", "")
    if safeguard_id in {x.strip() for x in raw.split(",") if x.strip()}:
        return True
    return FeatureLabelManager(config_dir).entry(safeguard_id)["label"] == LABEL_VERIFIED


def active_safeguards(config_dir: str | None = None) -> list[str]:
    """返回当前启用的护栏列表"""
    return [sid for sid in ALL_SAFEGUARDS if is_active(sid, config_dir)]


def status(config_dir: str | None = None) -> dict[str, Any]:
    """只读输出四项护栏的来源、打标与启用状态（供 check / safeguards 子命令）"""
    mgr = FeatureLabelManager(config_dir)
    return {
        "default_closed": True,
        "total_registered": len(ALL_SAFEGUARDS),
        "tier1_implemented": sorted(TIER1_IMPLEMENTED),
        "active": active_safeguards(config_dir),
        "items": {
            sid: {
                "name": SAFEGUARD_NAMES[sid],
                "description": SAFEGUARD_DESCRIPTIONS[sid],
                "source": SAFEGUARD_SOURCES[sid],
                "label": mgr.entry(sid)["label"],
                "implemented": sid in IMPLEMENTED_SAFEGUARDS,
                "active": is_active(sid, config_dir),
                "evidence": mgr.entry(sid)["evidence"],
            }
            for sid in ALL_SAFEGUARDS
        },
    }


# ================================================================
# N1｜条件赋值 `>` / `<`（仅更严格才写）
# ================================================================
def process_conditional_assignment(
    new_value: str | int | None,
    current_value: str | int | None,
) -> tuple[str | None, str]:
    """
    解析 tuned 风格条件赋值操作符，返回 (resolved_value, decision)。
    resolved_value 为 None 表示跳过写入（当前值已更严格或字面非法）。
    - `>val`：仅当 val > current 时写 val（提高下限/更保守）
    - `<val`：仅当 val < current 时写 val（降低上限/更严格）
    - 无操作符：直接写原值，保持向后兼容
    - 无法比较/非法字面：fail-closed 返回 None，绝不写入 `<10` 之类带操作符字面
    """
    if new_value is None:
        return None, "null"
    text = str(new_value).strip()
    if len(text) <= 1 or text[0] not in (">", "<"):
        return text, "direct"
    op, literal = text[0], text[1:].strip()
    if not literal or not literal.lstrip("-").isdigit():
        return None, "invalid_literal"
    if current_value is None or str(current_value).strip() == "":
        return literal, "no_current_value"
    try:
        target = int(literal)
        current = int(str(current_value).strip())
    except ValueError:
        return None, "incomparable_current"
    if op == ">" and target > current:
        return literal, "strictly_increased"
    if op == "<" and target < current:
        return literal, "strictly_decreased"
    return None, "skipped_not_stricter"


def resolve_conditional_values(
    values: dict[str, str],
    current: dict[str, str],
) -> tuple[dict[str, str], list[dict[str, str]]]:
    """
    批量条件赋值：返回 (待写入字典, 决策明细列表)。
    决策明细用于审计日志，绝不把未解析的操作符字面透传给 sysctl。
    """
    plan: dict[str, str] = {}
    decisions: list[dict[str, str]] = []
    for key, raw in values.items():
        resolved, decision = process_conditional_assignment(raw, current.get(key))
        decisions.append({
            "key": key,
            "requested": str(raw),
            "current": str(current.get(key, "")),
            "resolved": resolved if resolved is not None else "",
            "decision": decision,
        })
        if resolved is not None:
            plan[key] = resolved
    return plan, decisions


# ================================================================
# N8｜zram 压缩比合理性校验（ratio > 32 提示单位可能错误）
# ================================================================
def check_zram_size_ratio(size_mb: int, memtotal_bytes: int) -> dict[str, Any]:
    """返回压缩比校验结果；MemTotal 不可用或超经验比均 fail-closed"""
    if memtotal_bytes <= 0:
        return {
            "ok": False,
            "ratio": None,
            "threshold": ZRAM_RATIO_WARN_THRESHOLD,
            "warning": "MemTotal 不可用，无法校验 zram 压缩比（fail-closed，拒绝写入）",
        }
    size_bytes = int(size_mb) * 1024 * 1024
    ratio = size_bytes / memtotal_bytes
    ok = ratio <= ZRAM_RATIO_WARN_THRESHOLD
    mem_mb = memtotal_bytes / (1024 ** 2)
    return {
        "ok": ok,
        "ratio": round(ratio, 3),
        "threshold": ZRAM_RATIO_WARN_THRESHOLD,
        "size_bytes": size_bytes,
        "memtotal_mb": round(mem_mb, 1),
        "warning": (
            ""
            if ok else
            f"zram-size ({size_mb}M = {size_bytes}B) 需要异常压缩比 {ratio:.1f} "
            f"（可用内存 {mem_mb:.1f}MB，经验上限 {ZRAM_RATIO_WARN_THRESHOLD}），"
            "单位可能错误；拒绝写入（fail-closed）"
        ),
    }


# ================================================================
# N12｜漂移归因增强（当前值＋期望值＋文件元数据＋人工核对建议）
# ================================================================
def attribute_drift(
    item_id: str,
    expected_state: Any,
    current_state: dict[str, Any],
    ledger: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成漂移归因说明；无 eBPF 事件权限时诚实声明能力边界，不虚构 PID"""
    ledger = ledger or {}
    expected_files = ledger.get("expected_files_sha256", {})
    ledger_ts = str(ledger.get("timestamp", ""))

    current_value = (
        current_state.get("current_value")
        or current_state.get("current_values")
        or current_state.get("rules")
        or current_state.get("reason")
    )
    attribution: dict[str, Any] = {
        "item_id": item_id,
        "current_value": current_value,
        "expected_value": expected_state,
        "evidence_source": "runtime_state",
        "modified_after_ledger": None,
        "suspect_path": "",
        "file_owner": "",
        "file_mtime": "",
        "attribution": "",
        "limitation": "无 CAP_BPF/CAP_TRACING 事件权限，未采集修改进程 PID/命令行；仅提供值比对与文件元数据",
    }

    # 从台账记录的目标文件中寻找 apply 之后被外部修改的线索
    if isinstance(expected_files, dict):
        for path in expected_files:
            if not isinstance(path, str) or not os.path.isfile(path):
                continue
            try:
                stat = os.stat(path)
                try:
                    owner = pwd.getpwuid(stat.st_uid).pw_name
                except KeyError:
                    owner = str(stat.st_uid)
                mtime = datetime.datetime.fromtimestamp(
                    stat.st_mtime, datetime.timezone.utc
                ).isoformat()
                after = bool(ledger_ts and mtime[:19] > ledger_ts[:19])
            except OSError:
                continue
            attribution.update({
                "evidence_source": "file_metadata",
                "modified_after_ledger": after,
                "suspect_path": path,
                "file_owner": owner,
                "file_mtime": mtime,
            })
            break

    parts = [
        f"{item_id} 当前值={current_value}，期望值={expected_state}"
    ]
    if attribution["suspect_path"]:
        parts.append(
            f"关联文件 {attribution['suspect_path']}（属主 {attribution['file_owner']}，"
            f"mtime {attribution['file_mtime']}，"
            f"{'台账固化后被改动' if attribution['modified_after_ledger'] else '未发现台账后改动'}"
            "）"
        )
    parts.append("建议人工核对 /etc/sysctl.d/*.conf、管理员近期 sudo/sysctl 变更后再决定是否回滚")
    attribution["attribution"] = "；".join(parts) + "。"
    return attribution


# ================================================================
# N3｜safe_name 白名单＋include 防环（tuned profiles/loader.py）
# ================================================================
SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9_.-]+$")


def safe_name(name: str) -> bool:
    """白名单正则 fullmatch（较 tuned re.match 加固：拒绝尾部附加非法字符）"""
    return bool(name) and SAFE_NAME_RE.fullmatch(name) is not None


def load_include_chain(
    names: list[str],
    include_map: Mapping[str, list[str]] | None = None,
) -> tuple[list[str], list[str]]:
    """
    解析 include 链，返回 (加载序列, 环告警列表)。
    processed_files 语义：已加载节点不再展开，避免 include 递归成环；
    不存在的 include 目标静默跳过，非法名称按 safe_name 过滤。
    """
    include_map = include_map or {}
    order: list[str] = []
    cycles: list[str] = []
    processed: set[str] = set()

    def _walk(items: list[str]) -> None:
        for name in items:
            if not safe_name(name):
                continue
            if name in processed:
                cycles.append(f"检测到重复/循环 include，跳过: {name}")
                continue
            processed.add(name)
            order.append(name)
            children = include_map.get(name, [])
            if children:
                _walk(list(children))

    _walk(list(names))
    return order, cycles


# ================================================================
# N4｜sysctl drop-in 字典序合并＋排除表＋冲突获胜日志（tuned plugin_sysctl.py）
# ================================================================
SYSCTL_CONFIG_DIRS: tuple[str, ...] = ("/run/sysctl.d", "/etc/sysctl.d")


def scan_sysctl_dropins(
    dirs: tuple[str, ...] = SYSCTL_CONFIG_DIRS,
    main_conf: str = "/etc/sysctl.conf",
    exclude_patterns: tuple[str, ...] = (),
) -> dict[str, Any]:
    """
    按目录顺序与文件名排序合并 sysctl .conf，后写覆盖先写（字典序获胜源）。
    返回 merged / sources / conflicts / excluded，冲突时输出「获胜源覆盖」日志文本。
    """
    files: list[str] = []
    for directory in dirs:
        if not os.path.isdir(directory):
            continue
        try:
            confs = sorted(f for f in os.listdir(directory) if f.endswith(".conf"))
        except OSError:
            continue
        files.extend(os.path.join(directory, f) for f in confs)
    if os.path.isfile(main_conf):
        files.append(main_conf)

    merged: dict[str, str] = {}
    sources: dict[str, str] = {}
    conflicts: list[dict[str, str]] = []
    excluded: list[str] = []
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for lineno, raw in enumerate(fh, 1):
                    line = raw.split("#", 1)[0].strip()
                    if not line or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    key, value = key.strip(), value.strip()
                    if not key:
                        continue
                    if any(fnmatch.fnmatch(key, pat) for pat in exclude_patterns):
                        excluded.append(f"{key}（排除于 {path}:{lineno}）")
                        continue
                    if key in merged and merged[key] != value:
                        msg = (
                            f"Overriding sysctl parameter '{key}' from '{merged[key]}' "
                            f"to '{value}' (winner={path})"
                        )
                        conflicts.append({"key": key, "from": merged[key],
                                          "to": value, "winner": path, "log": msg})
                    merged[key] = value
                    sources[key] = f"{path}:{lineno}"
        except OSError:
            continue
    return {"merged": merged, "sources": sources,
            "conflicts": conflicts, "excluded": excluded, "files": files}


# ================================================================
# N5｜ROLLBACK_NONE / SOFT / FULL 分级（tuned daemon/daemon.py + consts.py）
# ================================================================
ROLLBACK_NONE = 0
ROLLBACK_SOFT = 1
ROLLBACK_FULL = 2
ROLLBACK_SCOPE_NAMES: dict[str, int] = {
    "none": ROLLBACK_NONE, "soft": ROLLBACK_SOFT, "full": ROLLBACK_FULL,
}


def decide_rollback_scope(manifest: Mapping[str, Any], mode: str = "auto") -> int:
    """
    决定回滚分级：
    - none：不执行任何还原
    - soft：仅还原本次 apply 的文件备份，不执行 rollback_commands
    - full：还原文件＋执行 rollback_commands（含服务重启/swapoff 等系统级动作）
    auto：存在 rollback_commands 时取 full，否则取 soft
    """
    if mode in ROLLBACK_SCOPE_NAMES:
        return ROLLBACK_SCOPE_NAMES[mode]
    cmds = manifest.get("rollback_commands", [])
    if isinstance(cmds, list) and cmds:
        return ROLLBACK_FULL
    if str(manifest.get("rollback_boundary", "")) == "部分":
        return ROLLBACK_FULL
    return ROLLBACK_SOFT


# ================================================================
# N6｜双轨阈值取更严格者＋除零保护（earlyoom main.c:370-393）
# ================================================================
def merge_threshold_tracks(
    percent_value: float | None,
    absolute_kib: float | None,
    total_kib: float,
) -> dict[str, Any]:
    """百分比轨与绝对值轨均换算为 KiB，取 min（更严格者）；总量为 0 时除零保护"""
    if total_kib is None or total_kib <= 0:
        return {"ok": False, "effective_kib": None,
                "reason": "总量为 0 或不可用，拒绝换算（除零保护）"}
    tracks: dict[str, float] = {}
    if percent_value is not None:
        tracks["percent"] = float(percent_value) * float(total_kib) / 100.0
    if absolute_kib is not None:
        tracks["absolute"] = float(absolute_kib)
    if not tracks:
        return {"ok": False, "effective_kib": None,
                "reason": "未指定任何阈值轨，fail-closed"}
    source = min(tracks, key=lambda k: tracks[k])
    effective = tracks[source]
    return {
        "ok": True,
        "effective_kib": int(effective),
        "effective_percent": round(100.0 * effective / float(total_kib), 3),
        "source": source,
        "tracks_kib": {k: int(v) for k, v in tracks.items()},
        "policy": "min（百分比轨与绝对值轨取更严格者）",
    }


# ================================================================
# N7｜复合判据＋rss=0 僵尸主线程边界态（earlyoom kill.c:412-522）
# ================================================================
OOM_SCORE_PREFER = 1000
OOM_SCORE_AVOID = -1000


def compare_victim_candidate(
    cur: Mapping[str, Any],
    victim: Mapping[str, Any],
    sort_by_rss: bool = True,
    prefer_regex: str | None = None,
    avoid_regex: str | None = None,
    ignore_regex: str | None = None,
    memtotal_kib: int = 0,
) -> tuple[bool, list[str]]:
    """
    只读复合判据：返回 (cur 是否比 victim 更适合作为候选, 说明列表)。
    显式处理 pid<=2 / ppid==2 内核线程与 rss=0 僵尸主线程边界态。
    本工具不引入常驻 killer，此范式仅用于阈值/ victim 选择逻辑的审查与测试。
    """
    notes: list[str] = []
    pid = int(cur.get("pid", 0))
    ppid = int(cur.get("ppid", 0))
    if pid <= 2 or ppid == 2:
        return False, ["排除 pid<=2 或 ppid==2 的内核线程"]
    comm = str(cur.get("comm", ""))
    if ignore_regex and re.search(ignore_regex, comm):
        return False, ["命中 ignore_regex"]

    rss = int(cur.get("rss", 0))
    vmrss = int(cur.get("vmrss_kib", rss))
    oom_score = int(cur.get("oom_score", 0))
    v_rss = int(victim.get("rss", 0))
    v_vmrss = int(victim.get("vmrss_kib", v_rss))
    v_oom = int(victim.get("oom_score", 0))

    if sort_by_rss:
        if prefer_regex and re.search(prefer_regex, comm):
            vmrss += int(memtotal_kib * OOM_SCORE_PREFER / 1000)
            notes.append("命中 prefer_regex 加权")
        if avoid_regex and re.search(avoid_regex, comm):
            vmrss += int(memtotal_kib * OOM_SCORE_AVOID / 1000)
            notes.append("命中 avoid_regex 降权")

    if sort_by_rss and (rss == 0 or v_rss == 0):
        if rss == 0:
            notes.append(f"pid {pid}: rss=0 僵尸主线程边界态，改用 oom_score 判据")
        larger = (oom_score > v_oom or
                  (oom_score == v_oom and vmrss > v_vmrss))
        return larger, notes

    if sort_by_rss:
        larger = (vmrss > v_vmrss or
                  (vmrss == v_vmrss and oom_score > v_oom))
    else:
        larger = (oom_score > v_oom or
                  (oom_score == v_oom and vmrss > v_vmrss))
    return larger, notes


# ================================================================
# N9｜压缩算法链结构化表达（zram-generator config.rs:214-235）
# ================================================================
@dataclass
class CompressionAlgorithms:
    """主压缩算法＋后续二次重压缩（recompression）链"""
    compression_algorithms: list[tuple[str, str]] = field(default_factory=list)
    recompression_global: str = ""

    def format(self) -> str:
        """结构化文本表达：<default> 或 'lz4 then zstd (global recompress: ...)'"""
        if not self.compression_algorithms:
            text = "<default>"
        else:
            parts: list[str] = []
            for algo, params in self.compression_algorithms:
                parts.append(f"{algo} ({params})" if params else algo)
            text = " then ".join(parts)
        if self.recompression_global:
            text += f" (global recompress: {self.recompression_global})"
        return text


def parse_compression_algorithms(text: str) -> CompressionAlgorithms:
    """解析 zram comp_algorithm 风格文本为结构化算法链"""
    cleaned = text.strip()
    if not cleaned or cleaned == "<default>":
        return CompressionAlgorithms()
    chain: list[tuple[str, str]] = []
    for token in cleaned.split(" then "):
        token = token.strip()
        if not token:
            continue
        if token.startswith("(") and token.endswith(")"):
            continue
        if " (" in token and token.endswith(")"):
            algo, params = token[:-1].split(" (", 1)
            chain.append((algo.strip(), params.strip()))
        else:
            chain.append((token, ""))
    return CompressionAlgorithms(compression_algorithms=chain)


# ================================================================
# N10｜逐项错误计数汇总（BleachBit CLI.py:106-124 total_errors）
# ================================================================
class ErrorCounter:
    """逐项累计成功/失败，不以单一布尔判定整体成功"""

    def __init__(self) -> None:
        self.total = 0
        self.errors = 0
        self.details: list[dict[str, str]] = []

    def record(self, name: str, ok: bool, detail: str = "") -> None:
        self.total += 1
        if not ok:
            self.errors += 1
            self.details.append({"item": name, "detail": detail})

    def summary(self) -> dict[str, Any]:
        return {"total": self.total, "errors": self.errors,
                "ok": self.errors == 0, "error_details": self.details}


def count_action_errors(actions: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总 apply/rollback 动作列表中的逐项错误"""
    counter = ErrorCounter()
    for idx, action in enumerate(actions):
        name = str(action.get("type", f"action-{idx}"))
        ok = action.get("success", True) is not False
        counter.record(name, ok, str(action.get("detail", action.get("message", ""))))
    return counter.summary()


# ================================================================
# N11｜中断信号捕获并恢复原信号表（BleachBit CLI.py:39-58）
# ================================================================
@contextlib.contextmanager
def interrupt_on_termination() -> Iterator[None]:
    """将 SIGTERM/SIGHUP/SIGINT 转为 KeyboardInterrupt，finally 恢复原信号处理器"""

    def _raise_interrupt(signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt(f"收到终止信号 {signum}")

    names = [
        name for name in ("SIGTERM", "SIGHUP", "SIGINT")
        if hasattr(signal, name)
        and signal.getsignal(getattr(signal, name)) is not signal.SIG_IGN
    ]
    old_handlers = {
        name: signal.signal(getattr(signal, name), _raise_interrupt)
        for name in names
    }
    try:
        yield
    finally:
        for name, handler in old_handlers.items():
            signal.signal(getattr(signal, name), handler)


def sysctl_dropin_report(config_dir: str | None = None) -> dict[str, Any]:
    """N4 只读报告：合并 sysctl drop-in 并应用配置目录的排除表"""
    from .utils import load_json
    cfg = (config_dir or os.environ.get("KYLIN_OPT_CONFIG_DIR")
           or os.path.expanduser("~/.config/kylin-optimizer"))
    data = load_json(os.path.join(cfg, "sysctl-exclude.json"))
    patterns = tuple(str(p) for p in data.get("exclude", [])) if isinstance(data, dict) else ()
    report = scan_sysctl_dropins(exclude_patterns=patterns)
    return {**report, "exclude_patterns": list(patterns)}


def zram_compression_algorithms() -> dict[str, Any]:
    """N9 只读报告：读取 /sys/block/zram0/comp_algorithm，结构化表达主压缩与候选算法"""
    path = "/sys/block/zram0/comp_algorithm"
    if not os.path.isfile(path):
        return {"available": False, "raw": "", "active": "", "candidates": [],
                "algorithm_chain": CompressionAlgorithms().format()}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read().strip()
    except OSError:
        return {"available": False, "raw": "", "active": "", "candidates": [],
                "algorithm_chain": CompressionAlgorithms().format()}
    match = re.search(r"\[([^\]]+)\]", raw)
    active = match.group(1) if match else ""
    choices = re.findall(r"\[?([a-zA-Z0-9_]+)\]?", raw)
    chain = CompressionAlgorithms([(active or (choices[0] if choices else ""), "")])
    return {"available": True, "raw": raw, "active": active,
            "candidates": choices, "algorithm_chain": chain.format()}
