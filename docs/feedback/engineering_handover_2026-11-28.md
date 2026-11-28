# 工程交接记录（按功能 / 模块拆分新对话专用）

> 编制时间：2026-11-28 22:32 CST  
> 适用范围：项目根目录 `/Users/zhaoyifei/Documents/ChatGPT/战锤`  
> 角色分工：本记录仅负责**核实技术事实、沉淀隐性工程决策、暴露规格与代码差异、提供新对话启动词与对接重绑说明**；总索引（`docs/INDEX.md`）、需求规格修订与全局项目状态收口交由统筹 Agent 处理。  
> 操作纪律：本次交接**零代码改动、零新功能启动、零篡改历史定稿报告**。

---

## 一、全局基线：旧报告记载 vs 本次亲自复验（2026-11-28 22:31–22:32 CST）

> **关键运行环境事实（本次核实）**：
> - 工作区 `/Users/zhaoyifei/Documents/ChatGPT/战锤` **不是 Git 仓库**（`.git` 不存在），新对话不可依赖 `git diff` / `git checkout` 回滚，修改敏感文件（尤其是历史回放、投影白名单、TTS 脚本）前务必先核对哈希或做好局部备份。
> - 项目 Python 解释器固定为 `.venv/bin/python`（含 `numpy`/`shapely`/`pydantic`/`PIL`）；系统 `python3` 仅可用于无第三方依赖的工具脚本（如 `codex_cmd.py`）。
> - 仓库当前包含 **64 个 `.py` 源码文件**（`arena/`）、**23 个测试文件**（`tests/test_*.py`）、**8 份静态夹具**（`arena/fixtures/`）与 **2 份 TTS 桌面脚本**（`arena/tts/arena.lua`、`arena/tts/hud.xml`）。

| 核验项 | 旧报告记载结果 | 本次亲自复验结果（2026-11-28 22:31–22:32 CST） | 结论 |
|---|---|---|---|
| **全量自动化单测** | `stress_2000pt_bugfix_feedback.md` 记载 `339/339 OK (14.255s)` | 实跑 `.venv/bin/python -m unittest discover -s tests` → **`rc=0`，`Ran 339 tests in 14.777s`，`OK`** | ✅ 实时复验一致 |
| **全部历史与验收 `.jsonl` 回放复原** | 旧报告记载 `48/48` 复原通过（37 份 `v1–v12` + 4 份 `v13` 金样本 + 2 份 `5E` 验收 + 5 份 2000 分局） | 实跑 `arena.replay.restore()` 遍历 `tests/` 与 `output/` 下全部 `.jsonl` → **`48/48` 全部无损复原**（版本分布：`v1:1, v2:7, v3:3, v4:3, v5:3, v6:2, v7:2, v8:10, v9:1, v10:3, v11:1, v12:1, v13:11`） | ✅ 实时复验一致 |
| **`arena preflight`（官方 Aqshy 380 分表）** | `5E-2b2` 记载 5 张 Aqshy 图均返回 `rc=0` | 实跑 `arena preflight --battlepack aqshy-2026-27 --battleplan-id into_the_fire`（双 380 分表）→ **`rc=0, ok=True, issues=0, red_pts=380, blue_pts=380`** | ✅ 实时复验一致 |
| **TTS 文件冻结校验** | 5D-2 后要求 `arena.lua` 与 `hud.xml` 零修改 | 实核 `arena/tts/arena.lua`（`24,749 B`, `sha256=c4e6561ac4f52bd7...`）与 `arena/tts/hud.xml`（`4,225 B`, `sha256=e31107efab811503...`）与 `TS_Save_1503.json` 字节完全一致 | ✅ 实时复验一致 |
| **5 × 2000 分实战重跑与双审计** | 20:27 CST 终跑全 5 场（7,035 事件）双审计 `FINDINGS=0 / bugs=0 / obscuring_exposures=0`，见 [stress_2000pt_dossier.md](../specs/stress_2000pt_dossier.md) §6 | 本次核实 `output/stress_2000pt/m{1..5}/run/replay.jsonl` 5 份均通过 `restore()`，且 `run_summary.json` / `audit_report.json` / `deep_audit_report.json` 均存在（未重复耗时 18 分钟重跑模拟） | ⚠️ 依赖 20:27 实跑记录，回放复原已本次复验 |
| **本机 TTS 实机播放** | 3C3 记载 33 模与 120 模实机播通；5A/5B/5C/5D 记载为 TCP 环回通过、实机待复核 | 本日 21:16–21:19 CST 实机连接用户本机 TTS（`Table_RPG`, `scene_protocol=2`）成功加载并校准 **M2 开局 138 个锁定物件**（暂停态检查后按用户指令停止）；另用内存干跑 M2 全部 1,694 步零报错（最大包 `38,112 B`），但发现 **20 种 v13 Aqshy 事件缺专属中文字幕** | ⚠️ M2 实机仅验开局校准与暂停态，未实机播完 1,694 步 |
| **付费 DeepSeek API 对战与 Judge** | `README.md` 与 `阶段性开发指导.md` 记载 3A/3B/3C2/3C3/Phase 4 早期实测；Phase 4 终补丁双向镜像仍待验收 | 5D–5E 全程遵守 **0 次付费 DeepSeek API 调用**，本次未调用任何外部 API（仅通过 `tests/test_tool_agent.py` 等本地单测回归） | ⚠️ 仅依赖旧报告与离线单测 |
| **Codex App Server 线程状态** | 手册记载 `01a21b15-084f-7241-9c4e-54fa540dc7d9`（`gpt-6.2-sol / high`） | 本次 22:31 实调 `codex_cmd.py status`：5h 剩余 **`22.0%`**（`resets_at=1795881245` ≈ `23:54 CST`），周剩余 **`88.0%`**；最近轮次 `01a2228f-80a9-7023-8be4-0bc8d9a103fd` 为 `interrupted`，此前 `01a22226-...`（Phase 6 Round 2 评估）为 `completed` | ✅ 实时核实（注意最新 `interrupted` 轮次） |

---

## 二、按活跃模块盘点实现现状、运行入口与兼容约束

### 模块 1：核心规则引擎、2.5D 几何与多模型排阵（`v1–v13`）
- **关键代码**：`arena/model.py`（2,091 行）、`arena/engine.py`（644 行）、`arena/battle.py`（544 行）、`arena/live.py`（741 行）、`arena/combat_v8.py`（364 行）、`arena/attack_v8.py`（372 行）、`arena/attack_math.py`（193 行）、`arena/advanced_v9.py`（570 行）、`arena/squadplay.py`（222 行）、`arena/geometry.py`（238 行）、`arena/formation.py`（282 行）、`arena/formation_solver.py`（357 行）、`arena/casualties.py`（88 行）、`arena/magic.py`（525 行）、`arena/dice.py`（50 行）、`arena/obscuring.py`（34 行）、`arena/movement_v13.py`（59 行）、`arena/rules_v13.py`（179 行）、`arena/replay.py`（226 行）。
- **运行与复现入口**：
  - CLI：`arena/__main__.py`（`demo` / `replay` / `match` / `roster` / `abilities compile` / `preflight` / `tts`），`arena/match_cli.py`（**默认 `--rules 9`**）。
  - 单测：`tests/test_phase1.py`、`test_live.py`、`test_battle.py`、`test_formation_play.py`、`test_aos_movement.py`、`test_combat_v8.py`、`test_magic.py`、`test_advanced_v9.py`、`test_matchplay_v13.py`、`test_phase5e2a.py`、`test_aqshy_audit.py`。
- **已实现**：
  - 五轮完整阶段状态机、优先权/双回合、CP、命令规则唯一性、圆/椭圆/混合底盘 2.5D 移动与旋转计距、7+ 模双邻连贯性、手动选伤亡保连贯、分火、预备队、全部常规通用指令（All-out Attack/Defence, Rally, Redeploy, Covering Fire, Counter-charge, Magical Intervention, Power Through）。
  - `v13`：有界随机攻击/复合伤害骰式与精确离散卷积（`arena/dice.py`）、`BeginAttack → AttackCountsRolled → DeclareAttack` 锁存防重掷分火窗口、FAQ 暴击未命中分离与 `Crit (2 Hits)` / `CritChoices`、`Anti-X` / `Charge (+1 Damage)` / `Shoot in Combat`、同池分分量 `DamageComponent` + 条件 `Ward` + `WardResolution`、官方 Aqshy `Obscuring`（全队 1″ 仅 3″ 内敌可见 + §27.0 先减半向下取整再加值，`arena/obscuring.py`）、混合 `WIZARD+PRIEST` 共享驱散槽位（`arena/magic.py:32-36, 125-132, 188-196`）。
- **已评估但尚未实现**：
  - 移动菜单同快照接战查询缓存 + `squadplay.engaged_units()` 保守 AABB 宽相优化（已在 `p6_eval_1/2` 冻结于 `6A-1a`）。
  - `live.py:721` `play_window()` 对 `ScriptPlayer` 首项被拒时的快速失败保护（已冻结于 `6A-1a`）。
  - 阶段 `6A-2a/2b/2c` 新原语（战损档位、随机 Move 锁存、2″ 连贯、直出致命伤+超载/`Crit (D6 Hits)`、4 类有限反应续接帧、延迟队列、骰池/绑定/Token、复合几何与承载）。
- **仍待核实**：
  - 移动菜单优化后的 M5 端到端全五轮实际耗时（目前仅 `cProfile` 采样了 4 个单窗口，见 [p6_eval_1_answer.md](p6_eval_1_answer.md) §5）。
- **硬兼容约束**：
  - `arena match` 默认 `--rules` 必须保持 `9`；`abilities compile` 默认 `--rules` 保持 `10`；`v1–v13` 48 份既有回放必须 100% 保持原件、摘要与复原终局不变。
  - `v13` 当前 `season_v10.config_projection()`（`season_v10.py:190-195`）与 `aqshy.content_digest()`（`aqshy.py:31-33`）尚未做递归字段白名单冻结——**任何新增嵌套 Pydantic 默认字段前必须先在 `6A-1a` 冻结两者投影！**

### 模块 2：强类型规则原语、伤害调度、战团能力与派系地形（`v11–v13`）
- **关键代码**：`arena/warscroll_v11.py`（420 行）、`arena/primitives_v12.py`（556 行）、`arena/damage_v12.py`（203 行）、`arena/terrain_v12.py`（402 行）、`arena/terrain_geometry.py`（37 行）、`arena/terrain_transit.py`（93 行）。
- **运行与复现入口**：
  - 验收脚本：`.venv/bin/python -m arena.phase5c`、`.venv/bin/python -m arena.phase5d`。
  - 单测：`tests/test_warscroll_v11.py`、`test_primitives_v12.py`、`test_terrain_v12.py`、`test_prayers_loreseekers_v13.py`。
- **已实现**：
  - `UnitPredicate` / `SpatialConstraint` / `WeaponFilter` / `RuleModifier`（含 `AttackRollDelta`/`WeaponDelta`/`WeaponTraitGrant`/`ConditionalWardRule`/`MovementExclusionAura`/`MagicRollModifier`）/ `PlacementSpec` / `DamagePlan`（带 `pool_id` 与显式 `continuation`）。
  - 双 380 分表全部 **23 项已审核规则 / 0 unresolved / 0 unhandled weapon traits** 闭环（含 2 战团 `Claw-picked` & `Synchronised Strikes`、4 项祈祷 `Bless Weapons` / `Filth-crust` / `Rabid-tough` / `Bile-torrent`、`Indomitable Loreseekers`、以及 `Gnawhole` 全套规则 `Volatile Ground` / `Tunnels Through Reality` / `The Endless Vermintide` / `Splinters of the Vermindoom` + 合成 `Stormreach Portal` 测试夹具）。
- **已评估但尚未实现**：
  - 其余 6 个雷铸/斯卡文战团能力、官方 `Stormreach Portal` 已审核能力、雷铸其余 60+ 战卷与斯卡文其余 35+ 战卷（排入 `6B` / `6C`）。
  - 从 `primitives_v12.V13_REVIEWED` 静态 Python 字典迁移至 `v14` 外部数据驱动 `arena/catalog/` 快照闭包（已冻结于 `6A-1a`）。
- **硬兼容约束**：
  - 严禁修改 `primitives_v12.V12_REVIEWED` / `V13_REVIEWED` 中已有条目的 ID 与摘要，否则 `replay.py:123` `validate_pack()` 会直接拒绝历史 `v12`/`v13` 回放。
  - 静态派系地形仅在 **Combat 阶段**视为单位参与交战（GW 2026-11 PDF p.9），不可改为 Charge 阶段接战；空置友方派系地形不提供 `Guarded Hero`。

### 模块 3：军表导入、官方底盘目录、整军部署与预检（`v13`）
- **关键代码**：`arena/roster.py`（164 行）、`arena/new_recruit.py`（350 行）、`arena/judge.py`（246 行）、`arena/deployment_v13.py`（314 行）、`arena/preflight.py`（205 行）、`arena/fixtures/base_sizes.json`（**110 条**官方 Nov 2026 雷铸+斯卡文底盘档案）。
- **运行与复现入口**：
  - CLI：`.venv/bin/python -m arena preflight --red-roster ... --blue-roster ... --battlepack aqshy-2026-27 --battleplan-id into_the_fire ...`
  - 单测：`tests/test_roster.py`、`test_new_recruit.py`、`test_phase5e2a.py`。
- **已实现**：
  - New Recruit AoS 4 JSON 解析、常驻 `Ward (X+)` 导入、混合底盘 `base_variant`（如 `Longstrike Crossbows` / `Plaguepack` 5 战斗模型排除 Skritter Token）、派系地形计分与 Nov 2026 辅助单位 `+20/+40...` 累进加分、`SPECIAL_WEAPONS` 阻塞门禁（如 `Warp Lightning Cannon`）。
  - 世界坐标 `Polygon | MultiPolygon` 确定性整军规划器（160+ 模型自动部署 <1s，手工部署共用校验器）与 `arena preflight` 严格非零退出码门禁。
- **已评估但尚未实现**：
  - `arena/catalog/{schema,loader,bindings}.py`、自有稳定主键 + `SourceBinding`、`RulesPatchOverlay`、`ResolvedRoster` 双格式统一入口（目录原生 `arena_catalog_roster_v1` + New Recruit 导出）、`current / accepted_stale / unresolved` 三态漂移处理、`arena catalog validate/diff`（已冻结于 `6A-1a`）。
  - 完整 `ArmyCompositionValidator`（军团带队白名单、`0–1`、Unique、不可加强、强化、RoR 跨阵营隔离，排入 `6B-1` 与 `6D`）。
- **硬兼容约束**：
  - `import_roster(..., include_faction_terrain=False)` 默认行为冻结（`tests/test_new_recruit.py:42` 断言默认将 `Gnawhole` 放进 `deferred` 且锁定 6 支单位）；`preflight` 默认保持 `v13` 行为。

### 模块 4：赛季战局与官方 GHB 2026–27 阿克夏赛季（`v10`, `v13`）
- **关键代码**：`arena/season_v10.py`（561 行）、`arena/aqshy.py`（454 行）、`arena/aqshy_registry.py`（69 行）、`arena/aqshy_official.py`（325 行）、`arena/aqshy_cards.py`（206 行）、`arena/phase5e2b1.py`（134 行）、`arena/fixtures/aqshy_battleplans_60x44.json`（5 张真实官方战局）。
- **运行与复现入口**：
  - CLI：`.venv/bin/python -m arena match --rules 13 --battlepack aqshy-2026-27 --battleplan-id <id> ...`
  - 验收脚本：`.venv/bin/python -m arena.phase5b`、`.venv/bin/python -m arena.phase5e2b1`；5 × 2000 分专项压测脚本见第五节 `scratch/` 清单。
  - 单测：`tests/test_season_v10.py`、`test_aqshy.py`、`test_aqshy_official.py`、`test_aqshy_audit.py`。
- **已实现**：
  - `v10` 原创 3 图 + 4 卡；`v13` 完整 Aqshy 赛季引擎（`Raising the Heat` / `Simmering Rage` / `Activate Place of Power` / 推迟生命截断的 `Fight Through the Pain` / `Eruption of Fury` / §32.3 非粘性地形控制 / `ObjectiveRemoved` / GHB `Seizing the Initiative` 11+ VP 例外 / 官方 8 地形间距校验器）。
  - 5 张官方 `60″×44″` 战局（`into_the_fire`、`bloodstained_coasts`、`avalanche_of_ash`、`whats_yours_is_ours`、`warped_ruins`）+ 全部 6 张官方战术卡（18 阶梯含 Nov 2026 p.25 勘误）+ `Glorious Victory`。
- **已评估但尚未实现**：
  - 余下 7 张 GHB 2026–27 官方战局（单开 `6A-M` 切片，按共享 Twist 分组验收）。
- **硬兼容约束**：
  - `aqshy.enabled()` 与 `aqshy_official.enabled()` 当前写死 `rules_revision == 13`（`aqshy.py:28`、`aqshy_official.py:24`）；`v14` 必须改走显式注册的 `kernel_profile` / 战局能力位，绝不可机械改为 `>= 13`。

### 模块 5：阶段 6A-1 基础设施（目录 / 补丁 / v14 回放 / 调试器 / 独立审计器）
- **规范入口**：[phase6_architecture.md](../specs/phase6_architecture.md) §2、§3、§6；[p6_eval_1_answer.md](p6_eval_1_answer.md)；[p6_eval_2_answer.md](p6_eval_2_answer.md)。
- **状态**：**全部为“已双轮只读评估并冻结，尚未实现”**（按用户指令“冻结6a1后先停一下”暂停在开工前）。
  - `6A-1a`：v14 `CatalogBattleHeader` + `CatalogSnapshot` 完整闭包 + 冻结 v13 投影 + 只解析回放读接口 + `arena/catalog/` + `RulesPatchOverlay` + `ResolvedRoster` + `catalog validate/diff` + `match/preflight --rules 14` + 移动菜单优化与 `ScriptPlayer` 拒首项快速失败。
  - `6A-1b`：`arena/debug.py`（`debug explain` 按需 trace sink + `debug sandbox`）+ `arena/audit/`（不调用 `apply_event()` 的真·独立离线审计器 `audit-replay [--strict] [--bisect]` + 篡改负例自证）。

### 模块 6：阶段 6A-2 / 6A-M / 6B–6F（全游戏 25 族 0-Bug 扩张）
- **规范入口**：[phase6_architecture.md](../specs/phase6_architecture.md) §2.3、§5；官方资料存于 `scratch/official/`（见第五节）。
- **状态**：**“宏观框架已评估收敛，具体子切片尚未细化冻结、尚未实现”**。
  - 明确排序：`6A-1a → 6A-1b → 6A-2a → 6A-2b → 6A-2c → 6A-M → 6B(4批,雷铸63) → 6C(3批,斯卡文43) → 6D(公共显化+RoR+3项异族联合门禁) → 6E(余23族) → 6F(跨阵营矩阵)`。

### 模块 7：AI 选手、战术工具与 Judge（`ai` / `tool-ai` / `--judge-model`）
- **关键代码**：`arena/agent.py`（247 行）、`arena/prompt.py`（216 行）、`arena/tactics.py`（433 行）、`arena/tool_agent.py`（264 行）、`arena/move_preview.py`（197 行）、`arena/benchmark_3c3.py`（266 行）、`arena/benchmark_phase4.py`（244 行）、`arena/phase4_puzzles.py`（139 行）。
- **单测与入口**：`tests/test_scale_3c3.py`、`tests/test_tool_agent.py`。
- **已实现**：共享前缀 Prompt 缓存、单位摘要、5 项只读战术工具与航点修复/绕障、成本与缓存率计量。
- **仍待核实**：
  - Phase 4 终版补丁上的“双向付费 DeepSeek 镜像对照”尚未跑（`README.md:242` 与 `阶段性开发指导.md:116` 均明记）。
  - `tool-ai` / `ai` 在 `v12`/`v13`（特别是 Aqshy 窗口、随机攻击 `BeginAttack`、`Fight Through the Pain`、`Eruption of Fury`）尚未跑过真实付费 DeepSeek 对局（仅离线单测通过）。

### 模块 8：TTS 桌面桥接、回放播放与 2D 渲染（当前按用户指示暂缓调优）
- **关键代码**：`arena/tts/{arena.lua,hud.xml,playback.py,scene.py,transport.py,player.py,table.py,loopback.py}`、`arena/i18n.py`（269 行）、`arena/render.py`（252 行）、`arena/visuals.py`（60 行）。
- **运行与测试入口**：
  - 单测：`tests/test_tts.py`（TCP 环回与存档检查）；`arena tts make-save / inspect / play`。
  - 本机最新存档：`~/Library/Tabletop Simulator/Saves/TS_Save_1503.json`（`Arena 3C3 Test`）。
- **已实现**：协议 2 增量回传、墓地托盘（含 `v12` 替换单位谱系预留槽与动态地形不污染 `pitch`）、中文 HUD + 暂停/单步/调速控件、120+ 模大桌容量验证（M2 开局 138 锁定组件实机校准成功）。
- **仍待核实 / 待调优**：
  - `arena/tts/playback.py` `cues()` 缺 **20 种 v13 Aqshy 事件**的专属中文播报（目前落入默认 `"战局就绪"`，在 M2 1,694 步中占比 `481` 步）；
  - M2 等 2000 分完整对局尚未在真实 TTS GUI 播完 5 轮（仅验证开局校准 + 暂停态）；
  - 5B/5C/5D/5E 均未进行本机真实 TTS GUI 视觉调优（按用户要求留待回归后专项处理）。

---

## 三、最易随旧对话丢失的隐性工程知识

### 1. 历史上被明确否决的 12 个方案（切勿在后续对话重踩）

| # | 被否决的方案 | 否决原因 | 溯源文档 / 代码 |
|---|---|---|---|
| 1 | 图灵完备脚本/表达式 DSL 表达战卷能力 | 极易导致安全/状态机爆炸、无法在校验期拒错、预测与实判分叉；改为有限强类型 Pydantic 判别联合 | [batch_5d_spec.md](../specs/batch_5d_spec.md)、[engineering_playbook.md](../specs/engineering_playbook.md) 不变量 #1 |
| 2 | 按能力名称模糊匹配启用战卷规则 | GW 季度更新改数值但保留同名会静默跑错规则；改为 ID + 文本 SHA-256 绑定（v14 升级为自有主键 + `SourceBinding`） | [b5d_eval_1_answer.md](b5d_eval_1_answer.md)、[p6_eval_1_answer.md](p6_eval_1_answer.md) §2 |
| 3 | 靠 `if state.fight:` 猜测伤害窗恢复点，或按 `target_id` 删伤害池 | Retreat+Volatile Ground 同目标双池会被误删，Pile-in 过境伤害会误关未出刀的 Fight；改为带 `pool_id` 与显式 `continuation` 的 `DamagePlan` | [batch_5d_spec.md](../specs/batch_5d_spec.md) §1 #4、`arena/damage_v12.py` |
| 4 | 用 `state.version` 做几何缓存键 | `tactics.py` 与试探性状态会复用同一 `version` 导致缓存污染；改按实际实体位姿/足迹快照建键 | [b5d_eval_2_answer.md](b5d_eval_2_answer.md)、[engineering_playbook.md](../specs/engineering_playbook.md) 不变量 #7 |
| 5 | 静态派系地形在 Charge 阶段也视为交战单位 | 逐字核对 GW 2026-11 PDF p.9 勘误后纠正：仅 **Combat 阶段**参与交战（仍允许冲锋停在其 ½″ 内） | [batch_5d_spec.md](../specs/batch_5d_spec.md) §1 #1、`arena/squadplay.py:35-39` |
| 6 | 在 2000 分压测表中强行塞入未实现的特殊战卷（`Warp Lightning Cannon` / `Doom-Flayers` / `HPA` / 未审 `Stormreach Portal`） | 违反“绝不静默降级造假”红线；改为合法替代并列入 `SPECIAL_WEAPONS` 阻塞与阶段 6A-2/6B/6C 验收标靶 | [b5e2_eval_answer.md](b5e2_eval_answer.md)、`arena/new_recruit.py` |
| 7 | 在 `v13` 上原地追加目录快照与补丁字段推进阶段 6 | `v13` 回放仍调用 `reviewed_catalog(13)` 且 `config_projection()` 未冻结嵌套默认字段；改为从 `6A-1a` 开 `v14` `CatalogBattleHeader` | [p6_eval_1_answer.md](p6_eval_1_answer.md) §1 |
| 8 | `RulesPatchOverlay` 允许自由组合核心规则布尔开关（`toggle_core_rule`） | 会产生未经测试的规则组合矩阵；改为仅允许选择显式注册并审核过的 `kernel_profile` | [p6_eval_1_answer.md](p6_eval_1_answer.md) §2 |
| 9 | 用通用事件订阅回调做 `ReactionBus`，或在 `model.py:1125` `decision_kind` 上继续叠加跨窗优先级 | 极易死锁与重入，且污染死亡/击杀账本；改为严格限定的 4 类反应时点 + 显式续接帧 | [p6_eval_1_answer.md](p6_eval_1_answer.md) §3 |
| 10 | 把 `arena audit-replay` 实现为包装 `engine.apply_event()` 或复用待测规则查询 | 引擎自身 Bug 会自证清白；改为 `6A-1a` 只解析读接口 + `6A-1b` 独立域状态投影 + 篡改负例自证 | [p6_eval_1_answer.md](p6_eval_1_answer.md) §4、[p6_eval_2_answer.md](p6_eval_2_answer.md) §1 |
| 11 | `play_window()` 中 `ScriptPlayer` 首项被拒时自动跳过试第 2 项 | 会掩盖“合法菜单生成”与“权威引擎校验”之间的分叉 Bug；改为直接停局报错（含 `seq`、窗口、候选、拒因） | [p6_eval_2_answer.md](p6_eval_2_answer.md) §4 |
| 12 | 仅凭“雷铸+斯卡文 106 战卷”假设已覆盖全游戏 90%+ 直接铺 23 族 | 缺乏跨阵营反证支撑；强制增加 **3 项异族反证用例**（Tzeentch 命运骰替代、死亡前拦截、Kharadron 飞艇承载）于 `6A-2b/2c` 早反证 + `6C末/6D入口` 联合终审 | [p6_eval_1_answer.md](p6_eval_1_answer.md) §3、[p6_eval_2_answer.md](p6_eval_2_answer.md) §5 |

### 2. 已解决的关键难题 vs 当前仍阻塞 / 待收口问题
- **已解决（已落地并回归锁死）**：
  1. `v10`/`v11`/`v12` 递归配置哈希冻结与 48 份回放兼容性（`season_v10.py`）；
  2. 多源伤害池、人工拔模、延迟过境伤害、推迟生命截断的 `Fight Through the Pain` 与 `Eruption of Fury` 窗口流转（`damage_v12.py`、`aqshy.py`）；
  3. 2026-11 FAQ 暴击分离、随机攻击锁存防重掷、同池分分量条件 Ward（`rules_v13.py`、`dice.py`、`attack_math.py`）；
  4. 5 × 2000 分专项日志审计抓出的 **3 项真实核心规则 Bug**（GHB 2026–27 `Obscuring` 7 次实战违例、混合 `WIZARD+PRIEST` 驱散双扣、`Avalanche of Ash` 空集误判 `Execute the Plan`，见 [stress_2000pt_bugfix_feedback.md](stress_2000pt_bugfix_feedback.md) 与 `tests/test_aqshy_audit.py`）。
- **仍阻塞 / 未收口**：
  1. **大桌移动菜单性能瓶颈**：实测 M5（153 模）整局 `1,120s`，Codex `cProfile` 采样证实单移动菜单 `5.6s–18.2s` 中 75%+ 消耗在重复调用 `engaged_units()`（7.7 万–14.2 万次距离计算）；方案已冻结在 `6A-1a`，尚未实施。
  2. **`v13` 哈希投影脆性**：`season_v10.config_projection()`（`v13`）与 `aqshy.content_digest()` 仍依赖当前 Pydantic 默认字段，新增嵌套字段前必须先完成 `6A-1a` 历史冻结。
  3. **`ScriptPlayer` 拒首项死循环隐患**：`arena/live.py:721` `play_window()` 若首项被拒会无限重试；方案已冻结在 `6A-1a`，尚未实施。
  4. **TTS 表现层 20 项 v13 Aqshy 字幕缺失 & 实机全程验证待做**：按用户指示暂缓，待 TTS 专项开启时统一处理。
  5. **未实现的 2000 分特殊机制单位**：`Warp Lightning Cannon`、`Doom-Flayers`、`Hell Pit Abomination`、官方 `Stormreach Portal` 技能。

### 3. 看似局部、实则触发跨模块连锁爆炸的 8 处“地雷”
1. **给 `BattleState` / `Battleplan` / `BattlepackConfig` / `Unit` / `BattleModel` / `Board` 新增任何带默认值的字段** → 若未先更新 `season_v10.config_projection()` 与 `aqshy.content_digest()`，会立刻炸毁 `v13` 回放哈希与 `BattlepackConfig.content_sha256`（`season_v10.py:190`、`aqshy.py:31`、`replay.py:118`）。
2. **新增 `rules_revision=14` 时漏改散落的硬编码分流点** → `live.py:666` 会把 `14` 误派到 `v12` 头、`match_cli.py:160` 缺输出目录映射、`aqshy.py:28` 与 `aqshy_official.py:24` 写死 `== 13`（改 `>= 13` 又会隐式泄漏规则）。
3. **只改 `attack_v8.py` 或 `squadplay.py` 而不检查全链路** → 会破坏不变量 #3（`effective_weapon_range`、`AttackGeometry.reach`、`in_range_weapons`、`attack_profiles`、`attack_math.batches`、`advanced_v9.attack_options`、`tactics.py`、`prompt.py` 必须完全一致）。
4. **调整 `arena/model.py:1125` 附近 `decision_kind` 优先级判断** → 会同时影响 `engine.py`、`battle.py`、`live.py`、`tts/scene.py` 的窗口状态流转与回放校验。
5. **改动 `primitives_v12.V12_REVIEWED` / `V13_REVIEWED` 任何已有键或摘要** → 立刻破坏历史 `v12`/`v13` 回放的 `validate_pack()`（`replay.py:123`）。
6. **改动 `Unit.models` / `replacement_of` / `terrain_profile` 语义** → 必须同步核对 `arena/tts/scene.py` `SceneLayout.build()` 的墓地预留槽、销毁 `remove_keys` 和 `verify_ack()`，否则 `test_tts.py` 与 `test_terrain_v12.py` 失败。
7. **修改 `arena/tts/arena.lua` 或 `hud.xml` 后未同步更新本机 TTS 存档** → `~/Library/Tabletop Simulator/Saves/TS_Save_1503.json` 会与桥接协议脱节（且当前阶段明确禁止修改此两文件）。
8. **重跑旧会话脚本 `scratch/build_stress_2000pt.py`** → 该脚本第 802–809 行仍是旧错误字段（`from_round` / `min_enemy_distance`），重跑会覆盖磁盘上已修好的 `output/stress_2000pt/rosters/m2-reserves.json` 导致 M2 预备队校验失败！

---

## 四、对照需求规格与实际代码：请统筹 Agent 核对的 10 项差异

| # | 涉及规格 / 文档 | 实际代码 / 产物现状 | 建议统筹 Agent 核对动作 |
|---|---|---|---|
| **D1** | [stress_2000pt_dossier.md](../specs/stress_2000pt_dossier.md) §2–§4 写有 4 个不同雷铸战团、4 个不同斯卡文战团、`Stormreach Portal (20)`、`WLC`、`Doom-Flayers`、`HPA` 及对应 1980–2000 分 | `output/stress_2000pt/rosters/{sce,skv}-{1..5}.json` 实际全部采用已审战团 `Thunderhead Host` / `Claw-horde`，省略 `Stormreach Portal`（SCE-1/2/3 实为 1980 分、SCE-4 为 1960、SCE-5 为 1970），并用合法单位替换 `WLC`/`Doom-Flayers`/`HPA`（仅在 §6 末段以附注说明） | 在总案 §2–§4 明确标注“计划原表 vs 实跑合法子集”对照表，避免后续对话误以为那 6 个战团和 4 个特殊单位已实现 |
| **D2** | `scratch/build_stress_2000pt.py:802-809` 写出 `from_round`/`min_enemy_distance` | 磁盘实测生效文件 `output/stress_2000pt/rosters/m2-reserves.json` 是手工修正后的 `{"source": "deploy", "min_enemy_gap": 9.0, "earliest_round": 1}` | 归档或标注切勿直接重跑该旧脚本；若迁入仓库脚本库须先修齐 schema |
| **D3** | `README.md` 与 `docs/阶段性开发指导.md` | 停留在 **Phase 5C（v11）**，完全未反映 `v12`（5D）、`v13`（5E）、5×2000 审计、Bug 修复与 Phase 6 | 由统筹 Agent 统一决定是以 `docs/INDEX.md` + `docs/specs/` 接管权威入口，还是同步刷新 `README.md` |
| **D4** | [batch_5e_spec.md](../specs/batch_5e_spec.md) 第 26 行写 `arena compile-abilities --rules 13` | `arena/__main__.py:56-61` 实际子命令是 `arena abilities compile --rules 13`（且默认 `--rules 10`） | 修正文档命令示例，防新对话抄错命令 |
| **D5** | [roadmap_5b_5c.md](../specs/roadmap_5b_5c.md) 含 1 处指向旧会话 `.gemini/antigravity/brain/672cd47a-...` 的链接；`docs/feedback/p6_eval_1_answer.md`、`p6_eval_2_answer.md`、`b4_eval_feedback.md` 含 Codex 原文相对/带行号链接 | 在 `docs/feedback/` 目录下部分相对链接解析路径不存在（保留了 Codex 原始回答未改动） | 统筹 Agent 决定是否将 `roadmap_5b_5c.md` 的 brain 链接改为 `batch_5d_spec.md`，并对反馈区链接策略做统一约定 |
| **D6** | `docs/specs/phase6_architecture.md`（已合并 Round 1/2 定稿 `6A-1a/1b`）提到 `phase6_progress.json` | 仓库中尚无 `phase6_progress.json` 文件 | 统筹 Agent 在收口项目状态时统一建台账文件或改为以 `docs/INDEX.md` + `engineering_playbook.md` 为唯一台账 |
| **D7** | 5E/阶段 6 规格宣称“中间层零 TTS 改动” | 代码确已守住 `arena.lua`/`hud.xml` 零改动，但 `playback.cues()` 缺 20 种 v13 Aqshy 事件中文字幕，M2 实机仅验开局 138 物件校准 | 统筹 Agent 将“补齐 20 种 v13 字幕 + M2 全程实机播放”正式记入后续 TTS 专项待办，避免误以为 5E 已完成 TTS 表现验收 |
| **D8** | Phase 4 双向付费 DeepSeek 镜像终版验收 | `README.md:242` 与 `docs/阶段性开发指导.md:116` 均明记尚未在终补丁重跑；5D/5E 全程 0 付费调用 | 统筹 Agent 确认该项是永久归档放弃，还是排入后续 AI 对战专项 |
| **D9** | `docs/Codex-当前对话对接说明.md` 仅记录单线程 `01a21b15-...`，未记录桥接脚本与多对话分线规则 | 实际桥接脚本 `codex_cmd.py`、2000 分审计脚本与 GW 官方 PDF 原件均存放在旧对话外部 `scratch/` 目录，不在仓库内 | 统筹 Agent 决定是否把通用化后的脚本与官方资料清单登记进仓库管理，同时严格保留原对话绑定不破坏 |
| **D10** | [engineering_playbook.md](../specs/engineering_playbook.md) 与 [phase6_architecture.md](../specs/phase6_architecture.md) 同写额度治理、开发范式与主线表格 | 两份文档均含主线与范式章节，后续多对话并行容易出现双份台账漂移 | 建议统筹 Agent 明确唯一状态台账归属（例如 `engineering_playbook.md` 管纪律与总状态、`phase6_architecture.md` 管阶段 6 技术规格） |

---

## 五、旧对话外部 `scratch/` 资产与 Codex 自动对接重绑说明

### 1. 仅存在于原对话目录（未进项目仓库）的关键文件
原对话目录 `/Users/zhaoyifei/.gemini/antigravity/brain/672cd47a-1774-4596-9847-a9f39d141735/scratch/` 存有下列高价值工具与权威资料，新对话如需读取请直接按绝对路径只读引用（勿修改原对话文件）：
- **Codex 桥接脚本**：`scratch/codex_cmd.py`（支持 `status` / `fork` / `send`，内置 `5h <= 10%` 熔断码 `42` 与 `weekly < 2%` 重置判定）
- **5 × 2000 分专项脚本**：`scratch/run_5x2000pt.py`、`scratch/audit_5x2000pt_logs.py`、`scratch/deep_audit_5x2000pt.py`（⚠️ `scratch/build_stress_2000pt.py` 勿直接运行，见差异 D2）
- **GW 官方原始资料**（`scratch/official/`）：`battle_profiles_2026_11.pdf`（75 页 25 族官方点数/底盘/编制）、核心规则 PDF、2026-11 Rules Updates PDF、`ghb_2026_27/verified_aqshy_pack_spec.md`、`five_battleplans_60x44.json`、`warscrolls_2000pt_verified.md`

### 2. 新对话沿用 Codex 自动对接时的重绑规范（务必保留原对话配置）
- **严禁破坏的原对话配置**：
  - 保留 `docs/Codex-当前对话对接说明.md` 原文不变；
  - 保留原对话 `scratch/codex_cmd.py` 中的 `DEFAULT_THREAD = "01a21b15-084f-7241-9c4e-54fa540dc7d9"` 不改；
  - **绝对禁止两个对话同时向同一个 `threadId` 发 `turn/start`**（Codex App Server 同一线程必须严格串行；且本次 22:31 核实原线程最新轮次 `01a2228f-80a9-7023-8be4-0bc8d9a103fd` 状态为 `interrupted`，若要继续操作原线程须先确认无其他客户端占用）。
- **新模块对话必须重绑的 4 项配置**：
  1. **独立 `threadId`**：每个模块新对话启动时，二选一生成专属线程——① 从原线程分叉继承上下文：`python3 <codex_cmd.py> fork --thread 01a21b15-084f-7241-9c4e-54fa540dc7d9 --model gpt-6.2-sol`，记录返回的 `new_thread_id`；② 或用 App Server `thread/start`（`cwd="/Users/zhaoyifei/Documents/ChatGPT/战锤"`）开全新干净线程。此后所有 `status` / `send` 调用一律显式传 `--thread <NEW_THREAD_ID>`。
  2. **独立输出路径 `--out` 与提示词文件**：写到各自新对话的 `scratch/` 目录，并在评估/验收完成后将可读 Markdown 反馈双写归档到仓库 `docs/feedback/`。
  3. **保持统一的模型与额度治理红线**：固定 `model="gpt-6.2-sol"`、`effort="high"`；5 小时剩余 `<= 10%` 且周剩余 `>= 2%` 时禁重置并暂停定时等待 `primary_resets_at + 90s`；**当且仅当周剩余 `< 2%`** 时显式向 Codex 请求一次额度重置（需 `--allow-low-for-reset`）；全程 0 付费 DeepSeek API 调用。
  4. **统一 `cwd` 与二进制**：`cwd="/Users/zhaoyifei/Documents/ChatGPT/战锤"`，`CODEX_BIN="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"`（若路径变更改用 `command -v codex`）。

---

## 六、可直接发送给新代码对话的模块启动词

> **权限状态总说明**：用户在 20:34 CST 明确指示“**冻结6a1后先停一下**”。因此下方所有模块启动词均严格标注当前真实授权状态——**`6A-1a` / `6A-1b` 为“规格已冻结、当前仅获准只读复核，需你回复放行指令后才转入获准实施”**，其余模块均为**“只读评估”**，杜绝新对话越权改代码。

### 启动词 1：模块 `Phase 6A-1a`（v14 目录快照 / 补丁覆盖层 / 回放冻结 + 移动菜单优化）
```text
你接手项目 `/Users/zhaoyifei/Documents/ChatGPT/战锤` 的【Phase 6A-1a：v14 目录快照、热修覆盖层、历史冻结与移动菜单优化】模块。

【当前授权状态】
规格已双轮评估冻结，但当前处于【只读复核 / 待放行】状态——请先完成只读复核与施工检查表确认，严禁修改任何文件；待我明确回复“获准实施 6A-1a”后再开始写代码。

【必读规格与交接文档】
1. `docs/specs/phase6_architecture.md`（重点 §2、§6.A）
2. `docs/feedback/p6_eval_1_answer.md`、`docs/feedback/p6_eval_2_answer.md`
3. `docs/feedback/engineering_handover_2026-11-28.md`
4. `docs/specs/engineering_playbook.md`

【关键代码与验证入口】
- 重点阅读：`arena/model.py`、`arena/replay.py`、`arena/season_v10.py`（line 187）、`arena/aqshy.py`（line 27-34）、`arena/aqshy_official.py`（line 22）、`arena/primitives_v12.py`、`arena/new_recruit.py`、`arena/judge.py`、`arena/preflight.py`、`arena/match_cli.py`、`arena/live.py`（line 378, 666, 721）、`arena/battle.py`（line 122）、`arena/squadplay.py`（line 42）、`arena/__main__.py`。
- 解释器与基线测试：`.venv/bin/python -m unittest discover -s tests`（当前基线 339/339 通过）+ 全部 48 份 `tests/` & `output/` 下 `.jsonl` 经 `arena.replay.restore()` 100% 无损复原。

【已知高危风险与硬红线】
1. 工作区不是 Git 仓库（无 `.git`），修改前务必核对基线哈希；禁止触碰 `arena/tts/arena.lua` 与 `arena/tts/hud.xml`；0 付费 DeepSeek API 调用。
2. 严禁破坏 `v1–v13` 48 份历史回放原件与摘要：`season_v10.config_projection()`（v13）和 `aqshy.content_digest()` 必须先递归冻结，旧头严格拒绝 v14 字段；`arena match` 默认 `--rules` 保持 `9`，`preflight` 默认保持 v13。
3. 不可把 `aqshy.enabled()` / `aqshy_official.enabled()` 机械改为 `>= 13`，v14 必须走注册的 `kernel_profile` + `CatalogSnapshot` 完整依赖闭包（脱离外部目录可复原）。
4. 移动优化（`engaged_units` 保守 AABB 宽相 + `choose_actions` 局部接战缓存）与 `ScriptPlayer` 拒首项快速失败（`live.py:721`）必须分开验收，前者须保证逐动作顺序与固定种子对局 100% 等价并测 M5 `seq 33/139/513/932` 前后耗时。

【若启用 Codex 自动对接】
不要直接复用原线程 `01a21b15-084f-7241-9c4e-54fa540dc7d9` 发消息！请保留原配置不动，用 `/Users/zhaoyifei/.gemini/antigravity/brain/672cd47a-1774-4596-9847-a9f39d141735/scratch/codex_cmd.py fork --thread 01a21b15-084f-7241-9c4e-54fa540dc7d9 --model gpt-6.2-sol` 分叉出本模块专属 `threadId`（或新开线程），显式传 `--thread <NEW_ID>`、固定 `gpt-6.2-sol / high` 并遵守 5h<=10% 暂停闹钟、周<2% 才请求一次重置的额度纪律。

【第一项任务】
只读复核 `6A-1a` 冻结契约与上述关键源码，列出：① 你准备新增/修改的精确文件清单；② `CatalogSnapshot` 与 `v13` 历史投影冻结的校验点；③ 任何新发现的阻塞或遗漏。然后停下等我批准实施。
```

### 启动词 2：模块 `Phase 6A-1b`（`arena debug explain/sandbox` + 真·独立 `arena audit-replay`）
```text
你接手项目 `/Users/zhaoyifei/Documents/ChatGPT/战锤` 的【Phase 6A-1b：按需溯源调试器与真·独立离线规则审计器】模块。

【当前授权状态】
规格已双轮评估冻结，但强依赖 Phase 6A-1a 交付的三项接口（只解析回放读接口、稳定来源 `provenance` 标识、v14 金样本）。当前处于【只读评估 / 待命】状态，严禁修改代码；待 6A-1a 验收且我明示放行后再实施。

【必读规格与交接文档】
1. `docs/specs/phase6_architecture.md`（重点 §3、§6.B）
2. `docs/feedback/p6_eval_1_answer.md`（§4）、`docs/feedback/p6_eval_2_answer.md`（§1）
3. `docs/feedback/engineering_handover_2026-11-28.md`
4. 既有原型参考（只读）：`/Users/zhaoyifei/.gemini/antigravity/brain/672cd47a-1774-4596-9847-a9f39d141735/scratch/audit_5x2000pt_logs.py` 与 `deep_audit_5x2000pt.py`

【关键代码与验证入口】
- 重点阅读：`arena/replay.py`、`arena/attack_v8.py`、`arena/attack_math.py`、`arena/squadplay.py`、`arena/obscuring.py`、`arena/primitives_v12.py`、`arena/aqshy.py`、`arena/aqshy_official.py`、`arena/aqshy_cards.py`、`arena/__main__.py`。
- 实测日志样本：`output/stress_2000pt/m{1..5}/run/replay.jsonl`（共 7,035 条事件）+ 6A-1a 产出的 v14 金样本。
- 回归基线：`.venv/bin/python -m unittest discover -s tests`。

【已知高危风险与硬红线】
1. `arena audit-replay` 严禁靠调用 `engine.apply_event()` 或直接复用待检规则查询来“自证清白”，必须基于 6A-1a 的只解析读接口独立重建各域投影，并编写故意篡改回放（可见性/少扣 CP/伤害池顺序/空集计分/伪造摘要）的负例测试自证检出能力。
2. `arena debug explain` 的 trace sink 必须按需开启，正常对局路径零额外分配；`--seq N` 严格定义为第 N 个事件之前，非法提案用 `--command <json>` 给出权威拒因；`debug sandbox` 非法命令不消耗骰子且禁止默认人工裁定。
3. 零 TTS 修改、0 付费 DeepSeek API 调用；工作区无 `.git`。

【若启用 Codex 自动对接】
切勿直接向原线程 `01a21b15-084f-7241-9c4e-54fa540dc7d9` 发消息；用 `codex_cmd.py fork` 或新开专属线程并显式 `--thread <NEW_ID>`，保留原配置与额度红线不变。

【第一项任务】
只读审查两份 5×2000 分审计原型脚本与 `arena/replay.py`，输出 `arena/audit/` 独立域状态投影字段清单、覆盖规则矩阵（区分已检查/违例/缺证据/无检查器）以及 `debug explain` 按需 trace sink 的零开销注入点设计，待 6A-1a 落地与我确认后开工。
```

### 启动词 3：模块 `Phase 6A-2`（通用规则原语扩展 `6A-2a / 2b / 2c` + 三项异族早反证）
```text
你接手项目 `/Users/zhaoyifei/Documents/ChatGPT/战锤` 的【Phase 6A-2：面向全 25 族的通用规则原语内核（6A-2a / 6A-2b / 6A-2c）】模块。

【当前授权状态】
当前处于【只读评估】状态，严禁修改任何代码文件。目标是先将 `6A-2a` 细化为精确冻结规格（依赖 6A-1a 的 v14 `kernel_profile` / `CatalogSnapshot` 底座）。

【必读规格与交接文档】
1. `docs/specs/phase6_architecture.md`（重点 §1、§2.3、§5）
2. `docs/feedback/p6_eval_1_answer.md`（§3）、`docs/feedback/p6_eval_2_answer.md`（§5）
3. `docs/feedback/engineering_handover_2026-11-28.md`
4. `docs/specs/engineering_playbook.md`（10 条架构不变量）

【关键代码与验证入口】
- 重点阅读：`arena/model.py`（尤其 line 1125 `decision_kind`）、`arena/engine.py`、`arena/damage_v12.py`、`arena/primitives_v12.py`、`arena/rules_v13.py`、`arena/attack_math.py`、`arena/combat_v8.py`、`arena/terrain_v12.py`、`arena/tactics.py`。
- 基线单测：`.venv/bin/python -m unittest discover -s tests`（当前 339/339）。

【已知高危风险与硬红线】
1. 拒绝图灵完备脚本 DSL，拒绝在 `engine.py`/`battle.py`/`attack_math.py` 写具体单位名或种族名 `if` 分支（不变量 #1, #8）。
2. `ReactionBus` 严禁做成任意事件回调总线，也严禁继续在 `model.py:1125` `decision_kind` 上堆跨窗优先级；必须用 4 类有限反应时点 + 显式续接帧，免死裁定必须在死亡事实发布前完成，延迟队列严禁 `DamagePlanOpened` 重入。
3. 强制保留 3 项异族早期微场景反证：`6A-2b` 验证 Tzeentch 命运骰替代（带骰面/来源/权限的骰池）+ 死亡前拦截；`6A-2c` 验证 Kharadron 飞艇承载/随船移动/毁灭落位。
4. 动态属性严禁只按 `unit.id` 缓存；复合几何凸包仅作宽相；所有新能力必须通过新的 v14 `kernel_profile` / `enabled_rule_ids` 显式启用，零影响 `v1–v13` 48 份回放与 v14 基础金样本。

【若启用 Codex 自动对接】
用 `codex_cmd.py fork` 或 `thread/start` 建立本模块独立 `threadId`，切勿与原线程 `01a21b15-084f-7241-9c4e-54fa540dc7d9` 混用，固定 `gpt-6.2-sol / high` 与既有额度红线。

【第一项任务】
只读核对源码后，为 `6A-2a`（有效动态档案/战损档位、随机 Move 锁存、2″ 连贯、直出致命伤+超载/`Crit (D6 Hits)`、跑撤后射击/冲锋权限）起草精确 Pydantic 模型与状态流转规格草案，明确列出预测层（`attack_math`/`tactics`）支持与显式标不支持的边界，提交只读评审。
```

### 启动词 4：模块 `Phase 6A-M`（补齐余下 7 张 GHB 2026–27 官方战局至 12/12）
```text
你接手项目 `/Users/zhaoyifei/Documents/ChatGPT/战锤` 的【Phase 6A-M：GHB 2026–27 剩余 7 张官方战局（补齐 12/12）】模块。

【当前授权状态】
当前处于【只读评估】状态，严禁修改任何代码文件。

【必读规格与交接文档】
1. `docs/specs/phase6_architecture.md`（§5）
2. `docs/specs/stress_2000pt_dossier.md`（已落地 5 张图的官方标准与地形口径）
3. `docs/feedback/engineering_handover_2026-11-28.md`
4. 官方参考资料（只读）：`/Users/zhaoyifei/.gemini/antigravity/brain/672cd47a-1774-4596-9847-a9f39d141735/scratch/official/ghb_2026_27/verified_aqshy_pack_spec.md` 与 `five_battleplans_60x44.json`

【关键代码与验证入口】
- 重点阅读：`arena/fixtures/aqshy_battleplans_60x44.json`、`arena/aqshy_registry.py`、`arena/aqshy.py`、`arena/aqshy_official.py`、`arena/aqshy_cards.py`、`arena/deployment_v13.py`。
- 现有测试：`tests/test_aqshy.py`、`tests/test_aqshy_official.py`、`tests/test_aqshy_audit.py`；复现入口 `.venv/bin/python -m arena preflight --battlepack aqshy-2026-27 --battleplan-id <id> ...`。

【已知高危风险与硬红线】
1. 绝不凭记忆臆造官方 60″×44″ 目标点坐标、8 地形坐标、领地/部署区多边形或 Twist 文本；必须逐图核验官方来源并满足 `aqshy.validate_pack()`（距边 >3″、距 40mm 目标 >3″、距其他地形 >6″、Core Rules §10.1 距敌领地 >9″）。
2. 严禁修改已落地的 5 张战局定义与既有 `v13` 金样本/5×2000 实战回放摘要；按 Codex 建议将余下 7 张图按共享 Twist 机制分组分批验收（需先确认落入 v13 还是 v14 `CatalogSnapshot`）。
3. 零 TTS 修改、0 付费 DeepSeek API 调用；工作区无 `.git`。

【若启用 Codex 自动对接】
建立本模块独立 `threadId`，保留原线程 `01a21b15-084f-7241-9c4e-54fa540dc7d9` 配置不变。

【第一项任务】
只读核查官方 GHB 2026–27 剩余 7 张战局的权威坐标、领地形状、Twist 规则与特殊计分机制，对比现有 `aqshy_official.py` 原语，输出“可直接数据录入 vs 需新增小原语”的分批规格表供评审。
```

### 启动词 5：模块 `Phase 6B / 6C`（双试点种族全战卷工厂：雷铸 63 + 斯卡文 43）
```text
你接手项目 `/Users/zhaoyifei/Documents/ChatGPT/战锤` 的【Phase 6B / 6C：雷铸神兵（63 战卷）与斯卡文（43 战卷）双试点全覆盖】模块。

【当前授权状态】
当前处于【只读评估】状态，严禁修改任何代码文件。代码落地强依赖 6A-1a（目录与补丁格式）与 6A-2（通用原语内核），但现在可先行完成官方战卷盘点、机制缺口清单与分批方案（严格每批 ≤20 战卷：雷铸 4 批、斯卡文 3 批）。

【必读规格与交接文档】
1. `docs/specs/phase6_architecture.md`（§1、§2.2、§3.5、§5）
2. `docs/feedback/engineering_handover_2026-11-28.md`（特别留意差异 D1：实跑 2000 分表未覆盖 6 个战团与 4 个特殊单位）
3. GW 官方 2026-11 权威档案（只读）：`/Users/zhaoyifei/.gemini/antigravity/brain/672cd47a-1774-4596-9847-a9f39d141735/scratch/official/battle_profiles_2026_11.pdf`（雷铸 p.20-23、斯卡文 p.36-37）、Rules Updates 2026-11（Skaven p.67-68、Stormcast p.74-75）与 `warscrolls_2000pt_verified.md`

【关键代码与验证入口】
- 重点阅读：`arena/fixtures/base_sizes.json`（已有 110 条）、`arena/primitives_v12.py`、`arena/terrain_v12.py`、`arena/new_recruit.py`、`arena/preflight.py`、`arena/fixtures/new_recruit/{stormcast,skaven}-380.json`。
- 现有测试：`tests/test_primitives_v12.py`、`tests/test_terrain_v12.py`、`tests/test_prayers_loreseekers_v13.py`、`tests/test_phase5e2a.py`。

【已知高危风险与硬红线】
1. 严禁向 `engine.py`/`battle.py`/`attack_math.py` 写入具体单位名或种族名 `if` 分支；严禁凭记忆编造战卷属性、点数、底盘或勘误。
2. 必须包含之前在 5×2000 分测试中刻意规避的硬骨头：`Warp Lightning Cannon`、`Doom-Flayers`、`Hell Pit Abomination`、`Stormreach Portal`、`Warp-Grinder`、`Warp Lightning Vortex`、`Dais Arcanum`、全部 8 个战团与强化、Scourge of Aqshy 增补。
3. 交付必须通过 5 道认证门禁（`verify-faction`），且雷铸 63 战卷拆 4 子批、斯卡文 43 战卷拆 3 子批防注意力稀释。

【若启用 Codex 自动对接】
为雷铸（6B）与斯卡文（6C）各自创建独立 `threadId`，保留原线程 `01a21b15-084f-7241-9c4e-54fa540dc7d9` 配置不变。

【第一项任务】
只读核对 2026-11 Battle Profiles 与 Rules Updates，列出雷铸 63 战卷（4 子批）与斯卡文 43 战卷（3 子批）的完整清册，逐条标注每个战卷/战团/强化/显化依赖哪组 `6A-2` 原语，暴露尚未覆盖的机制缺口。
```

### 启动词 6：模块 `TTS 表现层调优与实机观战`（当前暂缓，待用户解锁）
```text
你接手项目 `/Users/zhaoyifei/Documents/ChatGPT/战锤` 的【TTS 表现层调优与大桌实机观战】模块。

【当前授权状态】
当前处于【暂缓 / 只读评估】状态——此前用户要求先聚焦中间层、不动 `arena/tts/arena.lua` 与 `arena/tts/hud.xml`；除非我在本对话明确解禁 TTS 修改，否则严禁修改任何代码或覆盖本地 TTS 存档。

【必读规格与交接文档】
1. `docs/feedback/engineering_handover_2026-11-28.md`（模块 8 & 差异 D7）
2. `README.md`（第二阶段、3C3 实机验收节）与 `docs/阶段性开发指导.md`（§3 TTS、§7 3C3）

【关键代码与验证入口】
- 重点阅读：`arena/tts/arena.lua`（`24,749 B`）、`arena/tts/hud.xml`（`4,225 B`）、`arena/tts/playback.py`、`arena/tts/scene.py`、`arena/tts/transport.py`、`arena/tts/table.py`、`arena/i18n.py`、`arena/render.py`。
- 测试与实机入口：`.venv/bin/python -m unittest tests/test_tts.py`、`.venv/bin/python -m arena tts inspect`、`.venv/bin/python -m arena tts play output/stress_2000pt/m2/run/replay.jsonl --paused`。
- 本机当前存档：`~/Library/Tabletop Simulator/Saves/TS_Save_1503.json`（`Arena 3C3 Test`，与当前 `arena.lua`/`hud.xml` 字节一致）。

【已知事实与待解决项】
1. M2（119 开局模 + 6 预备队 + 啮洞，共 1,694 事件）已在本机 TTS 实机验证开局 138 锁定组件校准与暂停态，离线干跑最大单帧 38 KB（远低于 256 KB 上限），但尚未在真实 TTS GUI 播完 5 轮。
2. `arena/tts/playback.py` `cues()` 缺少 20 种 v13 Aqshy 事件的专属中文字幕（目前落入默认“战局就绪”，M2 中共 481 步）。
3. 严禁把“TCP 环回测试通过”混写成“本机真实 TTS GUI 实测通过”；TTS 14.2.2 嵌套 Lua 回包会丢包，必须保留外层扁平 JSON 字符串封装；修改 `arena.lua`/`hud.xml` 后必须同步生成新存档。

【第一项任务】
只读核查 `playback.py`、`scene.py`、`i18n.py` 与 `arena.lua`/`hud.xml`，整理“补齐 20 种 v13 Aqshy 中文播报 + 2000 分大桌观战视觉/节奏/镜头/HUD 调优”清单并评估改动边界，等我确认解禁后再实施。
```
