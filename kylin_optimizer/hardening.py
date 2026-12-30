"""
第一档加固范式模块（N13–N56 中的 17 项已落地条目）
================================================
依据《参考项目全源码借鉴面深挖报告》第一档，自研实现，不复制第三方代码（任务书 S9）：

- N13 tuned `_safe_script_path`：realpath 消解后须位于允许基目录内，拒绝相对路径与逃逸
- N15 bpftune `trusted_plugin_path`：绝对路径、无 `.`/`..`、root 属主、禁组/其他写、
  拒 POSIX ACL、`O_NOFOLLOW`＋常规文件
- N16 zram-generator `verify_mount_point`＋`systemd.zram` 全局急停＋沙盒根
- N17 BleachBit 提权环境净化：剥离 `LD_*`/`PYTHONPATH`/`BASH_ENV`，过滤用户可写 PATH
- N18 BleachBit 路径锚定 `pin_top`/`check_below` 防 TOCTOU＋硬禁区
- N20 BleachBit `--except` fail-closed：禁通配符、非法项整块拒绝
- N21 auto-cpufreq 三方 `fstat/stat` `(dev,ino,size,mtime_ns)` 签名一致才采纳
- N22 BleachBit 状态原子落盘：临时文件＋fsync＋`os.replace`、拒链/硬链、损坏改名 `.bad`
- N26 tuned 逆序回滚：清理命令 reversed、先设备后全局
- N27 tuned `_switch_profile`：try/except/finally 失败必回旧档
- N31 tuned `write_to_file(ignore_same)`：写前同值跳过＋errno 白名单
- N34 tuned 装饰器自动注册 get/set 配对自检
- N35 tuned `DeviceMatcher.match`：正负通配默认拒绝、排除优先
- N40 earlyoom `startup_selftests`：启动 dry-run 探测链＋能力预检降级
- N41 earlyoom `parse_term_kill_tuple`：严格数值解析，禁 NaN/尾字符，单值 kill=term/2
- N46 BleachBit 进程存活闸门：执行前目标应用运行即拒绝
- N49 BleachBit 风险元数据分级＋受保护路径清单＋影响估算＋专家确认 SHA256 记忆

所有函数均为纯标准库、离线、fail-closed；是否生效统一由
`safeguards.is_active("Nxx")`（实测打标 verified）控制，未打标时零行为变化。
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import stat
import threading
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from . import safeguards
from .utils import json_dumps_pretty, sha256_file

# N18 硬禁区：root 下禁止直接操作的挂载点
HARD_FORBIDDEN_PATHS: frozenset[str] = frozenset({"/", "/proc", "/sys", "/run"})

# N17 提权子进程必须剥离的环境变量前缀与精确键
SANITIZE_ENV_PREFIXES: tuple[str, ...] = ("LD_",)
SANITIZE_ENV_KEYS: frozenset[str] = frozenset({"PYTHONPATH", "BASH_ENV", "ENV", "IFS"})
STANDARD_PATH_DIRS: tuple[str, ...] = ("/usr/local/sbin", "/usr/local/bin",
                                       "/usr/sbin", "/usr/bin", "/sbin", "/bin")


_ACTIVE_STATE = threading.local()


def _active(sid: str) -> bool:
    """
    护栏门控：须经实测打标 verified（或受控测试临时放行）。
    重入守卫：标签/门控管理器读取元配置时会经 utils.load_json，
    若门控读取再触发 load_json 将无限递归；重入期间回退默认路径（False），
    顶层判定结果不受影响。
    """
    if getattr(_ACTIVE_STATE, "busy", False):
        return False
    _ACTIVE_STATE.busy = True
    try:
        return safeguards.is_active(sid)
    finally:
        _ACTIVE_STATE.busy = False


# ================================================================
# N13｜路径白名单（realpath 前缀校验，拒绝相对路径与逃逸）
# ================================================================
def safe_path_within(path: str, allowed_roots: Iterable[str]) -> tuple[bool, str]:
    """消解符号链接后校验 path 是否位于某个允许基目录内（fail-closed）"""
    if not path or not os.path.isabs(path):
        return False, "拒绝相对路径或空路径"
    resolved = os.path.realpath(path)
    for root in allowed_roots:
        if not root or not os.path.isabs(root):
            continue
        base = os.path.realpath(root)
        if resolved == base or resolved.startswith(base.rstrip("/") + "/"):
            return True, resolved
    return False, f"路径越出允许目录: {resolved}"


# ================================================================
# N15｜可信文件路径（root 属主 / 禁组与其他写 / 无 ACL / O_NOFOLLOW）
# ================================================================
def trusted_path(path: str, require_root: bool = True) -> tuple[bool, str]:
    """逐级校验绝对路径可信性，拒绝符号链接、组/其他写与 POSIX ACL"""
    if not path or not os.path.isabs(path):
        return False, "拒绝相对路径"
    parts = path.split("/")
    if any(p in (".", "..") for p in parts):
        return False, "路径含 . 或 .. 段"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        return False, f"无法以 O_NOFOLLOW 打开（可能是符号链接或不可读）: {e}"
    st = os.fstat(fd)
    os.close(fd)
    if not stat.S_ISREG(st.st_mode):
        return False, "非常规文件"
    if require_root and st.st_uid != 0:
        return False, f"属主非 root（uid={st.st_uid}）"
    if st.st_mode & 0o022:
        return False, f"组或其他用户可写（mode={oct(st.st_mode & 0o777)}）"
    if st.st_nlink > 1:
        return False, f"存在硬链接（nlink={st.st_nlink}）"
    try:
        if os.getxattr(path, "system.posix_acl_access"):
            return False, "存在 POSIX ACL"
    except OSError:
        pass  # ENODATA / ENOTSUP 视为无 ACL
    return True, "可信"


# ================================================================
# N16｜挂载点规范化＋全局急停＋沙盒根
# ================================================================
def verify_mount_point(path: str, root: str | None = None) -> tuple[bool, str]:
    """规范化绝对路径并拒 `..`；可选沙盒根用于离线演练"""
    if not path or not path.startswith("/"):
        return False, "挂载点必须为绝对路径"
    if ".." in path.split("/"):
        return False, "挂载点含 .. 段"
    normalized = os.path.normpath(path)
    if root is not None:
        ok, resolved = safe_path_within(normalized, [root])
        return (ok, resolved if ok else f"沙盒根越界: {resolved}")
    return True, normalized


def global_kill_switch(cmdline: str, token: str = "systemd.zram=0") -> bool:
    """末参生效解析内核命令行急停开关（解析失败不禁用）"""
    try:
        args = cmdline.split()
    except (AttributeError, ValueError):
        return False
    active = False
    for arg in args:
        if arg == token:
            active = True
        elif arg.startswith("systemd.zram="):
            active = arg == token
    return active


def sandbox_root(env: Mapping[str, str] | None = None) -> str | None:
    """离线演练沙盒根（KYLIN_OPT_ROOT），仅用于路径演练，不触碰真实系统"""
    e = env if env is not None else os.environ
    value = e.get("KYLIN_OPT_ROOT", "").strip()
    return os.path.normpath(value) if value and os.path.isabs(value) else None


# ================================================================
# N17｜提权子进程环境净化
# ================================================================
def sanitized_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """剥离 LD_*/PYTHONPATH/BASH_ENV，PATH 仅保留标准目录并剔除用户可写目录"""
    src = dict(env if env is not None else os.environ)
    cleaned = {
        k: v for k, v in src.items()
        if k not in SANITIZE_ENV_KEYS
        and not any(k.startswith(p) for p in SANITIZE_ENV_PREFIXES)
    }
    path_entries = [p for p in src.get("PATH", "").split(os.pathsep) if p]
    safe_path = [
        p for p in path_entries
        if p in STANDARD_PATH_DIRS
        and os.path.isdir(p)
        and not (os.stat(p).st_mode & 0o022)
    ]
    cleaned["PATH"] = os.pathsep.join(safe_path or list(STANDARD_PATH_DIRS[:4]))
    return cleaned


def safe_which(cmd: str, env: Mapping[str, str] | None = None) -> str:
    """在净化后的 PATH 中解析可执行文件，找不到返回空字符串"""
    if not cmd or os.path.basename(cmd) != cmd:
        return ""  # 仅允许纯命令名，拒绝路径形式
    for directory in sanitized_env(env).get("PATH", "").split(os.pathsep):
        candidate = os.path.join(directory, cmd)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return ""


# ================================================================
# N18｜路径锚定防 TOCTOU＋硬禁区
# ================================================================
def is_hard_forbidden(path: str) -> bool:
    """判断路径是否落在硬禁区（含其直接子路径判定交由调用方）"""
    resolved = os.path.normpath(path)
    return resolved in HARD_FORBIDDEN_PATHS


@contextlib.contextmanager
def pin_top(path: str) -> Any:
    """以 O_DIRECTORY|O_NOFOLLOW 打开父目录 fd 锚定，产出 (dir_fd, 父目录真实路径)"""
    parent = os.path.dirname(os.path.normpath(path)) or "."
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield (fd, os.path.realpath(parent))
    finally:
        os.close(fd)


def check_below(pinned: tuple[int, str], name: str) -> str:
    """在锚定目录 fd 下以 O_NOFOLLOW 校验子项存在，返回其绝对路径"""
    dir_fd, parent_real = pinned
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    os.close(fd)
    return os.path.join(parent_real, name)


# ================================================================
# N20｜--except fail-closed（禁通配符、非法项整块拒绝）
# ================================================================
def validate_exclusions(requested: Iterable[str], allowed: Iterable[str]) -> tuple[list[str], str]:
    """排除项校验：禁通配符、须全部在 allowed 内，任一非法即整块拒绝"""
    allowed_set = set(allowed)
    picked: list[str] = []
    for item in requested:
        if any(ch in item for ch in ("*", "?", "[")):
            return [], f"排除项禁止通配符: {item}"
        if item not in allowed_set:
            return [], f"排除项不存在: {item}"
        if item not in picked:
            picked.append(item)
    return picked, ""


# ================================================================
# N21｜三方 fstat/stat 签名一致（拒绝半写配置）
# ================================================================
def _file_signature(st: os.stat_result) -> tuple[int, int, int, int]:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def atomic_snapshot_read(path: str) -> tuple[dict[str, Any] | None, str]:
    """读前 fstat、读后 fstat、最终 stat 三方一致才采纳 JSON，否则 fail-closed"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            before = os.fstat(fh.fileno())
            data = json.load(fh)
            after = os.fstat(fh.fileno())
        final = os.stat(path)
    except (FileNotFoundError, PermissionError, json.JSONDecodeError, OSError) as e:
        return None, f"读取失败: {e}"
    if not (_file_signature(before) == _file_signature(after) == _file_signature(final)):
        return None, "三方文件签名不一致（读期间被并发修改，拒绝采纳）"
    if not isinstance(data, dict):
        return None, "顶层不是对象"
    return data, ""


# ================================================================
# N22｜状态原子落盘（临时文件＋fsync＋os.replace、拒链/硬链、损坏 .bad）
# ================================================================
def atomic_save_json(path: str, data: Any) -> tuple[bool, str]:
    """原子落盘；目标为符号链接或硬链接时拒绝，保留原文件属主权限"""
    try:
        if os.path.islink(path):
            return False, "拒绝写入符号链接"
        if os.path.exists(path) and os.stat(path).st_nlink > 1:
            return False, "拒绝写入硬链接目标"
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        tmp = f"{path}.tmp-{os.getpid()}"
        content = json_dumps_pretty(data)
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if os.path.exists(path):
            st = os.stat(path)
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            try:
                os.chown(tmp, st.st_uid, st.st_gid)
            except OSError:
                pass
        os.replace(tmp, path)
        return True, "原子落盘完成"
    except OSError as e:
        return False, f"原子落盘失败: {e}"


def preserve_corrupt_json(path: str) -> bool:
    """损坏的 JSON 配置改名为 .bad 保留，不直接删除"""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            json.load(fh)
        return False
    except (json.JSONDecodeError, OSError):
        try:
            os.replace(path, f"{path}.bad")
            return True
        except OSError:
            return False


# ================================================================
# N26｜逆序回滚（清理命令 reversed、先设备后全局）
# ================================================================
def reverse_rollback_order(commands: list[list[str]]) -> list[list[str]]:
    """回滚命令逆序执行；设备级（含 /dev/）优先于全局级"""
    if not commands:
        return []
    device = [c for c in reversed(commands) if any("/dev/" in a for a in c)]
    global_cmds = [c for c in reversed(commands) if not any("/dev/" in a for a in c)]
    return device + global_cmds


# ================================================================
# N27｜失败必回旧档（try/except/finally 语义）
# ================================================================
def restore_on_failure(
    apply_fn: Callable[[], Any],
    restore_fn: Callable[[], bool],
) -> tuple[bool, Any, str]:
    """执行 apply_fn，异常或返回假值即调用 restore_fn 回到旧档，绝不留在半配置态"""
    try:
        result = apply_fn()
    except Exception as e:  # noqa: BLE001 - 统一收敛为失败并触发恢复
        ok = restore_fn()
        return False, None, f"apply 异常({e})；{'已回退旧档' if ok else '回退失败，须人工核对'}"
    if isinstance(result, dict) and result.get("success") is False:
        ok = restore_fn()
        return False, result, f"apply 失败；{'已回退旧档' if ok else '回退失败，须人工核对'}"
    return True, result, ""


# ================================================================
# N31｜写前同值跳过＋errno 白名单
# ================================================================
def write_if_changed(
    path: str,
    content: str,
    mode: int | None = None,
    no_error: tuple[int, ...] = (),
) -> tuple[bool, bool, str]:
    """返回 (成功, 是否实际写入, 说明)；内容相同则跳过无谓写，减少 mtime 抖动"""
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                if fh.read() == content:
                    return True, False, "内容一致，跳过写入"
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mode is not None:
            os.chmod(path, mode)
        return True, True, "已写入"
    except OSError as e:
        if e.errno in no_error:
            return True, False, f"命中 errno 白名单: {e.errno}"
        return False, False, f"写入失败: {e}"


# ================================================================
# N34｜命令注册与 get/set 配对自检
# ================================================================
def assert_command_pairing(commands: Mapping[str, Mapping[str, Any]]) -> tuple[bool, list[str]]:
    """自检每个注册项的 set 与 get 是否成对，缺失即返回错误（不抛异常）"""
    missing: list[str] = []
    for name, spec in commands.items():
        has_set = "set" in spec or "apply" in spec
        has_get = "get" in spec or "verify" in spec
        if has_set != has_get:
            missing.append(f"{name}: set/get 未配对（set={has_set}, get={has_get}）")
    return not missing, missing


# ================================================================
# N35｜正负通配默认拒绝、排除优先
# ================================================================
def match_rules(target: str, positive: Iterable[str], negative: Iterable[str]) -> bool:
    """命中任一正规则且不命中任一负规则才匹配；无正规则隐含 `*`"""
    import fnmatch
    pos = list(positive) or ["*"]
    neg = list(negative)
    if any(fnmatch.fnmatch(target, pat) for pat in neg):
        return False
    return any(fnmatch.fnmatch(target, pat) for pat in pos)


# ================================================================
# N40｜启动 dry-run 探测链与能力预检降级
# ================================================================
def startup_selftests(checks: Mapping[str, Callable[[], bool]]) -> dict[str, Any]:
    """启动先逐项 dry-run 探测，失败项记录并降级禁用而非致命中断"""
    passed: list[str] = []
    degraded: list[str] = []
    for name, fn in checks.items():
        try:
            if fn():
                passed.append(name)
            else:
                degraded.append(f"{name}: 探测未通过，禁用该项")
        except Exception as e:  # noqa: BLE001 - 单项探测异常按降级处理
            degraded.append(f"{name}: 探测异常({e})，禁用该项")
    return {"ok": not degraded, "passed": passed, "degraded": degraded}


# ================================================================
# N41｜严格阈值解析（禁 NaN/尾字符，单值 kill=term/2）
# ================================================================
def parse_term_kill_tuple(text: str, lower: float, upper: float) -> tuple[dict[str, float] | None, str]:
    """解析 `term` 或 `term:kill`；禁 NaN/Inf/尾字符/越界，term<kill 抬平，0:0 拒绝"""
    parts = str(text).strip().split(":")
    if len(parts) not in (1, 2):
        return None, "格式须为 term 或 term:kill"
    values: list[float] = []
    for part in parts:
        try:
            val = float(part)
        except ValueError:
            return None, f"非法数值: {part}"
        if math.isnan(val) or math.isinf(val):
            return None, "拒绝 NaN / Inf"
        if val < lower or val > upper:
            return None, f"数值越界 [{lower}, {upper}]: {val}"
        values.append(val)
    term = values[0]
    kill = values[1] if len(values) == 2 else term / 2
    if term == 0 and kill == 0:
        return None, "拒绝 term=kill=0"
    kill = min(kill, term)
    return {"term": term, "kill": kill}, ""


# ================================================================
# N46｜进程存活闸门（只读 /proc/*/comm）
# ================================================================
def running_processes(names: Iterable[str]) -> list[str]:
    """返回当前运行的匹配进程名列表（只读 /proc/*/comm）"""
    targets = set(names)
    found: set[str] = set()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for pid in entries:
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as fh:
                comm = fh.read().strip()
        except OSError:
            continue
        if comm in targets:
            found.add(comm)
    return sorted(found)


# ================================================================
# N49｜风险元数据分级＋受保护路径＋SHA256 记忆
# ================================================================
PROTECTED_PREFIXES: tuple[str, ...] = (
    "/etc/fstab", "/etc/sudoers", "/etc/shadow", "/etc/passwd", "/boot/",
)


def risk_gate(
    item_id: str,
    high_risk_items: Iterable[str],
    target_paths: Iterable[str],
    expert: bool = False,
    remembered_sha: str = "",
) -> tuple[bool, str]:
    """高风险项或受保护路径默认拒绝，须专家确认＋SHA256 记忆方可放行"""
    if item_id in set(high_risk_items) and not expert:
        return False, f"{item_id} 为高风险项，非专家模式默认拒绝"
    for path in target_paths:
        if any(path.startswith(p) for p in PROTECTED_PREFIXES):
            current = sha256_file(path)
            if not expert or not remembered_sha or current != remembered_sha:
                return False, f"受保护路径须专家确认且 SHA256 记忆匹配: {path}"
    return True, "允许"


def impact_estimate(target_paths: Iterable[str]) -> dict[str, Any]:
    """只读估算影响范围（文件数与总字节）"""
    count = 0
    total = 0
    for path in target_paths:
        try:
            st = os.stat(path)
            count += 1
            total += st.st_size
        except OSError:
            continue
    return {"files": count, "bytes": total}


def tier1_status(config_dir: str | None = None) -> dict[str, Any]:
    """返回第一档 17 条的打标与启用状态（只读）"""
    return {
        "implemented": sorted(safeguards.TIER1_IMPLEMENTED),
        "active": [sid for sid in sorted(safeguards.TIER1_IMPLEMENTED)
                   if safeguards.is_active(sid, config_dir)],
        "default_closed": True,
    }
