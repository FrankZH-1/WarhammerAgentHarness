# Batch 5D 最终评审与冻结规格

**两段开发，共用 `v12 / aos4-2026-11-formations-terrain`。** 5D-1 交付规则原语、两个战团与伤害调度。5D-2 交付动态派系地形、Gnawhole 全生命周期、替换单位与 TTS。`Splinters of the Vermindoom` 纳入 5D-2，由场景显式启用。本轮只读核对了源码、军表和官方条文，未修改或新建文件，未调用付费 API。

## 一、静态派系地形与动作资格

**上一轮对冲锋阶段接战的结论有误，现已纠正。** 2026 年 11 月 PDF **第 9 页**把 Terrain §1.5 首个项目的 *“In the charge phase and the combat phase”* 改为 *“In the combat phase”*。核心规则仍允许冲锋结束在敌方派系地形 **½″** 内。第 10 页是指令、布设与驻守例外的 FAQ。因此保留 `squadplay.combat_enemies()` 对空置静态地形的阶段判断，以及 `battle.charge_enemies()` 的冲锋终点例外。禁止为了统一入口，把空置静态地形加进冲锋阶段的接战判定。 [11 月勘误第 9 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=9) · [第 10 页 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=10) · [核心规则 Terrain §1.5](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf#page=32)

**确认出刀漏洞。** `fight_candidates()` 和 `advance_window()` 的先攻名单各自检查接战，均缺少派系地形武器资格。当前 `advance_window()` 会以“有单位必须 Fight”为由阻止关闭阶段，随后 `pile_in_event()` 还能按固定 3″ 给它生成路线。冻结为以下规则：

| 入口 | v12 权威校验 |
|---|---|
| `fight_candidates`、先攻名单、`BeginFight`、直接近战声明 | 派系地形只有具备近战武器才有资格 Fight。静态但有近战武器的地形可原地出刀。Gnawhole 无武器，从全部激活名单排除。 |
| `Move`、`BeginCharge`、`BeginManeuver`、`PileIn`、普通移动预检 | 静态地形始终没有移动资格。合法的静态持武器 Fight 只允许跳过 Pile-in。`Run` 的额外骰与 Pile-in 固定 3″ 都不能绕过资格检查。 |
| `Rally`、`Redeploy`、`Counter-charge`、`Covering Fire` 等通用指令 | 地形默认无资格。只有该活体地形自身战卷明示的指令可以授权，并照常检查阶段、同名限次、来源限次和 CP。普通 `Shoot` 只对有远程武器的地形开放。 |
| 被攻击、掩体与驻守 | 保留地形作为合法敌方目标以及 `Cover` 的被动效果。`Covering Fire` 的**目标**保留驻守例外。空置地形不能充当 `Guarded Hero` 的友军护卫。 |

脚本、终端、AI 菜单和预检共用资格判定，命令执行层再独立拒绝手工构造的非法命令。定向测试包含**只有 Gnawhole 处于接战时阶段能结束**，以及**静态持武器地形可出刀却无法位移**。 [11 月第 8–10 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=8)

## 二、四处重构提议全部采纳

| 提议 | 冻结决定 |
|---|---|
| `Stalwart Defenders` | **纳入重构。** `PassiveControlRule` 在 `(unit, objective)` 上求值。仅对该次合法争夺、且标记完整位于友方领地的目标点加 3。v12 `season_v10.contests()` 不再识别 `STALWART` ID。已结算归属与走位后的控分预测共用评估器，仍分别保存。 |
| `Ride for Vengeance` | **重构触发与效果查询。** 使用 `DestroyedFriendlyUnit` 条件和两个强类型效果 `ChargeReroll`、`ConditionalStrikeFirst`。`combat_v8.order_of()`、普通与反冲锋掷骰、`tactics` 概率均查同一规则。保留既有重掷命令与近战排序。减员、传送离场和地形销毁均不满足真实友军全灭条件。 |
| `Healing Storm` | **重构选靶，保留治疗结算。** 声明与强化群体筛选共用 `TargetFilter` 和 `SpatialConstraint`。灵活复用整队射程与可见条件，强化仍逐单位独立掷 D3，原目标最多处理一次。v12 的 Skitterleap、Translocation、Healing Storm、Starfall 全部绕开 `warscroll_v11.special_target()`。 |
| 统一审查目录 | **纳入 5D-1。** v12 以 `(rule_id, source_hash, owner_scope, required_selection)` 校验已审档案。涵盖 `supported_spec` 的既有能力、`SEASON_SOURCE`、`warscroll_v11.SOURCES`、战团与地形。还要校验实际阵营、军表选择和来源所有者。文本变更降级为 `unresolved`。v10/v11 继续走旧编译入口和旧折叠。 |

原语保持有限类型。出攻、受攻、武器属性、目标点控制、冲锋重掷及先攻标签各用自己的上下文，避免一个通用 `Modifier` 接受无意义的字段组合。武器有效档案仍由**选靶、分火、实掷与预测**共用。保留第一轮的 Companion、Rend 和封顶口径，并补 `BEAST` 队长回归。

## 三、主动能力与轮初布设的命令契约

**Claw-picked 使用一条原子命令。** `ActivateAbility(ability_id, source_id, target_ids)` 直接校验 1–3 个不同、合法且本回合成功冲锋的目标，无选靶子状态。`choose_actions()` 按稳定顺序优先给最大合法组合，再补少量不同组合。即使只有 4 支合格单位，15 个非空子集也超过现有 TTS `MAX_CHOICES=9`，所以候选必须服从**窗口总预算**，并为结束窗口和其他行动留位。终端支持直接指定任意合法组合。

**Tunnels 和 Vermintide 也各用一条原子命令。** §5.2 允许有匹配时机的反应，不能对未来所有战卷作出无反应的保证。本批两条战卷能力没有内置反制，在已支持规则和验收军表中也没有匹配反应，因此无需预开窗口或取消命令。未来若引入确实匹配的反应，再显式扩展流程。 [核心规则与 11 月 §5.2 更新](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=2) · [Gnawhole 战卷](https://assets.warhammer-community.com/articles/7f5217d5-7cc9-4b65-bc03-b873ab84dfb5/yomcyfmwtyxqgt4k.jpg)

- `UseTunnels(source_terrain_id, target_unit_id, dest_terrain_id, positions)`。一次校验起点整队 6″、未接战、落点在**另一座**友方活洞完整 6″ 内、严格 `>9″` 敌距及全队净空。成功才写使用次数、重设与布置账本。
- `UseVermintide(source_terrain_id, target_unit_id, dest_terrain_id, selected_model_ids, positions)`。一次校验原单位真实全灭、可替换、模型子集、落点整队 6″、严格 `>3″` 敌距、CP 和限次。成功才扣 CP、记次数及创建新单位。阵亡的原单位不改写。终端可自选模型和逐模位姿，脚本用稳定顺序。**Clanrats 与 Warplock Jezzails 都要验**，分别覆盖 `Seething Swarm` 重绑与人数上限、`Warpstone Snipers` 重绑。
- 菜单只列有合法位姿的建议，搜索失败时省略建议，终端仍可提交自定义方案。非法提交不写事件、不扣资源、不消耗 RNG。法术和祈祷仍沿用成功后才能选择位置的 `PlaceRelocated` 流程。

**Splinters 纳入 5D-2。** `skaven-380.json` 未导出该战斗特质。新增 v12 `ArmyTraitGrant(side, reviewed_rule_key)` 场景配置，校验该方有合格的 Skaven 名单与已审 Gnawhole 档案。配置摘要包含授权方、官方档案和 FAQ 来源哈希、编译规格、足迹及初始地形配置。红蓝两边都能启用，双方皆可不启用。从部署区外选择轮初位置是合法的，只需满足轮初布设条件。 [GW 战斗特质卡](https://assets.warhammer-community.com/articles/7f5217d5-7cc9-4b65-bc03-b873ab84dfb5/b3nkocaeixhdtcqt.jpg) · [11 月 Skaven 勘误](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=67)

v12 顺序固定为**优先权 → 劣势方 → 发 CP → 轮初能力 → `TurnStarted`**。轮初窗口单独记录先手方和当前操作者，先手方完成或跳过后才轮到后手方，避免读到上回合的 `active_side`。双方均无资格时直接进入原回合流程。有资格但候选搜索未找到位置时，保留终端提交和显式跳过；搜索超时不构成无资格的证明。v10/v11 沿用原 `ChoosePriority → TurnStarted`。 [核心规则 §12](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf#page=13)

`PlaceFactionTerrain(rule_key, position, yaw)` 原子提交。多边形来自已审配置，命令只能改变位姿。检查**场上少于 3 座友方活洞、每轮每军一次、完整在桌内、距敌军 `>9″`、距目标标记边缘 `>3″`、距所有其他地形 `>1″`**，另拒绝与任何现有模型、地形或目标标记重叠。11 月版取消了对友军单位的旧 1″ 间隔，不能把普通净空检查写成额外的 1″ 限制。初始部署仍走领地与 `>3″` 地形间隔的独立校验。 [11 月 Skaven 勘误](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=67)

## 四、过境、伤害与导入的冻结边界

- **几何。** 飞行与步行都从已验证的逐模 `poses` 重建完整平面扫掠，逐段与洞口足迹求交，正相交面积 `> EPSILON` 即触发。飞行调度中仅看落点的碰撞优化继续适用于路径让行，过境检测单独计算。旧单圆单位用自身半径、初始位置和事件航点重建。覆盖椭圆旋转扫入、擦边、同一洞被多模穿过、两洞及折返。Gnawhole 的有效地面高度固定为 0，穿越本身不额外扣攀爬距离。旋转扫掠在临界处须细化或用专门测试锁住容差，避免保守的碰撞包络误报伤害。 [11 月飞行 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=68)
- **求解器。** `self.manifestations` 的机制收口为 `passable_no_stop`，Gnawhole 进入该通道，只禁止最终落位及布设。`Impassable` 进入地面路径占位和所有终点禁停，并由飞行路径豁免越障。动态足迹只进入一次占位索引。单模移动、自动排阵、手动路线、重设和站位预测都需直接覆盖，不能只修 `Planner`。
- **预检。** `validate_and_repair_move` 返回 `transit_hazards`，至少含地形 ID、来源方、逐来源及合计 `expected_mortal_damage_after_ward`，并标明这是**伤亡前**的期望值与分析是否完整。满有效路线时，无 Ward 每洞期望为 `5/3`，固定 Ward 5+ 为 `10/9`。不消费 RNG，不把预检位置伪装成拔模后的真实状态。分析缺失时明确报不完整，不能用空列表表示安全。
- **结算。** 采用已批准的项目裁定：**每次移动每洞一次，跨两座分别掷骰，能力本体先于过境延迟效果**。同一能力内部按 §18 由主动方先进行己方分配，各指挥官选择自己单位的池。多个同时延迟的效果按 §30 由相应方决定顺序。`pool_id` 区分同一目标的两个池。Charge 记清合法冲锋与随后阵亡，Pile-in 在拔模后恢复到选攻击目标或明确关闭 Fight。零伤、Ward 全挡、先结池已使目标全灭都要确定性关窗。 [核心规则 §18](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf#page=19) · [11 月 §§15.6、30](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=2)
- **导入。** [tests/test_new_recruit.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/tests/test_new_recruit.py:42) 确实断言 `deferred` 包含 `Faction terrain: Gnawhole`，下一行还锁定原六支单位。冻结 `import_roster(..., include_faction_terrain=False)`，仅 v12 `load_battle()` 显式传 `True`。已审地形放独立导入清单，避免地形被普通步兵自动部署、预备队、底盘查表或点数入口误处理。档案不匹配时返回明确诊断。

## 五、最终分片与验收

### 最终重构清单

| 分类 | 冻结项目 |
|---|---|
| `REFACTOR_IN_5D` | Thundershock、Warpstone Snipers、Skitterleap、Translocation、Starfall、Stalwart Defenders、Ride for Vengeance 的条件与效果查询、Healing Storm 的选靶、v12 已审目录。 |
| `KEEP_SPECIALIZED` | Lightning Blast、Wither、Warpgale、Seething Swarm、Healing Storm 的治疗结算、Ride for Vengeance 的重掷窗口、Warpstone Shards、Champion、Standard Bearer、Musician、Guarded Hero、Cover、Obscuring。Champion 和 Guarded Hero 含已确认的 v12 修正。 |
| `DEFER` | Indomitable Loreseekers、Bless Weapons、Filth-crust、Rabid-tough、Bile-torrent，以及未列入的其他 Skaven 战斗特质和通用驻守机制。保留现有驻守测试与规则钩子。 |
| `NEW_IN_5D` | Claw-picked、Synchronised Strikes、Volatile Ground、Tunnels Through Reality、The Endless Vermintide、Splinters of the Vermindoom、第二种合成派系地形。 |

### 分片契约

| | 5D-1 规则与调度 | 5D-2 地形与生命周期 |
|---|---|---|
| **数据** | `TargetFilter`、`SpatialConstraint`、`WeaponFilter`、`PassiveControlRule`、战局条件与武器修正、已审目录、`DamagePlan/Pool` 与明确恢复点。冻结 v10/v11 **递归**哈希投影。 | `FactionTerrainProfile/Instance`、活体几何索引、`ArmyTraitGrant`、轮初窗口、`PlacementSpec` 的锚点扩展、替换谱系与预留墓地槽位。 |
| **命令与事件** | `ActivateAbility`、按 `pool_id` 选池、复用人工拔模。事件记录能力使用、修正、带来源的池打开与关闭、明确恢复或完成。保留旧命令载荷和版本折叠。 | `UseTunnels`、`UseVermintide`、`PlaceFactionTerrain`、结束轮初窗口。事件覆盖 `UnitRelocated`、`ReplacementCreated`、`FactionTerrainPlaced/Destroyed`、过境原骰与来源。确认无效动作不生成中间事件。 |
| **文件重点** | `model`、`engine`、`replay`、`judge`、`magic`、`warscroll_v11`、`season_v10`、`combat_v8`、`advanced_v9`、`attack_math`、`squadplay`、`live`、`tactics`。 | `new_recruit`、`demo`、`battle`、`geometry`、`formation`、`formation_solver`、`attack_v8`、`move_preview`、`match_cli`、`render`、`prompt`、`i18n`、`tts/scene`、`tts/playback`。 |
| **独立验收** | 两项战团实战与预测一致。原红表光环不生效、合成锚点生效、双锚点各覆盖半队失败。注入双池测试五类移动恢复、人工拔模、反噬。全量回归、36 份 v1–v11 回放、4 份历史摘要金样本。 | 约 60 模五轮固定种子脚本，从一座初始洞布设至第二、第三座，验证销毁后可重新布设。Clanrats 与 Jezzails 替换各有真实命令覆盖，至少一次替换单位再阵亡。合成地形校验阻挡与单锚传送。协议 2 验证销毁移除、墓地槽、重连和重复帧去重，补 120 模容量检查。再跑全量回归及 v1–v12 回放。 |

**发布与剩余风险。** 5D-1 的 v12 日志用于内部审计，整个 v12 在 5D-2 通过后统一发布，避免同一版本出现两种公开语义。`arena match` 仍默认 v9。TTS 保持现有 `arena.lua`、`hud.xml` 与中文存档，动态地形走可删除 actor，地形不参与墓地间距。环回证明协议行为，原存档上的代理外观仍需实机确认。若上线后新增可反制这两项能力的档案、复杂驻守地形或更精细的实体足迹，须独立审核对应规则；本批验收覆盖已冻结的军表和档案。

两段均为 **0 付费 DeepSeek 调用**，各自执行 **5 小时额度 `<10%`** 的熔断要求。以可观测额度为准，接近阈值时保留验证断点并报告已通过和待跑项目。