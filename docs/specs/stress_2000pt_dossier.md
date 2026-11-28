# 5 × 2000 分真实对局专项测试总案（GHB 2026–27 · November 2026 Battle Profiles）

> 编制时间：2026-11-28 17:15 CST  
> 权威资料溯源（全部落盘于本会话 `scratch/official/`）：
> 1. GW 官方 `Battle Profiles — November 2026`（雷铸第 20–23 页、斯卡文第 36–37 页、显化第 59–66 页）
> 2. GW 官方 `Core Rules`（67 页，含地形 §1.3–§1.7 尺寸与规则）
> 3. GW 官方 `Rules Updates — November 2026`（80 页，含 Core Rules p.2–14、GHB 2026–27 p.25、Skaven p.67–68、Stormcast Eternals p.74–75）
> 4. `aosmissions.app` 公开的 GHB 2026–27（The Aqshy Season）全量赛季规则、6 张战术卡与 8 张官方战局 SVG 矢量地图坐标

---

## 模块交接与数据口径

**目标与状态。** 本专项已结项，作为 v13 规则回归和 Phase 6 独立审计的输入。首轮发现的三项缺陷见[修补回执](../feedback/stress_2000pt_bugfix_feedback.md)，修补后重跑与双日志审计见[第六节](#stress-final-audit)。本交接不启动新对局。接手第一步是用同场次的 `preflight.json`、`run/replay.jsonl` 和审计报告绑定输入，再确认检查器覆盖范围。

- **计划和实跑各有出处。** 第二至五节保留筹备时的矩阵、档案与尺寸。实跑预检中 M2 为 124 模、M4 为 139 模，而计划表为 120／140。部分红方实跑点数低于计划，例如 M1 为 1,980 分。重跑五场合计 7,035 条事件，聊天里的 6,709 条属于修补前。复验以实际产物为准；若需要核对名单调整原因，由代码 Agent 提供生成或导入差异。
- **“真实对局”与军表输入来源分开记录。** 聊天及专项报告用“真实 2000 分对局”指官方战局和实际跑出的五轮日志。客户端 `scratch/build_stress_2000pt.py` 的说明及 `build_roster()` 显示，这批 JSON 以原始 380 分导出作模板，结合核对过的档案组装并输出到 `output/stress_2000pt/rosters/`。`generatedBy` 是继承来的字段。实际证据覆盖这批 New Recruit 格式夹具的预检和五轮对局。2000 分原始网页导出兼容性仍需补原件或代码 Agent 提供对应验收证据。 [5E-2a 回执](../feedback/v13_engineering_baseline.md) · [M1 实际军表样例](../../output/stress_2000pt/rosters/sce-1.json)
- **验收与容量分开。** 161 模部署产物证明容量和几何，不能替代真实军表预检。[5E 工程回执](../feedback/v13_engineering_baseline.md)记录了这一限制。专项 0 findings 只覆盖当次日志和检查项，未纳入的能力继续按 Phase 6 排期。
- **输入与来源。** [修补后跑局汇总](../../output/stress_2000pt/run_summary.json) · [审计](../../output/stress_2000pt/audit_report.json) · [深度审计](../../output/stress_2000pt/deep_audit_report.json) · [Aqshy 核验底稿](aqshy_2026_27_sources.md) · [项目内五图坐标](../../arena/fixtures/aqshy_battleplans_60x44.json)。五场实际预检见 [M1](../../output/stress_2000pt/m1/preflight.json)、[M2](../../output/stress_2000pt/m2/preflight.json)、[M3](../../output/stress_2000pt/m3/preflight.json)、[M4](../../output/stress_2000pt/m4/preflight.json)、[M5](../../output/stress_2000pt/m5/preflight.json)。

## 一、统一赛季口径：General's Handbook 2026–27（The Aqshy Season）

- **标准 2000 分桌面尺寸**：`60″ × 44″`，官方 4×4 网格每格 **`15″ × 11″`**（SVG 图示 `44×30` 按 4×4 比例映射至 `60″ × 44″`，严格核验全部 8 块地形满足官方距边 `> 3″`、距目标点 `> 3″`、距其他地形 `> 6″`）。
- **官方地形尺寸与属性（Core Rules §1.3–§1.4）**：
  - Small（`Domicile Shell`、`Nexus Syphon`）：适配 `≤ 7″ × 7″`；
  - Medium（`Cleansing Aqualith`、`Wyldwood`）：适配 `≤ 7″ × 12″`；
  - Obstacle：`Cover + Unstable`；Obscuring Terrain：`Cover + Obscuring + Unstable`；Place of Power：`Cover + Place of Power + Unstable`。
- **赛季核心机制**：
  - `Raising the Heat`（部署阶段：进攻方 `Fury = 1`，防守方 `Fury = 2`）；
  - `Simmering Rage`（轮初：获等于 `Fury` 的 `Rage Dice`，轮末清空）；
  - `Activate Place of Power`（回合初 3″ 内友方 Hero 投 D6：1 吃 D3 致命伤；2+ 三选一：`Ignite Fury` +2 Rage & +2 Fury 上限 7 / `Channel Wrath` 施法或祈祷 +1 / `Dizzying Rage` 非法祭获得 `Wizard (1)` 反制与驱散）；
  - `Eruption of Fury`（任意回合末花至多 3 颗 Rage 骰用 1 把近战武器打等量次数，不能暴击，原骰 6 对所有接战敌军 D3 致命伤且对手 Fury +1，原骰 1 结算后自吃 D3 不可 Ward 致命伤；遵循 Nov 2026 FAQ p.25 显化/派系地形排除与非战斗阶段反应限制）；
  - `Fight Through the Pain`（分伤前一次性花任意颗 Rage 骰，每颗降 Fury 1 并投 D6，3+ 从伤害池移除 1 点伤害）。
- **6 张官方战术卡**：`Blazing Onslaught`、`Burning for Vengeance`、`Flanking Firestorm`、`Legend of the Parch`、`Siege of Ashes`、`Smokescreen`（含 Nov 2026 p.25 `Flanking Firestorm` 与 `Legend of the Parch` 勘误）。

---

## 二、5 组真实 2000 分对阵矩阵（5 张真实 GHB 2026–27 战局）

| 场次 | GHB 2026–27 战局 | 红方：雷铸神兵（2000 分） | 蓝方：斯卡文（2000 分） | 总模型数 | 核心规则压测重点 |
|---|---|---|---|---|---|
| **M1** | **BP1 · Into the Fire**（Table 1） | **SCE-1 · Thunderhead Host**（2000/2000，49 模） | **SKV-1 · Claw-horde**（2000/2000，111 模） | **160 模** | 40 模氏族鼠编制部署与凝聚、`Synchronised Strikes` + `Claw-picked`、`Place of Power` 赋予 `Anti-charge (+1 Rend)`、劣势方 +3 控点、Gnawhole + Portal |
| **M2** | **BP2 · Bloodstained Coasts**（Table 1） | **SCE-2 · Sentinels of the Bleak Citadels**（2000/2000，40 模） | **SKV-2 · Warpcog Convocation**（1990/2000，80 模） | **120 模** | `Ratling Guns` `3D6` 随机攻击次数 + 分火窗口、`Ionus` `Priest (2)`、`Annihilators` 天降预备队、`Emberstone` 命中/致伤抉择、第 2 轮起翻盘抢点计分 |
| **M3** | **BP3 · Avalanche of Ash**（Table 1） | **SCE-3 · Lightning Echelon**（2000/2000，13 模） | **SKV-3 · Fleshmeld Menagerie**（1990/2000，79 模） | **92 模** | 超大底盘（160mm / 120×92mm / 105×70mm）几何与 `Fly`、`Collapsing Pass` 移除目标点与地形兜底计分、巨兽对 40 模群潮 |
| **M4** | **BP5 · What's Yours is Ours**（Table 1） | **SCE-4 · Vanguard Wing**（1980/2000，29 模） | **SKV-4 · Virulent Procession**（2000/2000，111 模） | **140 模** | 5 级祭司密集祈祷（`Filth-crust Unlimited` + `Rabid-tough` + `Bile-torrent` + `Bless Weapons`）、`Krondys` `Wizard (2)` + 长弩狙杀、单双轮 Coveted 配对目标切换 |
| **M5** | **BP7 · Warped Ruins**（Table 2） | **SCE-5 · Thunderhead Host**（1990/2000，53 模） | **SKV-5 · Claw-horde**（1970/2000，100 模） | **153 模** | `Spreading Warpfire` 多单位 6″ 范围 D3 致命伤进 `DamagePlan`、`Fight Through the Pain` Rage 减伤、原生 `Ward (5+/6+)`、`Anti-Charge` Vindictors、双大魔 |

---

## 三、5 份雷铸神兵 2000 分表（逐行核对 2026-11 Battle Profiles p.20–23）

### SCE-1 · Thunderhead Host（2000 / 2000 pts，3 Drops，49 模）
- **General's Regiment**：`Lord-Commander Bastian Carthalos`（190, 50mm）、`Liberators`×10 加强（180, 40mm）、`Vanquishers`×10 加强（180, 40mm）、`Vigilors`×5（140, 40mm）、`Stormstrike Palladors`×6 加强（360, 90×52mm）
- **Regiment 1**：`Knight-Arcanum`（110, 40mm）、`Liberators`×5（90, 40mm）、`Stormstrike Chariot`（110, 120×92mm）
- **Regiment 2**：`Lord-Relictor`（120, 40mm）、`Prosecutors`×6 加强（300, 40mm）、`Vanguard-Raptors with Longstrike Crossbows`×3（200, 60×35mm / 冠军 40mm）
- **Faction Terrain**：`Stormreach Portal`（20）

### SCE-2 · Sentinels of the Bleak Citadels（2000 / 2000 pts，3 Drops，40 模）
- **General's Regiment**：`Ionus Cryptborn, Warden of Lost Souls`（340, 100mm）、`Reclusians`×6 加强（280, 40mm）、`Prosecutors`×6 加强（300, 40mm）、`Annihilators with Meteoric Grandhammers`×6 加强（360, 40mm）
- **Regiment 1**：`Lord-Terminos`（140, 40mm）、`Reclusians`×3（140, 40mm）、`Vigilors`×5（140, 40mm）
- **Regiment 2**：`Knight-Arcanum`（110, 40mm）、`Liberators`×5（90, 40mm）、`Gryph-hounds`×6（80, 40mm）
- **Faction Terrain**：`Stormreach Portal`（20）

### SCE-3 · Lightning Echelon（2000 / 2000 pts，3 Drops，13 模）
- **General's Regiment**：`Karazai the Scarred`（420, 160mm）、`Stormdrake Guard`×4 加强（580, 105×70mm）、`Dracothian Guard Fulminators`×4 加强（380, 90×52mm）
- **Regiment 1**：`Knight-Draconis`（200, 105×70mm）、`Stormdrake Guard`×2（290, 105×70mm）
- **Regiment 2**：`Knight-Arcanum`（110, 40mm）
- **Faction Terrain**：`Stormreach Portal`（20）

### SCE-4 · Vanguard Wing（1980 / 2000 pts，3 Drops，29 模）
- **General's Regiment**：`Krondys, Son of Dracothion`（480, 160mm）、`Praetors`×3（120, 40mm）、`Vanguard-Raptors with Longstrike Crossbows`×6 加强（400, 60×35mm / 冠军 40mm）、`Vanguard-Palladors with Starstrike Javelins`×3（260, 75×42mm）
- **Regiment 1**：`Lord-Aquilor`（140, 90×52mm）、`Vanguard-Raptors with Hurricane Crossbows`×6 加强（220, 40mm）、`Aetherwings`×3（80, 32mm）
- **Regiment 2**：`Knight-Relictor`（120, 40mm）、`Vigilors`×5（140, 40mm）
- **Faction Terrain**：`Stormreach Portal`（20）

### SCE-5 · Thunderhead Host（1990 / 2000 pts，3 Drops，53 模）
- **General's Regiment**：`Yndrasta, the Celestial Spear`（270, 60mm）、`Liberators`×10 加强（180, 40mm）、`Vindictors`×10 加强（180, 40mm）、`Annihilators`×6 加强（260, 40mm）、`Annihilators with Meteoric Grandhammers`×3（180, 40mm）
- **Regiment 1**：`Gardus Steel Soul`（160, 50mm）、`Vanquishers`×10 加强（180, 40mm）、`Prosecutors`×3（150, 40mm）
- **Regiment 2**：`Knight-Arcanum`（110, 40mm）、`Stormcoven`×3（210, 40mm）、`Liberators`×5（90, 40mm）
- **Faction Terrain**：`Stormreach Portal`（20）

---

## 四、5 份斯卡文 2000 分表（逐行核对 2026-11 Battle Profiles p.36–37）

### SKV-1 · Claw-horde（2000 / 2000 pts，3 Drops，111 模）
- **General's Regiment**：`Grey Seer on Screaming Bell`（310, 120×92mm）、`Clanrats`×40 加强（300, 25mm）、`Clanrats`×20（150, 25mm）、`Stormvermin`×20 加强（220, 28.5mm）、`Clawlord`（70, 32mm）
- **Regiment 1**：`Lord Skreech Verminking`（350, 120×92mm，`Wizard (2)` per p.67）、`Clanrats`×20（150, 25mm）、`Warplock Jezzails`×6 加强（240, 60×35mm）
- **Regiment 2**：`Grey Seer`（110, 32mm）、`Doom-Flayers`×2（100, 50mm）
- **Faction Terrain**：`Gnawhole`（0）

### SKV-2 · Warpcog Convocation（1990 / 2000 pts，3 Drops，80 模）
- **General's Regiment**：`Thanquol on Boneripper`（310, 105×70mm）、`Clanrats`×20（150, 25mm）、`Clanrats`×20（150, 25mm）、`Clanrats`×20（150, 25mm）
- **Regiment 1**：`Arch-Warlock`（140, 32mm）、`Ratling Guns`×6 加强（320, 60×35mm）、`Warplock Jezzails`×6 加强（240, 60×35mm）、`Warp Lightning Cannon`（120, 120×92mm）
- **Regiment 2**：`Warlock Galvaneer`（120, 32mm）、`Warpvolt Scourgers`×3（170, 60×35mm）、`Warp Lightning Cannon`（120, 120×92mm）
- **Faction Terrain**：`Gnawhole`（0）

### SKV-3 · Fleshmeld Menagerie（1990 / 2000 pts，2 Drops，79 模）
- **General's Regiment**：`Grey Seer on Screaming Bell`（310, 120×92mm）、`Clanrats`×40 加强（300, 25mm）、`Clanrats`×20（150, 25mm）、`Brood Terror`（200, 90mm）、`Hell Pit Abomination`（200, 120×92mm）
- **Regiment 1**：`Master Moulder`（80, 32mm）、`Rat Ogors`×6 加强（260, 50mm）、`Rat Ogors`×6 加强（260, 50mm）、`Stormfiends`×3（230, 60mm）
- **Faction Terrain**：`Gnawhole`（0）

### SKV-4 · Virulent Procession（2000 / 2000 pts，3 Drops，111 模）
- **General's Regiment**：`Vizzik Skour, Prophet of the Horned Rat`（340, 130mm）、`Clanrats`×20（150, 25mm）、`Clanrats`×20（150, 25mm）、`Plaguepack`×5（130, 32/28.5/25mm）
- **Regiment 1**：`Plague Priest on Plague Furnace`（350, 120×92mm）、`Plague Monks`×40 加强（280, 25mm）、`Plague Monks`×20（140, 25mm）、`Plagueclaw`（100, 120×92mm）
- **Regiment 2**：`Verminlord Corruptor`（260, 120×92mm）、`Doom-Flayers`×2（100, 50mm）
- **Faction Terrain**：`Gnawhole`（0）

### SKV-5 · Claw-horde（1970 / 2000 pts，3 Drops，100 模）
- **General's Regiment**：`Verminlord Deceiver`（360, 120×92mm）、`Clanrats`×20（150, 25mm）、`Clanrats`×20（150, 25mm）、`Night Runners`×10（130, 28.5mm）、`Deathmaster`（120, 32mm，`Ward (6+)` per p.67）
- **Regiment 1**：`Verminlord Warpseer`（300, 120×92mm）、`Stormvermin`×20 加强（220, 28.5mm）、`Warplock Jezzails`×3（120, 60×35mm）、`Rat Ogors`×3（130, 50mm）
- **Regiment 2**：`Krittok Foulblade`（140, 40mm）、`Clanrats`×20（150, 25mm）
- **Faction Terrain**：`Gnawhole`（0）

---

## 五、5E-2 需纳入 `base_sizes.json` 的全量官方底盘（共 43 项，100% 源自 2026-11 Battle Profiles）

- **Stormcast Eternals（23 单位）**：Bastian Carthalos (50mm), Gardus (50mm), Ionus Cryptborn (100mm), Karazai (160mm), Knight-Arcanum (40mm), Knight-Draconis (105×70mm), Knight-Relictor (40mm), Krondys (160mm), Lord-Aquilor (90×52mm), Lord-Relictor (40mm), Lord-Terminos (40mm), Yndrasta (60mm), Aetherwings (32mm), Annihilators (40mm), Annihilators w/ Meteoric Grandhammers (40mm), Dracothian Guard Fulminators (90×52mm), Gryph-hounds (40mm), Liberators (40mm), Praetors (40mm), Prosecutors (40mm), Reclusians (40mm), Stormcoven (40mm), Stormdrake Guard (105×70mm), Stormstrike Chariot (120×92mm), Stormstrike Palladors (90×52mm), Vanguard-Palladors w/ Starstrike Javelins (75×42mm), Vanguard-Raptors w/ Hurricane Crossbows (40mm), Vanguard-Raptors w/ Longstrike Crossbows (60×35mm + Champ 40mm), Vanquishers (40mm), Vigilors (40mm), Vindictors (40mm)。
- **Skaven（22 单位）**：Arch-Warlock (32mm), Clawlord (32mm), Deathmaster (32mm), Grey Seer (32mm), Grey Seer on Screaming Bell (120×92mm), Krittok Foulblade (40mm), Lord Skreech Verminking (120×92mm), Master Moulder (32mm), Plague Priest on Plague Furnace (120×92mm), Thanquol on Boneripper (105×70mm), Verminlord Corruptor (120×92mm), Verminlord Deceiver (120×92mm), Verminlord Warpseer (120×92mm), Vizzik Skour (130mm), Warlock Galvaneer (32mm), Brood Terror (90mm), Clanrats (25mm), Doom-Flayers (50mm), Hell Pit Abomination (120×92mm), Night Runners (28.5mm), Plague Monks (25mm), Plagueclaw (120×92mm), Plaguepack (32mm [1] / 28.5mm [1] / 25mm [4]), Rat Ogors (50mm), Ratling Guns (60×35mm), Stormfiends (60mm), Stormvermin (28.5mm), Warp Lightning Cannon (120×92mm), Warplock Jezzails (60×35mm), Warpvolt Scourgers (60×35mm)。

---

<a id="stress-final-audit"></a>

## 六、专项测试轮最终验收报告（2026-11-28 20:27 CST · ✅ 5/5 全通 0 规则 Bug）

### 1. 初跑逐日志审计抓出并彻底修补的 3 项真实核心规则 Bug
1. **BUG-1（高优，初跑 M2/M4/M5 日志共抓出 7 次真实违例）**：官方 GHB 2026–27 `Obscuring` 规则升级。现已实现于 [obscuring.py](file:///Users/zhaoyifei/Documents/ChatGPT/战锤/arena/obscuring.py) 并全链路接入 `attack_v8`、`squadplay`、`magic`、`primitives_v12`、`aqshy_cards`、`attack_math`、`tactics`：全队存活模型在 `Obscuring` 地形 1″ 内的非 `MONSTER`/非 `WAR MACHINE`/非 `FLY` 单位仅对 3″ 接战范围内敌军可见，且向外射击基础射程按 Core Rules §27.0 **先减半向下取整、再叠加加值**；仅在官方 Aqshy（`config_version == 2`）启用，零破坏历史回放。
2. **BUG-2（中优，混合 `WIZARD (X) + PRIEST (Y)` 单位）**：`arena/magic.py` 修复 `Banish` 双重扣减施法与祈祷槽位问题，改为共享总槽位 `max(WIZARD, dizzy) + PRIEST`（`v13`）。
3. **BUG-3（中优，`Avalanche of Ash` + `Smokescreen`）**：`arena/aqshy_cards.py` 修复敌方领地 0 活动目标点时 `Execute the Plan` 空集误判得分。
- 回归结果：**339/339 单测全绿**（+9 定向审计单测 [test_aqshy_audit.py](file:///Users/zhaoyifei/Documents/ChatGPT/战锤/tests/test_aqshy_audit.py)）、**48/48 历史与验收回放 100% 无损复原**、默认 `--rules 9` 与 TTS 文件零变更。

### 2. 修补后全 5 场 2000 分五轮实战重跑 & 独立双日志审计终验
> 5 场均以离线 `arena preflight`（`rc=0, ok=True, issues=[]`）+ 5 轮 10 回合满打完赛，合计 **7,035 条事件**（265 次攻击结算、219 次命令消费、230 次施法/祈祷、410+ 次移动、50 次主分、252 次 `Fight Through the Pain`、43 次 `Eruption of Fury`、25 次 `Place of Power`、24 次随机攻击次数掷骰、41 次原生/条件 Ward），**0 崩溃、5/5 逐字节无损 `restore()`、0 规则违例、0 Obscuring 违例**。

| 场次 | 战局（GHB 2026–27） | 先手 | 总事件 | 终局 VP（红:蓝） | 胜负 | 审计 findings | 深度审计 bugs | Obscuring 违例 | 耗时 |
|---|---|---|---|---|---|---|---|---|---|
| **M1** | `into_the_fire` | Red | 1,284 | `36 : 38` | Blue Minor | **0** | **0** | **0** | 712.8s |
| **M2** | `bloodstained_coasts` | Blue | 1,693 | `42 : 43` | Blue Minor | **0** | **0** | **0** | 529.9s |
| **M3** | `avalanche_of_ash` | Red | 1,131 | `21 : 51` | Blue Major | **0** | **0** | **0** | 167.0s |
| **M4** | `whats_yours_is_ours` | Blue | 1,465 | `54 : 19` | Red Major | **0** | **0** | **0** | 436.5s |
| **M5** | `warped_ruins` | Red | 1,462 | `12 : 35` | Blue Major | **0** | **0** | **0** | 1,119.9s |
| **合计** | **5/5 真实战局** | — | **7,035** | — | **5/5 完赛** | **0** | **0** | **0** | 1,119.9s 并行 |

> **诚实边界说明（已排入阶段 6A-2 / 6B / 6C）**：本轮严格遵循真实规则不造假原则，暂未在军表中强行塞入尚未实现的特殊机制单位（`Warp Lightning Cannon` 命中直出致命伤+超载、`Doom-Flayers`/`Hell Pit Abomination` 随机移动、未审核 `Stormreach Portal` 技能），已全部作为阶段 6A-2 / 6B / 6C 首批验收标靶。同时实测发现 153 模对局单场耗时达 18 分钟，阶段 6A 将纳入无语义变更的热点性能优化，以支撑后续 25 种族 × 多流派大规模矩阵回归。
