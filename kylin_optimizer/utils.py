"""
工具函数模块
============
提供系统检测、SHA256 校验、路径管理、命令执行等通用功能。
所有函数均为只读或经明确授权的操作。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import select
import shutil
import subprocess
import sys
import time
from datetime import datetime
from typing import Any


def sha256_file(path: str) -> str:
    """计算文件 SHA256，文件不存在返回空字符串"""
    if not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
    except (PermissionError, OSError):
        return ""
    return h.hexdigest()


def sha256_content(content: str) -> str:
    """计算字符串内容的 SHA256"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def file_owner(path: str) -> str:
    """获取文件属主用户名"""
    try:
        st = os.stat(path)
        import pwd
        return pwd.getpwuid(st.st_uid).pw_name
    except (KeyError, OSError, ImportError):
        return "unknown"


def file_permissions(path: str) -> str:
    """获取文件权限位（八进制字符串）"""
    try:
        st = os.stat(path)
        return oct(st.st_mode & 0o777)
    except OSError:
        return "000"


def run_cmd(cmd: list[str], timeout: int = 30, check: bool = False,
            env: dict[str, str] | None = None,
            stdin: str | None = None) -> tuple[int, str, str]:
    """
    安全执行命令（禁止 shell=True）。
    返回 (退出码, stdout, stderr)。stdin 非 None 时作为标准输入传入。
    """
    # N17 提权子进程环境净化：剥离 LD_*/PYTHONPATH/BASH_ENV，过滤用户可写 PATH
    if env is None:
        from . import hardening
        if hardening._active("N17"):
            env = hardening.sanitized_env()
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, input=stdin,
            timeout=timeout, check=check, env=env
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "command timed out"
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except Exception as e:  # noqa: BLE001 - 命令执行异常统一归一化为退出码 1
        return 1, "", str(e)


def read_file(path: str) -> str:
    """读取文本文件，失败返回空字符串"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except (PermissionError, OSError, FileNotFoundError):
        return ""


def read_file_lines(path: str) -> list[str]:
    """读取文本文件行列表"""
    content = read_file(path)
    return content.splitlines() if content else []


def write_file(path: str, content: str, mode: int | None = None) -> bool:
    """写入文本文件，创建父目录；N31 启用时同值跳过无谓写"""
    from . import hardening
    if hardening._active("N31"):
        ok, _, _ = hardening.write_if_changed(path, content, mode=mode)
        return ok
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        if mode is not None:
            os.chmod(path, mode)
        return True
    except (PermissionError, OSError):
        return False


def copy_file(src: str, dst: str) -> bool:
    """复制文件，创建父目录"""
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        return True
    except (PermissionError, OSError, shutil.SameFileError):
        return False


def file_exists(path: str) -> bool:
    """检查文件是否存在"""
    return os.path.isfile(path)


def dir_exists(path: str) -> bool:
    """检查目录是否存在"""
    return os.path.isdir(path)


def is_root() -> bool:
    """检查是否以 root 权限运行"""
    return os.geteuid() == 0


def get_system_info() -> dict[str, str]:
    """获取系统基本信息"""
    info = {
        "os": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python_version": platform.python_version(),
        "hostname": platform.node(),
    }
    # 发行版信息
    for path in ["/etc/os-release", "/etc/kylin-release", "/etc/lsb-release"]:
        content = read_file(path)
        if content:
            info["distro_info"] = content[:500]
            break
    return info


def get_kernel_version() -> str:
    """获取内核版本"""
    return platform.release()


def timestamp_str() -> str:
    """获取当前时间戳字符串（用于文件名）"""
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def timestamp_iso() -> str:
    """获取 ISO 8601 时间戳"""
    return datetime.now().isoformat()


def read_key_from_file(path: str, key: str, section: str = "") -> str | None:
    """
    从配置文件中读取键值（支持 INI 格式）。
    section 为空时全局搜索。
    """
    lines = read_file_lines(path)
    current_section = ""
    for line in lines:
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current_section = line[1:-1].strip()
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if k == key and (not section or current_section == section):
                return v
    return None


def grep_in_file(path: str, pattern: str) -> list[str]:
    """在文件中搜索匹配行"""
    try:
        import re
        result = []
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if re.search(pattern, line):
                    result.append(line.rstrip("\n"))
        return result
    except (PermissionError, OSError, FileNotFoundError):
        return []


def grep_in_file_with_line(path: str, pattern: str) -> list[tuple[int, str]]:
    """在文件中搜索匹配行，返回 (行号, 行内容)"""
    try:
        import re
        result = []
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f, 1):
                if re.search(pattern, line):
                    result.append((i, line.rstrip("\n")))
        return result
    except (PermissionError, OSError, FileNotFoundError):
        return []


def parse_size_to_bytes(size_str: str) -> int:
    """解析容量字符串（如 '1G', '500M', '10%') 为字节数"""
    if not size_str:
        return 0
    size_str = size_str.strip()
    if size_str.endswith("%"):
        return int(float(size_str[:-1]) / 100 * _get_total_memory())
    units = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
    for unit, multiplier in units.items():
        if size_str.upper().endswith(unit):
            try:
                return int(float(size_str[:-len(unit)]) * multiplier)
            except ValueError:
                return 0
    try:
        return int(size_str)
    except ValueError:
        return 0


def _get_total_memory() -> int:
    """获取总内存字节数"""
    try:
        with open("/proc/meminfo", "r") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def get_available_memory_kb() -> int:
    """获取可用内存（KB）"""
    try:
        with open("/proc/meminfo", "r") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def read_sysctl(key: str) -> str:
    """读取 sysctl 值"""
    code, out, _ = run_cmd(["sysctl", "-n", key], timeout=5)
    return out if code == 0 else ""


def write_sysctl(key: str, value: str) -> bool:
    """写入 sysctl 值（临时）"""
    code, _, _ = run_cmd(["sysctl", "-w", f"{key}={value}"], timeout=5)
    return code == 0


def read_sysfs(path: str) -> str:
    """读取 sysfs 节点值"""
    return read_file(path).strip()


def write_sysfs(path: str, value: str) -> bool:
    """写入 sysfs 节点值；N14 启用时校验 ^/sys/.* 前缀防越界"""
    from . import hardening
    if hardening._active("N14"):
        from .tier2 import check_sysfs_glob
        _, err = check_sysfs_glob(path)
        if err:
            return False
    try:
        with open(path, "w") as f:
            f.write(value)
        return True
    except (PermissionError, OSError):
        return False


def read_proc_swaps() -> list[dict[str, Any]]:
    """读取 /proc/swaps"""
    lines = read_file_lines("/proc/swaps")
    if len(lines) < 2:
        return []
    result = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) >= 5:
            result.append({
                "type": parts[0],
                "size": parts[1],
                "used": parts[2],
                "priority": parts[3],
            })
    return result


def read_proc_meminfo() -> dict[str, str]:
    """读取 /proc/meminfo"""
    info = {}
    for line in read_file_lines("/proc/meminfo"):
        parts = line.split(":")
        if len(parts) >= 2:
            key = parts[0].strip()
            val = parts[1].strip()
            info[key] = val
    return info


def read_pressure(metric: str = "cpu") -> dict[str, str]:
    """读取 PSI 压力指标"""
    path = f"/proc/pressure/{metric}"
    content = read_file(path)
    result = {}
    if content:
        for part in content.split():
            if "=" in part:
                k, v = part.split("=", 1)
                result[k] = v
    return result


def get_disk_usage(path: str = "/") -> dict[str, Any]:
    """获取磁盘使用情况"""
    code, out, _ = run_cmd(["df", "-h", path], timeout=5)
    if code != 0 or not out:
        return {}
    lines = out.strip().splitlines()
    if len(lines) < 2:
        return {}
    parts = lines[1].split()
    if len(parts) >= 6:
        return {
            "filesystem": parts[0],
            "size": parts[1],
            "used": parts[2],
            "available": parts[3],
            "use_percent": parts[4],
            "mountpoint": parts[5],
        }
    return {}


def get_block_devices() -> list[dict[str, str]]:
    """获取块设备列表（使用 --pairs 避免树形字符与含空格挂载点导致的字段错位）"""
    code, out, _ = run_cmd(
        ["lsblk", "-P", "-o", "NAME,TYPE,SIZE,ROTA,RO,MOUNTPOINT"], timeout=10
    )
    if code != 0 or not out:
        return []
    result: list[dict[str, str]] = []
    for line in out.strip().splitlines():
        pairs = dict(re.findall(r'([A-Z]+)="([^"]*)"', line))
        if not pairs.get("NAME") or not pairs.get("TYPE"):
            continue
        result.append({
            "name": pairs["NAME"],
            "type": pairs["TYPE"],
            "size": pairs.get("SIZE", ""),
            "rotational": pairs.get("ROTA", ""),
            "read_only": pairs.get("RO", ""),
            "mountpoint": pairs.get("MOUNTPOINT", ""),
        })
    return result


def get_device_discard_info(device: str) -> dict[str, str]:
    """获取设备 discard 能力信息"""
    info = {}
    for key in ["discard-granularity", "discard-max", "discard-max-bytes"]:
        path = f"/sys/block/{device}/{key}"
        val = read_sysfs(path)
        if val:
            info[key] = val
    return info


def get_device_scheduler(device: str) -> str:
    """获取设备当前调度器"""
    return read_sysfs(f"/sys/block/{device}/queue/scheduler")


def get_device_schedulers(device: str) -> list[str]:
    """获取设备可用调度器列表"""
    val = read_sysfs(f"/sys/block/{device}/queue/scheduler")
    # 格式如: "[mq-deadline] none bfq"
    import re
    return re.findall(r'\[?(\w+)\]?', val.replace("[", " ").replace("]", " "))


def get_device_rotational(device: str) -> str:
    """获取设备 rotational 标志"""
    return read_sysfs(f"/sys/block/{device}/queue/rotational")


def is_service_enabled(service: str) -> bool:
    """检查 systemd 服务是否启用"""
    code, out, _ = run_cmd(["systemctl", "is-enabled", service], timeout=10)
    return code == 0 and out.strip() in ("enabled", "enabled-runtime")


def is_service_active(service: str) -> bool:
    """检查 systemd 服务是否运行中"""
    code, out, _ = run_cmd(["systemctl", "is-active", service], timeout=10)
    return code == 0 and out.strip() == "active"


def get_service_status(service: str) -> str:
    """获取服务状态字符串"""
    code, out, _ = run_cmd(["systemctl", "status", service], timeout=10)
    return out if code == 0 else ""


def journal_disk_usage() -> str:
    """获取 journald 日志磁盘用量"""
    code, out, _ = run_cmd(["journalctl", "--disk-usage"], timeout=15)
    return out if code == 0 else ""


def get_current_user() -> str:
    """获取当前登录用户"""
    return os.environ.get("USER", os.environ.get("LOGNAME", "unknown"))


def get_session_type() -> str:
    """获取当前会话类型"""
    return os.environ.get("XDG_SESSION_TYPE", "unknown")


def has_command(cmd: str) -> bool:
    """检查命令是否存在"""
    return shutil.which(cmd) is not None


def ensure_dir(path: str) -> bool:
    """确保目录存在"""
    try:
        os.makedirs(path, exist_ok=True)
        return True
    except OSError:
        return False


def json_dumps_pretty(data: Any) -> str:
    """格式化 JSON 输出"""
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def load_json(path: str) -> dict[str, Any] | None:
    """加载 JSON 文件；N21 启用时三方 fstat/stat 签名一致才采纳"""
    from . import hardening
    if hardening._active("N21"):
        data, _ = hardening.atomic_snapshot_read(path)
        return data
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, PermissionError):
        return None


def save_json(path: str, data: Any) -> bool:
    """保存 JSON 文件；N22 启用时改用原子落盘（fsync + os.replace）"""
    from . import hardening
    if hardening._active("N22"):
        ok, _ = hardening.atomic_save_json(path, data)
        return ok
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        return True
    except (PermissionError, OSError):
        return False


def confirm(prompt: str, default: bool = False) -> bool:
    """交互式确认"""
    try:
        suffix = " [Y/n]: " if default else " [y/N]: "
        response = input(prompt + suffix).strip().lower()
        if not response:
            return default
        return response in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def countdown(seconds: int, prompt: str) -> bool:
    """倒计时确认：seconds 秒内输入 y/yes/回车确认执行，超时或 EOF 一律取消（fail-closed）"""
    try:
        print(f"{prompt}（{seconds} 秒内输入 y 并回车确认，超时自动取消）",
              file=sys.stderr)
        deadline = time.monotonic() + seconds
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                print("\r超时取消", file=sys.stderr)
                return False
            readable, _, _ = select.select([sys.stdin], [], [], min(1.0, remain))
            if readable:
                line = sys.stdin.readline()
                if not line:
                    print("\r输入结束，取消", file=sys.stderr)
                    return False
                ans = line.strip().lower()
                return ans in ("y", "yes", "")
    except (KeyboardInterrupt, EOFError):
        print("\n用户取消", file=sys.stderr)
        return False


# ============================================================
# 门控与容量辅助函数（T0 / 互斥约束 / 动态容量）
# ============================================================

def read_kernel_config() -> str:
    """读取当前运行内核配置（优先 /boot/config-<release>，其次 /proc/config.gz）"""
    release = platform.release()
    path = f"/boot/config-{release}"
    content = read_file(path)
    if content:
        return content
    code, out, _ = run_cmd(["zcat", "/proc/config.gz"], timeout=10)
    return out if code == 0 else ""


def kernel_config_enabled(symbol: str) -> bool | None:
    """检查内核配置符号是否启用；无法读取返回 None"""
    content = read_kernel_config()
    if not content:
        return None
    for line in content.splitlines():
        if line.strip() == f"CONFIG_{symbol}=y":
            return True
        if line.strip() == f"CONFIG_{symbol}=m":
            return True
        if line.strip() == f"# CONFIG_{symbol} is not set":
            return False
    return False


def get_zswap_enabled() -> bool | None:
    """检查内核 zswap 是否已启用（禁止项 7：zswap 与 zram 不得叠加）"""
    for path in ("/sys/module/zswap/parameters/enabled",
                 "/sys/kernel/mm/zswap/enabled"):
        val = read_sysfs(path).lower()
        if val in ("y", "1", "true"):
            return True
        if val in ("n", "0", "false"):
            return False
    code, out, _ = run_cmd(["sysctl", "-n", "vm.zswap.enabled"], timeout=5)
    if code == 0 and out.strip().lower() in ("1", "0"):
        return out.strip() == "1"
    cmdline = read_file("/proc/cmdline")
    if "zswap.enabled=1" in cmdline:
        return True
    return None


def get_mounts_for_device(device: str) -> list[dict[str, str]]:
    """获取指定块设备的挂载点列表（含 FSTYPE/OPTIONS）"""
    code, out, _ = run_cmd(["findmnt", "-rn", "-o", "TARGET,FSTYPE,OPTIONS,SOURCE"],
                            timeout=10)
    if code != 0:
        return []
    result: list[dict[str, str]] = []
    dev_path = device if device.startswith("/") else f"/dev/{device}"
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        target, fstype, options, source = parts[0], parts[1], parts[2], parts[3]
        if source == dev_path or source.endswith(f"/{device}"):
            result.append({
                "target": target,
                "fstype": fstype,
                "options": options,
                "source": source,
            })
    return result


def get_total_memory_bytes() -> int:
    """获取总内存字节数"""
    return _get_total_memory()


def get_available_memory_bytes() -> int:
    """获取可用内存字节数"""
    return get_available_memory_kb() * 1024


def parse_journal_disk_usage_bytes(usage: str) -> int:
    """解析 journalctl --disk-usage 输出为字节数"""
    match = re.search(r"(\d+(?:\.\d+)?)\s*([KMGTP]?)", usage or "")
    if not match:
        return 0
    try:
        num = float(match.group(1))
    except ValueError:
        return 0
    factor = {"": 1, "K": 1024, "M": 1024**2,
              "G": 1024**3, "T": 1024**4}.get(match.group(2).upper(), 1)
    return int(num * factor)


def get_paging_rate_kb_per_s() -> tuple[int, int]:
    """采样 /proc/vmstat 的 pswpin/pswout 速率（KB/s，间隔 2 秒）"""
    def _read() -> tuple[int, int]:
        info: dict[str, int] = {}
        for line in read_file_lines("/proc/vmstat"):
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ("pswpin", "pswout"):
                try:
                    info[parts[0]] = int(parts[1])
                except ValueError:
                    return 0, 0
        return info.get("pswpin", 0), info.get("pswout", 0)

    pin1, pout1 = _read()
    time.sleep(2)
    pin2, pout2 = _read()
    return max(0, (pin2 - pin1) // 2), max(0, (pout2 - pout1) // 2)