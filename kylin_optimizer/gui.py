"""
GUI 模块（仿 Dism++ 风格，纯产品视角）
======================================
面向最终用户的桌面优化工具界面，仅呈现用户可理解的信息：
  ┌ 菜单栏（文件 / 操作 / 关于）
  ├ 工具栏（重新扫描 / 应用当前项 / 回滚 / 筛选）
  ├ 顶部分类条（全部 / 可优化 / 已符合 / 不适用 / 已应用 / 已回滚）
  ├ 右侧功能列表（名称 / 适用性 / 风险 / 说明）
  ├ 底部详情面板（名称、功能说明、适用性与风险提示、可恢复性）
  └ 状态栏 + 主操作按钮「应用此项」

界面文案面向最终用户，仅展示优化项名称、功能说明、风险与恢复方式。
核心引擎无 GUI 依赖，可独立运行；GUI 仅作展示与受控前端。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from . import __version__

# ================================================================
# 产品化优化项目录（面向最终用户，不含工程/评估口径）
# ================================================================
PRODUCT_ITEMS: dict[str, dict[str, str]] = {
    "A1": {
        "name": "桌面窗口卡顿修复",
        "description": "优化桌面合成器配置，缓解拖动窗口卡顿与高占用；应用前自动备份，可随时恢复。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A2": {
        "name": "系统日志空间限制",
        "description": "限制系统日志占用的磁盘空间，防止日志目录不断膨胀；可随时恢复。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A3": {
        "name": "任务栏自动隐藏",
        "description": "设置任务栏悬停时自动隐藏或恢复，不替换桌面组件，可随时恢复。",
        "risk": "低",
        "recover": "可完整恢复",
    },
    "A4": {
        "name": "空闲自动锁屏",
        "description": "按用户偏好开启或关闭空闲自动注销与锁屏，仅作用于当前用户。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A5": {
        "name": "固态硬盘定期优化（TRIM）",
        "description": "开启固态硬盘定期 TRIM，减少写入放大、延缓性能下降；先只读检查再启用。",
        "risk": "低",
        "recover": "可完整恢复",
    },
    "A6": {
        "name": "内存换页倾向优化",
        "description": "仅在检测到换页瓶颈时调整内存换页倾向，避免盲目压低导致变慢。",
        "risk": "低",
        "recover": "可完整恢复",
    },
    "A7": {
        "name": "压缩内存交换（zram）",
        "description": "按需启用压缩内存交换，提升内存紧张时的响应速度；与 zswap 互斥，可恢复。",
        "risk": "高",
        "recover": "部分可恢复",
    },
    "A8": {
        "name": "内存不足应急保护",
        "description": "可选开启内存不足时的应急保护，默认关闭；可能提前结束未保存数据的程序，请谨慎启用。",
        "risk": "高",
        "recover": "部分可恢复",
    },
    "A9": {
        "name": "磁盘写入节流优化",
        "description": "在确认磁盘写回瓶颈后逐档微调写回参数，避免固定值带来的风险。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A10": {
        "name": "磁盘调度策略优化",
        "description": "根据硬盘类型（机械／固态）自动选择合适的 I/O 调度策略。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A11": {
        "name": "目录缓存回收优化",
        "description": "在确认目录与文件索引缓存回收拖慢文件访问时适度调整，避免频繁重复读取。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A12": {
        "name": "内存碎片整理优化",
        "description": "在确认内存碎片化引起卡顿后调整后台整理力度，避免整理过于频繁造成波动。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A13": {
        "name": "内存回收提前量优化",
        "description": "在内存回收滞后于写入时提前唤醒回收，减少卡顿；需实测核定，不写死数值。",
        "risk": "中",
        "recover": "可完整恢复",
    },
    "A14": {
        "name": "网络路径探测",
        "description": "在确认网络存在路径不通导致的连接卡顿时启用自动探测，仅按需开启。",
        "risk": "低",
        "recover": "可完整恢复",
    },
    "A15": {
        "name": "文件监听上限调整",
        "description": "当文件管理器或开发工具提示监听数量不足时按需上浮，不改变默认设置。",
        "risk": "低",
        "recover": "可完整恢复",
    },
    "A16": {
        "name": "文件与线程上限核对",
        "description": "只读检查系统文件句柄与线程上限是否充足，仅在确认不足时提示人工处理。",
        "risk": "低",
        "recover": "只读检查",
    },
    "A17": {
        "name": "大页内存模式核对",
        "description": "只读检查大页内存模式是否会引起周期性卡顿，需要调整时由人工确认。",
        "risk": "低",
        "recover": "只读检查",
    },
    "A18": {
        "name": "关机等待超时核对",
        "description": "只读检查关机等待时长与超时设置，定位拖慢关机的原因，不自动修改。",
        "risk": "低",
        "recover": "只读检查",
    },
}


# ================================================================
# CLI 桥接
# ================================================================
def run_cli(args: list[str]) -> dict[str, Any]:
    """通过 subprocess 调用 CLI 命令并返回结果"""
    cmd = ["kylin-opt"] + args
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120, check=False
        )
        if result.returncode == 0:
            try:
                return json.loads(result.stdout)
            except json.JSONDecodeError:
                return {"success": True, "raw_output": result.stdout}
        return {
            "success": False, "exit_code": result.returncode,
            "stderr": result.stderr, "stdout": result.stdout,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "message": "命令超时"}
    except FileNotFoundError:
        return {"success": False, "message": "kylin-opt 命令未找到"}


def get_check_data() -> dict[str, Any]:
    return run_cli(["check"])


def get_diff_data(item_id: str) -> dict[str, Any]:
    return run_cli(["diff", item_id])


def apply_item(item_id: str, gate: str = "persist",
               confirm_restart: bool = False) -> dict[str, Any]:
    args = ["apply", item_id]
    if gate == "live":
        args.append("--live")
    elif gate == "persist":
        args.append("--persist")
    if confirm_restart:
        args.append("--confirm-restart")
    return run_cli(args)


def rollback_item(item_id: str, timestamp: str | None = None) -> dict[str, Any]:
    args = ["rollback", item_id]
    if timestamp:
        args.append(timestamp)
    return run_cli(args)


# ================================================================
# 关于信息 / 风险分级色 + 字体探测（杜绝豆腐块）
# ================================================================
def about_text() -> str:
    """组装关于弹窗文本：版本、仓库、版权、著作权（与 pyproject.toml 保持一致）"""
    repo = str(Path(__file__).resolve().parents[1])
    return (
        f"银河麒麟桌面优化工具 v{__version__}\n"
        f"仓库：{repo}\n"
        f"版权：MIT License\n"
        f"著作权：WorkBuddy\n\n"
        "一键体检、按需优化、操作前自动备份，支持随时恢复。\n"
        "本工具依据当前系统实际情况逐项判断是否适用，仅对适用项进行优化。"
    )


RISK_COLORS: dict[str, str] = {
    "高": "#cf1322",
    "中": "#d48806",
    "低": "#389e0d",
}


def risk_color(risk_text: str) -> str:
    for key, val in RISK_COLORS.items():
        if key in risk_text:
            return val
    return "#8c8c8c"


def _pick_cjk_family() -> str:
    """探测系统可用的中文字体族"""
    import tkinter as tk
    from tkinter import font as tkf
    order = [
        "song ti", "fangsong ti", "wenquanyi bitmap song",
        "Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Micro Hei",
        "Source Han Sans CN", "SimSun", "Microsoft YaHei", "DejaVu Sans",
    ]
    fallback = "song ti"
    try:
        r = tk.Tk()
        r.withdraw()
        available = set(tkf.families())
        for fam in order:
            if fam in available:
                r.destroy()
                return fam
        for fam in sorted(available):
            low = fam.lower()
            if any(k in low for k in ("cjk", "song", "hei", "han", "sans")):
                r.destroy()
                return fam
        r.destroy()
    except tk.TclError:
        return fallback
    except OSError:
        return fallback
    return fallback


_FONT_FAMILY = "song ti"


def _font(size: int, bold: bool = False) -> tuple[str, int] | tuple[str, int, str]:
    """统一的字体工厂"""
    return (_FONT_FAMILY, size, "bold") if bold else (_FONT_FAMILY, size)


def _build_catalog_data() -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """供 headless 检查：返回产品化优化项目录（无开发口径项）"""
    return {k: {**v, "label": "verified"} for k, v in PRODUCT_ITEMS.items()}, {}


# 扫描结果 → 产品口径适用性文案
_FIT_LABEL: dict[str, str] = {
    "actionable": "可优化",
    "compliant": "已符合",
    "disabled": "不适用",
    "error": "检查异常",
}
_FIT_TAG_BG: dict[str, str] = {
    "可优化": "#e6f4ff",
    "已符合": "#f6ffed",
    "不适用": "#f5f5f5",
    "检查异常": "#fff7e6",
    "待检查": "#ffffff",
}
_FIT_HINT: dict[str, str] = {
    "可优化": "当前系统适用，可执行优化以改善性能。",
    "已符合": "当前系统已满足优化目标，无需重复调整。",
    "不适用": "当前系统不满足该优化的适用条件，已自动跳过。",
    "检查异常": "适用性检查未完成，建议重新扫描后再操作。",
    "待检查": "尚未完成扫描，点击「重新扫描」判断是否适用。",
}


def _fit_of(scan: dict[str, str], cid: str) -> str:
    """取某项的适用性文案，未扫描到则显示待检查"""
    return _FIT_LABEL.get(scan.get(cid, ""), "待检查")


# ================================================================
# 启动（首选栈检测 + 降级）
# ================================================================
def launch_gui() -> int:
    preferred = ("PySide2", "PyQt5", "gi")
    for name in preferred:
        try:
            __import__(name)
            print(f"提示: 检测到首选 GUI 栈 {name}；当前内置前端为 tkinter 降级实现。",
                  file=sys.stderr)
            break
        except ImportError:
            continue
    else:
        print("提示: PySide2/PyQt5 与 GTK3+PyGObject 均不可用，降级至 tkinter。",
              file=sys.stderr)
    return launch_tkinter_gui()


def launch_tkinter_gui() -> int:
    """Dism++ 风格 tkinter 主界面"""
    import tkinter as tk
    from tkinter import messagebox, ttk

    global _FONT_FAMILY
    _FONT_FAMILY = _pick_cjk_family()

    root = tk.Tk()
    root.title(f"银河麒麟桌面优化工具 v{__version__}")
    root.geometry("1120x700")
    root.minsize(940, 580)

    # ---------- ttk 样式 ----------
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Treeview", font=_font(9), rowheight=27,
                    background="#ffffff", fieldbackground="#ffffff",
                    foreground="#1f2937", borderwidth=0)
    style.configure("Treeview.Heading", font=_font(9, True),
                    background="#eef2f7", foreground="#1f2937",
                    relief="flat", padding=(4, 3))
    style.map("Treeview",
              background=[("selected", "#cce8ff")],
              foreground=[("selected", "#1f2937")])
    style.configure("TButton", font=_font(9))

    state: dict[str, Any] = {
        "applied": set(), "rolledback": set(),
        "cat": "all", "scan": {}, "selected": None,
    }

    # ============ 1. 菜单栏 ============
    menubar = tk.Menu(root, font=_font(9))
    file_menu = tk.Menu(menubar, tearoff=0, font=_font(9))
    file_menu.add_command(label="退出", command=root.destroy)
    menubar.add_cascade(label="文件", menu=file_menu)

    op_menu = tk.Menu(menubar, tearoff=0, font=_font(9))
    op_menu.add_command(label="重新扫描", command=lambda: do_scan())
    op_menu.add_command(label="应用当前项", command=lambda: do_apply())
    op_menu.add_separator()
    op_menu.add_command(label="回滚已应用", command=lambda: do_rollback())
    menubar.add_cascade(label="操作", menu=op_menu)

    about_menu = tk.Menu(menubar, tearoff=0, font=_font(9))
    about_menu.add_command(label="关于本工具", command=lambda: messagebox.showinfo(
        "关于", about_text()))
    menubar.add_cascade(label="关于", menu=about_menu)
    root.config(menu=menubar)

    # ============ 2. 工具栏 ============
    tb = tk.Frame(root, bg="#f5f7fa", bd=1, relief="solid", padx=6, pady=4)
    tb.pack(fill="x")

    def _tbbtn(text: str, cmd: Any, primary: bool = False) -> tk.Button:
        b = tk.Button(tb, text=text, command=cmd, font=_font(9, primary),
                      bg="#1890ff" if primary else "#ffffff",
                      fg="white" if primary else "#1f2937",
                      activebackground="#096dd9" if primary else "#e6f4ff",
                      relief="flat", padx=10, pady=3)
        b.pack(side="left", padx=(0, 4))
        return b

    _tbbtn("重新扫描", lambda: do_scan())
    _tbbtn("应用当前项", lambda: do_apply(), primary=True)
    _tbbtn("回滚已应用", lambda: do_rollback())

    tb_search_var = tk.StringVar()
    tk.Entry(tb, textvariable=tb_search_var, width=22, font=_font(9),
             relief="solid", bd=1).pack(side="right", padx=(4, 0))
    tk.Label(tb, text="筛选:", bg="#f5f7fa", font=_font(9)).pack(side="right")
    tb_search_var.trace_add("write", lambda *a: refresh_list())

    # 分类按钮条（平铺，按适用性与操作状态筛选）
    cat_bar = tk.Frame(root, bg="#fafafa", bd=1, relief="solid")
    cat_bar.pack(fill="x", padx=4, pady=(4, 0))

    def _make_cat_cmd(key: str) -> Callable[[], Any]:
        """生成分类按钮的点击回调（延迟引用 _on_cat，避免定义前使用）"""
        def _cmd() -> None:
            _on_cat(key)
        return _cmd

    tk.Label(cat_bar, text="分类", bg="#fafafa", fg="#595959",
             font=_font(9)).pack(side="left", padx=(8, 4), pady=4)
    cat_vars: dict[str, tk.BooleanVar] = {}
    for label, key in [
        ("全部", "all"), ("可优化", "actionable"), ("已符合", "compliant"),
        ("不适用", "disabled"), ("已应用", "applied"), ("已回滚", "rolledback"),
    ]:
        v = tk.BooleanVar(value=(key == "all"))
        cat_vars[key] = v
        tk.Button(cat_bar, text=label, textvariable=v,
                  command=_make_cat_cmd(key),
                  font=_font(9), relief="solid", bd=1,
                  activebackground="#1890ff",
                  bg="#ffffff" if key != "all" else "#1890ff",
                  fg="#1f2937" if key != "all" else "white",
                  padx=12, pady=3).pack(side="left", padx=(0, 4))

    # ============ 4. 主体：列表 + 详情 ============
    paned = tk.PanedWindow(root, orient="horizontal", sashwidth=4, bg="#d0d7de", bd=0)
    paned.pack(fill="both", expand=True, padx=4, pady=4)

    list_frame = tk.Frame(paned)
    paned.add(list_frame, stretch="always")

    tree_list = ttk.Treeview(
        list_frame, columns=("name", "fit", "risk", "desc"),
        show="headings", selectmode="browse",
    )
    from typing import Literal
    cols: list[tuple[str, str, int, Literal["center", "w"]]] = [
        ("name", "名称", 210, "w"),
        ("fit", "适用性", 80, "center"),
        ("risk", "风险", 60, "center"),
        ("desc", "功能说明", 480, "w"),
    ]
    for col, text, width, anchor in cols:
        tree_list.heading(col, text=text)
        tree_list.column(col, width=width, anchor=anchor, stretch=(col == "desc"))
    tree_list.pack(fill="both", expand=True, side="left")
    ls = ttk.Scrollbar(list_frame, orient="vertical", command=tree_list.yview)
    tree_list.configure(yscrollcommand=ls.set)
    ls.pack(side="right", fill="y")

    # 适用性与风险用浅底色区分，行文字保持黑色（Dism++ 克制风）
    for tag, bg in _FIT_TAG_BG.items():
        tree_list.tag_configure(f"fit_{tag}", background=bg, foreground="#1f2937")
    tree_list.tag_configure("risk_高", background="#fff2f0", foreground="#1f2937")
    tree_list.tag_configure("risk_中", background="#fffbe6", foreground="#1f2937")
    tree_list.tag_configure("risk_低", background="#f6ffed", foreground="#1f2937")

    detail = tk.LabelFrame(paned, text="详细信息", padx=10, pady=6,
                           bg="#fafafa", font=_font(9, True))
    paned.add(detail, minsize=130, height=150, stretch="never")
    detail_vars = {
        "title": tk.StringVar(value="选择一项查看详细说明"),
        "desc": tk.StringVar(value=""),
        "tip": tk.StringVar(value=""),
    }
    tk.Label(detail, textvariable=detail_vars["title"], bg="#fafafa",
             font=_font(11, True), anchor="w").pack(fill="x", pady=(0, 3))
    tk.Label(detail, textvariable=detail_vars["desc"], bg="#fafafa",
             font=_font(9), anchor="w", justify="left", wraplength=900).pack(fill="x")
    tk.Label(detail, textvariable=detail_vars["tip"], bg="#fafafa",
             font=_font(8), fg="#8c8c8c", anchor="w", justify="left",
             wraplength=900).pack(fill="x", pady=(4, 0))

    # ============ 5. 状态栏 + 主操作 ============
    statusbar = tk.Frame(root, bg="#eef2f7", bd=1, relief="solid", padx=8, pady=4)
    statusbar.pack(fill="x", side="bottom")
    status_var = tk.StringVar(value="就绪")
    tk.Label(statusbar, textvariable=status_var, bg="#eef2f7",
             font=_font(8), fg="#555").pack(side="left")
    tk.Label(statusbar, text="操作前自动备份 · 支持随时恢复",
             bg="#eef2f7", font=_font(8), fg="#8c8c8c").pack(side="left", padx=20)
    tk.Button(statusbar, text="应用此项", command=lambda: do_apply(),
              bg="#1890ff", fg="white", font=_font(9, True),
              activebackground="#096dd9", relief="flat",
              padx=16, pady=3).pack(side="right")

    # ============ 主逻辑 ============
    def _summary_text() -> str:
        sc = state["scan"]
        n_opt = sum(1 for v in sc.values() if v == "actionable")
        n_ok = sum(1 for v in sc.values() if v == "compliant")
        n_no = sum(1 for v in sc.values() if v == "disabled")
        return (f"可优化 {n_opt} 项 · 已符合 {n_ok} 项 · 不适用 {n_no} 项 · "
                f"已应用 {len(state['applied'])} 项")

    def refresh_list() -> None:
        tree_list.delete(*tree_list.get_children())
        kw = tb_search_var.get().strip().lower()
        cat = state["cat"]
        count = 0
        for cid in sorted(PRODUCT_ITEMS.keys(), key=lambda x: int(x[1:])):
            m = PRODUCT_ITEMS[cid]
            rk = m["risk"]
            fit = _fit_of(state["scan"], cid)
            if cat == "actionable" and fit != "可优化":
                continue
            if cat == "compliant" and fit != "已符合":
                continue
            if cat == "disabled" and fit != "不适用":
                continue
            if cat == "applied" and cid not in state["applied"]:
                continue
            if cat == "rolledback" and cid not in state["rolledback"]:
                continue
            blob = (m["name"] + " " + m["description"]).lower()
            if kw and kw not in blob:
                continue
            desc_short = m["description"]
            if len(desc_short) > 44:
                desc_short = desc_short[:42] + "…"
            tree_list.insert(
                "", "end", iid=cid,
                values=(m["name"], fit, rk, desc_short),
                tags=(f"fit_{fit}", f"risk_{rk}"),
            )
            count += 1
        status_var.set(_summary_text())

    def _on_cat(key: str) -> None:
        for k, v in cat_vars.items():
            v.set(k == key)
        state["cat"] = key
        state["selected"] = None
        refresh_list()
        detail_vars["title"].set("选择一项查看详细说明")
        detail_vars["desc"].set("")
        detail_vars["tip"].set("")

    def on_list_select(_e: Any) -> None:
        sel = tree_list.selection()
        if not sel:
            return
        cid = sel[0]
        state["selected"] = cid
        m = PRODUCT_ITEMS.get(cid, {})
        fit = _fit_of(state["scan"], cid)
        detail_vars["title"].set(m.get("name", ""))
        detail_vars["desc"].set(m.get("description", ""))
        done = "已应用" if cid in state["applied"] else (
            "已恢复" if cid in state["rolledback"] else "未应用")
        detail_vars["tip"].set(
            f"适用性：{fit}（{_FIT_HINT.get(fit, '')}）\n"
            f"风险等级：{m.get('risk', '')}   |   恢复方式：{m.get('recover', '')}   |   "
            f"当前状态：{done}   |   应用前自动备份原配置")

    tree_list.bind("<<TreeviewSelect>>", on_list_select)

    def do_scan() -> None:
        """扫描：解析体检结果，逐项判断当前系统是否适用"""
        result = get_check_data()
        if not result.get("success", True):
            status_var.set("扫描失败：" + str(result.get("message", "")))
            return
        scan: dict[str, str] = {}
        for it in result.get("items", []):
            cid = it.get("id")
            status = it.get("status", "")
            if cid and status:
                scan[cid] = status
        state["scan"] = scan
        if not scan:
            status_var.set("扫描完成：未获取到逐项检查结果，可点击「重新扫描」重试")
        refresh_list()
        children = tree_list.get_children()
        if children:
            tree_list.selection_set(children[0])
            on_list_select(None)

    def do_apply() -> None:
        iid = state.get("selected")
        if not iid:
            messagebox.showinfo("未选择", "请先在列表中选中一项")
            return
        r = apply_item(iid, gate="persist", confirm_restart=True)
        ok = bool(r.get("success"))
        if ok:
            state["applied"].add(iid)
            state["rolledback"].discard(iid)
        name = PRODUCT_ITEMS.get(iid, {}).get("name", iid)
        detail_vars["title"].set(name)
        detail_vars["desc"].set(f"{name}  {'应用成功' if ok else '应用失败：' + str(r.get('message', ''))}")
        detail_vars["tip"].set("已应用项可随时通过「回滚已应用」恢复")
        status_var.set(f"应用{'成功' if ok else '失败'}：{name}")
        refresh_list()

    def do_rollback() -> None:
        if not state["applied"]:
            messagebox.showinfo("无已应用项", "当前没有可恢复的优化项")
            return
        log = []
        ok_n = 0
        for iid in sorted(state["applied"]):
            r = rollback_item(iid)
            ok = bool(r.get("success"))
            ok_n += ok
            name = PRODUCT_ITEMS.get(iid, {}).get("name", iid)
            log.append(f"{name}  {'已恢复' if ok else '失败：' + str(r.get('message', ''))}")
            if ok:
                state["applied"].discard(iid)
                state["rolledback"].add(iid)
        detail_vars["title"].set("恢复结果")
        detail_vars["desc"].set("\n".join(log))
        detail_vars["tip"].set("")
        status_var.set(f"恢复完成：成功 {ok_n} 项")
        refresh_list()

    root.after(150, do_scan)

    root.mainloop()
    return 0


def main() -> int:
    try:
        import tkinter as _tk
        try:
            return launch_gui()
        except _tk.TclError as e:
            print(f"无法创建 GUI 窗口（缺少 DISPLAY 或图形环境）: {e}", file=sys.stderr)
            return 1
    except ImportError:
        print("错误: tkinter 不可用，请使用 CLI 模式。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(launch_gui())
