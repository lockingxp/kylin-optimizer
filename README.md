# 银河麒麟桌面 V10 通用 Linux 桌面优化工具

面向银河麒麟桌面 V10（UKUI）的一键优化工具：以官方 FAQ 与上游手册为依据，
提供**可回滚的修复、按需的性能优化与 Win10 使用习惯引导**。不做系统组件替换，
也不做特定 CPU／机型专用调优。

## 核心特性

- **三闸门**：`--monitor`（零写入）→ `--live`（临时生效）→ `--persist`（持久化）；A1／A2／A3 不适用 `--live`。
- **T0 门控**：未实测项默认 `disabled` 且 fail-closed，须登记实测证据后方可应用。
- **全面可回滚**：参数所有权台账 + `manifest.json`（SHA256 校验、原值栈回滚、回滚边界声明）。
- **互斥与不可逆护栏**：A7↔zswap、A8↔systemd-oomd 互斥；重启／服务中断须 `--confirm-restart` 倒计时确认。
- **fail-closed**：目标无效或断言失败即整体中止，不部分应用。
- **GUI 与 CLI 分离**：核心引擎无 GUI 依赖，GUI 仅调用 CLI；提供 PyQt5 主界面与 tkinter 降级界面。

## 快速开始

```bash
pip install -e .            # 安装
kylin-opt gui               # 启动图形界面
kylin-opt check             # 只读体检（零写入）
```

界面打开即自动扫描，逐项判断当前系统是否适用（可优化／已符合／不适用），
仅对适用项进行优化。所有写操作前自动备份，可随时恢复。

## 命令一览

| 子命令 | 说明 | 写系统 |
|---|---|---|
| `check` | 只读体检（含 PSI 三路采样） | 否 |
| `diff <item>` | 前后对照、风险级别、回滚边界 | 否 |
| `apply <item> [--diff]` | 应用优化项（`--diff` 仅展示对照） | 按闸门 |
| `apply all` | 逐项交互确认批量应用 | 逐项确认后 |
| `rollback <item> [timestamp]` | 回滚；省略时间戳仅列出可回滚清单 | 是 |
| `verify` | 期望配置 vs 实测值漂移检测 | 否 |
| `diagnose <topic>` | 只读诊断（C1–C5、C-A1–C-A3、C-G2、C-G6、B-LOOP） | 否 |
| `guide` | Win10 使用习惯引导（只读提示） | 否 |
| `labels` | 实测打标分组与实验性功能清单 | 否 |
| `safeguards` | 借鉴护栏的来源、打标与启用状态 | 否 |
| `label <item> --as <label> --evidence <text>` | 对优化项实测打标（`--measured` 升 `verified` 必需） | 否（改台账） |
| `candidate <id> --source <text>` | 登记新增／借鉴优化点（默认 `unlabeled` 关闭） | 否（改台账） |
| `gui [--headless]` | 启动图形界面；`--headless` 仅构建数据（测试用） | 否 |

全局参数：`--monitor`／`--live`／`--persist`（默认 `--monitor`）、`--confirm-restart`、
`--dry-run`（apply／rollback 等价 monitor+diff）、`--ignore-missing`（verify）、
`--except`（apply all 排除项，禁通配符）。

## 安全机制

1. **闸门与默认拒绝**：任何写操作都需显式指定闸门；未实测项、`unlabeled` 项默认 fail-closed（退出码 3）。
2. **参数所有权**：对比基准为首次接管／上次 apply 台账固化的原值或官方默认，不覆盖管理员后续修改。
3. **回滚边界**：`manifest.json` 记录原值栈与 SHA256；回滚按清单分级执行，避免多余的系统级操作。
4. **只读诊断**：A16–A18 仅检查不修改；`check`、`diff`、`verify`、`diagnose` 全程零写入。

## 优化项与护栏

### A1–A18 优化项

按当前系统实际情况逐项判断是否适用；详细解释与来源依据见
`docs/catalog.json` 与 `docs/优化项总览.html`。

| ID | 名称 | 闸门 | 实测标签 |
|---|---|---|---|
| A1 | ukui-kwin-x11 高 CPU／拖动窗口卡顿修复 | monitor／persist | verified |
| A2 | journald 日志限额 | monitor／persist | verified |
| A3 | 任务栏悬停自动隐藏／恢复 | monitor／persist | verified |
| A4 | 空闲自动注销／锁屏用户级开关 | monitor／live／persist | verified |
| A5 | SSD TRIM 状态启用 | monitor／live／persist | verified |
| A6 | swappiness 按瓶颈条件调整 | monitor／live／persist | verified |
| A7 | zram 压缩交换（条件启用） | monitor／live／persist | experimental |
| A8 | earlyoom 救急（默认关闭） | monitor／live／persist | experimental |
| A9 | 脏页写回节流 | monitor／live／persist | verified |
| A10 | 按介质选 I/O 调度器 | monitor／live／persist | verified |
| A11 | 目录项缓存回收倾向 | monitor／live／persist | verified |
| A12 | 后台内存碎片整理 | monitor／live／persist | experimental |
| A13 | 内存水位线间距 | monitor／live／persist | verified |
| A14 | 路径 MTU 探测 | monitor／live／persist | verified |
| A15 | epoll 监听上限 | monitor／live／persist | verified |
| A16 | 文件描述符与线程上限核对 | monitor（只读） | verified |
| A17 | 透明大页模式核对 | monitor（只读） | verified |
| A18 | 关机等待超时核对 | monitor（只读） | verified |

> A11–A15 不设默认推荐值：须经 T0 实测并由用户显式传入合法目标值方可写入，
> 写入独立 `/etc/sysctl.d/99-kylin-opt-*.conf` 并支持原值栈回滚。A16–A18 为只读诊断。

### N1–N56 借鉴护栏

从参考项目提炼的安全范式（仅借鉴设计，不复制第三方代码）。每项含名称、机制、
来源指纹（项目 HEAD、文件行号、许可）与实测状态，完整清单见：

- `docs/catalog.json` —— 结构化清单（18 优化项 + 56 护栏）
- `docs/优化项总览.html` —— 可视化预览
- `docs/全量审计报告_对照任务书.md` —— 逐项审计与打标依据

### 实测打标与实验性功能

所有优化项（含内置项与新增／借鉴点）须经实机实测打标，采用四态标签：

| 标签 | 含义 | 默认状态 |
|---|---|---|
| `verified` | 实测达标，正式功能（须 T0 通过＋实测证据＋`--measured`） | 可进入三闸门 |
| `experimental` | 实测未达标但保留 | 默认关闭（disabled＋fail-closed） |
| `discarded` | 实测未达标且丢弃 | 禁止实施 |
| `unlabeled` | 新增／借鉴未打标 | 默认关闭（fail-closed） |

当前 `experimental` 项：A7（zram-generator 未安装）、A8（earlyoom 未安装）、
A12（当前内核无 `vm.compaction_proactiveness`），均如实保留、默认关闭。

## 使用示例

```bash
kylin-opt check                              # 只读体检
kylin-opt diff A1                            # 查看 A1 前后对照
kylin-opt apply A1 --diff                    # 预演 A1（仅展示对照，不写系统）
kylin-opt apply A1 --persist --confirm-restart  # 应用 A1（按闸门写入）
kylin-opt apply all --persist                # 批量应用命中项（逐项交互确认）

kylin-opt rollback A1                        # 列出 A1 可回滚清单（不回滚）
kylin-opt rollback A1 --dry-run              # 预演回滚（校验所有权，不改动系统）
kylin-opt rollback A1 20261228-205000        # 按时间戳真正回滚

kylin-opt verify                             # 漂移检测
kylin-opt diagnose C1                        # 只读诊断
kylin-opt guide                              # Win10 习惯引导
```

## 约束与禁止项

1. 禁止 `swapoff -a` 禁用 swap。
2. 禁止改动白名单外的系统服务与组件。
3. 禁止写未证实百分比，禁止硬编码 CPU 型号支持表。
4. 禁止 GRUB 加 `intel_idle.max_cstate=0` 或持久化改写 GRUB。
5. 禁止破坏审计与取证留痕。
6. 禁止 `noatime`。
7. 禁止 zswap 与 zram 叠加。
8. 禁止同时启用 systemd-oomd 与 earlyoom。
9. 禁止无人值守一键总写入。

## 证据分级

- **L1 官方一手**：厂商官网 PDF／发布说明、kb.kylinos.cn 站内关键词搜索页。
- **L2 上游一手**：kernel.org、man7、Red Hat 官方文档、UKUI 上游项目文档。
- **L3 麒麟知识库镜像**：本地镜像文件（受限，未独立复核须标注）。
- **L4 二手／推导**：社区实测、工程阈值、互斥最佳实践。

## 许可

MIT License。核心引擎自研，不复制 GPL／LGPL 代码。
