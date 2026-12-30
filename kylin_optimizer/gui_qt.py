"""
PyQt5 图形界面（Dism++ 风格，纯产品视角）
=========================================
由系统 Python 3.8 启动（自带 PyQt5 + Noto Sans CJK SC 矢量字体）。
面向最终用户，列表仅展示优化项的名称、适用性、风险、功能说明；
不显示内部编号、勾选列与开发口径。

交互逻辑：
  1. 打开界面即自动「扫描」，逐项判断当前系统是否适用（可优化／已符合／不适用）。
  2. 顶部分类按钮按适用性与操作状态筛选列表，点击即切换，无层级负担。
  3. 选中某项 → 详情面板查看说明，点「应用此项」；已应用项可「恢复此项」。

布局：菜单栏 + 工具栏 + 顶部分类条 + 右侧紧凑列表 + 底部详情面板 + 状态栏。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .product_catalog import load_product_data

# 扫描结果 → 产品口径适用性文案
_FIT_LABEL: dict[str, str] = {
    "actionable": "可优化",
    "compliant": "已符合",
    "disabled": "不适用",
    "error": "检查异常",
}
_FIT_FILL: dict[str, str] = {
    "可优化": "#e6f4ff",
    "已符合": "#f6ffed",
    "不适用": "#f5f5f5",
    "检查异常": "#fff7e6",
}


def _about_text() -> str:
    """组装关于弹窗文本：版本、仓库、版权、著作权（与 pyproject.toml 保持一致）"""
    try:
        from importlib.metadata import metadata, version

        ver = version("kylin-optimizer")
        _meta = metadata("kylin-optimizer")
        meta: dict[str, str] = {_k: _meta[_k] for _k in _meta}
        lic = meta.get("License", "MIT")
        auth = meta.get("Author", "WorkBuddy")
    except Exception:  # noqa: BLE001 - 未安装为源码运行时回退默认值
        ver, lic, auth = "1.0.0", "MIT", "WorkBuddy"
    repo = str(Path(__file__).resolve().parents[1])
    return (
        "银河麒麟桌面优化工具\n"
        f"版本：{ver}\n"
        f"仓库：{repo}\n"
        f"版权：{lic} License\n"
        f"著作权：{auth}\n\n"
        "一键体检、按需优化、操作前自动备份，支持随时恢复。\n"
        "本工具依据当前系统实际情况逐项判断是否适用，仅对适用项进行优化。"
    )


def run_cli(args: list[str]) -> dict[str, Any]:
    """调用命令行工具并解析 JSON 结果"""
    cmd = ["kylin-opt"] + args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        if p.returncode == 0:
            try:
                return json.loads(p.stdout)
            except json.JSONDecodeError:
                return {"success": True, "raw_output": p.stdout}
        return {"success": False, "exit_code": p.returncode,
                "stderr": p.stderr, "stdout": p.stdout}
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return {"success": False, "message": str(e)}


def get_check_data() -> dict[str, Any]:
    return run_cli(["check"])


def apply_item(item_id: str) -> dict[str, Any]:
    return run_cli(["apply", item_id, "--persist", "--confirm-restart"])


def rollback_item(item_id: str) -> dict[str, Any]:
    return run_cli(["rollback", item_id])


def _fit_of(scan: dict[str, str], cid: str) -> str:
    """取某项的适用性文案，未扫描到则显示待检查"""
    return _FIT_LABEL.get(scan.get(cid, ""), "待检查")


def main() -> int:
    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtGui import QColor, QFont
    from PyQt5.QtWidgets import (
        QApplication,
        QButtonGroup,
        QFrame,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QSplitter,
        QTreeWidget,
        QTreeWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    app = QApplication(sys.argv)
    app.setFont(QFont("Noto Sans CJK SC", 10))

    items, _ = load_product_data()
    state: dict[str, Any] = {
        "applied": set(), "rolledback": set(), "cat": "all", "scan": {},
    }

    win = QMainWindow()
    win.setWindowTitle("银河麒麟桌面优化工具")
    win.resize(1120, 700)
    win.setMinimumSize(940, 580)

    # ---------- 菜单栏 ----------
    menubar = win.menuBar()
    m_file = menubar.addMenu("文件")
    act_exit = m_file.addAction("退出")
    act_exit.triggered.connect(win.close)
    m_op = menubar.addMenu("操作")
    act_scan = m_op.addAction("重新扫描")
    act_apply = m_op.addAction("应用当前项")
    m_op.addSeparator()
    act_rollback = m_op.addAction("回滚已应用")
    m_about = menubar.addMenu("关于")
    act_about = m_about.addAction("关于本工具")
    act_about.triggered.connect(lambda: QMessageBox.information(
        win, "关于", _about_text()))

    # ---------- 工具栏 ----------
    tb = QFrame()
    tb.setStyleSheet("QFrame{background:#f5f7fa;border-bottom:1px solid #d9dfe7;}")
    tbl = QHBoxLayout(tb)
    tbl.setContentsMargins(8, 5, 8, 5)
    tbl.setSpacing(6)

    def tb_button(text: str, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setFont(QFont("Noto Sans CJK SC", 10, QFont.Bold if primary else QFont.Normal))
        if primary:
            b.setStyleSheet(
                "QPushButton{background:#1890ff;color:white;border:none;border-radius:3px;padding:5px 14px;}"
                "QPushButton:hover{background:#096dd9;}")
        else:
            b.setStyleSheet(
                "QPushButton{background:#ffffff;color:#1f2937;border:1px solid #d9dfe7;border-radius:3px;padding:5px 12px;}"
                "QPushButton:hover{background:#e6f4ff;}")
        tbl.addWidget(b)
        return b

    btn_scan = tb_button("重新扫描")
    btn_apply = tb_button("应用当前项", True)
    btn_rollback = tb_button("回滚已应用")
    tbl.addStretch(1)
    tbl.addWidget(QLabel("筛选:"))
    search = QLineEdit()
    search.setPlaceholderText("输入名称或说明…")
    search.setFixedWidth(200)
    tbl.addWidget(search)

    # ---------- 主体 ----------
    body = QWidget()
    bl = QVBoxLayout(body)
    bl.setContentsMargins(0, 0, 0, 0)
    bl.setSpacing(0)
    bl.addWidget(tb)

    # ---------- 分类按钮条（平铺，按适用性与操作状态筛选，无层级负担） ----------
    cat_bar = QFrame()
    cat_bar.setStyleSheet("QFrame{background:#fafafa;border-bottom:1px solid #d9dfe7;}")
    cbl = QHBoxLayout(cat_bar)
    cbl.setContentsMargins(10, 4, 10, 4)
    cbl.setSpacing(4)
    lbl_cat = QLabel("分类")
    lbl_cat.setStyleSheet("color:#595959;font-size:10pt;")
    cbl.addWidget(lbl_cat)
    cat_buttons: dict[str, QPushButton] = {}
    for text, key in [
        ("全部", "all"), ("可优化", "actionable"), ("已符合", "compliant"),
        ("不适用", "disabled"), ("已应用", "applied"), ("已回滚", "rolledback"),
    ]:
        b = QPushButton(text)
        b.setCheckable(True)
        b.setFont(QFont("Noto Sans CJK SC", 10))
        b.setStyleSheet(
            "QPushButton{background:#ffffff;color:#1f2937;border:1px solid #d9dfe7;"
            "border-radius:12px;padding:4px 14px;}"
            "QPushButton:checked{background:#1890ff;color:white;border:1px solid #1890ff;}"
            "QPushButton:hover:!checked{background:#e6f4ff;}")
        b.setChecked(key == "all")
        cat_buttons[key] = b
        cbl.addWidget(b)
    cbl.addStretch(1)
    bl.addWidget(cat_bar)

    # 右侧：列表 + 详情
    right = QSplitter(Qt.Vertical)
    lst = QTreeWidget()
    lst.setColumnCount(4)
    lst.setHeaderLabels(["名称", "适用性", "风险", "功能说明"])
    lst.setRootIsDecorated(False)
    lst.setStyleSheet(
        "QTreeWidget{background:#ffffff;border:none;font-size:10pt;}"
        "QTreeWidget::item{height:30px;border-bottom:1px solid #f0f2f5;}"
        "QTreeWidget::item:selected{background:#cce8ff;color:#1f2937;}"
        "QHeaderView::section{background:#eef2f7;font-size:10pt;font-weight:bold;"
        "padding:5px;border:none;border-bottom:1px solid #d9dfe7;}")
    hdr = lst.header()
    lst.setColumnWidth(0, 210)
    lst.setColumnWidth(1, 80)
    lst.setColumnWidth(2, 60)
    hdr.setSectionResizeMode(3, QHeaderView.Stretch)
    right.addWidget(lst)

    detail = QGroupBox("详细信息")
    detail.setStyleSheet("QGroupBox{font-size:10pt;font-weight:bold;color:#1f2937;}")
    dl = QVBoxLayout(detail)
    dl.setContentsMargins(12, 8, 12, 8)
    dl.setSpacing(4)
    lbl_title = QLabel("选择一项查看详细说明")
    lbl_title.setFont(QFont("Noto Sans CJK SC", 11, QFont.Bold))
    lbl_desc = QLabel("")
    lbl_desc.setWordWrap(True)
    lbl_desc.setStyleSheet("color:#374151;font-size:10pt;")
    lbl_tip = QLabel("")
    lbl_tip.setWordWrap(True)
    lbl_tip.setStyleSheet("color:#8c8c8c;font-size:9pt;")
    dl.addWidget(lbl_title)
    dl.addWidget(lbl_desc)
    dl.addWidget(lbl_tip)
    act_row = QHBoxLayout()
    btn_apply_one = QPushButton("应用此项")
    btn_apply_one.setFont(QFont("Noto Sans CJK SC", 9, QFont.Bold))
    btn_apply_one.setStyleSheet(
        "QPushButton{background:#1890ff;color:white;border:none;border-radius:3px;padding:4px 14px;}"
        "QPushButton:hover{background:#096dd9;}")
    btn_revert_one = QPushButton("恢复此项")
    btn_revert_one.setFont(QFont("Noto Sans CJK SC", 9))
    btn_revert_one.setStyleSheet(
        "QPushButton{background:#ffffff;color:#cf1322;border:1px solid #d9dfe7;border-radius:3px;padding:4px 12px;}"
        "QPushButton:hover{background:#fff2f0;}")
    act_row.addWidget(btn_apply_one)
    act_row.addWidget(btn_revert_one)
    act_row.addStretch(1)
    dl.addLayout(act_row)
    right.addWidget(detail)
    right.setStretchFactor(0, 4)
    right.setStretchFactor(1, 1)
    bl.addWidget(right, 1)

    # 底部状态条（用 QFrame 完全控制样式，避免系统主题下 QStatusBar 出现黑块/边框）
    status = QFrame()
    status.setStyleSheet("QFrame{background:#eef2f7;border-top:1px solid #d9dfe7;}")
    sl = QHBoxLayout(status)
    sl.setContentsMargins(10, 2, 10, 2)
    status_lbl = QLabel("就绪")
    status_lbl.setStyleSheet("background:transparent;color:#595959;border:none;")
    status_right = QLabel("操作前自动备份 · 支持随时恢复")
    status_right.setStyleSheet("background:transparent;color:#8c8c8c;border:none;")
    sl.addWidget(status_lbl)
    sl.addStretch(1)
    sl.addWidget(status_right)
    bl.addWidget(status)
    win.setCentralWidget(body)

    RISK_BG = {"高": "#fff2f0", "中": "#fffbe6", "低": "#f6ffed"}
    selected: dict[str, Any] = {"cid": None}

    def _summary_text() -> str:
        sc = state["scan"]
        n_opt = sum(1 for v in sc.values() if v == "actionable")
        n_ok = sum(1 for v in sc.values() if v == "compliant")
        n_no = sum(1 for v in sc.values() if v == "disabled")
        return (f"可优化 {n_opt} 项 · 已符合 {n_ok} 项 · 不适用 {n_no} 项 · "
                f"已应用 {len(state['applied'])} 项")

    def refresh() -> None:
        lst.clear()
        cat = state["cat"]
        kw = search.text().strip().lower()
        for cid in sorted(items.keys(), key=lambda x: int(x[1:])):
            m = items[cid]
            rk = m["risk"]
            fit = _fit_of(state["scan"], cid)
            # 分类筛选：适用性分类按扫描结果，操作状态分类按应用记录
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
            if kw and kw not in (m["name"] + " " + m["description"]).lower():
                continue
            it = QTreeWidgetItem(lst)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it.setText(0, m["name"])
            it.setText(1, fit)
            it.setTextAlignment(1, Qt.AlignCenter)
            it.setText(2, rk)
            it.setTextAlignment(2, Qt.AlignCenter)
            it.setText(3, m["description"])
            it.setData(0, Qt.UserRole, cid)
            # 适用性浅底色 + 风险浅底色：以适用性为主，风险列单独着色
            if fit in _FIT_FILL:
                for c in (0, 1, 3):
                    it.setBackground(c, QColor(_FIT_FILL[fit]))
            if rk in RISK_BG:
                it.setBackground(2, QColor(RISK_BG[rk]))
        status_lbl.setText(_summary_text())

    def on_select(item: QTreeWidgetItem, _col: int) -> None:
        if item is None:
            return
        cid = item.data(0, Qt.UserRole)
        selected["cid"] = cid
        m = items.get(cid, {})
        fit = _fit_of(state["scan"], cid)
        lbl_title.setText(m.get("name", ""))
        lbl_desc.setText(m.get("description", ""))
        fit_hint = {
            "可优化": "当前系统适用，可执行优化以改善性能。",
            "已符合": "当前系统已满足优化目标，无需重复调整。",
            "不适用": "当前系统不满足该优化的适用条件，已自动跳过。",
            "检查异常": "适用性检查未完成，建议重新扫描后再操作。",
            "待检查": "尚未完成扫描，点击「重新扫描」判断是否适用。",
        }
        done = "已应用" if cid in state["applied"] else (
            "已恢复" if cid in state["rolledback"] else "未应用")
        lbl_tip.setText(
            f"适用性：{fit}（{fit_hint.get(fit, '')}）\n"
            f"风险等级：{m.get('risk', '')}   |   恢复方式：{m.get('recover', '')}   |   "
            f"当前状态：{done}   |   应用前自动备份原配置")
        btn_apply_one.show()
        btn_revert_one.setVisible(cid in state["applied"])

    lst.currentItemChanged.connect(on_select)
    search.textChanged.connect(lambda _: refresh())

    # 分类按钮：互斥单选，点击即筛选
    cat_group = QButtonGroup(win)
    cat_group.setExclusive(True)

    def _on_cat(key: str, checked: bool) -> None:
        if not checked:
            return
        state["cat"] = key
        selected["cid"] = None
        refresh()
        lbl_title.setText("选择一项查看详细说明")
        lbl_desc.setText("")
        lbl_tip.setText("")
        btn_apply_one.hide()
        btn_revert_one.hide()

    for key, b in cat_buttons.items():
        cat_group.addButton(b)
        b.toggled.connect(lambda checked, k=key: _on_cat(k, checked))

    def do_scan() -> None:
        """扫描：解析体检结果，逐项判断当前系统是否适用"""
        r = get_check_data()
        if not r.get("success", True):
            status_lbl.setText("扫描失败：" + str(r.get("message", "")))
            return
        scan: dict[str, str] = {}
        for it in r.get("items", []):
            cid = it.get("id")
            status = it.get("status", "")
            if cid and status:
                scan[cid] = status
        state["scan"] = scan
        if not scan:
            status_lbl.setText("扫描完成：未获取到逐项检查结果，可点击「重新扫描」重试")
        refresh()
        # 选中首项，便于用户直接查看说明
        first = lst.topLevelItem(0) if lst.topLevelItemCount() else None
        if first is not None:
            lst.setCurrentItem(first)

    def do_apply_one() -> None:
        cid = selected["cid"]
        if cid not in items:
            QMessageBox.information(win, "未选择", "请先在列表中选中一项")
            return
        r = apply_item(cid)
        ok = bool(r.get("success"))
        if ok:
            state["applied"].add(cid)
            state["rolledback"].discard(cid)
        lbl_desc.setText(f"{items[cid]['name']}  {'应用成功' if ok else '应用失败：' + str(r.get('message', ''))}")
        lbl_tip.setText("已应用项可随时通过「恢复此项」或「回滚已应用」恢复")
        btn_revert_one.setVisible(ok)
        status_lbl.setText(f"应用{'成功' if ok else '失败'}：{items[cid]['name']}")
        refresh()

    def do_revert_one() -> None:
        cid = selected["cid"]
        if cid not in items:
            return
        r = rollback_item(cid)
        ok = bool(r.get("success"))
        if ok:
            state["applied"].discard(cid)
            state["rolledback"].add(cid)
        lbl_desc.setText(f"{items[cid]['name']}  {'已恢复' if ok else '恢复失败：' + str(r.get('message', ''))}")
        btn_revert_one.hide()
        status_lbl.setText(f"恢复{'成功' if ok else '失败'}：{items[cid]['name']}")
        refresh()

    def do_rollback() -> None:
        if not state["applied"]:
            QMessageBox.information(win, "无已应用项", "当前没有可恢复的优化项")
            return
        log, ok_n = [], 0
        for cid in sorted(state["applied"]):
            r = rollback_item(cid)
            ok = bool(r.get("success"))
            ok_n += ok
            log.append(f"{items[cid]['name']}  {'已恢复' if ok else '失败：' + str(r.get('message', ''))}")
            if ok:
                state["applied"].discard(cid)
                state["rolledback"].add(cid)
        lbl_title.setText("恢复结果")
        lbl_desc.setText("\n".join(log))
        lbl_tip.setText("")
        btn_apply_one.hide()
        btn_revert_one.hide()
        status_lbl.setText(f"恢复完成：成功 {ok_n} 项")
        refresh()

    btn_scan.clicked.connect(do_scan)
    btn_apply.clicked.connect(do_apply_one)
    btn_rollback.clicked.connect(do_rollback)
    btn_apply_one.clicked.connect(do_apply_one)
    btn_revert_one.clicked.connect(do_revert_one)
    act_scan.triggered.connect(do_scan)
    act_apply.triggered.connect(do_apply_one)
    act_rollback.triggered.connect(do_rollback)

    btn_apply_one.hide()
    btn_revert_one.hide()
    refresh()
    QTimer.singleShot(150, do_scan)
    win.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
