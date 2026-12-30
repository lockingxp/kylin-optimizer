"""
优化项与借鉴护栏元数据目录（单一数据源）
======================================
为全部 A1–A10 优化项与 N1–N56 借鉴护栏提供统一的：
- name（名称）
- description（解释：做什么、为什么、边界）
- source（来源依据：官方文档／上游手册／参考项目源码指纹）

本模块为纯数据，不导入其他模块，避免循环依赖；traits 与 safeguards 均以此为准。
许可边界（任务书 S9）：核心引擎自研，N 系列仅借鉴范式，不复制第三方代码文本。
"""
from __future__ import annotations

from typing import Any

# ================================================================
# A1–A10 优化项
# ================================================================
A_META: dict[str, dict[str, str]] = {
    "A1": {
        "name": "ukui-kwin-x11 高 CPU／拖动窗口卡顿修复",
        "description": "针对 UKUI 合成器高 CPU 与拖动窗口卡顿，按官方 FAQ 与知识库镜像修正 ukui-kwinrc 配置；需 --confirm-restart 倒计时重启显示服务，属可回滚修复。",
        "source": "L3 镜像 faq_10413.md/faq_7231.md + 19-ukui-kwin-x11占用高.pdf（机制无官方说明）",
    },
    "A2": {
        "name": "journald 日志限额",
        "description": "限制 systemd-journald 日志磁盘占用以防 /var/log 膨胀；知识库示例值 500M/250M/1G 仅作容量示例，不写死为默认配置，须 T0 核定。",
        "source": "L3 镜像 faq_13312.md（示例值未独立复核）+ L2 journald.conf(5)",
    },
    "A3": {
        "name": "任务栏隐藏／恢复（悬停自动隐藏）",
        "description": "按 UKUI 面板机制设置任务栏悬停自动隐藏或恢复，通过 ukui-panel 配置实现；不替换桌面组件，重启面板须倒计时确认。",
        "source": "L2 ukui-panel.md + L3 镜像 faq_6990.md",
    },
    "A4": {
        "name": "空闲自动注销／锁屏用户级开关",
        "description": "在用户级 dconf/gsettings 中开关空闲自动注销与锁屏；桌面版键名与 dconf 锁状态【仍待核·T0】，须先探测登记再应用。",
        "source": "L1 官方 PDF + L3 镜像 14398.pdf/faq_7871.md（桌面键与 dconf 锁【仍待核·T0】）",
    },
    "A5": {
        "name": "SSD TRIM 状态启用",
        "description": "确认并启用 fstrim.timer 周期性 TRIM，避免 SSD 长期写入放大与性能衰退；先只读检查 unit 内容与默认启用状态。",
        "source": "L2 fstrim(8) man page",
    },
    "A6": {
        "name": "swappiness 按瓶颈条件调整",
        "description": "仅在确认换页型瓶颈（si/so 持续非零且 available 低）时按工程建议值调整 vm.swappiness；10 为工程值非官方数值，快 SSD 上盲目压低可能更差。",
        "source": "L2 kernel.org sysctl/vm.html + 内核提交 c843966c",
    },
    "A7": {
        "name": "zram 压缩交换（条件启用）",
        "description": "与 zswap 互斥，按动态容量 min(MemTotal×0.25, 换页峰值×1.5) 夹逼 [512MB,4GB] 启用 zram；swapoff 会丢失压缩页，须二次确认与完整回滚链。",
        "source": "L2 docs.kernel.org zram.html + L4 互斥最佳实践（禁止项 7）",
    },
    "A8": {
        "name": "earlyoom 救急（可选，默认关闭）",
        "description": "与 systemd-oomd 互斥，仅在反复 OOM 记录下可选启用 earlyoom；可能提前终止进程导致未保存数据丢失，默认关闭且须显式二次确认。",
        "source": "L2 earlyoom man (GitHub rfjakob/earlyoom) + L2 systemd-oomd.service(8)",
    },
    "A9": {
        "name": "脏页写回节流",
        "description": "须经 3×60s 采样确认脏页写回型瓶颈并核定基线后，按 total available memory 逐档试调；禁止写固定绝对值与 dirty_writeback_centisecs=0。",
        "source": "L2 kernel.org sysctl/vm.html + L2 SUSE 文档（官方无桌面推荐绝对值）",
    },
    "A10": {
        "name": "按介质选 I/O 调度器",
        "description": "真查 CONFIG_IOSCHED_BFQ 与逐设备调度器，按旋转介质与 udev 规则（ID_SERIAL/rotational）选择调度器；不硬编码机型支持表。",
        "source": "L2 kernel.org switching-sched.html + L2 Red Hat udev 规则（中文意译）",
    },
    "A11": {
        "name": "目录项缓存回收倾向（vfs_cache_pressure）",
        "description": "仅在 dentry/inode 缓存成为可观测回收瓶颈时适度下调 vm.vfs_cache_pressure（配合 *_denom）；严禁置 0，不写死推荐值，须 T0 实测核定。",
        "source": "L1 kernel.org docs/admin-guide/sysctl/vm.html",
    },
    "A12": {
        "name": "后台内存碎片整理（compaction_proactiveness）",
        "description": "仅当 buddyinfo 证实高阶碎片化并伴随 kcompactd 停顿时调整，范围 [0,100] 默认 20，避开 0/100 极端；写非零值会立即触发整理。",
        "source": "L1 kernel.org docs/admin-guide/sysctl/vm.html",
    },
    "A13": {
        "name": "内存水位线间距（watermark_scale_factor）",
        "description": "以 1/10000 内存为单位调整水位线间距，提早唤醒 kswapd 回收以避免同步脏页写回叠加；麒麟官网金融案例佐证方向，不写死数值。",
        "source": "L1 kernel.org sysctl/vm.html + L1 麒麟官网金融案例",
    },
    "A14": {
        "name": "路径 MTU 探测（tcp_mtu_probing）",
        "description": "0/1/2 三值；仅当观测到 ICMP 被屏蔽导致的 PMTU 黑洞时启用探测；先读当前值，不写死默认值。",
        "source": "L1 kernel.org docs/networking/ip-sysctl.html",
    },
    "A15": {
        "name": "epoll 监听上限（fs.epoll.max_user_watches）",
        "description": "仅当监听耗尽报错时按原值估算上浮；非社区流传的 inotify 魔法数，不写死 524288。",
        "source": "L1 kernel.org docs/admin-guide/sysctl/fs.html",
    },
    "A16": {
        "name": "文件描述符与线程上限核对",
        "description": "只读核对 fs.file-max、kernel.threads-max 与当前占用；仅当报上限耗尽时按原值上浮，不自动修改。",
        "source": "L1 kernel.org sysctl/fs.html + sysctl/kernel.html",
    },
    "A17": {
        "name": "透明大页（THP）模式核对",
        "description": "只读核对透明大页是否为 madvise；always 模式的后台整理可能引发周期性 CPU 尖刺；改全局 THP 需 T0 实测与显式确认。",
        "source": "L1 Arch Wiki Improving performance（THP madvise）",
    },
    "A18": {
        "name": "关机等待超时核对",
        "description": "只读核对 systemd DefaultTimeoutStopSec；关机约 15 秒等待常源于会话管理器等待进程退出；改全局超时需按单元覆盖并留痕。",
        "source": "L1 freedesktop systemd-system.conf(5) + L1 麒麟官网关机等待说明",
    },
}

# ================================================================
# N1–N56 借鉴护栏（名称 + 解释 + 来源依据）
# ================================================================
N_META: dict[str, dict[str, str]] = {
    "N1": {
        "name": "条件赋值严格化",
        "description": "借鉴 tuned 的 >/< 条件赋值，仅当目标值比当前值更严格才写入，防止放宽管理员手改阈值；解析失败 fail-closed，绝不写入带操作符字面。",
        "source": "tuned 7e72aef plugins/base.py:495-518 _process_assignment_modifiers (GPL-2.0, 仅范式)",
    },
    "N2": {
        "name": "崩溃残留原值栈检测",
        "description": "清单区分 pending/committed；检测到上次 apply 中断残留的原值栈时给出回滚提示并在二次 apply 前 fail-closed，不自动回滚以免覆盖管理员后改。",
        "source": "tuned 7e72aef plugins/plugin_sysctl.py:47-56 _instance_init (GPL-2.0, 仅范式)",
    },
    "N3": {
        "name": "标识符白名单与防环",
        "description": "safe_name 正则 fullmatch 过滤 item/topic 参数，防路径穿越；include 链以 processed_files 防递归成环（当前无 include 机制，能力待命）。",
        "source": "tuned 7e72aef profiles/loader.py:33,74-86 safe_name + processed_files (GPL-2.0, 仅范式)",
    },
    "N4": {
        "name": "sysctl drop-in 合并与冲突日志",
        "description": "按目录与文件名排序合并 sysctl .conf，后写覆盖先写并记录冲突获胜源；支持 glob 排除表，仅只读诊断不修改 /etc/sysctl.d。",
        "source": "tuned 7e72aef plugins/plugin_sysctl.py:118-180 _apply_system_sysctl (GPL-2.0, 仅范式)",
    },
    "N5": {
        "name": "分级回滚",
        "description": "ROLLBACK_NONE/SOFT/FULL 三级：none 不还原，soft 仅还原文件备份不执行系统级命令，full 走完整 trait 回滚；auto 按清单是否含系统级命令判定。",
        "source": "tuned 7e72aef daemon/daemon.py:265-285 + consts.py:99-101 ROLLBACK (GPL-2.0, 仅范式)",
    },
    "N6": {
        "name": "双轨阈值取严与除零保护",
        "description": "百分比轨与绝对值轨统一换算 KiB 后取 min（更严格者）；总量为 0 时除零保护 fail-closed，不写死推荐百分比。",
        "source": "earlyoom 0a5559d main.c:370-393 双轨阈值取 min (MIT, 仅范式)",
    },
    "N7": {
        "name": "受害者复合判据与边界态",
        "description": "按 VmRSSkiB 与 oom_score 复合排序，显式排除内核线程，rss=0 僵尸主线程边界态回退 oom_score；本工具不引入常驻 killer，仅作判据审查。",
        "source": "earlyoom 0a5559d kill.c:412-522 is_larger 复合判据 (MIT, 仅范式)",
    },
    "N8": {
        "name": "zram 压缩比合理性告警",
        "description": "校验 disksize/MemTotal 是否超过经验上限 32，超限提示「单位可能错误」并拒绝写入，叠加 A7 容量夹逼形成双护栏。",
        "source": "zram-generator 7855941 src/config.rs:148-156 ratio>32 (MIT, 仅范式)",
    },
    "N9": {
        "name": "压缩算法链结构化表达",
        "description": "结构化表达主压缩与二次重压缩算法链并只读探测 /sys/block/zram0/comp_algorithm，不虚构二次压缩链。",
        "source": "zram-generator 7855941 src/config.rs:214-235 Algorithms (MIT, 仅范式)",
    },
    "N10": {
        "name": "逐项错误计数汇总",
        "description": "以 ErrorCounter 累计逐项成功/失败与错误明细，不以单一布尔判定整体成功，附 error_details 供审计。",
        "source": "BleachBit 61c139c CLI.py:106-124 total_errors (GPL-3.0, 仅范式)",
    },
    "N11": {
        "name": "中断信号捕获与信号表恢复",
        "description": "将 SIGTERM/SIGHUP/SIGINT 转为 KeyboardInterrupt 并在 finally 恢复原信号处理器，跳过 SIG_IGN，保证中断不半途留痕。",
        "source": "BleachBit 61c139c CLI.py:39-58 _interrupt_on_termination (GPL-3.0, 仅范式)",
    },
    "N12": {
        "name": "verify 漂移归因增强",
        "description": "在漂移条目附当前值、期望值、台账目标文件属主/mtime 与人工核对建议；诚实声明无 CAP_BPF 权限、未采集 PID/命令行，不虚构归因。",
        "source": "bpftune d5d9f60 src/sysctl_tuner.c:106-114 pid2cmd (GPL-2.0, 仅范式)",
    },
    "N13": {
        "name": "路径前缀白名单",
        "description": "realpath 消解后须位于允许基目录内，拒绝相对路径与 .. 逃逸，防止配置诱导的路径穿越。",
        "source": "tuned 7e72aef plugins/base.py:217-234 _safe_script_path (GPL-2.0, 仅范式)",
    },
    "N14": {
        "name": "sysfs glob 前缀校验",
        "description": "glob 展开后逐项校验 ^/sys/ 前缀并拒绝符号链接越界，挂接于 write_sysfs 写前守卫。",
        "source": "tuned 7e72aef plugins/plugin_sysfs.py:52-60,77-78 _check_sysfs (GPL-2.0, 仅范式)",
    },
    "N15": {
        "name": "可信文件路径校验",
        "description": "逐级校验绝对路径无 ./..、root 属主、禁组/其他写、无 POSIX ACL、无硬链接并以 O_NOFOLLOW 打开，拒绝非可信来源文件。",
        "source": "bpftune d5d9f60 src/libbpftune.c:828-956 trusted_plugin_path (GPL-2.0, 仅范式)",
    },
    "N16": {
        "name": "挂载点规范化与全局急停",
        "description": "规范化绝对路径并拒 .. 段；解析 systemd.zram 末参生效的全局急停开关，支持 KYLIN_OPT_ROOT 沙盒根离线演练。",
        "source": "zram-generator 7855941 src/config.rs:436-448,581-614 verify_mount_point (MIT, 仅范式)",
    },
    "N17": {
        "name": "提权子进程环境净化",
        "description": "剥离 LD_*/PYTHONPATH/BASH_ENV 等危险变量，PATH 仅保留属主与权限可信的标准目录，直击桌面提权 env 劫持风险。",
        "source": "BleachBit 61c139c bleachbit/General.py:107-156 提权环境净化 (GPL-3.0, 仅范式)",
    },
    "N18": {
        "name": "路径锚定防 TOCTOU 与硬禁区",
        "description": "以 O_DIRECTORY|O_NOFOLLOW 打开父目录 fd 锚定子项校验，防符号链接替换；/、/proc、/sys、/run 为硬禁区。",
        "source": "BleachBit 61c139c bleachbit/FileUtilities.py:662-1021 路径锚定 (GPL-3.0, 仅范式)",
    },
    "N19": {
        "name": "规则来源信任分级",
        "description": "拒绝全局可写规则、含内部子集 DTD 或 process 动作的规则，同 ID 先到先得，防规则注入与提权执行。",
        "source": "BleachBit 61c139c bleachbit/CleanerML.py:40-44,314-331 规则信任分级 (GPL-3.0, 仅范式)",
    },
    "N20": {
        "name": "排除项 fail-closed",
        "description": "apply all --except 禁通配符，任一排除项非法即整块拒绝，防「排除失效导致过度优化」；未打标时该能力返回退出码 3。",
        "source": "BleachBit 61c139c bleachbit/CLI.py:217-251 --except fail-closed (GPL-3.0, 仅范式)",
    },
    "N21": {
        "name": "三方文件签名校验",
        "description": "读前 fstat、读后 fstat、最终 stat 的 (dev,ino,size,mtime_ns) 三方一致才采纳 JSON，拒绝读期间并发修改的半写配置。",
        "source": "auto-cpufreq ae94279 config/config.py:97-141 三方 fstat/stat 校验 (GPL-3.0, 仅范式)",
    },
    "N22": {
        "name": "状态原子落盘",
        "description": "临时文件 + fsync + os.replace 原子替换，保留属主权限、拒绝符号链接与硬链接目标，损坏的 JSON 配置改名 .bad 保留。",
        "source": "BleachBit 61c139c bleachbit/Options.py:278-348 原子落盘 (GPL-3.0, 仅范式)",
    },
    "N23": {
        "name": "强类型配置规格表",
        "description": "按 bool/int/float/str 规格强类型解析配置，非法值记录错误并 fail-closed，而非静默降级。",
        "source": "tuned 7e72aef utils/global_config.py:20-62 强类型配置规格 (GPL-2.0, 仅范式)",
    },
    "N24": {
        "name": "配置读错阻塞执行",
        "description": "配置读取失败置 read_error 阻塞执行，须显式 reset/仅本次放行/取消，绝不静默重置默认配置后继续。",
        "source": "BleachBit 61c139c bleachbit/Options.py:854-860 配置读错 fail-closed (GPL-3.0, 仅范式)",
    },
    "N25": {
        "name": "双文件状态持久化",
        "description": "active_profile 与 profile_mode 双文件持久化，读取时严格枚举 auto/manual 校验，区分自动推荐与用户手选。",
        "source": "tuned 7e72aef utils/commands.py:484-525 active_profile 双文件 (GPL-2.0, 仅范式)",
    },
    "N26": {
        "name": "逆序回滚",
        "description": "回滚命令 reversed 逆序执行，设备级（含 /dev/）优先于全局级，保证依赖顺序下的可逆性。",
        "source": "tuned 7e72aef plugins/base.py:621-648 逆序回滚 (GPL-2.0, 仅范式)",
    },
    "N27": {
        "name": "失败必回退旧档",
        "description": "apply 失败且已创建备份时自动触发还原旧档，避免系统停留在半配置态；回退结果附于 n27_fallback 字段。",
        "source": "tuned 7e72aef daemon/controller.py:189-214 失败回退旧档 (GPL-2.0, 仅范式)",
    },
    "N28": {
        "name": "基线捕获与可选能力",
        "description": "启动时读取全部可调项存 initial_values 基线并校读回个数；必选键缺失拒绝，可选键缺失跳过（不扩大到三闸门必选项）。",
        "source": "bpftune d5d9f60 src/libbpftune.c:1522-1579 initial_values 基线 (GPL-2.0, 仅范式)",
    },
    "N29": {
        "name": "log_only 回滚命令展示",
        "description": "仅生成可手工执行的回滚命令文本供审核，不自动执行，避免与管理员手改冲突。",
        "source": "bpftune d5d9f60 src/libbpftune.c:974-1035 rollback + log_only (GPL-2.0, 仅范式)",
    },
    "N30": {
        "name": "安装器快照与失败回滚（已丢弃）",
        "description": "原借鉴安装器先快照公共文件、失败即回滚上一代；因常驻/安装态模型与一次性 CLI 不符，且核心子集已由 N27 覆盖，第三档判定丢弃。",
        "source": "auto-cpufreq ae94279 core.py:423-451 快照+失败回滚 (GPL-3.0, 仅范式)",
    },
    "N31": {
        "name": "写前同值跳过与 errno 白名单",
        "description": "写入前比对内容，一致则跳过无谓写以减少 mtime 抖动；支持 errno 白名单精细容错。",
        "source": "tuned 7e72aef utils/commands.py:93-132 ignore_same 写前去重 (GPL-2.0, 仅范式)",
    },
    "N32": {
        "name": "候选降级链",
        "description": "从 | 分隔候选链中读取硬件 available 列表并选首个支持值，适配多 CPU/固件，避免硬编码失败。",
        "source": "tuned 7e72aef plugins/plugin_cpu.py:536-563 候选降级链 (GPL-2.0, 仅范式)",
    },
    "N33": {
        "name": "写入顺序与上下限预检",
        "description": "预检 min≤max、按硬件上下限夹逼、能力未知时仅允许无写 no-op，固定「先 max 后 min」写入顺序。",
        "source": "auto-cpufreq ae94279 core.py:608-653 写入顺序与上下限预检 (GPL-3.0, 仅范式)",
    },
    "N34": {
        "name": "读写配对自检",
        "description": "自检每个调优项的 apply/verify（set/get）是否成对，缺失即报错，确保新增项无法漏实现读写对。",
        "source": "tuned 7e72aef plugins/base.py:389-430 get/set 配对自检 (GPL-2.0, 仅范式)",
    },
    "N35": {
        "name": "正负通配默认拒绝",
        "description": "命中任一正规则且不命中任一负规则才匹配（无正规则隐含 *），默认拒绝、排除优先，与 fail-closed 同构。",
        "source": "tuned 7e72aef hardware/device_matcher.py:14-42 正负通配默认拒绝 (GPL-2.0, 仅范式)",
    },
    "N36": {
        "name": "三条件筛选与分层合并",
        "description": "enabled + cpuinfo_regex + uname_regex 三条件筛选并按 priority 排序；多档分层按 replace/prepend/drop 合并。",
        "source": "tuned 7e72aef units/manager.py:63-117 三条件筛选+分层合并 (GPL-2.0, 仅范式)",
    },
    "N37": {
        "name": "多 policy 一致性聚合",
        "description": "逐 policy 聚合为集合：一致返单值、分歧标 mixed、任一读失败返 None，避免异构 CPU 误判生效。",
        "source": "auto-cpufreq ae94279 core.py:512-526 mixed 一致性语义 (GPL-3.0, 仅范式)",
    },
    "N38": {
        "name": "四态只读预检",
        "description": "基于单一快照纯函数评估 CHANGE/NO_CHANGE/UNAVAILABLE/INDETERMINATE，未知量返 INDETERMINATE 不臆造读数。",
        "source": "auto-cpufreq ae94279 modules/report_recommendations.py:11-35 四态预检 (GPL-3.0, 仅范式)",
    },
    "N39": {
        "name": "不可读≠空集合快照",
        "description": "将读失败的 sysfs 节点记入 unreadable 并跳过，快照区分「不可读」与「空集合」，避免误判无能力。",
        "source": "auto-cpufreq ae94279 modules/platform_profile.py:119-132 不可读≠空集合 (GPL-3.0, 仅范式)",
    },
    "N40": {
        "name": "启动 dry-run 探测链",
        "description": "启动先逐项 dry-run 跑通探测链，权限或探测失败项降级禁用而非致命中断，外部脚本须绝对路径可执行。",
        "source": "earlyoom 0a5559d main.c:70-103,433 startup_selftests (MIT, 仅范式)",
    },
    "N41": {
        "name": "严格阈值解析",
        "description": "解析 term 或 term:kill，拒 NaN/Inf/尾字符/越界，单值自动 kill=term/2，term<kill 抬平，term=kill=0 拒绝。",
        "source": "earlyoom 0a5559d msg.c:137-223 parse_term_kill_tuple (MIT, 仅范式)",
    },
    "N42": {
        "name": "/proc/meminfo 口径兜底",
        "description": "MemAvailable 缺失时用 MemFree+Cached+Buffers−Shmem 估算，SwapFree 负值归零，UserMemTotal 兜底 tmpfs 膨胀场景。",
        "source": "earlyoom 0a5559d meminfo.c:53-61,96-126 parse_meminfo (MIT, 仅范式)",
    },
    "N43": {
        "name": "写前二次采样复核与健壮解析",
        "description": "动作前二次采样与初值一致才执行；以最后 ')' 切分 proc pid stat 避免 comm 含空格错位，修补截断 UTF-8。",
        "source": "earlyoom 0a5559d main.c:561-575 poll_loop 二次采样复核 (MIT, 仅范式)",
    },
    "N44": {
        "name": "探测与执行分离",
        "description": "逐级只读探测支持级别并报告，探测低于阈值即拒绝启动，不执行任何写入。",
        "source": "bpftune d5d9f60 src/bpftune.c:283-304 探测与执行分离 (GPL-2.0, 仅范式)",
    },
    "N45": {
        "name": "在线相关负反馈与滞回步进",
        "description": "在线 Pearson 相关（≥10 样本、阈值 0.75）驱动负反馈纠偏，学习率指数步进＋滞回死区，证据门控与容量双向钳制。",
        "source": "bpftune d5d9f60 include/bpftune/corr.h:21-115 在线相关负反馈 (GPL-2.0, 仅范式)",
    },
    "N46": {
        "name": "进程存活闸门",
        "description": "只读扫描 /proc/*/comm，服务中断类项执行前若目标应用仍在运行则拒绝并提示先停服务，避免与运行态冲突。",
        "source": "BleachBit 61c139c bleachbit/Worker.py:232-238 进程存活闸门 (GPL-3.0, 仅范式)",
    },
    "N47": {
        "name": "延迟操作四阶段排序",
        "description": "按常规→深扫→内存→空余空间四阶段排序延迟操作，高影响项后置便于前置中止。",
        "source": "BleachBit 61c139c bleachbit/Worker.py:36-37,348-356 延迟操作优先级 (GPL-3.0, 仅范式)",
    },
    "N48": {
        "name": "错误分类统计",
        "description": "按 ENOENT/EACCES/LOCKED 分类累计错误，非特权失败附加「需管理员权限」提示，区别于 N10 的成功/失败计数。",
        "source": "BleachBit 61c139c bleachbit/Worker.py:151-180 错误分类统计 (GPL-3.0, 仅范式)",
    },
    "N49": {
        "name": "风险分级与受保护路径",
        "description": "高风险项默认非专家模式拒绝，受保护路径（/etc/fstab、/etc/sudoers、/boot 等）须专家确认且 SHA256 记忆匹配方可放行。",
        "source": "BleachBit 61c139c bleachbit/CleanerML.py:279-283 + ProtectedPath.py:55-231 风险分级与受保护路径 (GPL-3.0, 仅范式)",
    },
    "N50": {
        "name": "互斥命令计数与危险确认",
        "description": "互斥参数同时指定即报错退出（输出纯 JSON），危险开关默认焦点取消，须显式确认。",
        "source": "BleachBit 61c139c bleachbit/GuiBasic.py:186-238 危险操作二次确认 (GPL-3.0, 仅范式)",
    },
    "N51": {
        "name": "/proc fd 识别使用中文件（已丢弃）",
        "description": "原借鉴通过 /proc/*/fd 与 maps 识别被打开或 mmap 的文件；本工具无清理功能，无落地场景，第三档判定丢弃。",
        "source": "BleachBit 61c139c bleachbit/FileUtilities.py:131-150 /proc fd 识别 (GPL-3.0, 仅范式)",
    },
    "N52": {
        "name": "XDG 桌面校验与改后对照",
        "description": "正面范式：XDG 桌面入口须位于 $HOME 允许目录，并提供改后只读前后百分比对照；提权链仍属反面禁用。",
        "source": "kylin-perf-optimizer e8e3727 install-desktop.sh:16-21 + optimize-kylin.sh:110-113 正面校验 (MIT, 仅范式)",
    },
    "N53": {
        "name": "白名单函数展开与条件包含",
        "description": "${f:name:arg} 仅允许白名单纯标准库函数展开（禁 eval），`-` 前缀条件包含，basename 防目录跳出。",
        "source": "tuned 7e72aef profiles/functions/parser.py:40-86 白名单函数展开 (GPL-2.0, 仅范式)",
    },
    "N54": {
        "name": "/run 锁目录校验与原子发布",
        "description": "校验 /run 非符号链接且属主 root，临时文件 + os.link + os.replace 实现 ln -T 语义的原子发布。",
        "source": "auto-cpufreq ae94279 auto-cpufreq-installer:171-197 flock 原子发布 (GPL-3.0, 仅范式)",
    },
    "N55": {
        "name": "自适应采样与去重（已丢弃）",
        "description": "原借鉴按事件密度自适应采样率与 25ms 去重；本工具一次性执行无事件流与事件风暴风险，第三档判定丢弃。",
        "source": "bpftune d5d9f60 include/bpftune/bpftune.bpf.h:303-324 自适应采样与去重 (GPL-2.0, 仅范式)",
    },
    "N56": {
        "name": "loopback 只读查询与低内存切换（已丢弃）",
        "description": "原借鉴 loopback 只读查询服务与低内存成对可逆切换；需常驻进程且恢复逻辑与管理员手改让位冲突，第三档判定丢弃。",
        "source": "bpftune d5d9f60 src/libbpftune.c:2279-2305 loopback 只读查询 (GPL-2.0, 仅范式)",
    },
}


def full_catalog() -> dict[str, Any]:
    """返回全部 A1–A10 与 N1–N56 的名称、解释与来源依据"""
    return {
        "items": {k: dict(v) for k, v in A_META.items()},
        "safeguards": {k: dict(v) for k, v in N_META.items()},
    }
