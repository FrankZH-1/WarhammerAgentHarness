# 当前工程基线

2026-11-30。本地最高规则与回放版本为 **v13**。常规 `match` 默认规则仍是 **v9**，`abilities compile` 默认 **v10**。`phase5d.py` 是 v12 验收驱动，v13 在常规对局中由 `--rules 13` 显式启用。开工权限和跨模块决策见总索引及主线台账。[项目总索引](INDEX.md) · [主线台账](specs/engineering_playbook.md#main-ledger) · [工程交接回执](feedback/engineering_handover_2026-11-28.md)

## 规则与回放版本

| 回放头版本 | `ruleset` | 规则或数据基线 | 本地样本 |
| --- | --- | --- | ---: |
| v1 | 无此字段 | 单次移动、射击、反应和目标结算演示。现行 `demo` 写 v1。 | 1 |
| v2 | `arena-short-match` | 红蓝各一玩家回合。现行 `match --short` 写 v2。 | 7 |
| v3 | `arena-battle` | 早期五轮战斗及阶段状态机。 | 3 |
| v4 | `arena-squad-battle` | 逐模小队与军表框架。 | 3 |
| v5 | `arena-ability-battle` | 能力包、魔法及裁判接口。 | 3 |
| v6 | `arena-formation-battle` | 逐模排阵、路线及伤亡选择。 | 2 |
| v7 | `aos4-2026-11-movement` | AoS 移动、连贯性、接战和冲锋。 | 2 |
| v8 | `aos4-2026-11-combat` | 核心战斗、通用指令、视线和战技。 | 10 |
| v9 | `aos4-2026-11-advanced` | 分火、高阶反应、预备队与 Power Through。 | 1 |
| v10 | `aos4-2026-11-season` | 原创赛季三图四卡、双回合规则、配置摘要。 | 3 |
| v11 | `aos4-2026-11-warscrolls` | 战卷能力、祈祷、逐模重设、治疗。 | 1 |
| v12 | `aos4-2026-11-formations-terrain` | 战团、派系地形、替换单位、强类型规则原语及显式伤害续接。 | 1 |
| v13 | `aos4-2026-11-matchplay-foundation` | 随机攻击次数锁存、暴击选择、分分量 Ward、官方部署预检、Aqshy 五图六卡与专项规则修补。 | 11 |

v3–v7 为现行 CLI 的存量读取版本。v8–v13 可由 `match --rules N` 新建，默认五轮。v10–v13 校验 `config_sha256`，v12／v13 额外校验审核能力包及初始派系地形。回放按既有命令和事件折叠，含已落盘的骰值和落点。[回放头与读取器](../arena/replay.py) · [历史阶段记录](history/README-phases-archive.md) · [v13 回执](feedback/v13_engineering_baseline.md)

## 模块职责

| 领域 | 入口与职责 |
| --- | --- |
| CLI 和场景 | [`__main__.py`](../arena/__main__.py) 分派子命令，[`match_cli.py`](../arena/match_cli.py) 负责配置、选手和统计，[`demo.py`](../arena/demo.py) 构造场景与导入对局。 |
| 权威状态和事件 | [`model.py`](../arena/model.py) 定义状态、命令、事件和窗口，[`engine.py`](../arena/engine.py) 校验提交及应用事件，[`battle.py`](../arena/battle.py) 分派规则，[`live.py`](../arena/live.py) 驱动选手与正式对局。 |
| 移动与排阵 | [`geometry.py`](../arena/geometry.py)、[`formation.py`](../arena/formation.py)、[`formation_solver.py`](../arena/formation_solver.py)、[`squadplay.py`](../arena/squadplay.py)、[`movement_v13.py`](../arena/movement_v13.py) 负责底盘、逐模路线、顺序占位、连贯、接战和移动排阵。[`move_preview.py`](../arena/move_preview.py) 提供候选预览及修复。 |
| 战斗与魔法 | [`combat_v8.py`](../arena/combat_v8.py)、[`attack_v8.py`](../arena/attack_v8.py)、[`attack_math.py`](../arena/attack_math.py)、[`advanced_v9.py`](../arena/advanced_v9.py) 负责战斗、共享有效档案及预测、高阶反应和分火。另有 `magic.py`、`dice.py`、`casualties.py` 专管魔法骰、随机档案及拔模。 |
| 战卷及派系地形 | [`warscroll_v11.py`](../arena/warscroll_v11.py)、[`primitives_v12.py`](../arena/primitives_v12.py)、[`damage_v12.py`](../arena/damage_v12.py)、[`terrain_v12.py`](../arena/terrain_v12.py)、`terrain_geometry.py`、`terrain_transit.py`、[`rules_v13.py`](../arena/rules_v13.py) 负责战卷、规则原语、伤害续接、派系地形及旧载荷兼容。 |
| 军表和部署 | [`roster.py`](../arena/roster.py)、[`new_recruit.py`](../arena/new_recruit.py)、[`deployment_v13.py`](../arena/deployment_v13.py)、[`preflight.py`](../arena/preflight.py)、`judge.py` 负责原生／New Recruit 军表、部署和门禁、能力编译。夹具位于 [`arena/fixtures/`](../arena/fixtures/)。 |
| 赛季与计分 | [`season_v10.py`](../arena/season_v10.py)、[`aqshy.py`](../arena/aqshy.py)、`aqshy_registry.py`、`aqshy_official.py`、`aqshy_cards.py`、`obscuring.py` 负责赛季地图、战术卡、Aqshy 窗口、遮蔽及计分。 |
| AI 和观测 | [`agent.py`](../arena/agent.py)、[`tool_agent.py`](../arena/tool_agent.py)、`prompt.py`、[`tactics.py`](../arena/tactics.py)、`search_budget.py` 负责模型调用、提示和只读战术工具。通信与回放由 [`replay.py`](../arena/replay.py)、`spectator.py`、[`tts/`](../arena/tts/) 处理，`render.py`、`visuals.py`、`i18n.py` 负责图像及中文呈现。 |
| 验收驱动 | `phase5a.py`–`phase5d.py`、`phase5e2b1.py`、`benchmark_3c3.py`、`benchmark_phase4.py`、`phase4_puzzles.py`、`scale_3c3.py` 保存专项复现入口。 |

## BrainAgent B1 离线底座

B1 已通过 PM 独立审计并签字结项（`0a771b8`）。交付包括估值旁表和静态对位、权威引擎校验的离线候选、v13 可解释评分及独立探针。移动候选复验 23/23，攻击候选 7/7，固定有解例 7/7。全 25 次移动采样的偏移口径均值 0.014″，33 模热评分 P95 为 0.202 ms。运行 `.venv/bin/python -m arena.brain.probe` 可获取报告。[B1 工程回执](feedback/brain_b1_feedback.md)

## BrainAgent B2a 确定性选手

插件式 `pure-search` 已通过 PM 独立验收（工程提交 `d24d5d5`）。新增 `--red/--blue brain`、`--brain-profile pure-search`，对局按原协议落盘并增写 `brain_metrics`。定向 38 个选手窗、2 个裁判窗通过。官方 Aqshy 三图互换共六场打满并逐份复原，零实盘拒绝、崩溃、重试、兜底或外部 API。Brain 胜 4 负 2，场均净 VP +5.33。[B2a 工程回执](feedback/brain_b2a_feedback.md) · [B2a 独立验收](handoffs/brain-b2a-acceptance.md)

## BrainAgent B2b 有界搜索

`pure-search` 默认启用有界束搜索、冲锋双分支及交替近战推演。原编译器由 `BrainPlayer(search=False)` 保留，供同种子对照。完整移动菜单之外的合作式搜索预算为每窗 350 ms。B2b `5a23d56` 已通过 PM 独立验收。PM 复跑原版残局 8/8、12/12 场打满五轮并无损复原，对 `script` 5 胜 1 负、场均净 VP +20.50，对 B2a 2 胜 4 负、场均净 VP −8.50。[B2b 工程回执](feedback/brain_b2b_feedback.md) · [B2b 独立验收](handoffs/brain-b2b-acceptance.md)

## BrainAgent B3a L2 作战参谋

新增冻结的 `PhasePlan`、意图 ID 验证、峰时最坏情况两级账本、L2 协议适配和计划追踪。`fast` 与 `competitive` 可用注入 transport 验收，`pure-search` 仍为默认入口。B3a `fa4532a` 已通过 PM 独立验收。五轮 v13 Mock 实盘无损复原，21 次 Mock L2、零实盘非法、兜底、真实联网与付费调用。[B3a 工程回执](feedback/brain_b3a_feedback.md) · [B3a 独立验收](handoffs/brain-b3a-acceptance.md)

## BrainAgent B3b 真实 Flash 实测

纯文本、Thinking low/high 和 Thinking + PNG 最终在固定移动和射击窗均取得合法计划。择用 600 token 纯文本配置跑官方三图。旧 `tool-ai` 完赛 2/6，四局中止后补跑 B2b 6/6。八份完赛回放均无损复原，Brain 侧零非法、崩溃与兜底。对 B2b 四胜两负、场均净 VP −0.83。费用明细与 29 条双单位激活证据已归档，待 PM 独立验收。[B3b 工程回执](feedback/brain_b3b_feedback.md)

## 已复验

- 全量自动化测试 **397/397 通过**，含既有 390 项和 B3b 新增 7 项，耗时 69.075 秒。常规单测保持离线。
- 本地 v1–v13 **48/48 份 JSONL 复原通过**，施工前后的原件 SHA-256、适用配置摘要和复原终局指纹均一致。其中 5 份是 Git 内测试夹具，43 份是本机 `output/` 的历史产物。新检出需保留或另行复制该目录才能复验全部 48 份。
- 据专项回执，五场 2000 分对局共 7,035 条事件，终验双审计 `0 findings / 0 bugs / 0 obscuring exposures`。本次复原日志，专项重跑及审计结果沿用回执。[v13 修补回执](feedback/stress_2000pt_bugfix_feedback.md) · [专项终验](specs/stress_2000pt_dossier.md)

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe --replay-before output/brain_b1/replay-before.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.accept_b2b --root output/brain_b2b --jobs 3
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python - <<'PY'
from pathlib import Path
from arena.replay import restore

paths = [p for root in ("tests", "output") for p in sorted(Path(root).rglob("*.jsonl"))
         if p.name != "brain_trace.jsonl"]
for path in paths:
    restore(path)
print(f"{len(paths)} replays OK")
PY
```

## 已知未决事项

- **TTS 实机。** 3C3 有 33 模五轮和 120 模实机播通记录。v13 M2 实机只核实开局校准与暂停态，完整五轮实机播放待复核。1,694 步干跑与 TCP 环回有独立证据，20 种 Aqshy 事件仍缺专属中文字幕。专项排期暂缓。[工程回执](feedback/engineering_handover_2026-11-28.md)
- **数据覆盖。** 2000 分实际输入为 New Recruit 格式夹具，官方网页原始导出兼容还需取证。Aqshy 已落地五张详图，其余七图进入 Phase 6A-M，特殊战卷和其余战团仍按 Phase 6 分片。[专项总案](specs/stress_2000pt_dossier.md) · [Phase 6 路线](specs/phase6_architecture.md#phase6-roadmap)
- **底座与性能。** v14、目录、补丁和独立审计器已冻结待开工。v13 的递归配置投影仍需冻结。M5 移动菜单优化后的端到端收益待实测。[工程交接回执](feedback/engineering_handover_2026-11-28.md) · [Phase 6 评估](feedback/p6_eval_1_answer.md)
- **AI 的验证口径。** Phase 4 最终补丁的同版双向付费镜像待复验。B3b 留存 v13 旧 `tool-ai` 实测中止与离线复现，付费 `ai` 路径仍待专项验证。BrainAgent B3b 待 PM 独立验收。[工程交接回执](feedback/engineering_handover_2026-11-28.md) · [B3b 工程回执](feedback/brain_b3b_feedback.md)
