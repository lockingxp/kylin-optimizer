"""
C 档与 B 档只读诊断模块
=========================
C 档：条件化特例，全部只读，manual_only=true
B 档：厂商守护脚本忙等循环诊断，仅特征识别与风险提示
"""
from __future__ import annotations

import os
from typing import Any

from .utils import (
    file_exists,
    has_command,
    run_cmd,
)

# ============================================================
# C 档诊断项
# ============================================================
DIAGNOSTIC_TOPICS = {
    "C1": {
        "title": "GRUB 卡 Logo／去 kysec",
        "source": "L1 官方 FAQ《1.3》PDF",
        "manual_only": True,
    },
    "C2": {
        "title": "dpkg／更新锁",
        "source": "L2 包管理机制",
        "manual_only": True,
    },
    "C3": {
        "title": "session／组件重装",
        "source": "L2 UKUI 上游文档",
        "manual_only": True,
    },
    "C4": {
        "title": "打印机／外设／显卡栈",
        "source": "L1 官方兼容列表",
        "manual_only": True,
    },
    "C5": {
        "title": "启动耗时误读",
        "source": "L2 systemd-analyze(1)",
        "manual_only": True,
    },
    "C-A1": {
        "title": "peony 高 CPU",
        "source": "L3 镜像 faq_11018.md",
        "manual_only": True,
    },
    "C-A2": {
        "title": "软件属性服务高占用",
        "source": "L1 站内关键词搜索页",
        "manual_only": True,
    },
    "C-A3": {
        "title": "peony 三包版本一致性与缩略图",
        "source": "L1 官方 FAQ（2025-08-08）",
        "manual_only": True,
    },
    "C-G2": {
        "title": "登录自启动定位与 15s 关机等待",
        "source": "L4 二手《麒麟系统卡顿排查手册》",
        "manual_only": True,
    },
    "C-G6": {
        "title": "桌面缓存损坏／Qt 跨线程报错",
        "source": "L3 镜像",
        "manual_only": True,
    },
    "B-LOOP": {
        "title": "厂商守护脚本忙等循环诊断",
        "source": "L4 工程启发式（无官方依据）",
        "manual_only": True,
    },
}


def diagnose(topic: str) -> dict[str, Any]:
    """执行只读诊断"""
    if topic not in DIAGNOSTIC_TOPICS:
        return {"success": False, "message": f"未知 topic: {topic}",
                "valid_topics": list(DIAGNOSTIC_TOPICS.keys())}

    info = DIAGNOSTIC_TOPICS[topic]
    result = {
        "success": True,
        "topic": topic,
        "title": info["title"],
        "source": info["source"],
        "manual_only": info["manual_only"],
        "detection": {},
        "manual_steps": [],
        "risk_notes": [],
    }

    handler = _DIAGNOSTIC_HANDLERS.get(topic)
    if handler:
        handler(result)

    return result


def _c1_grub(result: dict[str, Any]):
    """GRUB 卡 Logo 诊断"""
    result["detection"]["grub_config"] = file_exists("/boot/grub2/grub.cfg") or \
                                          file_exists("/boot/grub/grub.cfg")
    result["detection"]["kysec_status"] = "unknown"
    result["manual_steps"] = [
        "重启进入 GRUB 编辑模式（启动时按 e 键）",
        "临时移除 kysec 参数（仅本次启动有效）",
        "确认系统可正常启动后再决定后续操作",
    ]
    result["risk_notes"] = [
        "禁止工具自动持久化改写 GRUB 参数",
        "GRUB 编辑须在物理/带外现场操作并留痕",
    ]


def _c2_dpkg(result: dict[str, Any]):
    """dpkg/更新锁诊断"""
    lock_files = [
        "/var/lib/dpkg/lock-frontend",
        "/var/lib/dpkg/lock",
        "/var/cache/apt/archives/lock",
    ]
    result["detection"]["lock_files"] = {lf: file_exists(lf) for lf in lock_files}

    # 检查包管理器进程
    code, out, _ = run_cmd(["pgrep", "-a", "-f", "dpkg|apt|apt-get"], timeout=10)
    if code == 0:
        result["detection"]["package_manager_processes"] = out.splitlines()
    else:
        result["detection"]["package_manager_processes"] = []

    result["manual_steps"] = [
        "确认包管理器进程确已结束",
        "再决定是否手动删除锁文件",
        "禁止无人值守执行 dpkg --configure -a 或 apt-get install -f",
    ]
    result["risk_notes"] = [
        "强行删除锁文件可能破坏包数据库一致性",
    ]


def _c3_session(result: dict[str, Any]):
    """session/组件重装诊断"""
    components = {
        "ukui-session-manager": has_command("ukui-session-manager"),
        "kylin-menu": has_command("kylin-menu"),
        "ukui-panel": has_command("ukui-panel"),
        "ukui-kwin": has_command("ukui-kwin"),
    }
    result["detection"]["components"] = components

    # 检查关键服务
    for svc in ["lightdm", "ukui-session-manager"]:
        code, out, _ = run_cmd(["systemctl", "is-active", svc], timeout=10)
        if code == 0:
            result["detection"][f"{svc}_status"] = out.strip()

    result["manual_steps"] = [
        "对照官方兼容列表确认版本",
        "通过官方渠道获取正确安装包",
        "手动执行安装/回退操作",
    ]
    result["risk_notes"] = [
        "禁止工具自动重装或替换桌面核心组件",
        "盲目重装可能引发登录循环或配置丢失",
    ]


def _c4_peripherals(result: dict[str, Any]):
    """打印机/外设/显卡栈诊断"""
    # 检查 PCI 设备
    code, out, _ = run_cmd(["lspci", "-n"], timeout=10)
    if code == 0:
        devices = []
        for line in out.splitlines()[:20]:
            devices.append(line.strip())
        result["detection"]["pci_devices"] = devices

    # 检查显卡驱动
    code, out, _ = run_cmd(["glxinfo", "-B"], timeout=10)
    if code == 0:
        result["detection"]["glxinfo"] = out[:500]
    else:
        result["detection"]["glxinfo"] = "glxinfo 不可用"

    result["manual_steps"] = [
        "对照官方外设兼容列表",
        "通过安全中心查看应用执行控制",
        "手动安装/回退驱动",
    ]
    result["risk_notes"] = [
        "驱动与硬件/内核模块强耦合，自动化改动风险高",
        "禁止工具自动修改驱动栈",
    ]


def _c5_boot(result: dict[str, Any]):
    """启动耗时误读诊断"""
    if has_command("systemd-analyze"):
        code, out, _ = run_cmd(["systemd-analyze", "blame", "--no-pager"], timeout=30)
        if code == 0:
            lines = out.splitlines()[:15]
            result["detection"]["blame"] = lines
        else:
            result["detection"]["blame"] = "无法获取"

        code, out, _ = run_cmd(["systemd-analyze", "critical-chain", "--no-pager"], timeout=10)
        if code == 0:
            result["detection"]["critical_chain"] = out[:500]
    else:
        result["detection"]["reason"] = "systemd-analyze 不可用"

    result["manual_steps"] = [
        "结合 systemd-analyze blame 与 critical-chain 交叉验证",
        "不要仅凭启动耗时自动禁用服务",
    ]
    result["risk_notes"] = [
        "systemd-analyze 输出可能误导：不包含 socket 激活等待与并行执行时间",
        "常驻服务的实际开销不在统计范围内",
    ]


def _c_a1_peony(result: dict[str, Any]):
    """peony 高 CPU 诊断"""
    # 检查 peony 进程
    code, out, _ = run_cmd(["pgrep", "-a", "peony"], timeout=10)
    if code == 0:
        result["detection"]["peony_processes"] = out.splitlines()
    else:
        result["detection"]["peony_processes"] = []

    # 检查包版本
    code, out, _ = run_cmd(["dpkg", "-l", "peony"], timeout=10)
    if code == 0:
        result["detection"]["peony_package"] = out[:300]

    result["manual_steps"] = [
        "确认 peony 包版本",
        "如版本低于 3.24.0.0-0k1.1，通过官方渠道升级 qt5-ukui-platformtheme 包",
    ]
    result["risk_notes"] = [
        "官方限定 V10SP1 全 ARM，属 bug 修复",
        "禁止工具自动升级系统组件（禁止项2）",
    ]


def _c_a2_software_props(result: dict[str, Any]):
    """软件属性服务高占用诊断"""
    code, out, _ = run_cmd(["systemctl", "status", "kylin-software-properties.service"],
                            timeout=10)
    if code == 0:
        result["detection"]["service_status"] = out[:500]

    code, out, _ = run_cmd(["pgrep", "-a", "kylin-software-properties"], timeout=10)
    if code == 0:
        result["detection"]["processes"] = out.splitlines()

    result["manual_steps"] = [
        "确认当前安装的 kylin-software-properties 包版本",
        "如存在已知版本缺陷，安装/回退到正常版本",
    ]
    result["risk_notes"] = [
        "官方解法是换包版本，不是禁用服务",
        "禁用该服务违反禁止项2，已明确剔除",
    ]


def _c_a3_peony_triple(result: dict[str, Any]):
    """peony 三包版本一致性与缩略图诊断"""
    for pkg in ["peony", "qt5-ukui-platformtheme", "ukui-style"]:
        code, out, _ = run_cmd(["dpkg", "-l", pkg], timeout=10)
        if code == 0:
            result["detection"][f"{pkg}_version"] = out[:200]

    result["manual_steps"] = [
        "确认三个包版本是否一致（均需 ≥3.25.0.0-0k5.39）",
        "在文件管理器设置中按需关闭大目录/网络目录缩略图",
    ]
    result["risk_notes"] = [
        "版本不一致可能导致右键黑屏或桌面图标消失",
        "缩略图关闭为可逆操作，改前记录原值",
    ]


def _c_g2_autostart(result: dict[str, Any]):
    """登录自启动定位与 15s 关机等待诊断"""
    # 检查自启动项
    autostart_dir = os.path.expanduser("~/.config/autostart")
    if os.path.isdir(autostart_dir):
        result["detection"]["autostart_items"] = os.listdir(autostart_dir)

    # 检查 systemd 用户服务
    code, out, _ = run_cmd(["systemctl", "list-units", "--type=service",
                             "--state=running", "--no-pager"], timeout=10)
    if code == 0:
        result["detection"]["user_services"] = out[:500]

    result["manual_steps"] = [
        "二分定位拖慢桌面就绪的自启动项",
        "保留企业安全客户端、输入法与管理组件",
    ]
    result["risk_notes"] = [
        "注销/关机等待约 15 秒常源于会话管理器等待某进程退出",
        "盲目禁用可能破坏企业安全基线",
    ]


def _c_g6_cache(result: dict[str, Any]):
    """桌面缓存损坏/Qt 跨线程报错诊断"""
    # 检查桌面缓存目录
    cache_dirs = [
        os.path.expanduser("~/.cache/ukui"),
        os.path.expanduser("~/.cache/peony"),
        os.path.expanduser("~/.cache/Qt"),
    ]
    result["detection"]["cache_dirs"] = {d: os.path.isdir(d) for d in cache_dirs}

    # 检查日志中的 Qt 错误
    code, out, _ = run_cmd(["journalctl", "--grep", "Qt", "-n", "10"], timeout=10)
    if code == 0:
        result["detection"]["qt_errors"] = out[:500]

    result["manual_steps"] = [
        "先重命名备份用户级桌面缓存（不直接删除）",
        "让会话自动重建缓存",
        "确认修复效果",
    ]
    result["risk_notes"] = [
        "直接删除缓存可能丢失自定义设置",
        "按备份名还原即可逆",
    ]


def _b_loop(result: dict[str, Any]):
    """厂商守护脚本忙等循环诊断"""
    # 找出单核持续高占用的 shell 脚本
    code, out, _ = run_cmd(["ps", "-eo", "pid,ppid,stat,pcpu,pmem,etime,cmd"],
                            timeout=10)
    if code == 0:
        lines = out.splitlines()
        candidates = []
        for line in lines[1:]:
            parts = line.split(None, 6)
            if len(parts) >= 7:
                try:
                    pcpu = float(parts[3])
                    if pcpu > 90:
                        candidates.append(line.strip())
                except ValueError:
                    pass
        result["detection"]["high_cpu_processes"] = candidates[:10]

    result["manual_steps"] = [
        "确认属主包（dpkg -S <绝对路径>）",
        "SHA256 留底",
        "通过官方渠道上报并等待厂商修复",
    ]
    result["risk_notes"] = [
        "修改发行包属主文件会被包升级覆盖",
        "忙等可能是刻意设计",
        "绝不自动改写",
    ]


_DIAGNOSTIC_HANDLERS = {
    "C1": _c1_grub,
    "C2": _c2_dpkg,
    "C3": _c3_session,
    "C4": _c4_peripherals,
    "C5": _c5_boot,
    "C-A1": _c_a1_peony,
    "C-A2": _c_a2_software_props,
    "C-A3": _c_a3_peony_triple,
    "C-G2": _c_g2_autostart,
    "C-G6": _c_g6_cache,
    "B-LOOP": _b_loop,
}


def list_topics() -> list[str]:
    """列出所有诊断 topic"""
    return list(DIAGNOSTIC_TOPICS.keys())