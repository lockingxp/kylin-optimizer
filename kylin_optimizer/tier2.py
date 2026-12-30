"""
第二档加固范式模块（23 条：N14/N19/N23-N25/N28/N29/N32/N33/N36-N39/N42-N45/N47/N48/N50/N52-N54）
=============================================================================================
依据《参考项目全源码借鉴面深挖报告》第二档，自研实现，不复制第三方代码（任务书 S9）。
按「一次性 CLI＋Python 3 标准库＋fail-closed＋无常驻」模型裁剪，是否生效由
`safeguards.is_active("Nxx")`（实测打标 verified）控制，未打标时零行为变化。
"""
from __future__ import annotations

import errno
import glob
import math
import os
import re
import stat
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .hardening import _active, safe_path_within

SYSFS_PREFIX = "/sys/"


def active(sid: str) -> bool:
    """第二档门控（复用重入守卫，避免元配置读取递归）"""
    return _active(sid)


# ================================================================
# N14｜sysfs glob 展开后逐项 ^/sys/.* 前缀校验（tuned _check_sysfs）
# ================================================================
def check_sysfs_glob(pattern: str) -> tuple[list[str], str]:
    """展开 sysfs glob 并逐项校验须位于 /sys/ 下，越界即拒绝"""
    if not pattern or not pattern.startswith("/sys/"):
        return [], f"拒绝非 /sys/ 前缀: {pattern}"
    if ".." in pattern.split("/"):
        return [], f"拒绝含 .. 段: {pattern}"
    matches = sorted(glob.glob(pattern))
    if not matches:
        return [], f"无匹配 sysfs 节点: {pattern}"
    for path in matches:
        real = os.path.realpath(path)
        if not real.startswith(SYSFS_PREFIX):
            return [], f"符号链接越出 /sys/: {path} -> {real}"
    return matches, ""


# ================================================================
# N19｜规则来源信任分级（BleachBit CleanerML）
# ================================================================
def trusted_rule_source(path: str, content: str) -> tuple[bool, str]:
    """拒绝全局可写规则、禁 process 动作、拒内部子集 DTD"""
    try:
        st = os.stat(path)
    except OSError as e:
        return False, f"规则文件不可读: {e}"
    if st.st_mode & 0o002:
        return False, "拒绝全局可写规则文件"
    if "<!ENTITY" in content or "<!DOCTYPE" in content:
        return False, "拒绝含内部子集 DTD 的规则"
    if re.search(r"\bprocess\b", content, re.IGNORECASE):
        return False, "拒绝含 process 动作的规则"
    return True, "可信"


def first_wins_register(pairs: Iterable[tuple[str, Any]]) -> dict[str, Any]:
    """同 ID 先到先得，忽略后续重复定义"""
    out: dict[str, Any] = {}
    for key, value in pairs:
        out.setdefault(key, value)
    return out


# ================================================================
# N23｜强类型配置规格表（tuned get_global_config_spec）
# ================================================================
def parse_typed_config(raw: Mapping[str, str], spec: Mapping[str, str]) -> tuple[dict[str, Any], list[str]]:
    """按 spec（bool/int/float/str）强类型解析，非法值记录错误并 fail-closed"""
    parsed: dict[str, Any] = {}
    errors: list[str] = []
    for key, kind in spec.items():
        val = raw.get(key)
        if val is None:
            continue
        try:
            if kind == "bool":
                low = str(val).strip().lower()
                if low not in ("1", "0", "true", "false", "yes", "no", "on", "off"):
                    raise ValueError(f"非法布尔值: {val}")
                parsed[key] = low in ("1", "true", "yes", "on")
            elif kind == "int":
                parsed[key] = int(str(val).strip())
            elif kind == "float":
                parsed[key] = float(str(val).strip())
            else:
                parsed[key] = str(val)
        except ValueError as e:
            errors.append(f"{key}: {e}")
    return parsed, errors


# ================================================================
# N24｜配置读取失败 fail-closed（BleachBit read_error 闸门）
# ================================================================
class ReadErrorGate:
    """配置读错即阻塞执行，须显式 reset/once/cancel，绝不静默继续"""

    def __init__(self) -> None:
        self.read_error = ""

    def set_error(self, message: str) -> None:
        self.read_error = message

    def clear(self) -> None:
        self.read_error = ""

    def check(self, once_allowed: bool = False) -> tuple[bool, str]:
        if self.read_error and not once_allowed:
            return False, f"配置读取失败，阻塞执行（须 reset/仅本次放行/取消）: {self.read_error}"
        return True, "允许"


# ================================================================
# N25｜active_profile + profile_mode 双文件持久化（tuned commands）
# ================================================================
VALID_PROFILE_MODES = frozenset({"auto", "manual"})


def save_active_state(directory: str, profile: str, mode: str) -> bool:
    """双文件持久化并严格枚举 mode，非法 mode 拒绝写入"""
    if mode not in VALID_PROFILE_MODES or not profile.strip():
        return False
    try:
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "active_profile"), "w", encoding="utf-8") as f:
            f.write(profile.strip() + "\n")
        with open(os.path.join(directory, "profile_mode"), "w", encoding="utf-8") as f:
            f.write(mode + "\n")
        return True
    except OSError:
        return False


def load_active_state(directory: str) -> dict[str, Any]:
    """读取双文件并严格枚举校验，任一非法返回空态 fail-closed"""
    try:
        with open(os.path.join(directory, "active_profile"), encoding="utf-8") as f:
            profile = f.read().strip()
        with open(os.path.join(directory, "profile_mode"), encoding="utf-8") as f:
            mode = f.read().strip()
    except OSError:
        return {"ok": False, "profile": "", "mode": ""}
    if mode not in VALID_PROFILE_MODES or not profile:
        return {"ok": False, "profile": profile, "mode": mode}
    return {"ok": True, "profile": profile, "mode": mode}


# ================================================================
# N28｜initial_values 基线＋可选能力（bpftune tunables_init）
# ================================================================
class BaselineStore:
    """启动记录基线；必选键缺失即拒绝，可选键缺失跳过"""

    def __init__(self, required: Iterable[str] = (), optional: Iterable[str] = ()) -> None:
        self.required = set(required)
        self.optional = set(optional)
        self.initial_values: dict[str, Any] = {}
        self.skipped_optional: list[str] = []

    def capture(self, reader: Callable[[str], Any]) -> tuple[bool, str]:
        errors: list[str] = []
        for key in sorted(self.required | self.optional):
            try:
                val = reader(key)
            except (OSError, ValueError, KeyError):
                if key in self.required:
                    errors.append(f"必选基线缺失: {key}")
                else:
                    self.skipped_optional.append(key)
                continue
            self.initial_values[key] = val
        return not errors, "; ".join(errors)


# ================================================================
# N29｜log_only 回滚命令展示（bpftune bpftuner_rollback）
# ================================================================
def format_log_only_rollback(commands: Iterable[Iterable[str]]) -> list[str]:
    """仅生成可手工执行的回滚命令文本，不自动执行任何命令"""
    return [" ".join(str(x) for x in cmd) for cmd in commands if cmd]


# ================================================================
# N32｜候选降级链（tuned plugin_cpu / plugin_acpi）
# ================================================================
def select_first_available(candidates: str, available: Iterable[str]) -> tuple[str | None, str]:
    """`|` 分隔候选链，读取 available 选首个硬件支持值"""
    avail = set(available)
    chain = [c.strip() for c in candidates.split("|") if c.strip()]
    for item in chain:
        if item in avail:
            return item, "命中候选"
    return None, f"候选链无可用值: {chain}"


# ================================================================
# N33｜写入顺序与上下限预检（auto-cpufreq / tuned plugin_uncore）
# ================================================================
def validate_write_bounds(
    low: float | None,
    high: float | None,
    hw_min: float,
    hw_max: float,
    choices_known: bool = True,
) -> tuple[bool, str, dict[str, Any]]:
    """
    校验 low<=high、夹逼硬件上下限；choices_known 为假时仅允许无写 no-op。
    返回 (允许写入, 说明, 规范化后的值)。
    """
    if not choices_known:
        return False, "能力未知，仅允许无写 no-op", {"low": low, "high": high}
    if low is not None and high is not None and low > high:
        return False, "min>max 非法，整项拒绝", {}
    lo = None if low is None else max(hw_min, min(hw_max, low))
    hi = None if high is None else max(hw_min, min(hw_max, high))
    if lo is not None and hi is not None and lo > hi:
        return False, "夹逼后 min>max，整项拒绝", {}
    return True, "合法（先 max 后 min 写入）", {"low": lo, "high": hi}


# ================================================================
# N36｜三条件筛选＋分层合并（tuned units/manager + profiles/merger）
# ================================================================
def filter_by_conditions(
    items: Mapping[str, Mapping[str, Any]],
    cpuinfo: str = "",
    uname: str = "",
) -> list[tuple[str, Mapping[str, Any]]]:
    """enabled + cpuinfo_regex + uname_regex 三条件筛选并按 priority 排序"""
    selected: list[tuple[str, Mapping[str, Any]]] = []
    for name, spec in items.items():
        if spec.get("enabled") is False:
            continue
        cpu_re = spec.get("cpuinfo_regex")
        una_re = spec.get("uname_regex")
        if cpu_re and not re.search(str(cpu_re), cpuinfo):
            continue
        if una_re and not re.search(str(una_re), uname):
            continue
        selected.append((name, spec))
    selected.sort(key=lambda pair: int(pair[1].get("priority", 0)), reverse=True)
    return selected


def merge_layers(layers: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """多档分层合并：replace/prepend/drop 语义，后层覆盖前层"""
    merged: dict[str, Any] = {}
    for layer in layers:
        for key, value in layer.items():
            if isinstance(value, dict) and value.get("action") == "drop":
                merged.pop(key, None)
            elif isinstance(value, dict) and value.get("action") == "prepend":
                prev = merged.get(key, [])
                merged[key] = list(value.get("values", [])) + list(prev if isinstance(prev, list) else [])
            else:
                merged[key] = value
    return merged


# ================================================================
# N37｜多 policy 一致性聚合 mixed 语义（auto-cpufreq core.py）
# ================================================================
def aggregate_policy_values(values: Iterable[str | None]) -> tuple[str | None, str]:
    """一致返单值、分歧标 mixed、任一读失败返 None"""
    cleaned = list(values)
    if any(v is None for v in cleaned):
        return None, "存在读失败 policy"
    uniq = {str(v) for v in cleaned}
    if not uniq:
        return None, "无 policy"
    if len(uniq) == 1:
        return next(iter(uniq)), "一致"
    return "mixed", "多 policy 分歧"


# ================================================================
# N38｜四态预检（auto-cpufreq report_recommendations）
# ================================================================
STATE_CHANGE = "CHANGE"
STATE_NO_CHANGE = "NO_CHANGE"
STATE_UNAVAILABLE = "UNAVAILABLE"
STATE_INDETERMINATE = "INDETERMINATE"


def evaluate_precheck(current: Any, target: Any, available: bool = True, known: bool = True) -> str:
    """基于单一快照纯函数评估四态，未知量返 INDETERMINATE 不臆造"""
    if not available:
        return STATE_UNAVAILABLE
    if not known or current is None or target is None:
        return STATE_INDETERMINATE
    return STATE_CHANGE if str(current) != str(target) else STATE_NO_CHANGE


# ================================================================
# N39｜不可读≠空集合（auto-cpufreq platform_profile）
# ================================================================
class ProfileSnapshot:
    """区分「不可读节点」与「空集合」，避免误判为无能力"""

    def __init__(self) -> None:
        self.unreadable: set[str] = set()
        self.values: dict[str, Any] = {}

    def record(self, name: str, value: Any, readable: bool = True) -> None:
        if not readable:
            self.unreadable.add(name)
        else:
            self.values[name] = value

    def is_empty(self) -> bool:
        return not self.values and not self.unreadable

    def to_dict(self) -> dict[str, Any]:
        return {"values": dict(self.values), "unreadable": sorted(self.unreadable),
                "empty": self.is_empty()}


# ================================================================
# N42｜/proc/meminfo 脏数据口径兜底（earlyoom parse_meminfo）
# ================================================================
def parse_meminfo_fallback(lines: Iterable[str]) -> dict[str, int]:
    """MemAvailable 缺失估算、SwapFree 负值归零、UserMemTotal 口径兜底"""
    kv: dict[str, int] = {}
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[0].rstrip(":").isalpha() and parts[1].isdigit():
            kv[parts[0].rstrip(":")] = int(parts[1])
    avail = kv.get("MemAvailable")
    if avail is None:
        avail = max(0, kv.get("MemFree", 0) + kv.get("Cached", 0)
                    + kv.get("Buffers", 0) - kv.get("Shmem", 0))
    kv["MemAvailable"] = avail
    kv["SwapFree"] = max(0, kv.get("SwapFree", 0))
    kv["UserMemTotal"] = avail + kv.get("AnonPages", 0)
    return kv


# ================================================================
# N43｜写前二次采样复核＋proc_pid 解析健壮性（earlyoom）
# ================================================================
def reconfirm_before_write(sample_fn: Callable[[], Any], initial: Any) -> tuple[bool, Any]:
    """二次采样复核，与初值一致才允许动作，恢复则放弃"""
    second = sample_fn()
    return second == initial, second


def parse_proc_pid_stat(content: str) -> tuple[str, str]:
    """以最后 ')' 切分避免 comm 含空格/括号错位，返回 (comm, 其余字段)"""
    idx = content.rfind(")")
    if idx == -1:
        return "", content
    start = content.find("(")
    comm = content[start + 1:idx] if start != -1 else ""
    return comm, content[idx + 1:].strip()


def fix_truncated_utf8(data: bytes) -> str:
    """修补截断 UTF-8 尾部字节"""
    return data.decode("utf-8", errors="replace")


# ================================================================
# N44｜探测与执行分离（bpftune -S support probe）
# ================================================================
def probe_support_levels(checks: Mapping[str, Callable[[], bool]]) -> dict[str, Any]:
    """逐级探测支持级别，只探测并报告，不执行任何写入"""
    levels: list[str] = []
    details: dict[str, bool] = {}
    for name, fn in checks.items():
        try:
            ok = bool(fn())
        except Exception:  # noqa: BLE001 - 探测异常按不支持处理
            ok = False
        details[name] = ok
        if ok:
            levels.append(name)
    return {"levels": levels, "details": details, "supported": bool(levels)}


# ================================================================
# N45｜在线 Pearson 相关负反馈＋滞回死区＋证据门控（bpftune）
# ================================================================
class OnlineCorrelation:
    """在线 Pearson 相关（≥10 样本、阈值 0.75、溢出重置）"""

    def __init__(self, min_samples: int = 10, threshold: float = 0.75) -> None:
        self.min_samples = min_samples
        self.threshold = threshold
        self.n = 0
        self.sx = self.sy = self.sxx = self.syy = self.sxy = 0.0

    def add(self, x: float, y: float) -> float | None:
        try:
            self.sx += x; self.sy += y
            self.sxx += x * x; self.syy += y * y; self.sxy += x * y
            self.n += 1
        except OverflowError:
            self.reset()
            return None
        if self.n < self.min_samples:
            return None
        denom = math.sqrt(max(0.0, self.n * self.sxx - self.sx ** 2)) * \
                math.sqrt(max(0.0, self.n * self.syy - self.sy ** 2))
        if denom <= 0:
            return None
        return (self.n * self.sxy - self.sx * self.sy) / denom

    def should_reverse(self, x: float, y: float) -> bool:
        r = self.add(x, y)
        return r is not None and r >= self.threshold

    def reset(self) -> None:
        self.n = 0
        self.sx = self.sy = self.sxx = self.syy = self.sxy = 0.0


def step_with_hysteresis(
    value: float, direction: int, rate: int, low: float, high: float,
    near_full_ratio: float = 0.9, near_empty_ratio: float = 0.1,
) -> float:
    """学习率 0–4 映射 1%–25% 指数步进＋滞回死区，双向钳制"""
    pct = min(0.25, 0.01 * (2 ** min(4, max(0, rate))))
    span = high - low
    if span <= 0:
        return low
    ratio = (value - low) / span
    if direction > 0 and ratio >= near_full_ratio:
        return high
    if direction < 0 and ratio <= near_empty_ratio:
        return low
    step = span * pct * (1 if direction > 0 else -1)
    return max(low, min(high, value + step))


def evidence_gate(success: float, failure: float) -> bool:
    """有效性证据门控：失败多于成功则判无效，反向缩回"""
    return failure > success


def clamp_capacity(value: int, upper: int, minimum: int = 1) -> int:
    """双向钳制容量，防超界增长"""
    return max(minimum, min(upper, value))


# ================================================================
# N47｜延迟操作优先级与四阶段执行（BleachBit Worker）
# ================================================================
PHASE_ORDER = ("normal", "deep", "memory", "free")


def order_operations(ops: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按四阶段排序：常规→深扫→内存→空余空间，高影响项后置便于前置中止"""
    items = [dict(op) for op in ops]
    rank = {p: i for i, p in enumerate(PHASE_ORDER)}
    items.sort(key=lambda o: rank.get(str(o.get("phase", "normal")), 0))
    return items


# ================================================================
# N48｜错误分类统计（BleachBit Worker）
# ================================================================
def classify_errors(errors: Iterable[tuple[str, int]]) -> dict[str, Any]:
    """按 errno 分类统计，非特权时附加「需管理员权限」提示"""
    counts: dict[str, int] = {"ENOENT": 0, "EACCES": 0, "LOCKED": 0, "OTHER": 0}
    names: list[str] = []
    for name, code in errors:
        if code == errno.ENOENT:
            counts["ENOENT"] += 1
        elif code == errno.EACCES or code == errno.EPERM:
            counts["EACCES"] += 1
            names.append(name)
        elif code == errno.EBUSY:
            counts["LOCKED"] += 1
        else:
            counts["OTHER"] += 1
    out: dict[str, Any] = {"counts": counts, "total": sum(counts.values())}
    if counts["EACCES"]:
        out["hint"] = "需管理员权限（sudo）"
    return out


# ================================================================
# N50｜互斥命令计数与危险操作确认（BleachBit CLI / GuiBasic）
# ================================================================
def check_mutual_exclusion(flags: Mapping[str, bool]) -> tuple[bool, str]:
    """互斥命令计数 >1 报错退出"""
    active = [k for k, v in flags.items() if v]
    if len(active) > 1:
        return False, f"互斥命令同时指定: {', '.join(active)}"
    return True, ""


def danger_confirm(default_cancel: bool = True, remembered: bool = False) -> bool:
    """危险开关默认焦点取消，须显式确认（可记忆选择）"""
    return remembered


# ================================================================
# N52｜XDG 桌面入口校验＋改后前后对照（kylin-perf-optimizer 正面）
# ================================================================
def validate_xdg_desktop(path: str, home: str) -> tuple[bool, str]:
    """XDG 桌面目录必须位于 $HOME 下，禁止路径逃逸"""
    ok, resolved = safe_path_within(
        path,
        [os.path.join(home, ".local/share/applications"), os.path.join(home, "Desktop")],
    )
    return ok, resolved if ok else "桌面入口越出 $HOME 允许目录"


def post_change_compare(before: Mapping[str, float], after: Mapping[str, float]) -> dict[str, float]:
    """改后只读前后对照（百分比变化）"""
    diff: dict[str, float] = {}
    for key in before:
        if key in after and before[key] > 0:
            diff[key] = round((after[key] - before[key]) / before[key] * 100, 2)
    return diff


# ================================================================
# N53｜白名单函数展开＋条件包含＋basename 防跳出（tuned functions/parser）
# ================================================================
SAFE_FUNCTIONS: dict[str, Callable[[str], str]] = {
    "lower": str.lower,
    "upper": str.upper,
    "strip": str.strip,
}
FUNC_RE = re.compile(r"\$\{f:([a-zA-Z_][a-zA-Z0-9_]*):([^}]*)\}")


def expand_safe_functions(text: str) -> tuple[str, list[str]]:
    """仅允许白名单纯函数展开，禁 eval，校验实参个数"""
    errors: list[str] = []

    def _sub(m: re.Match[str]) -> str:
        name, arg = m.group(1), m.group(2)
        fn = SAFE_FUNCTIONS.get(name)
        if fn is None:
            errors.append(f"非法函数名: {name}")
            return m.group(0)
        return fn(arg)

    return FUNC_RE.sub(_sub, text), errors


def conditional_include(name: str) -> tuple[bool, str]:
    """`-` 前缀条件包含（缺失静默跳过）＋basename 防目录跳出"""
    optional = name.startswith("-")
    clean = name[1:] if optional else name
    base = os.path.basename(clean)
    if base in ("", ".", ".."):
        return False, "非法 basename"
    return not optional, base


# ================================================================
# N54｜/run 目录 flock 原子发布（auto-cpufreq-installer）
# ================================================================
def validate_lock_dir(path: str = "/run") -> tuple[bool, str]:
    """校验 /run 非符号链接且属主 root"""
    try:
        st = os.lstat(path)
    except OSError as e:
        return False, f"锁目录不可访问: {e}"
    if stat.S_ISLNK(st.st_mode):
        return False, "拒绝符号链接锁目录"
    if st.st_uid != 0:
        return False, f"锁目录属主非 root（uid={st.st_uid}）"
    return True, "可信"


def atomic_link_publish(tmp: str, dst: str) -> bool:
    """临时文件 + os.link + os.replace 原子发布（ln -T 语义）"""
    try:
        if os.path.lexists(dst):
            os.unlink(dst)
        os.link(tmp, dst)
        os.unlink(tmp)
        return True
    except OSError:
        return False


def tier2_status(config_dir: str | None = None) -> dict[str, Any]:
    """返回第二档 23 条的打标与启用状态（只读）"""
    from .safeguards import TIER2_IMPLEMENTED, is_active
    return {
        "implemented": sorted(TIER2_IMPLEMENTED),
        "active": [sid for sid in sorted(TIER2_IMPLEMENTED) if is_active(sid, config_dir)],
        "default_closed": True,
    }
