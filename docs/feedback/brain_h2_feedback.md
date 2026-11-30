# Phase H2 工程回执

以 `e0af7de` 为基线完成 H2。开工依据为 Tool-First v1.2 §3.2、§6 与 H2 冻结开工单，H1 接口依据为 `89d38d0` 及 PM 独立验收。待 PM 独立验收 H2。

## 交付

| 文件 | 内容 |
|---|---|
| [arena/brain/tools.py](../../arena/brain/tools.py) | 六个离线工具、严格入参、权威落位、测算与公开结果 |
| [arena/brain/session.py](../../arena/brain/session.py) | 注册工具，在一次会话锁内读取快照及指定提案，在权威试投和原子落盘后填入公开提案 ID |
| [tests/test_brain_tools.py](../../tests/test_brain_tools.py) | 定向战术、CLI 落子与过期查询、提案碰撞、微决策及可独立复跑的性能入口 |

`arena session tool <DIR> <TOOL_NAME> --args '<JSON>'` 可调用六个工具。响应顶部含 `window_id`、`state_version` 和 `proposal_ids`。公开结果里每个非空的 `proposal_id` 对应同一响应中实际落盘的 ID，可用 `arena session commit <DIR> --window-id <WID> --proposal-id <ID>` 提交。

- `intel_brief` 从会话军表读取估值及来源，对双方单位列出满编期望伤排名前二的对手，分别列射击与近战，并提供当前目标控制和动态地形摘要。
- `evaluate_strike` 区分移动距离包络和权威接战见证。传入普通移动提案时从其落位起算。成功分支折叠 `Moved` 与 `ChargeFinished`，并分别测算冲锋失败和接战成功后暴露。反冲预算按 2 CP 校验，掩护射击按 1 CP 和最近合法目标校验，叠加伤害时合计 CP。
- `design_screen` 先锁定降级落位，再在约 300 ms 协作期限内搜索严格落位。前后间距按逐模平面底盘边缘测量。屏护走廊粗筛依据选定轴线和底盘投影。防涌入标志基于指定敌方的 3″ 涌入与接战包络，和间距判据分别报告。
- `design_hold_or_stage` 返回最多三项权威落位，包含目标 OC 变化、全遮蔽、护卫、冲锋威胁上界及可选 9″ 平面面积。以友军为锚点时核查实际后置方向和最小间距。
- `simulate_double_turn_risk` 先按逐模最终足迹检查提案间相交，再输出对手下轮先动的原位与草案测算。分开报告失点与预计主分，最多选择一次合法 `All-out Defence`。对手按当前最强射击和有见证的直达冲锋测算，伤亡用代表值折叠。若任一分支计算截断，比较差值返回 `null`。测算范围不含穿行伤、完整走位或反应链。
- `evaluate_micro_and_cp` 提供近战激活 Minimax 与后续合法激活方、攻防反应命令净伤害、集结期望、撤退对比守点，以及有界候选中的最大期望伤分火和暴击选择。随机攻击先提交启攻窗，再提交锁骰分配窗。v9 分火有内部回归覆盖，会话入口使用 v13。

## 定向验收

| 场景 | 实测 |
|---|---|
| 7″ 冲锋 | 原始与见证阈值均为 7，成功率 58.33%，重投 82.64% |
| 冲锋词条 | 接战条件期望伤 4.630，同一落位去除冲锋词条为 2.315 |
| 开阔火线 | 失败后下一敌方射击期望伤 5.787。成功后被接战射手的常规射击为 0，带 `Shoot in Combat` 的反例保留合法射击 |
| 反冲锋 | 独立反制单位在 2 CP 时有合法见证并产生正期望伤，1 CP 时反冲项为 0 |
| 屏护 | 前距 3.025″，后距 4.975″，防涌入判据为真。以公开提案 ID 经独立 CLI 进程提交，原生回放复原落点一致 |
| 双连动风险 | 代表局面预计战损从 8.198 降至 7.212，预计失点数差为 0，合法单次防御在原位测算可减少 1.157 期望伤 |
| 草案冲突与降级 | 两个各自合法的普通移动提案落点重叠时，命中双方逐模冲突且不计风险。拥挤走廊和注入超时均返回明确原因及已验证降级提案 |

工具读取和试投保持会话日志及私有游标的字节一致。CLI 正常及异常 JSON 检查覆盖私有字段、私有路径和试投骰流。

## 性能与复验

Apple M1，macOS 15.6.1，Python 3.12.1。33 模使用双 380 官方 Aqshy 回放，105 模使用 `output/phase5e2b1/acceptance/replay.jsonl`。每个工具取 20 次进程内测量的最近秩 P95，含参数校验、测算、提案复验和结果序列化。CLI 端到端 P95 取 5 次独立进程，含导入、会话恢复、提案落盘及 stdout。移动与微决策分别使用实盘移动与攻击声明前缀。

| 工具 | 33 模计算门槛 ms | 33 模计算 P95 ms | 33 模 CLI P95 ms | 105 模计算 P95 ms | 105 模 CLI P95 ms |
|---|---:|---:|---:|---:|---:|
| `intel_brief` | 50 | 7.73 | 391.62 | 4.91 | 366.25 |
| `evaluate_strike` | 120 | 87.44 | 471.00 | 90.06 | 442.38 |
| `design_screen` | 350 | 305.94 | 731.17 | 298.32 | 653.69 |
| `design_hold_or_stage` | 350 | 275.19 | 659.30 | 275.29 | 642.28 |
| `simulate_double_turn_risk` | 180 | 21.09 | 407.47 | 74.38 | 432.44 |
| `evaluate_micro_and_cp` | 180 | 3.98 | 522.93 | 3.82 | 388.72 |

| 分项 P95 ms | 33 模 | 105 模 |
|---|---:|---:|
| Python 模块启动与 CLI 帮助 | 329.61 | 336.80 |
| 移动前缀 `restore()` | 43.17 | 40.35 |
| 攻击前缀 `restore()` | 83.22 | 19.77 |

33 模六项计算全部过门槛。105 模用较短的诊断前缀，军表来源、几何复杂度和回放长度均可能影响耗时。每次恢复的前缀和窗口由性能入口固定。

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests

proof_dir=$(mktemp -d -t arena-h2-probe)
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json --output "$proof_dir/report.json"

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests .venv/bin/python -m test_brain_tools --benchmark
```

- 全量单测 431/431 通过，其中 H2 新增 16 项。
- B1 探针 `PASS`。历史回放清单 48/48，原件摘要、配置摘要及复原终局一致。
- Git 核验授权范围外差异为 0。外网请求及付费 DeepSeek 调用均为 0。
