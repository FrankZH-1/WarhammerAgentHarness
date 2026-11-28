# Batch 5E 冻结规格（`v13 / aos4-2026-11-matchplay-foundation`）

> 冻结时间：2026-11-28 14:25 CST  
> 模式：**纯中间层聚焦（零 TTS 表现层改动、0 付费 DeepSeek API 调用）**  
> 评估记录：2 轮严格只读对抗式评估完成（`b5e_eval_1_answer.md` / `b5e_eval_2_answer.md`）。

---

## 一、切片规划与额度适配

基于历史开发轮 5 小时窗口实测耗用（18%–29%），为避免跨 5 小时窗口中断并保证 0 返工，**Batch 5E** 拆分为三个共享 `v13` 规则版本的正交子切片：

| 子切片 | 核心范围 | 验收红线 |
|---|---|---|
| **5E-1a · 兼容性、伤害/Ward 与攻击链** | `v12` 三道兼容边界冻结、`v13` 日志与 CLI 边界、单池分分量 `DamageComponent` 与全量 `WardResolution` 日志、`ConditionalWardRule` 与统一 `effective_ward`、2026-11 FAQ 暴击未命中分离、`Crit (2 Hits)`、`CritChoices` 多暴击选择、`Anti-X`/`Charge (+1 Damage)`/`Shoot in Combat`、`RuleModifier` Save 修正与 `WeaponTraitGrant`。 | 37 份历史回放原样通过 + 5 份金样本哈希回归 + v12 新写出与旧版拒 v13 测试 + 全部新增单测通过 + 380 表 `0 unhandled weapon traits`。 |
| **5E-1b · Loreseekers 与 4 项祭司祈祷** | `ReserveSpec` 可选 `move`/`keywords` 与显化离场清理临时修正、`Indomitable Loreseekers`（3″ 移动排斥光环扫掠+终点双检、SUMMON/+1 Banish、条件 4+ Ward）、`Bless Weapons`（真实 ID `a212-6778-13b7-6956`）、`Filth-crust`（Unlimited + 8+ `Crit (Mortal)` + 氏族鼠多暴击联调）、`Rabid-tough`、`Bile-torrent` + `v13` 敌方技能选靶显化/派系地形。 | 合并预检证明原始双 380 表 **`0 unresolved / 0 unhandled weapon traits`** + 合成祭司与可移动/飞行显化定向验收通过 + 全量回归零破坏。 |
| **5E-2 · 真实 2000 分军表与 Battlepack 入口** | 随机 `Attacks` 与复合伤害骰式 + 稳定 ID 锁存分火窗口、`Ward (X+)` 导入、官方 2026-11 底盘目录扩充、版本化真实 Battlepack / Battleplan 加载器（Battlepack 管赛季、Battleplan 管单图、独立 8 块地形输入、严禁混用原创计分）、整军多单位部署 + 严格预检缺口报告 + 80–150 模（含 40 模加强队与大底盘）离线五轮冒烟局与回放验收。 | 5 组 2000 分真实对局预检清单闭环 + 80–150 模离线五轮跑通与回放通过，放行进入 5×2000 分专项逐日志审计轮。 |

---

## 二、已冻结的核心技术契约（5E-1a + 5E-1b）

### 1. `v12` 三道兼容边界与 `v13` 边界
1. **配置哈希递归冻结**：`season_v10.config_projection()` 对 `rules_revision == 12` 改为显式递归字段白名单（含 `units`、`models`、`base`、`weapons`、`terrain_profile`、`reserve_arrival`、`terrain_profiles`、`army_traits`、`roster_sources`、`ability_pack` 等全部旧字段与旧线格式）。金样本覆盖 3×v10 + 1×v11 + 1×v12 (`output/phase5d/acceptance/replay.jsonl`)，外加覆盖 `ReserveSpec`、可选地形档案与旧武器骰式的夹具正反测试。
2. **目录视图冻结**：`PrimitivesBattleHeader`（v12）继续校验冻结的 `v12` 能力目录视图，不因 `v13` 扩展目录或选靶元数据而拒绝旧回放；`MatchplayBattleHeader`（`format_version = 13`, `ruleset = "aos4-2026-11-matchplay-foundation"`）校验显式 `v13` 目录视图。
3. **写出、折叠与门禁**：`append_record()` 对 `< 13` 省略所有新增 `v13` 字段；`< 13` 严格拒绝携带 `v13` 专用语义的命令与事件；默认 `arena match --rules` 保持 `9`；`arena match --rules 13` 与 `arena compile-abilities --rules 13` 显式可用。

### 2. 同池分分量伤害与条件 Ward（`v13`）
- 保留一能力一目标一个逻辑 `DamagePoolV12`，在 `AttackPool` 内携带 `components: tuple[DamageComponent, ...]`；每个 `DamageComponent` 包含 `(amount, kind: Literal["normal", "mortal"], source: DamageSource, ward_allowed: bool = True)`，其中 `DamageSource(unit_id, is_manifestation, is_faction_terrain, ability_id)` 在伤害创建时冻结。
- `engine.roll_weapon_batches()`（`revision >= 13`）将普通失护伤害与 `Crit (Mortal)` 伤害分开掷骰与计数；过境延迟池在 `damage_v12.select()` 掷出伤害时同步构造来源分量。
- 所有 `v13` 伤害（攻击、法术、祈祷、过境、Power Through、Backlash、Miscast、Retreat）均写出逐分量 `WardResolution(kind, source, amount, ward_allowed, ward_threshold, ward_rolls, blocked)` 于 `AttackResolved` / `AbilityDamage`（同时保留展平 `ward_rolls`）。
- 实掷、`attack_math.attack_die(normal_ward, mortal_ward)`、`attack_distribution` 与 `tactics` 预测共享同一 `effective_ward()` 规则查询（对每点伤害取最优/最低门槛 Ward 投一次）；池内各分量 Ward 后合并未抵消伤害，仍只进一次分伤/人工拔模窗口。

### 3. 攻击序列、多暴击选择与通用武器特性（`v13`）
- **2026-11 FAQ 暴击未命中分离**：`is_crit` 与 `succeeds()` 分离；达到暴击门槛但修正后未命中时，仅 `Crit (Mortal)` 触发致命伤，`Crit (Auto-wound)` 与 `Crit (2 Hits)` 无效。
- **`Crit (2 Hits)`**：实掷生成 2 次独立致伤→保护→伤害流程；`attack_math.attack_die()` 对 2 命中做精确条件卷积。
- **`CritChoices` 协议**：`DeclareAttack` 与 `CoveringFire` 支持可选 `crit_choices: CritChoices(default=..., overrides=...)`，按 `(model_id, weapon_slot_id)` 覆盖，协议约定按每次攻击能力的模型武器槽锁定一次选择（分火沿用）；校验后展开写入 `AttackDeclared` → `PendingAttack` → `WeaponRolls.selected_crit`，所有动作生成器（`ScriptPlayer` / `TerminalPlayer` / `ToolAgentPlayer`）共用。
- **`Anti-X (+1 Rend)`**：仅对白名单受支持关键词/状态生效（`Anti-Infantry`/`Cavalry`/`Monster`/`Hero`/`Wizard`/`Priest`/`War Machine`/`Beast`/`Manifestation`/`Faction Terrain`/`Charge`），`Anti-Charge` 查**目标**本回合是否冲锋，`Anti-Manifestation` 走统一 `is_manifestation()` 入口；不同 `Anti` 累计、同名去重；未知 `Anti` 保持未支持/预检报错。
- **`Charge (+1 Damage)`**：查**攻击方**本回合是否冲锋，对每次实际伤害独立 `+1`（含固定伤、`D3`/`D6` 与 `Crit (Mortal)`）。
- **`Shoot in Combat`**：纳入 `new_recruit.HANDLED_TRAITS` 并补接战射击回归（`Covering Fire` 仍禁接战射手）。
- **`RuleModifier` 扩展**：`AttackRollDelta` 补 `stat="save"` 接入 `attack_math.batches()`（与 `All-out Defence`、`-rend` 合算后再封顶 `+1`）；新增 `WeaponTraitGrant`（支持授予 `Crit (Mortal)` 等，遵循 `WeaponFilter.companion`）。

### 4. `Indomitable Loreseekers` 与 4 项祈祷（5E-1b 落地）
- **`Indomitable Loreseekers` (`1aa8-9222-74e7-3a87`)**：① 逐活体拥有者 3″ 水平移动排斥光环（扫掠与终点分开校验，7 种移动含 `Fly` 全覆盖，起步在该拥有者 3″ 内仅豁免该拥有者，共享至 `formation_solver`）；② `SUMMON` 施法 `+1`（原骰 `(1,1)` 失控先判，保留 `Warpstone Shards` 禁修正）+ `Banish +1`（与额外显化加值叠加，非 Summon 与 Unbind `+0`）；③ 条件 `Ward (4+)` 仅对显化致命伤生效。`ReserveSpec` 补可选 `move`/`keywords`，`ManifestationRemoved` 时清理 `v13` 临时修正防 `reserve:<id>` 复生继承旧减益。
- **`Bless Weapons` (`a212-6778-13b7-6956`, 6/12+)**：可自选；12+ 替换为 12″ 内全部可见且整队在内的友方雷铸（去 `INFANTRY`、排显化/派系地形、原目标去重）。
- **`Filth-crust` (`f4dd-d5cd-fbbb-aa9`, 4/8+, `Unlimited`)**：`once_per_turn=False`（保留单祭司每阶段限一次），近战 `+1 wound`，8+ 追加近战 `Crit (Mortal)`（均跳 `Companion`）。
- **`Rabid-tough` (`df68-5cb3-fdcd-92c2`, 5/8+)**：所有来袭 `-1 wound`（含 `Companion`），8+ 追加 `+1 save`。
- **`Bile-torrent` (`4d8c-ca04-b33-21b9`, 4/8+)**：13″ 内可见敌军（`v13` 含敌方显化与带生命值派系地形，单体 Gnawhole 按 1 颗记作项目约定；`Wither`/`Lightning Blast`/`Thundershock`/`Warpgale` 同步开放 `v13` 选靶并走真实地形足迹/驻扎测距/视线，`Starfall` 维持 `INFANTRY`/`CAVALRY`）；零成功直接落 `AbilityDamage(amount=0, rolls=dice)` 不开空池。


---

## 三、Batch 5E-2 冻结拆分与 5E-2a 技术契约（冻结时间：2026-11-28 18:15 CST）

基于 5E-2 只读评估结论（`b5e2_eval_answer.md`），**5E-2** 继续留在 **`v13 / aos4-2026-11-matchplay-foundation`**，并细分为 **5E-2a**、**5E-2b1**、**5E-2b2** 三个正交子切片（每片独立验收、严格 0 返工门禁）：

| 子切片 | 范围 | 独立验收红线 |
|---|---|---|
| **5E-2a · 随机攻击、真实军表导入、整军部署与严格预检** | 冻结 5E-1 基础 v13 兼容边界；受限 `int \| str` 随机攻击与复合伤害骰式 + 精确离散卷积；`BeginAttack`→`AttackCountsRolled`→`DeclareAttack` 稳定 ID 锁存与分火窗口（含 `CoveringFire` 原子提交 + 显式 `attack_mode`/`ability_source`）；`Ward (X+)` 常驻导入 + `ModelGroup.base_variant` 混合底盘 + 2026-11 官方底盘目录全量扩充（含 `Stormreach Portal` 地形解析与辅助单位累进加分 + 特殊战卷门禁如 `Warp Lightning Cannon`）；世界坐标 `MultiPolygon` 确定性整军规划器（先地形/派系地形→大底盘/40 模大队→多方向多长宽比→有限回溯→区分 `ok`/`invalid`/`timeout`→手工部署共用验证器）；`arena preflight` 结构化缺口报告 CLI；160 模真实 2000 分（49 SCE + 111 SKV）+ 160mm + 分裂领地部署压测与手工复验。 | 5E-1 基础 v13 金样本 + 5E-2a 随机攻击分火金样本回放通过；37 份旧回放原样通过；`< 13` 拒绝新骰式与新字段；160 模实表整军自动部署 + 手工复验通过并报耗时；`arena preflight` 有任一阻塞项必返非零；全量单测绿；零 TTS 改动、0 付费 API。 |
| **5E-2b1 · Aqshy 赛季引擎（GHB 2026–27）** | 版本化 `BattlepackConfig` / `BattleplanConfig` / 独立 8 块地形场景加载器与官方间距校验（距边 `>3″`、距目标点 `>3″`、距地形 `>6″`）；正式地形控制原语；`roll_ward()` 推迟生命截断至 `Fight Through the Pain` 之后（Ward 后、分伤前、一次性花 Rage、排显化/派系地形）；`Raising the Heat`、`Simmering Rage`、`Activate Place of Power`（3 选项 + 掷 1 吃 D3）、`Eruption of Fury`（回合末续接、禁暴击、原骰 6 全接战敌 D3 + 对手 Fury+1、原骰 1 结清后直接分配不可 Ward 自伤、p.25 FAQ 排除）；`ObjectiveRemoved` 与活动目标视图；100+ 模 Aqshy 五轮离线冒烟局与回放验收。 | Aqshy 核心机制定向用例全绿（含 Ward 后 8 伤剩 3 血 Rage 减 4 仍致死、Eruption 不误发 `FightFinished`、1 点/0 点目标地形兜底）；100+ 模离线五轮跑通与回放恢复一致。 |
| **5E-2b2 · 5 张真实 GHB 2026–27 战局与 6 张官方战术卡** | 落地 `Into the Fire`、`Bloodstained Coasts`、`Avalanche of Ash`、`What's Yours is Ours`、`Warped Ruins` 精确 `60″×44″` 几何、Twist 与主分规则；落地全部 6 张 GHB 2026–27 战术卡（含 hideout / fugitive 赛前设置及 Nov 2026 p.25 勘误）；每张战局与战术卡独立规则验收用例；5 组真实 2000 分配对全链路 `arena preflight` 零阻塞放行。 | 5 图 + 6 卡定向验收全绿；5 组 2000 分对局预检零阻塞；全量单测与全部历史/v13 回放全绿。 |

### 5E-2a 冻结细则
1. **v13 基础兼容门禁**：从 5E-2a 起锁定现有 5E-1 基础 `v13` 的 `config_projection` 摘要、默认行为与回放头。所有新增字段/窗口/事件均缺省省略；`v1–v12` 37 份历史回放原样通过，`< 13` 严格拒绝新骰式（随机 `Weapon.attacks` 或超出 `int | "D3" | "D6"` 的 `Weapon.damage`）及新命令/事件。
2. **受限骰式与精确分布**：`Weapon.attacks` 与 `Weapon.damage` 存储层保持 `int | str`（整数写整数，`"D3"`/`"D6"` 原样写），支持有界 `{count}D{sides}` 及 `{count}D{sides}+{flat}`（`1 <= count <= 10`, `sides in {3, 6}`, `0 <= flat <= 20`）；计算层解析为不可变 `DiceExpr(count, sides, flat)`，`attack_math` 使用精确离散卷积（严禁对 `2D6`/`3D6` 均匀近似），每次伤害独立掷骰记录各颗骰面。
3. **两步锁存随机攻击协议**：
   - 固定攻击次数单位沿用一步 `DeclareAttack`；
   - 含随机攻击武器的射击/近战（近战仅在 Pile-in 完成后）走 `BeginAttack` → `AttackCountsRolled(attack_id, attacker_id, mode, ability_source, ...)` → 绑定同一 `attack_id` 的 `DeclareAttack`（支持单目标快捷或分火，逐 `(model_id, weapon_slot_id)` 守恒校验 + `CritChoices`；非法重提、断线恢复、重复提交复用已锁存骰面，窗口内禁止撤销换单位或结束阶段）；
   - `CoveringFire` 随机攻击因目标已锁定，在单次提交内原子生成次数、分配到唯一合法目标并扣一次 CP，照常进入反应窗口；
   - 攻击结算链显式接收 `attack_mode: Literal["ranged", "melee"]` 与 `ability_source: str`，不再仅靠 `phase == "combat"` 推断近战/射击。
4. **官方 2026-11 目录与军表导入**：
   - 扩充 `arena/fixtures/base_sizes.json` 覆盖 2026-11 Battle Profiles（p.20–23 & p.36–37）全量雷铸神兵与斯卡文常用及 5 组 2000 分所涉单位（含 `model_variant` 混合底盘，如 `Vanguard-Raptors with Longstrike Crossbows` 冠军 40mm + 其余 60×35mm；显式区分 token 与战斗模型，如 `Plaguepack` 5 战斗模型、排除 Skritter/Memorian/Gryph-hound tokens）；
   - `new_recruit.py` 支持 `v13` 常驻 `Ward (X+)` 导入、混合底盘 `base_variant` 绑定、`Stormreach Portal` 派系地形解析、准确计分校验（计入派系地形分、付费强化及 Nov 2026 p.25 辅助单位 `+20/+40...` 累进加分）；
   - 特殊武器规则战卷（如 `Warp Lightning Cannon` 的单目标+直接致命伤/超载自伤）在未通过专门审查实现前必须由预检显式标为 `unsupported` 阻塞，严禁静默降级为普通射击武器。
5. **确定性多单位整军规划器与 `arena preflight`**：
   - 支持世界坐标 `Polygon | MultiPolygon`（无蓝方 180° 坐标翻转假设），先预留固定地形与初始派系地形，按受限度优先排布（160mm/130mm/120×92mm 大底盘、40 模大队优先），多方向多长宽比按真实逐模底盘校验净空、高程与连贯性（7+ 模双邻），有限回溯并清晰区分 `ok` / `invalid` / `timeout`；手工 `--deployment` 共用同一验证器；
   - 新增 `arena preflight` 子命令输出定位到具体节点的 JSON 缺口报告，存在任意 `invalid` / `unsupported` / `timeout` / `season_pending` 阻塞项即返回非零退出码；
   - 新增真实 2000 分 160 模（SCE-1 49 模 + SKV-1 111 模）与 160mm+分裂领地部署基准验收用例，验证自动部署 + 手工复验闭环并输出耗时。
