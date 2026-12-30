"""
CLI 入口模块
============
实现 check / diff / apply / apply all / rollback / verify / diagnose / guide 子命令。
全局参数：--monitor / --live / --persist / --diff(仅 apply) / --confirm-restart /
         --ignore-missing / --dry-run(apply/rollback)。
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from . import __version__, safeguards
from .engine import KylinOptimizerEngine
from .utils import confirm, is_root, json_dumps_pretty


def _add_gate_args(parser: Any, suppress: bool = False) -> None:
    """添加三闸门互斥参数（子命令使用 SUPPRESS 避免覆盖全局值）"""
    group = parser.add_mutually_exclusive_group()
    default = argparse.SUPPRESS if suppress else "monitor"
    group.add_argument("--monitor", action="store_const", const="monitor",
                       dest="gate", default=default, help="零写入检测（默认）")
    group.add_argument("--live", action="store_const", const="live",
                       dest="gate", help="临时生效（重启失效）")
    group.add_argument("--persist", action="store_const", const="persist",
                       dest="gate", help="持久化写入")


def create_parser() -> argparse.ArgumentParser:
    """创建 CLI 参数解析器"""
    parser = argparse.ArgumentParser(
        prog="kylin-opt",
        description="银河麒麟桌面 V10 通用 Linux 桌面一键优化工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
子命令:
  check          只读体检（零写入）
  diff <item>    前后对照与风险评估
  apply <item>   应用优化项（须配合闸门参数）
  apply all      逐项交互确认批量应用
  rollback <item> [timestamp]  回滚（省略 ts 仅列出可回滚清单）
  verify         期望配置 vs 实测值漂移检测
  diagnose <topic>  只读诊断
  guide          仿 Win10 引导（只读提示）
  labels         实测打标分组与实验性功能清单（默认全关闭）
  safeguards     借鉴护栏 N1/N2/N8/N12 来源、打标与启用状态（只读）
  label <item> --as <label> --evidence <text>  对优化项实测打标
  candidate <id> --source <text>  登记新增／借鉴优化点（默认未打标关闭）

全局闸门参数（默认 --monitor）:
  --monitor      零写入检测（默认）
  --live         临时生效（重启失效）
  --persist      持久化写入
  --confirm-restart  确认后执行重启/服务中断操作（须倒计时确认）
  --ignore-missing    verify 时跳过平台不支持项
  --dry-run      等价 monitor+diff，不写系统（apply / rollback）

示例:
  kylin-opt check
  kylin-opt diff A1
  kylin-opt apply A1 --persist --confirm-restart
  kylin-opt apply A1 --diff
  kylin-opt apply all --persist
  kylin-opt rollback A1 --dry-run
  kylin-opt rollback A1 20261228-205000
  kylin-opt verify --ignore-missing
  kylin-opt diagnose C1
  kylin-opt guide
        """,
    )

    parser.add_argument("--version", action="version",
                         version=f"kylin-optimizer {__version__}")
    parser.add_argument("--manifest-dir", default=None,
                         help="备份清单目录")
    parser.add_argument("--config-dir", default=None,
                         help="配置目录")

    _add_gate_args(parser)
    parser.add_argument("--confirm-restart", action="store_true",
                         help="确认后执行重启/服务中断操作")
    parser.add_argument("--dry-run", action="store_true",
                         help="等价 monitor+diff，不写系统")
    parser.add_argument("--ignore-missing", action="store_true",
                         help="verify 时跳过平台不支持项")

    subparsers = parser.add_subparsers(dest="command", help="子命令")
    subparsers.add_parser("check", help="只读体检（零写入）")

    diff_parser = subparsers.add_parser("diff", help="前后对照与风险评估")
    diff_parser.add_argument("item", help="优化项 ID (A1-A10)")

    apply_parser = subparsers.add_parser("apply", help="应用优化项")
    apply_parser.add_argument("item", help="优化项 ID (A1-A10 或 all)")
    apply_parser.add_argument("--diff", action="store_true",
                               help="仅展示前后对照与风险，不写系统（仅 apply）")
    apply_parser.add_argument("--except", dest="exclude", action="append", default=None,
                               help="N20 排除项（仅 apply all，禁通配符，须实测打标启用）")
    apply_parser.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                               help="等价 monitor+diff，不写系统")
    apply_parser.add_argument("--confirm-restart", action="store_true",
                               default=argparse.SUPPRESS,
                               help="确认后执行重启/服务中断操作")
    _add_gate_args(apply_parser, suppress=True)

    rollback_parser = subparsers.add_parser("rollback", help="回滚")
    rollback_parser.add_argument("item", help="优化项 ID (A1-A10)")
    rollback_parser.add_argument("timestamp", nargs="?", default=None,
                                  help="备份时间戳（省略仅列出可回滚清单）")
    rollback_parser.add_argument("--dry-run", action="store_true",
                                  default=argparse.SUPPRESS,
                                  help="仅列出将还原的目标并校验所有权，不改动系统")
    rollback_parser.add_argument("--confirm-restart", action="store_true",
                                  default=argparse.SUPPRESS,
                                  help="确认后执行回滚相关服务中断")
    rollback_parser.add_argument("--scope", choices=["auto", "none", "soft", "full"],
                                  default=None,
                                  help="N5 回滚分级：none 不还原 / soft 仅文件 / full 含命令 / auto 自动")

    verify_parser = subparsers.add_parser("verify", help="期望配置 vs 实测值漂移检测")
    verify_parser.add_argument("--ignore-missing", action="store_true",
                               default=argparse.SUPPRESS,
                               help="跳过平台不支持项并登记")

    diagnose_parser = subparsers.add_parser("diagnose", help="只读诊断")
    diagnose_parser.add_argument("topic", help="诊断主题 (C1-C5, C-A1-C-A3, C-G2, C-G6, B-LOOP)")

    subparsers.add_parser("guide", help="仿 Win10 引导（只读提示）")
    subparsers.add_parser("labels", help="实测打标分组与实验性功能清单")
    subparsers.add_parser("safeguards", help="借鉴护栏 N1/N2/N8/N12 状态（只读）")
    gui_parser = subparsers.add_parser("gui", help="启动 tkinter GUI 预览界面（只读）")
    gui_parser.add_argument("--headless", action="store_true",
                            default=argparse.SUPPRESS,
                            help="跳过图形界面，仅构建数据并退出（测试用）")

    label_parser = subparsers.add_parser("label", help="对优化项实测打标")
    label_parser.add_argument("item", help="优化项 ID")
    label_parser.add_argument("--as", dest="label", required=True,
                              choices=["verified", "experimental", "discarded", "unlabeled"],
                              help="实测打标结果")
    label_parser.add_argument("--evidence", default="", help="实测证据（必填）")
    label_parser.add_argument("--rationale", default="", help="判定理由")
    label_parser.add_argument("--measured", action="store_true",
                              help="声明已完成实测（升 verified 必需）")

    cand_parser = subparsers.add_parser("candidate", help="登记新增／借鉴优化点")
    cand_parser.add_argument("item", help="候选 ID")
    cand_parser.add_argument("--source", required=True, help="来源（新增／借鉴出处）")
    cand_parser.add_argument("--description", default="", help="说明")
    return parser


def _check_root() -> None:
    """检查 root 权限（部分操作需要）"""
    if not is_root():
        print("警告: 建议以 root 权限运行（sudo），部分操作需要管理员权限。",
              file=sys.stderr)


def _emit(result: dict[str, Any]) -> None:
    """stdout 输出纯 JSON"""
    print(json_dumps_pretty(result))


def cmd_check(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.check()
    _emit(result)
    if result.get("report_path"):
        print(f"报告已保存: {result['report_path']}", file=sys.stderr)
    return 0 if result.get("success") else 2


def cmd_diff(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.diff_item(args.item)
    _emit(result)
    if not result.get("success"):
        print(f"错误: {result.get('message')}", file=sys.stderr)
        return result.get("code", 4)
    if result.get("ledger_status") == "missing":
        print("fail-closed: 无期望配置台账与备份清单（退出码 5）", file=sys.stderr)
        return 5
    return 0


def cmd_apply(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    if getattr(args, "diff", False):
        if args.item == "all":
            print("错误: --diff 仅适用于单个 item", file=sys.stderr)
            return 4
        return cmd_diff(engine, args)

    if args.item == "all":
        result = engine.apply_all(
            gate=args.gate,
            confirm_restart=args.confirm_restart,
            dry_run=args.dry_run,
            exclude=getattr(args, "exclude", None),
        )
    else:
        user_confirmed = False
        if not args.dry_run and args.gate == "persist":
            diff = engine.diff_item(args.item)
            status = diff.get("current_state", {}).get("status", "disabled")
            if status == "actionable":
                print(json_dumps_pretty(diff), file=sys.stderr)
                user_confirmed = confirm(f"确认应用 {args.item}（{diff.get('title', '')}）？",
                                         default=False)
                if not user_confirmed:
                    print("用户取消（退出码 8）", file=sys.stderr)
                    return 8
        result = engine.apply_item(
            args.item,
            gate=args.gate,
            confirm_restart=args.confirm_restart,
            dry_run=args.dry_run,
            user_confirmed=user_confirmed,
        )

    _emit(result)
    if not result.get("success"):
        print(f"错误: {result.get('message')}", file=sys.stderr)
        return result.get("code", 7)
    return 0


def cmd_rollback(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.rollback_item(args.item, args.timestamp,
                                  dry_run=args.dry_run,
                                  scope=getattr(args, "scope", None))
    _emit(result)
    if not result.get("success"):
        print(f"错误: {result.get('message')}", file=sys.stderr)
        return result.get("code", 9)
    return 0


def cmd_verify(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.verify(ignore_missing=args.ignore_missing)
    _emit(result)
    if not result.get("success"):
        return result.get("code", 11)
    return 0


def cmd_diagnose(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.diagnose(args.topic)
    _emit(result)
    if not result.get("success"):
        print(f"错误: {result.get('message')}", file=sys.stderr)
        return result.get("code", 4)
    return 0


def cmd_guide(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    _emit(engine.guide())
    return 0


def cmd_labels(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    _emit(engine.label_status())
    return 0


def cmd_safeguards(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    from . import safeguards
    _emit({"success": True, **safeguards.status(engine.config_dir)})
    return 0


def cmd_label(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.label_set(args.item, args.label, args.evidence,
                              args.rationale, args.measured)
    _emit(result)
    if not result.get("success"):
        print(f"错误: {result.get('message')}", file=sys.stderr)
        return 4
    return 0


def cmd_candidate(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    result = engine.label_register(args.item, args.source, args.description)
    _emit(result)
    if not result.get("success"):
        print(f"错误: {result.get('message')}", file=sys.stderr)
        return 4
    return 0


def cmd_gui(engine: KylinOptimizerEngine, args: argparse.Namespace) -> int:
    from . import gui as gui_mod
    if getattr(args, "headless", False):
        from .product_catalog import load_product_data
        items, guards = load_product_data()
        _emit({
            "success": True,
            "message": "GUI 数据构建完成（headless）",
            "item_count": len(items),
            "guard_count": len(guards),
        })
        return 0
    # 优先使用系统 Python 3.8 的 PyQt5（矢量中文字体，渲染清晰）
    import subprocess
    py = "/usr/bin/python3"
    pkg_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_dir + os.pathsep + env.get("PYTHONPATH", "")
    try:
        p = subprocess.run([py, "-m", "kylin_optimizer.gui_qt"], env=env, check=False)
        if p.returncode == 0:
            return 0
    except OSError:
        pass
    return gui_mod.launch_gui()


def main(argv: list[str] | None = None) -> int:
    """CLI 入口"""
    parser = create_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    if getattr(args, "gate", None) is None:
        args.gate = "monitor"

    # 将 --config-dir 透传至 traits 内部的门控/打标管理器（退出时恢复，避免污染调用方）
    prev_cfg_env: str | None = None
    if args.config_dir:
        prev_cfg_env = os.environ.get("KYLIN_OPT_CONFIG_DIR")
        os.environ["KYLIN_OPT_CONFIG_DIR"] = args.config_dir

    engine = KylinOptimizerEngine(
        manifest_dir=args.manifest_dir,
        config_dir=args.config_dir,
    )
    handlers = {
        "check": cmd_check, "diff": cmd_diff, "apply": cmd_apply,
        "rollback": cmd_rollback, "verify": cmd_verify,
        "diagnose": cmd_diagnose, "guide": cmd_guide,
        "labels": cmd_labels, "safeguards": cmd_safeguards,
        "label": cmd_label, "candidate": cmd_candidate,
        "gui": cmd_gui,
    }
    handler = handlers.get(args.command)
    if not handler:
        print(f"未知子命令: {args.command}", file=sys.stderr)
        return 1

    # N50 互斥命令计数：--diff 与 --dry-run 不得同时指定
    from . import tier2
    if tier2.active("N50"):
        ok, err = tier2.check_mutual_exclusion({
            "--diff": bool(getattr(args, "diff", False)),
            "--dry-run": bool(getattr(args, "dry_run", False)),
        })
        if not ok:
            _emit({"success": False, "code": 4, "message": f"N50 互斥命令拒绝: {err}"})
            print(f"N50 互斥命令拒绝: {err}", file=sys.stderr)
            return 4

    # N3 safe_name 白名单：拦截非法 item/topic 标识（含路径穿越字符）
    if safeguards.is_active("N3", engine.config_dir):
        for field_name in ("item", "topic"):
            val = getattr(args, field_name, None)
            if isinstance(val, str) and val != "all" and not safeguards.safe_name(val):
                print(f"N3 白名单拒绝非法 {field_name}: {val}", file=sys.stderr)
                return 4

    try:
        if safeguards.is_active("N11", engine.config_dir):
            with safeguards.interrupt_on_termination():
                return handler(engine, args)
        return handler(engine, args)
    except KeyboardInterrupt:
        print("\n用户取消（退出码 8）", file=sys.stderr)
        return 8
    except Exception as e:  # noqa: BLE001 - CLI 顶层兜底，保证异常转为退出码 1
        print(f"未预期的错误: {e}", file=sys.stderr)
        return 1
    finally:
        if args.config_dir:
            if prev_cfg_env is None:
                os.environ.pop("KYLIN_OPT_CONFIG_DIR", None)
            else:
                os.environ["KYLIN_OPT_CONFIG_DIR"] = prev_cfg_env


if __name__ == "__main__":
    sys.exit(main())
