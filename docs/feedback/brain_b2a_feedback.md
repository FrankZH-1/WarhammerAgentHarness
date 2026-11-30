# BrainAgent B2a 工程回执

2026-11-30。按 PRD v1.4 冻结开工单交付插件式 `pure-search` 确定性选手。施工基线为 `a9d8ff0`，B1 的 PM 独立签字为 `0a771b8`。[B2a 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b2a-freeze-order) · [B1 独立验收](../handoffs/brain-b1-acceptance.md)

## 交付与运行边界

| 文件 | 内容 |
| --- | --- |
| [compiler.py](../../arena/brain/compiler.py) | 按规则修订、窗口名、可用动作种类及决策方路由。用固定数量的 B1 几何候选、共享伤害概率和单窗评分。候选先过隔离引擎，使用独立随机源及无副作用持久化回调。 |
| [player.py](../../arena/brain/player.py) | 实现既有 `Player`、`max_attempts`、`record_fallback` 和 `record_accepted` 协议，记录五种策略及分项耗时。对空菜单、裁判、未知窗口和重试耗尽给出明确错误。 |
| [match_cli.py](../../arena/match_cli.py) | 新增 `--red/--blue brain` 和 `--brain-profile pure-search`，短局拒绝该模式。仅含 Brain 的对局增写 `brain_metrics`。默认规则 9、默认双方 script 及旧 AI 参数继续适用。 |
| [accept_b2a.py](../../arena/brain/accept_b2a.py) · [test_brain_b2a.py](../../tests/test_brain_b2a.py) | 独立验收六场、逐模质心验证及 38+2 定向窗测试。从真实 CLI 分派运行对局，验收桩只记录菜单耗时和双方提交拒绝。 |
| [probe.py](../../arena/brain/probe.py) | 历史清单排除 `output/brain_b*`，避免 Brain 新对局进入 48 份存量回放。B2a 生成回放在本轮另行验证。 |

优先权区分初始化、掷骰和先手选择。双方共享 `end_turn` 路由，决策方来自引擎。锁骰声明保留 `attack_id` 与槽位库存，Covering Fire 可在反应流内结算随机攻击。拔模候选以权威结果后的控点、连贯性损失和剩余兵力评分。伤害池保留 v12+ 的 ID、所有者和续接。血染海岸 `rally_spend` 可同时出现合法的 Emberstone 缓存动作，缓存后仍继续集结分配。

含 Brain 的常规对局由 `brain_metrics` 分列路由、候选、评分、权威试投和选手总时长。正式 `run_match` 在调用选手前生成完整菜单，直接 CLI 的 `menu_ms` 保留为空。六场验收报告用外部计时桩另记菜单耗时。拒绝的试探候选与实盘非法提交分开计数。B2a 用固定候选边界，束搜索、跨窗推演和费用模型属于后续切片。

## 验收命令

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json \
  --output output/brain_b2a/b1-regression.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.accept_b2a --jobs 3
.venv/bin/python -m arena match --help
```

六场矩阵从新的输出目录复跑时，用 `--root output/brain_b2a/independent` 与本轮产物并存。默认种子为 12。正式验收固定雷铸为红军、斯卡文为蓝军和同一战局配置，交换 Brain 与 Script 所控制的一方。

## 实跑结果

- **367/367 单测通过**，含既有 355 项和新增 12 项。38 个选手窗逐个通过 `choose_actions → BrainPlayer → play_window → Engine.submit`，两种裁判窗均拒绝选手代发。空菜单、陌生动作、错误决策方及两次拒绝后终止有定向覆盖。历史 `ai`／`tool-ai` 回归随全套单测通过。
- **48/48 历史回放一致**。B1 探针 `PASS`，原件 SHA-256、适用配置摘要和终局指纹无差异。
- **6/6 实盘完成五轮、十回合并复原一致**。实盘双方拒绝、崩溃、选手重试、兜底与保守降级均为 0。外部访问、Brain 模型调用与付费 API 调用为 0。B2a 目录内含开发复跑共 21 份回放，另逐份复原至五轮终局。被引擎拒绝的试探分支单列在 `rejected_trials`。
- 六场实盘的 Brain 共经历 **1,132 窗**，包括 **642 个 forced、490 个 strategy**，实盘覆盖 32 种。锁骰分配、手动伤亡、反噬、祈祷、弃骰及轮首布设由定向用例补齐。两个裁判窗口单独覆盖拒绝与委托标签。
- `arena match --help` 展示 Brain 选项。参数解析及默认 v9 实跑确认双方 script、规则 9 默认。旧对局的 `metrics.json` 保持原结构。TTS Lua/HUD 的完整 SHA-256 与冻结基线相同，核心及 PM 文件无差异。

### 官方 Aqshy 三图配对

| 地图 | Brain 方 | 红 : 蓝 VP | Brain 净 VP | 结果 | 事件 | 菜单 P95 ms | 选手 P95 ms |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |
| Into the Fire | 红 | 33 : 36 | −3 | 负 | 695 | 185.94 | 90.27 |
| Into the Fire | 蓝 | 33 : 35 | +2 | 胜 | 604 | 286.22 | 199.88 |
| Bloodstained Coasts | 红 | 32 : 22 | +10 | 胜 | 653 | 152.44 | 112.56 |
| Bloodstained Coasts | 蓝 | 14 : 36 | +22 | 胜 | 731 | 390.60 | 230.62 |
| Avalanche of Ash | 红 | 20 : 50 | −30 | 负 | 768 | 92.35 | 114.61 |
| Avalanche of Ash | 蓝 | 6 : 37 | +31 | 胜 | 537 | 57.52 | 98.25 |

固定三对共 **4 胜、2 负、0 平**，胜率 **66.7%**，Brain 场均净胜 **+5.33 VP**。每场菜单和选手 P95 按 Brain 方窗口分别统计，来自 3 个并行验收进程。单次计时的其余分项与按窗指标见原报告。这六场只用于冻结验收，胜率为该矩阵的观测值。

### 双 380 真实多模快照

每组包括一次原回放中的合法落点作为对照和七个 B1 采样点。取各单位首次实盘移动前的提交边界，重新提交所有输出候选，直接从权威 `Moved.model_positions` 重算质心。偏移按实际 `dist(anchor, landing)` 计算，原生场次也用实际值。无解、超时保留空偏移和失败原因。

| 单位 | 快照 | 输出合法／采样 | 输出合法率 | 分类 | 实际偏移均值／最大 |
| --- | --- | ---: | ---: | --- | --- |
| Liberators，5 模 | `1:1:move:39` | 3／8 | 100% | 原生 1、修复 2、超时 5 | 0.417″／0.750″ |
| Stormstrike Palladors，3 个椭圆底盘 | `1:1:move:35` | 3／8 | 100% | 原生 1、修复 2、无解 1、超时 4 | 0.250″／0.500″ |
| Clanrats，20 模 | `1:2:move:77` | 4／8 | 100% | 原生 4、超时 4 | 0.000″／0.000″ |

三组全部有自由采样候选通过。24 次尝试共 10 个输出全部合法，整体采样产出率为 41.7%。超时集中在拥挤实盘快照。其成因和时延已单独保留供 B2b 独立冻结。

本地验收产物沿用 `output/` 忽略规则。B2a 等待 PM 独立验收，后续切片按各自放行条件执行。[六场与多模报告](../../output/brain_b2a/report.json) · [全量单测](../../output/brain_b2a/unittest.log) · [B1 历史基线](../../output/brain_b2a/b1-regression.json) · [B2a 回放复核清单](../../output/brain_b2a/new-replay-restore.json)
