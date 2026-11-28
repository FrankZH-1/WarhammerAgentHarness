# v13 基线 · 5E-2 代码 Agent 回执归档

归档客户端已完成回执的最终答复。批次状态及独立验收见[主线台账](../specs/engineering_playbook.md#main-ledger)。后续 v13 专项覆盖、修补和重跑见[修补回执](stress_2000pt_bugfix_feedback.md)与[实战总案](../specs/stress_2000pt_dossier.md)。

## 5E-2a · 随机攻击、军表及部署

客户端回执 `scratch/b5e2a_dev_result.json` · 轮次 `01a221a7-1476-76e3-9906-0afb53f3fa8c`

**Batch 5E-2a 的 v13 实现与离线复验已完成。** 随机攻击锁存、分火、混合底盘导入、整军部署和严格预检均已接通。**2000 分 New Recruit 原始导出验收仍待补件**。本地资料有完整军表清单，但只有两份 380 分原始 JSON。容量测试使用了按该清单逐项转录的官方档案数据。

#### 交付与文件

| 模块 | 新增或修改 |
|---|---|
| 随机攻击与分火 | `dice.py`、`model.py`、`engine.py`、`advanced_v9.py`、`attack_math.py`、`attack_v8.py`、`squadplay.py` |
| 决策与兼容 | `battle.py`、`live.py`、`prompt.py`、`tactics.py`、`replay.py`、`rules_v13.py`、`primitives_v12.py`、`season_v10.py` |
| 军表、部署与 CLI | `new_recruit.py`、`roster.py`、`demo.py`、`__main__.py`、`deployment_v13.py`、`preflight.py`、`base_sizes.json` |
| 测试与验收 | [20 项定向测试](../../tests/test_phase5e2a.py)、[部署夹具](../../tests/fixtures/phase5e2a)、[验收产物](../../output/phase5e2a/acceptance) |

随机攻击按武器槽锁存原骰和修正后次数，重提与断线恢复复用原骰。固定攻击保留一步声明，随机掩护射击在一次提交内完成锁存、扣 CP 和攻击声明。底盘目录扩至 **110 条档案（含变体）**。预检会阻塞尚未审核的特殊规则，包括 `Warp Lightning Cannon` 的直接致命伤与超载机制，以及 `Stormreach Portal` 的战卷效果。

#### 整军部署实测

SCE-1 与 SKV-1 均为 **2000 分**。按清单逐项计数，SKV-1 有 **112** 枚战斗模型，因此主样本为 **49 + 112 = 161 模**，另有两座派系地形。三份自动部署清单均通过同一手工验证入口复验。

| 部署场景 | 战斗模型 | 自动部署 | 手工复验 |
|---|---:|---:|---:|
| Into the Fire · L 形 · 双方 2000 分 | 161 | 620.3 ms | 104.8 ms |
| Into the Fire · L 形 · 160 mm Karazai | 125 | 464.1 ms | 94.8 ms |
| What’s Yours is Ours · 分裂领地 · 160 mm Krondys | 141 | 467.6 ms | 98.3 ms |

主样本的 `preflight` 摘要如下。`deployment.status` 表示几何验证结果，退出码 `1` 表示仍有正式对局阻塞项。双 380 分原始导出预检退出码为 `0`。

```json
{
  "ok": false,
  "battlepack": "aqshy-2026-27",
  "deployment": {"status": "ok", "mode": "automatic"},
  "issues": ["season_pending", "unsupported（部署清单缺少原始战卷导出）"]
}
```

[完整基准数据](../../output/phase5e2a/acceptance/summary.json) · [161 模部署清单](../../output/phase5e2a/acceptance/dossier-161/deployment.json) · [完整预检 JSON](../../output/phase5e2a/acceptance/dossier-161/auto.json)

#### 回归验收

- **295/295 项单测通过**，耗时 **10.879 秒**，含既有 TTS 回归。
- **37/37 份 v1–v12 历史回放通过**，原件 SHA-256 无变化。
- **2/2 份 v13 金样本通过**。[5E-1 基础五轮回放](../../tests/fixtures/matchplay-v13-base.jsonl)恢复至 521 个事件、VP 31:5。[随机攻击分火回放](../../tests/fixtures/matchplay-v13-random-split.jsonl)锁存 13 次攻击并复原两个目标的伤害结算。
- `arena match` 默认仍为 **v9**，v13 通过 **`--rules 13`** 显式启用。`arena.lua` 和 `hud.xml` 的 SHA-256 与开发前一致。**0 次外部联网或付费 API 调用。**

## 5E-2b1 · Aqshy 赛季核心

客户端回执 `scratch/b5e2b1_dev_result.json` · 轮次 `01a221c1-3375-78d2-816a-dc216c0ce31b`

**Batch 5E-2b1 已完成离线自验。** Aqshy 赛季核心已接入 v13。合成 **105 模**验收局跑完 **5 轮、10 回合、676 个事件**，用时 **149.877 秒**，回放与终局状态逐字段一致。

#### 已交付

- 版本化 Battlepack 快照与八块非派系地形的间距、尺寸校验。回放可脱离外部资料目录复原。
- 先手抢占与劣势方覆盖、Fury 和 Rage 生命周期、英雄阶段前的 Place of Power 窗口。脚本、终端和 ToolAgent 共用合法动作菜单。
- `Fight Through the Pain` 按 **Ward → Rage 减伤 → 生命截断 → 分伤**执行。定向测试验证了 Ward 后剩 8 点伤害、花 Rage 移除 4 点时，3 血目标依然阵亡。
- `Eruption of Fury` 关闭暴击，先结清敌方伤害，再直接分配不可 Ward 的反噬，随后回到原回合末窗口。
- 非粘性地形控制与 `ObjectiveRemoved` 活动目标视图。剩余 1 个或 0 个活动目标均通过控制结算测试，原始地图与历史记录保持完整。

#### 验收结果

| 项目 | 结果 |
|---|---|
| 全量单测 | **313/313 通过**，含 18 项新增测试，13.329 秒 |
| 历史回放 | **37/37** 份 v1–v12 逐份通过，原件 SHA-256 与基线一致 |
| v13 金样本 | **3/3** 通过。基础局和随机分火样本的文件 SHA-256、配置摘要及恢复终局维持基线 |
| 五轮实战触发 | Raising the Heat 1 次、Simmering Rage 5 次、Place of Power 11 次、Fight Through the Pain 15 次、Eruption of Fury 12 次 |
| 地形控制 | 结算 11 次，T1 在无人继续争夺后失去控制 |

[验收报告](../../output/phase5e2b1/acceptance/report.json) · [Battlepack 快照](../../output/phase5e2b1/acceptance/battlepack.json) · [Aqshy 金样本回放](../../tests/fixtures/matchplay-v13-aqshy-smoke.jsonl) · [预检报告](../../output/phase5e2b1/acceptance/preflight.json)

#### 文件与版本边界

- 新增 [aqshy.py](../../arena/aqshy.py)、[phase5e2b1.py](../../arena/phase5e2b1.py)、[test_aqshy.py](../../tests/test_aqshy.py) 和 Aqshy 回放及验收产物。
- 修改规则与结算模块 `model.py`、`rules_v13.py`、`engine.py`、`battle.py`、`advanced_v9.py`、`damage_v12.py`、`combat_v8.py`、`magic.py`、`warscroll_v11.py`、`season_v10.py`、`terrain_v12.py`，以及决策与入口模块 `live.py`、`prompt.py`、`tactics.py`、`match_cli.py`、`preflight.py`。

五张正式战局的 Twist、专属主分和六张官方战术卡仍待 **5E-2b2**。严格预检已实测返回 `season_pending` 和退出码 `1`。默认 `--rules` 仍为 **9**，`arena.lua` 与 `hud.xml` 的 SHA-256 均未变化。全程 **0 次外部联网或付费 API 调用**。

## 5E-2b2 · 五图六卡

客户端回执 `scratch/b5e2b2_dev_result.json` · 轮次 `01a221d5-25b7-7c02-9fb7-d6b8a4c016a7`

**Batch 5E-2b2 已完成离线自验。** v13 已接入五张正式 Aqshy 战局的 Twist 与主分、六张官方战术卡的全部 **18 个阶梯**、赛前 hideout／fugitive 选择，以及 Glorious Victory 判定。`arena match` 和 `arena preflight` 均可按战局 ID 选择正式配置，也支持读取离线快照。

双 380 分 New Recruit 原始军表在 **Into the Fire** 跑完五轮十回合，共 **664 个事件**。蓝方 **31:19 大胜**，完成一项 Smokescreen 战术。运行及回放复验共 **15.301 秒**，复原终局与实战状态逐字段一致。 [五轮验收报告](../../output/phase5e2b2/acceptance/official/official-report.json) · [第 4 份 v13 金样本](../../tests/fixtures/matchplay-v13-aqshy-official.jsonl)

#### 预检与部署

双 380 分原始导出在五张地图上均返回 **`ok: true`、退出码 `0`、零阻塞项**。五图各八块地形均通过间距校验。161 模配置在五图均完成自动部署，并用导出的位姿清单通过手工入口复验。

| 战局 | 161 模自动部署 | 手工复验 | 底座距敌方领地最小值 |
|---|---:|---:|---:|
| Into the Fire | 596 ms | 184 ms | 9.001″ |
| Bloodstained Coasts | 519 ms | 239 ms | 9.001″ |
| Avalanche of Ash | 625 ms | 201 ms | 9.063″ |
| What’s Yours is Ours | 597 ms | 118 ms | 9.001″ |
| Warped Ruins | 456 ms | 111 ms | 9.001″ |

Warped Ruins 的八块地形中，最远的最近邻距离为 **8.319″**。161 模验收使用 5E-2a 的部署清单，覆盖几何和容量。该清单缺少原始战卷导出，正式军表预检仍返回 `unsupported`。 [几何与容量报告](../../output/phase5e2b2/acceptance/geometry-and-capacity.json)

#### 回归与文件

- **330/330 单测通过**，含 **17 项新增测试**，耗时 **13.897 秒**。**37/37** 份 v1–v12 历史回放和 **4/4** 份 v13 金样本逐份通过。既有原件 SHA-256 与基线一致，三份既有 v13 金样本的配置摘要及复原终局维持基线。
- 新增 `aqshy_registry.py`、`aqshy_official.py`、`aqshy_cards.py`、[五图矢量配置](../../arena/fixtures/aqshy_battleplans_60x44.json)及[定向测试](../../tests/test_aqshy_official.py)。
- 修改 `model.py`、`aqshy.py`、`battle.py`、`engine.py`、`damage_v12.py`、`season_v10.py`、`primitives_v12.py`、`rules_v13.py`、`deployment_v13.py`、`demo.py`、`live.py`、`prompt.py`、`match_cli.py`、`preflight.py`、`__main__.py`、`i18n.py` 和 `test_phase5e2a.py`。
- 默认 `--rules` 仍为 **9**。`arena.lua` 与 `hud.xml` 的 SHA-256 均未变化，既有 TTS 回归通过。全程 **0 次联网或 DeepSeek API 调用**。
