"""
仿 Win10 引导模块（只读提示）
=============================
仅输出官方逐字已核的引导入口，不替换系统组件。
"""
from __future__ import annotations

from typing import Any

GUIDE_ENTRIES = [
    {
        "id": "N-G1",
        "title": "麒麟管家修复任务栏",
        "source": "L1 站内关键词搜索页（2025-11-19）",
        "steps": [
            "开始菜单搜索并打开「麒麟管家」",
            "百宝箱 → 故障修复",
            "找到「修复任务栏」选项并点击",
            "根据提示选择是否重启系统",
        ],
        "note": "仅只读入口提示，不自动点击/重启",
    },
    {
        "id": "N-A4",
        "title": "UKUI 电源模式 GUI 开关",
        "source": "L3（T0 待核）",
        "steps": [
            "控制中心 → 电源",
            "查看/切换电源模式",
        ],
        "note": "「低电量<20%自动切节能模式」待 T0 核实，不写降频表述",
    },
    {
        "id": "N-G3",
        "title": "浏览器硬解开关",
        "source": "L4",
        "steps": [
            "在浏览器设置中查看硬件加速选项",
        ],
        "note": "与 A1 同族不同键，不可盲目叠加",
    },
    {
        "id": "N-G4",
        "title": "字体缓存",
        "source": "L2",
        "steps": [
            "终端执行: fc-cache -fv",
        ],
        "note": "仅手动执行指引",
    },
    {
        "id": "N-G5",
        "title": "按需启动",
        "source": "L4",
        "steps": [
            "保留企业安全客户端、输入法、管理组件的自启动",
        ],
        "note": "不建议盲目禁用",
    },
]

WIN10_GUIDANCE = {
    "taskbar_pin": {
        "title": "固定软件到任务栏",
        "kylin": "打开开始菜单 → 在所有软件中找到相应软件 → 右键选择「固定到任务栏」",
        "source": "L1《银河麒麟桌面操作系统 V10 常见问题》2025-04 PDF",
    },
    "start_menu": {
        "title": "Win 键开关开始菜单",
        "kylin": "Win 键（Super）开关开始菜单",
        "source": "L1 麒麟官方科普【中高】",
    },
    "start_fullscreen": {
        "title": "开始菜单全屏切换",
        "kylin": "开始菜单支持全屏切换",
        "source": "L1 麒麟官方科普【中高】",
    },
    "search": {
        "title": "拼音首字母搜索",
        "kylin": "开始菜单支持拼音首字母搜索",
        "source": "L1 麒麟官方科普【中高】",
    },
    "computer_shortcut": {
        "title": "「计算机」快捷方式",
        "kylin": "开始菜单中「计算机」可作为快捷方式使用",
        "source": "L1 麒麟官方科普【中高】",
    },
    "desktop_icons": {
        "title": "回收站／我的电脑桌面图标",
        "kylin": "通过系统设置可在桌面显示回收站和「我的电脑」图标",
        "source": "L1 官方用户手册与 PDF 截图【高】",
    },
    "screenshot": {
        "title": "截图快捷键",
        "kylin": "PrtSc 全屏、PrtSc+Shift 区域、Ctrl+PrtSc 窗口",
        "source": "L1 麒麟官方科普【中高】",
    },
    "lock_screen": {
        "title": "锁屏 GUI 路径",
        "kylin": "开始菜单 → 设置 → 个性化 → 锁屏",
        "source": "L1 官方 V10 常见问题 PDF",
    },
}

NOT_SUPPORTED = [
    "C/D 盘符映射",
    "批量映射 Win+E/D/R/A/V 快捷键",
    "Win+V 剪贴板历史",
]


def show_guide() -> dict[str, Any]:
    """输出引导信息"""
    result: dict[str, Any] = {
        "success": True,
        "win10_guidance": [],
        "kylin_entries": [],
        "not_supported": [],
        "t0_pending": [],
    }

    for val in WIN10_GUIDANCE.values():
        result["win10_guidance"].append({
            "topic": val["title"],
            "kylin_way": val["kylin"],
            "source": val["source"],
        })

    for entry in GUIDE_ENTRIES:
        result["kylin_entries"].append({
            "id": entry["id"],
            "title": entry["title"],
            "source": entry["source"],
            "steps": entry["steps"],
            "note": entry["note"],
        })

    result["not_supported"] = NOT_SUPPORTED

    result["t0_pending"] = [
        "桌面「主文件夹」逐字标签（社区报告在银河麒麟被报告无效，禁采）",
        "侧边栏呼出快捷键",
        "输入法设置完整路径",
        "N-A4 电源模式 GUI 开关逐字表述（T0 核对前删除「降频」表述）",
    ]

    return result


def get_guide_entry(entry_id: str) -> dict[str, Any]:
    """获取指定引导条目"""
    for entry in GUIDE_ENTRIES:
        if entry["id"] == entry_id:
            return {"success": True, "entry": entry}
    for key, val in WIN10_GUIDANCE.items():
        if key == entry_id:
            return {"success": True, "entry": val}
    return {"success": False, "message": f"未找到引导条目: {entry_id}"}