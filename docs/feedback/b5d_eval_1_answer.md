# Batch 5D 架构评审

建议拆成 **5D-1 规则原语与伤害调度**、**5D-2 派系地形与替换单位**，两段验收后统一发布 **`v12 / aos4-2026-11-formations-terrain`**。最容易造成返工的是伤害池收尾、活体地形的几何缓存，以及历史回放哈希。三处都应先固定验收口径，再接入 Gnawhole。

本轮只读检查了源码、两份 New Recruit 导出、36 份回放的头部及 GW 规则。未修改或创建仓库文件，未运行产物脚本，未调用付费 API。36 份是本轮核对的样本数量，回放逐份复验列入开发验收。

## 一、v1–v11 能力审计与重构清单

本地编译器离线读取现有导出后，得到 **5 条通用能力、2 条赛季能力、6 条 v11 战卷能力、6 项原生指挥模型标记、7 条 `unresolved`**。Gnawhole 的三个能力没有出现在这 7 条里，因为 `new_recruit.collect()` 把整座地形延期，`judge.source_rules()` 又跳过了整棵派系地形节点。5D 应修通这两条入口，并校验**军表确实选择了对应战团**，再按导出 ID、完整字段哈希及已审 FAQ 版本启用能力。按名称匹配或静默接受未知文本都容易把规则漂移带进实战。

| 能力 | 当前落点 | 5D 归类与处理 |
|---|---|---|
| Lightning Blast | `judge.supported_spec`、`magic.eligible_targets`、`magic.finish_effect` | `KEEP_SPECIALIZED`。继续复用伤害效果。最近可见、同距可选、跳过本回合已被此能力指定的敌军由法术选靶保留。伤害进入 v12 调度器。 |
| Wither | `judge.supported_spec`、`magic.finish_effect` | `KEEP_SPECIALIZED`。已有可见、13″、D3 致命伤的数据路径。直接接入 v12 伤害调度。 |
| Thundershock | `judge.supported_spec`、`magic.finish_effect`、`attack_math.batches` | `REFACTOR_IN_5D`。用带来源和到期边界的出攻 `wound_roll −1`。保留施法方下回合开始到期，以及对 `Companion` 生效的负面影响。 |
| Warpgale | `magic.finish_effect`、`combat_v8.order_of` | `KEEP_SPECIALIZED`。`Strike-last` 改变出刀顺序，与 `Strike-first` 抵消。继续使用战斗标签及现有队列。 |
| Seething Swarm | `magic.finish_effect`、`magic.return_slots` | `KEEP_SPECIALIZED`。按 §22 回原单位、原模型 ID，保留回场连贯锚点与接战限制。与 §24.2 创建替换单位分开。 |
| Stalwart Defenders | `season_v10.contests`、`marker_zone`、`has_ability` | `KEEP_SPECIALIZED`。加成绑定**正在争夺且标记完全在友方领地内的那个点**。单位全局 `control +3` 会污染其他目标点和假设落位预测。 |
| Warpstone Snipers | `season_v10.snipers_available/event_changes`、`battle` 的 `ActivateSnipers`、`squadplay.effective_weapon_range` | `REFACTOR_IN_5D`。v12 使用统一主动激活、回合账本条件和武器射程修正。v12 不再读写 `sniper_units` 或派发专用激活命令，旧事件和折叠路径留给 v10/v11。 |
| Skitterleap | `warscroll_v11.magic_specs/special_target/setup_positions/resolve` | `REFACTOR_IN_5D`。收口至 `TargetFilter`、整队射程和 `PlacementSpec`。施法、反制、成功后才选落位的顺序保留。 |
| Translocation | 同上，另有 `RelocationProtected`、`incoming_hit_penalties` | `REFACTOR_IN_5D`。共享落位，8+ 在落位成功后写入大轮到期的受攻命中修正。v12 不再依赖专用保护列表，v11 旧事件照常折叠。 |
| Healing Storm | `warscroll_v11.effect_events/wounds_to_heal`、`combat_v8.heal_unit` | `KEEP_SPECIALIZED`。可复用整队射程筛选。保留祈祷择点、强化逐单位独立 D3、溢出舍弃及不复活规则。 |
| Starfall | `warscroll_v11.special_target/charge_dice/roll_charge`、`charge_dice_penalties` | `REFACTOR_IN_5D`。共用带到期条件的冲锋骰数修正，最低一骰由冲锋入口统一执行。v12 去掉对专用减骰列表的依赖，v11 事件保留。 |
| Ride for Vengeance | `warscroll_v11.vengeance/roll_charge/resolve/destruction`、`combat_v8.order_of` | `KEEP_SPECIALIZED`。复用真实全灭记录，保留整组重掷、最多一次和成功冲锋后先攻。地形销毁不能冒充友军单位全灭。 |
| Warpstone Shards | `warscroll_v11.start_shard_cast/finish_cast_roll/resolve`、`magic` | `KEEP_SPECIALIZED`。保留弃骰前双 1、原总和 13、禁止修正与反制、全部法术效果结清后独立反噬。反噬可接入统一伤害调度，弃骰窗口继续专用。 |
| Champion | `attack_math.batches`、`judge.NATIVE_ROLE_IDS` | `KEEP_SPECIALIZED`，**v12 修错**。现在所有 `Companion` 都被排除。导出明确写有 `BEAST` 例外。仅存活的队长模型获得加成，其非 `Companion` 武器照常加，`BEAST` 队长的 `Companion` 也加。分火声明、实掷、预测共用同一攻击次数。 |
| Standard Bearer | `squadplay` 控制分、`season_v10.contests` | `KEEP_SPECIALIZED`。至少一个存活旗手时单位控制分 `+1`。角色减少立即重算，多个旗手不重复累加。 |
| Musician | `combat_v8.has_musician/rally_points/resolve_window` | `KEEP_SPECIALIZED`。有存活乐手时可选额外一颗 Rally 骰。仍归集结流程。 |
| Guarded Hero | `attack_v8.guarded/protection` | `KEEP_SPECIALIZED`。保留射击减命中及逐射手 12″ 选靶限制。v12 要补测**空置的友方派系地形不能充当非英雄护卫**，当前循环没有排除它。 |
| Cover | `attack_v8.protection/behind`、`AttackGeometry` | `KEEP_SPECIALIZED`。继续逐攻击模型判定，加入活体地形投影。两处掩体只产生一次效果，成功冲锋与 `FLY` 豁免保持。 |
| Obscuring | 同上及 `attack_v8.attack_profiles` | `KEEP_SPECIALIZED`。直接影响射击资格，需要留在选靶层。与 `Cover` 共用动态几何，不能合成命中修正。 |
| Claw-picked | `judge.compile_exports` 当前 `unresolved` | **5D 新增**。使用多目标主动能力、回合使用账本、近战武器 `Rend +1`。 |
| Synchronised Strikes | 同上 | **5D 新增**。使用单锚点整队射程和被动近战命中修正。 |
| Volatile Ground | `new_recruit.collect` 和 `judge.source_rules` 跳过 Gnawhole | **5D 新增**。复用动态地形足迹、实走路径穿越检测、延迟致命伤池。 |
| Tunnels Through Reality | 同上 | **5D 新增**。复用主动激活与重设，起点和终点须为不同的合格锚点。 |
| The Endless Vermintide | 同上 | **5D 新增**。复用主动激活、指令账本、落位验证，单独实现替换单位创建。 |
| Indomitable Loreseekers | `judge.compile_exports` 当前 `unresolved` | `DEFER`。同时涉及召唤和驱散修正、按伤害来源判 Ward，以及显化从范围内起步的例外。5D 记录来源，但先不实现条件 Ward。 |
| Bless Weapons | 同上 | `DEFER`。普通只选步兵，12+ 改为全部合格友军。武器攻击次数原语可复用，强化目标替换和祈祷时序单独审核。 |
| Filth-crust | 同上 | `DEFER`。8+ 在原增益之外授予 `Crit (Mortal)`，涉及武器特性、暴击优先级及 Companion。 |
| Rabid-tough | 同上 | `DEFER`。受攻造伤 `−1` 与强化保护 `+1` 可落入新原语，仍要单独验证强化是追加效果、到期正确，以及对不同来源的攻击一致。 |
| Bile-torrent | 同上 | `DEFER`。按目标模型数掷骰并统计成功数，强化改变阈值。5D 无需为它扩充通用骰式语言。 |

底层机制同步收口的范围是**武器有效档案、选靶与落位、伤害调度、活体地形读取**。v7 的移动扫掠和连贯、v8 的近战排序和 Rally、v9 的分火声明和 CP 规则、v10 的先手和计分，以及 v11 的祈祷和重掷各自保留规则流程。用一套通用能力状态机重写这些流程，会扩大旧回放与新规则一起出错的范围。 [核心规则 §§18–25、指挥模型](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf) · [2026 年 11 月更新 §§20、24、28](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

## 二、统一原语与声明窗口

### 强类型数据边界

| 数据 | 建议设计 |
|---|---|
| `UnitPredicate` / `TargetFilter` | 相对来源定义 `friendly/enemy/self`，关键词 `all/any/none`，显式在场或已全灭、接战、成功冲锋、使用过 `MOVE`、布置或重设过、是否替换、是否可被替换。目标数、去重、来源权限由引擎校验。`used_move_ability` 取账本，不能从坐标是否改变推断。 |
| `SpatialConstraint` | 明确量测模式、比较符、是否要视线及量测对象。`within` 使用底盘边缘，需可见时让距离与可见由同一目标模型满足。`wholly_within` 要求每枚存活模型的整个底盘满足条件。普通能力距离沿现有 2.5D 高度口径，交战范围用水平圆柱，布设敌距继续按项目明确采用的水平规则，三者分别调用。 |
| `WeaponFilter` | `melee/ranged`、可选规范化武器名、适用武器槽位和 Companion 策略。修正记录能力来源与所属方，明确覆盖 Companion 的例外。词表只归一化导出中已确认的别名。 |
| 修正 | 使用 Pydantic 判别联合，分成掷骰修正、武器属性修正、冲锋骰数与必要的控制分修正。`attack/phase/turn/round/next_turn` 各有明确失效边界，`next_turn` 带来源方。被动光环按当前状态计算，临时修正由事件落盘。非法组合在加载时拒绝。 |
| `ActivatedAbilitySpec` / `PlacementSpec` | 激活规格声明窗口、来源类型、目标数量、次数限制、CP、效果。效果只允许固定类型，包括加修正、重设、创建替换。落位规格独立声明锚点、整队距离、敌距、全底盘、是否排除本单位旧位置。 |

`Synchronised Strikes` 应先找出活着且合格的锚点，再逐个验证，形式为 **存在一个锚点，且受益单位的每枚底盘都完全在该锚点单位 12″ 内**。可以合并同一个锚点单位内各模型的作用范围，不能把多个单位拼成一个光环。符合多个锚点仍只加一次，无附加视线要求。原红方三支单位全部带 `WARRIOR CHAMBER`，应在原表测试光环始终不生效，再加一个明确标为合成验证单位的合格锚点。另测双锚点各覆盖半队、锚点被击杀、锚点移动以及椭圆底盘边界。 [核心规则 §§2.1、5.3、5.4](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf)

**主动入口统一，后续决定按场景保留。** 新增 `ActivateAbility(ability_id, source_id, target_ids)`，覆盖 Snipers、Claw-picked、Tunnels 和 Vermintide。Claw-picked 由玩家作为来源，在自己的 `combat_abilities` 窗口，也就是 `fight_tier == "pre"` 时选择 1–3 支不同的合格单位，按军队每回合一次。Snipers 由单位自身使用，两项地形能力由指定地形使用。终端支持直接提交目标清单，快捷菜单分步选目标，避免枚举全部组合。法术声明、反制、落位提交、伤害池选择继续使用各自的命令。 [核心规则 §§13.1、28.2](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf)

**实战与预测共用有效武器档案。** 引擎分火选项和攻击次数、`attack_v8` 射程粗筛与精筛、`attack_math.batches()`、`tactics.forecast()/simulate_combat()` 走同一计算。声明时固定合法目标、槽位和攻击次数。反应后按已冻结分配应用攻防修正，再投攻击骰。预测使用其假设落位对应的几何和光环，保持零副作用。两项战团的正面增益都跳过 `Companion`。11 月规则允许负面修正正常作用，`All-out Attack` 等明示例外单独授权。命中和造伤的**净值**封顶 ±1；保护在合计保护修正与 Rend 后只封正向 +1；Rend 本身最低 0，无 ±1 上限。当前 `attack_math.batches()` 的护甲封顶顺序正确，缺的是计算每个槽位的有效 Rend。 [核心规则 §§17.1、27](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf) · [11 月 Companion 更新](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=3)

## 三、派系地形全生命周期

### 活体地形、战斗资格与布设

- **一份权威足迹。** Gnawhole 可继续以 `faction_terrain=True` 的战场实体承载 Health 6、Save 4+ 和归属，另附带朝向、显式多边形、地形特性。由存活实体派生动态地形，`Board.terrain` 只保留静态地图。普通占位层不得再把同一地形当作圆形单位挡一次。过境、终点禁停、掩体、墙体视线、目标资格和接战由各自规则查询。Gnawhole 的 `Cover` 在 GW 战卷图上有明确标注。 [GW Gnawhole 战卷](https://assets.warhammer-community.com/articles/7f5217d5-7cc9-4b65-bc03-b873ab84dfb5/yomcyfmwtyxqgt4k.jpg)
- **缓存按真实几何快照复用。** `geometry.terrain_polygons(Board)` 继续缓存静态部分，动态索引按存活实体 ID、足迹、位姿和特性构建。销毁、布设和假设落位都取相应快照。同一 `state.version` 可以有多个假设位置，不能拿版本号当几何缓存键。`AttackGeometry.fighting()` 当前临时裁剪 `state.units`，接入动态地形后须共享完整几何上下文。`targeting_rows()` 也要能按动态地形 ID 查驻守轮廓。否则预测、实战和 TTS 会各自看到不同的地图。
- **静态派系地形在冲锋与战斗阶段均参与接战。** `squadplay.combat_enemies()` 目前只在战斗阶段纳入静态派系地形，`battle.charge_enemies()` 却允许落到其 ½″ 内。两者须统一。典型回归是单位在移动阶段可以合法走近洞口，进入冲锋阶段后若已与其接战，就不能再当作脱战单位声明标准冲锋。普通射击和显式指定目标的敌方能力可按各自条件选择它，`Covering Fire` 仍保留 FAQ 的排除及驻守例外。静态地形不争夺目标点，销毁也不计作歼灭单位。 [核心规则 Terrain §1.5](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf#page=32) · [11 月派系地形 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=10)
- **初始部署与轮初生洞用不同校验。** 官方档案按 `Use model` 量测，建议内置一个明示为近似的多边形，例如 6″ × 5″ 外廓，并允许场景提供实测足迹。初始可选择部署，须完全位于友方**领地**，距所有目标标记和其他地形严格 `>3″`。场上可达三座，额外洞口走 `Splinters of the Vermindoom` 轮初能力，11 月条件为距敌军 `>9″`、目标点 `>3″`、其他地形 `>1″`。当前 `ChoosePriority` 发完 CP 便进入 `TurnStarted`，完整 Skaven 验收要加入轮初能力窗口测试。若冻结只实现三个战卷能力，预置两座以上只能标为合成验证场景。 [官方 Battle Profiles](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_battle_profiles-zkklb3imsv-mdlgxppjam.pdf) · [核心规则 §§10、12](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf) · [GW Skaven 轮初能力](https://assets.warhammer-community.com/articles/7f5217d5-7cc9-4b65-bc03-b873ab84dfb5/b3nkocaeixhdtcqt.jpg) · [11 月勘误](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=67)

第二种模式用**合成 `Stormreach Portal` 风格档案**。同一几何层验证 `Impassable + Cover`、地面不得穿越、飞行可越过但不可落位、从单一地形出发并在全桌满足 `>9″` 后重设。把它放进测试夹具，避免被编译器当作完整官方战卷。 [GW Stormreach Portal 介绍](https://www.warhammer-community.com/en-gb/articles/PllTiC7s/stormcast-eternals-reinforcements-the-stormstrike-palladors-and-the-stormreach-portal/)

### Volatile Ground 与伤害窗口

用最终通过权威校验的**逐模实际航点和转向**检测足迹穿越。任一模型扫过地形内部就记录该次移动的来源，同一次移动中多模穿过同一座只计一次。纯擦边与真实扫过要有确定性测试。飞行跨过照样触发，友军过境无伤害，重设和空降不产生过境。官方 FAQ 明确了飞行，未找到直接裁定“一次跨两座”的 FAQ。按每座能力的来源文字，建议冻结为 **两座分别掷骰**，并明确这是项目对 §5.3 与触发时点的解释，不能写成 FAQ 已确认。D3 为 1 无伤害，2 或 3 生成等量致命伤。 [GW 战卷](https://assets.warhammer-community.com/articles/7f5217d5-7cc9-4b65-bc03-b873ab84dfb5/yomcyfmwtyxqgt4k.jpg) · [11 月 Skaven FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=68)

**先替换 v12 的两条隐式收尾路径。** `Engine.submit()` 当前只处理尾部伤害。`advanced_v9.state_changes()` 在池清空时遇到 `state.fight` 就结束近战，`engine.apply_event()` 的 `AttackResolved` 也有旧式自动收尾。v12 应为每个池分配稳定 `pool_id`，并挂在带**来源能力、目标、结算步骤与恢复点**的伤害计划上。两个池打同一单位也能独立结算。一次只开放当前的 Ward 或人工拔模窗口，最后由计划明确恢复原流程。全挡、目标已死、零伤害、重复或过期命令都要可确定地关闭或拒绝，**不能依据 `state.fight` 是否存在来猜下一步**。

| 移动情形 | 建议冻结的事件流 |
|---|---|
| Normal Move / Run / Redeploy | 提交已验证移动与动作记账 → 记录各地形过境骰 → 按独立来源逐池 Ward、拔模与连贯移除 → 回到原操作者及阶段窗口。Redeploy 恢复的是对手窗口。 |
| Retreat | 本次撤退的 D3 已记录 → 移动完成 → 撤退自伤与各地形伤害分别入池。§18 的分池顺序适用于同一能力，两个来源不能混成一个池。建议冻结**先结撤退本体，再结地形延迟效果**；若先结池已全灭，剩余池记录为失去合法目标，仍全部关闭。 |
| Charge / Counter-charge | 先记录合法接触与冲锋成功这一事实，再处理过境伤害。全灭时关闭冲锋窗口，保留其已完成合法冲锋与随后全灭的因果，不能再进入近战激活。仅损失接触模型时，仍记成功冲锋；之后按当前交战状态判断出刀。 |
| Pile-in | 移动结束 → 暂停在选攻击目标之前 → 处理地形伤害。存活则按剩余模型与当前接战重新选靶。全灭或无合法目标时明确结束该次 Fight 并推进交替一次。只有真正完成攻击的伤害计划才走攻击收尾。 |
| Power Through | 目标 D3 先记录 → 完成可选移动 → 结算 Power Through 的目标池和地形触发的移动单位池。建议按**能力本体、再地形延迟效果**分组。组内按 §18 由主动方先处理己方池、各指挥官选自己单位的池顺序；同时发生的延迟能力按 §30 排序。指令使用者可能是非主动方，账本必须保留两者。 |

后两个同时涉及多个来源的排序属于建议冻结口径。关键是日志分开记录**触发顺序、池的所有者、选池顺序**，让自动和人工拔模得到同样的事件结果。用同一调度器验证 Warpstone Shards 在目标伤害或传送完整收尾后才进入自身反噬。 [核心规则 §§17.2、18、30](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf) · [11 月规则更新](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

### 重设、替换与 TTS

- **Tunnels。** 由活着的起点地形使用。整队在该洞 6″ 内且未接战，落位须整队位于**另一座**合格友方洞 6″ 内，同时严格 `>9″`。导出没有军队每回合一次标记，按每座发行者、每阶段一次处理。目标用过 `MOVE` 仍可被传送，成功重设后本回合移动阶段不得再用 `MOVE`。拓展 `warscroll_v11.setup_positions()` 时保留同 ID、伤势、持续修正和布置账本。现有 `no_landing()` 只给出一种无解充分条件，应区分**已找到合法位姿、已证明无解、搜索未判定**。超时不能提交“无解”。 [GW 战卷](https://assets.warhammer-community.com/articles/7f5217d5-7cc9-4b65-bc03-b873ab84dfb5/yomcyfmwtyxqgt4k.jpg) · [11 月 §24.0 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=7)
- **Vermintide 的 1 CP 与落位。** 发令的活体 Gnawhole 占该地形本阶段指令名额，扣所属玩家 1 CP，同时写同名指令的军队阶段限次和每回合限次。被替换单位及落位锚点不占发行者名额，换一座洞也不能规避限次。该能力可落在任何一座合格友方洞的完整 6″ 范围内，且严格 `>3″`。§24.0 要求全队都能布设才可用。推荐**先开落位选择，接受全队合法落位时原子扣 CP、记次数、创建单位**。选择阶段可退出，求解器只提供建议；无需在扣费后靠“全局无解证明”解除窗口。战卷上的指令是派系地形可用指令的明确例外。 [核心规则 §24、指令 §1.2](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf) · [11 月派系地形指令 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=10)
- **替换单位。** 从原始完整名单选 `ceil(N/2)` 枚模型。真人可选原有队长、旗手、乐手和特殊装备，脚本默认按稳定顺序选并将名单落盘。新单位与模型用全新 ID、满血，保留战卷原生能力、所选模型装备与基础属性，清除旧临时效果、战中获得的能力和 Enhancement。绑定到原单位 ID 的编译档案应经谱系重绑，新单位的 Rally 上限是替换后的模型数。原单位仅可被替换一次，替换单位再被全灭仍产生正常 `UnitDestroyed`，但不能继续替换。地形另记销毁事件，该事件不进入单位击杀或战术账本。 [核心规则 §24.2](https://assets.warhammer-community.com/ageofsigmar_corerules%26keydownloads_therules_eng_24.09-tbf4egjql3.pdf) · [11 月替换单位 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=7)
- **TTS 协议 2。** `SceneLayout.build()` 在开局按可替换原单位预留最大替换规模的位置，槽位键用**原单位谱系和新模型序号**，与实际挑选哪个指挥模型解耦。重连从回放初始名单和同一 ID 规则重建布局。活体地形走既有 `actors/upserts/remove_keys`，销毁直接移除，始终不参与墓地 `pitch`。协议 2 的静态桌面轮廓不会随普通增量清除，所以动态地形用可删除的棋子代理，2D 图绘真实规则足迹。两份中文存档以原 `arena.lua` 和 `hud.xml` 验收。TTS 环回证明同步和重连，代理的实机外观另行确认。

## 四、历史回放与配置哈希冻结

`season_v10.config_digest()` 的风险属实，而且 **v10 也有一部分风险**。现有 `V10_PACK_FIELDS` 与 `V10_PLAN_FIELDS` 只切顶层，`Board`、战术进度与嵌套分支仍完整序列化。v11 连这层切分都没有。给任一嵌套模型加一个默认字段就可能改变旧摘要。

| 哈希节点 | v10/v11 应冻结的字段 |
|---|---|
| 根 | `board`, `plan`, `tactics`, `ability_pack`，保留旧顺序无关的 canonical JSON 序列化、默认值和 `null` 表现。 |
| `Board` | `width`, `height`, `obstacles`, `terrain`, `objectives`。`Obstacle(name, vertices)`、`TerrainRegion(id, vertices, kind, height, elevation, no_stop, cover, obscuring)`、`Objective(id, center, radius, marker_diameter_mm, contest_range_inches)`。 |
| `Battleplan` 与 `SeasonConfig` | `id, rounds, initial_tie_side, cp_per_round, vp_per_objective, combat_range, charge_finish_range, reserve_expiry_round, season`。`season` 保留 `version, source, name, territories, deployment_zones, primary, primary_cap, seize_vp_threshold, cards`。递归冻结区域的 `side/vertices`、主分的 `condition/vp`、卡的 `id/name/tiers`、阶的 `stage/instruction/vp`。 |
| `CardProgress` | `side, card_id, completed`。 |
| `AbilityPack` | `version, source, source_hashes, compiler, entries, reserves, unresolved, season_abilities, native_rules`。v11 另有 `warscroll_abilities`。递归冻结两类能力索引的 `id/side/owner_id/source_hash`；`native_rules` 按原字符串序列保留。 |
| `AbilitySpec` / `ReserveSpec` | `AbilitySpec` 冻结 `id, name, side, kind, source_hash, threshold, target, range, visible, owner_id, effect, enhanced_at, enhanced_effect, judge_choices, once_per_turn, any_turn, exclude_used_targets, until_caster_next_turn, caster_keyword`。按旧联合类型冻结 `effect` 子字段，包括 v11 的 `relocate/protected`、`heal/group`、`charge_dice`。`ReserveSpec` 冻结 `id, side, name, base, max_health, save, min_enemy_gap, placement_range, banish_value, melee`，再递归冻结底盘与武器字段。 |

建议建立显式、递归的两套历史投影，用 3 份 v10 和 1 份 v11 **已存的摘要**做金样本。测试给嵌套模型增加默认字段后旧哈希保持，改动旧受保护字段时失配。v12 单独定义配置投影，覆盖新能力规格、来源哈希、初始阵容身份和动态地形足迹。不能用当前默认值反推旧版格式。

新增 `PrimitivesBattleHeader(format_version=12, ruleset="aos4-2026-11-formations-terrain")`，严格要求 `initial.rules_revision == 12`。`arena match` 仍默认 v9，v12 显式开启。v7–v11 保留事件载荷、`decision_kind/window_id` 和原折叠语义，v12 的伤害与落位事件只在 v12 生效。验收逐份执行 `arena replay`，校验既有终局与 TTS 投影，并用事件穿插测试确认旧版本拒绝 v12 专用事件。当前版本判断还要审计 `live.py` 中精确 `revision == 11` 的入口，不能只改 CLI 的版本选项。

## 五、拆批、验收与拍板项

**一轮做完整范围，我判断一次过审的把握约三到四成。** 这是工程估计。最容易翻车的三处有明确的验收条件。

1. **伤害收尾跨窗口。** Pile-in 提前结束 Fight、同目标双池被一起移除、Power Through 或反噬抢占人工拔模。要求逐事件断言操作者、池 ID 和恢复状态，不能只看五轮能否结束。
2. **地形存在、移动距离和战斗身份混用。** Gnawhole 消失后留下掩体或挡路、静态地形在冲锋阶段接战判错、假设状态命中旧缓存。要求用同一几何样本分别走引擎、预检、概率与 TTS。
3. **历史与动态 ID。** 旧哈希被默认字段改写，替换单位首死缺墓地槽，或重连时同一角色出现两枚棋子。要求以既有日志和替换后的重连流程冻结。

| 开发切片 | 文件与交付门槛 | 测试估计 |
|---|---|---|
| **5D-1** | `model.py`、`replay.py`、`season_v10.py`、`judge.py`、新增原语与伤害调度模块，接入 `magic.py`、`warscroll_v11.py`、`engine.py`、`advanced_v9.py`、`combat_v8.py`、`squadplay.py`、`attack_math.py`、`live.py`、`tactics.py`、`prompt.py`。交付两项战团、表内五项重构、Champion 修正、旧哈希金样本和可注入双伤害池的状态机测试。 | 约 24–32 项新增，外加全量回归与 36 份历史回放。 |
| **5D-2** | `new_recruit.py`、`geometry.py`、`formation.py`、`formation_solver.py`、`battle.py`、`attack_v8.py`、派系地形与替换模块，以及 `render.py`、`tts/scene.py`、`tts/playback.py`、`i18n.py`。交付 Gnawhole 生命周期、第二种合成地形、约 60 模固定种子五轮脚本、协议 2 断线重连与重复包去重。补 120 模含动态地形和替换槽的容量检查。 | 约 30–42 项新增，外加全量回归、历史与新 v12 回放复验。 |

两段都使用脚本、终端、离线概率和 TCP 环回，**付费 DeepSeek 调用为 0**。五轮验收局应实际触发两个战团、两种地形状态、跨洞传送、地形销毁、替换单位进场后再次阵亡，并包含一次需要人工拔模的过境伤害。少见的五种伤害碰撞分别用定向夹具覆盖。这样一次普通脚本局没碰到边界时，也不会漏过它。

**建议第二轮只拍板三项。**

1. 是否将 `Splinters of the Vermindoom` 纳入 5D-2。我建议纳入，才能用一座初始洞合法演示完整 Skaven 生命周期。
2. 是否冻结一次移动跨两洞分别掷骰，以及这批的跨能力结算顺序为**能力本体优先、再处理过境延迟效果**。建议采用，并把两处明确记为项目裁定。
3. 是否采用**全队位姿通过才扣 Vermintide 的 CP**，同时允许真人选择替换阵容中的原模型，脚本按稳定顺序选。建议采用，覆盖官方布设前提并消除扣费后无处落位的死锁。