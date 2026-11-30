# BrainAgent 技术评估与 B1 开工决策

2026-11-30。离线测量于 2026-11-28 完成。评估基线为 Git 根提交 `85caef7` 的规则内核和本机 48 份历史回放。B1 等待用户与 PM 拍板和明确授权。本轮只归档、审查、做离线验证和查询公开 API 文档，付费模型请求为零。[PRD 交接](../specs/BrainAgent-PRD与架构设计.md#brainagent-handoff) · [当前工程基线](../00-project-status.md) · [主线台账](../specs/engineering_playbook.md#main-ledger)

## 接手第一步

| 项目 | 本轮结论与出处 |
| --- | --- |
| 已定事项 | BrainAgent 是策略选手，正式动作沿用同一引擎和事件链。B1 评审按离线范围，付费 DeepSeek 单独授权，TTS 表现层暂缓。v14 属于 Phase 6A-1，BrainAgent 无该阶段交付义务。现有规则、验收和发布权限继续按台账执行。[PRD 交接](../specs/BrainAgent-PRD与架构设计.md#brainagent-handoff) · [总索引](../INDEX.md) |
| 代码 Agent 已核实的事实 | v13 能跑双 380 分官方赛季，具备 2000 分专项日志。已有 339 项单测和 48 份回放验收。ToolAgent 现成菜单能经过若干新窗，Phase 4 的 8/8 来自残局，双向付费镜像来自终补丁前，最终同版镜像及 v12／v13 的付费表现尚无验收。此轮补核了逐单位点数来源、配置摘要冲突和窗口覆盖，见下文。[工程交接回执](../feedback/engineering_handover_2026-11-28.md) · [Phase 4 汇总](../../output/phase4/summary.json) |
| 开工前仍需核实 | 用 PM 同意的固定案例联测候选、权威提交、计分和 P95。对 v13 的完整合规攻击组合、无菜单可用的重设，以及 Phase 6A-1a 的接口和性能收益各留独立验收。官方 API 文档仅能确立协议，授权后才验组合调用、计费及耗时。[v13 回执](../feedback/v13_engineering_baseline.md) · [Phase 6 Round 2](../feedback/p6_eval_2_answer.md) |
| 用户与 PM 决策 | 定首验版本与排期、点数口径、B1 胶水边界和离线验收阈值。B3 之后另定付费限额、联赛和 TTS 验收。跨线取舍由项目总对话收口，详见末节。[PRD 待确认项](../specs/BrainAgent-PRD与架构设计.md#brainagent-decisions) |

**建议的离线 B1 首验**采用 v13 官方 Aqshy 的双 380 分夹具，另取一个 v13 原创战局快照校验计分适配。小桌固定用例覆盖普通走位、绕障窄路、混合或椭圆底盘、20 模连贯、目标被移除、动态地形销毁及相同 `state.version` 的分支隔离。输入从既有回放在提交边界取快照，另用固定初始配置复现。B1 交付点数与估值旁表、候选和静态／几何评分、探针与离线报告。收集几何合法率、可行案例候选覆盖率、控制与伤害预测误差、单次评分耗时。完整五轮选手接线、全窗路由和搜索留 B2。原有 339 项和 v1–v13 的 48 份回放全通，原始字节、配置摘要及终局均需保持。[双 380 军表](../../arena/fixtures/new_recruit/) · [官方 Aqshy 金样本](../../tests/fixtures/matchplay-v13-aqshy-official.jsonl) · [历史测试口径](../00-project-status.md#已复验)

## 接口与向后兼容

### 点数、兵力估值和回放

- `Unit` 与原生 `RosterUnit` 没有单队点数。New Recruit 的导入结果已经有 v13 的 `ImportedRoster.point_breakdown["units"]` 和 roster 源文件摘要。按 `side:node_id` 接到对局单位，双 380 表实际可取雷铸 110／90／180，斯卡文 110／150／120。地形、强化与辅助累进另有账项。已审核档案可能按编制规模计基础价，目录缺项时也可能使用导出值。应带核价来源和目录修订，整军总点数和单队基础值各有用途。[导入器](../../arena/new_recruit.py#L268) · [对局军表入口](../../arena/demo.py#L49) · [预检](../../arena/preflight.py)
- PRD 所谓可选默认值兼容，经内存探针复核会破坏 v13。用临时 Pydantic `Unit`／`BattleState` 派生模型模拟增加 `points=None`，同一官方 v13 金样本的原始配置摘要前缀 `21bcd6fc03e7` 变为 `66cec19594cc`，触发回放头摘要拒绝条件。v12 样本仍为 `8ad1084fb072`，因其对单位字段有递归白名单。除此之外，常规 JSON dump 和嵌套替换／显化事件的兼容也要单独验证。[投影实现](../../arena/season_v10.py#L157) · [回放头校验](../../arena/replay.py#L108) · [兼容与省略规则](../../arena/rules_v13.py)
- 建议 B1 把价值放在每场外置旁表，以版本、源摘要和单位 ID 绑定。区分审核基础点数、导出点数、推算价值和未知，历史日志缺原始军表时走明示的估值分支。用于战力的单位值应定义剩余血量／存活武器和 OC，分别处理预备队、强化、地形、显化及替换谱系。替换单位的新 ID 可追溯到 `replacement_of`，避免把半队视作一份完整购买点数。显化／地形单列边际战术价值，真实点数为零时 PPD 用空值或单列，避免除零。若最终需要持久化点数，由项目总对话安排纳入 Phase 6 的版本化目录与回放契约。[替换实现](../../arena/terrain_v12.py#L188) · [Phase 6A-1a](../specs/phase6_architecture.md#phase6a1a)

### 决策窗口核对

PRD §4.2 表内逐一展开是 **33 个名字**。正常 v8–v13 路径使用其中 32 个，`end_turn_opponent` 的双方先后都复用 `end_turn`，由 `Decision.side` 确定当前一方。按本地 48 份回放的 v8–v13 提交记录，实见 **38 种可提交窗口**。源码另有 `ruling`／`magic_judge` 两种由 `run_match` 直接派给裁判的窗口，合计为 **38 个选手窗口 + 2 个裁判窗口**。这是当前正式五轮流程的核对口径。短局旧 `attack`、Phase 类型的 `start_turn` 和终局 `complete` 不计入选手覆盖目标。用版本、`decision_kind`、实际动作类型和 `Decision.side` 一起路由，单一窗口名无法分辨合约。以下是逐项核对结果。[状态模型](../../arena/model.py#L1125) · [窗口归属](../../arena/battle.py#L74) · [菜单及正式对局](../../arena/live.py#L121) · [裁判分流](../../arena/live.py#L683)

| PRD 窗口 | 现有语义与接入建议 |
| --- | --- |
| `priority` | 有开局控点／地形分配及 Initialize、强制掷优先权、真正选先手三类。只对 `ChoosePriority` 评估双回合和赛季抢先手，不为例行操作启用战略层。 |
| `start_of_round` | v12 起派系地形轮首布设，按菜单、实际布设顺序、障碍与地形尺寸。拐点采样仅作为种子。 |
| `hero` | 施法、祈祷、驱散、集结及该阶段战卷／赛季动作。支持当前审核菜单，监督相应资源与触发上限。 |
| `move` | 常规移动、跑／撤声明、预备队和 v12 Tunnels 原子传送。走路与设置单位需要不同校验，不能走同一个 `Decision.move`。 |
| `shooting` | 原有射击／分火、赛季及审核能力。v13 遇 `BeginAttack` 先选互斥武器组合并锁骰，再另窗分配。 |
| `charge` | 先声明并掷骰，然后看票据决定是否重掷或落位。意图目标仅用于排序，不能在声明时锁死目标。 |
| `combat` | 当前方及 `BeginFight` 候选受先攻／普攻／后攻和已激活状态控制。联同 `combat_abilities`、`pile_in`、`fight_target` 串联。 |
| `end_turn` 与 `end_turn_opponent` | 只实际路由 `end_turn`，双方依次关闭。v9 Power Through、v12 Vermintide、v13 Eruption of Fury 和魔法共用窗口，按命令与资源分流。 |
| `hero_opponent` | 按版本提供 Rally 和 Magical Intervention，准备后续骰池或魔法反制窗。 |
| `move_opponent` | 结束敌移动阶段前可以声明 Redeploy，使用该次随机额度进入 `redeploy_place`。 |
| `shooting_opponent` | Covering Fire 有 CP、目标约束、武器组合与暴击选择。随机攻击可在这一反应流程内结算，不能一律要求先走自己的 `BeginAttack`。 |
| `charge_opponent` | Counter-charge 走引擎资格、CP 与其真实冲锋票据。 |
| `combat_opponent` | 近战前对手能力窗由预备近战状态推进，现有样本主要是结束操作。保留动作类型分流，常规交替挥刀走 `combat`。 |
| `run_place` | Move + 已锁存跑骰的额度与真实跑步语义。 |
| `retreat_place` | 用撤退专用验证，估价退出接战、撤退伤害和 v12 过境伤害，保留同目标多伤害池。 |
| `redeploy_place` | 只使用反应方的票据和锁存距离，为反应方评分。 |
| `charge_place` | 按已掷骰检查逐模路线、可见且符合完成距离的接战与弃冲。 |
| `pile_in` | 按当前交战约束及三英寸路线校验，可跳过。几何落点和触发伤害分开评估。 |
| `power_through_place` | 用专属继续命令，保留原接战集合与伤害续接，也可不移动结束。 |
| `magic_relocate` | `PlaceRelocated` 的逐模重设由战卷落位验证器处理。搜索找不到建议不等于证明无解，菜单可能为空。 |
| `combat_abilities` | 预先处理两方权限、v12 主动能力及 v13 Emberstone 等菜单动作，随后交给原有 fight tier。 |
| `fight_target` | Pile-in 后的攻击／跳过，v13 随机档案可引向 `allocate_attacks`。近战模拟按状态实际决定下一方。 |
| `reaction` | v8 总体反应，v9+ 可按目标选择防御，分火时须分别预测有效档案、保护和资源边际。 |
| `allocate_damage` | 逐模拔除、默认伤亡序及强制连贯损失。不能永远优先保特职，需权衡阵位、控点和后续合法动作。 |
| `select_damage_pool` | v9–v11 目标键，v12+ 以 `pool_id`、owner 和显式 continuation 为准，同一目标可同时有多个池。 |
| `charge_reroll` | 比较保留现有骰与整组重掷结果，使用实际 dice 数、可选落位与可能的反制。 |
| `rally_spend` | 使用已掷可花点数比较回归模型与治疗，维持连贯、武器和 OC。 |
| `magic_counter` | 决策方是对手，比较引擎允许的驱散／放行，考虑共享槽位和实际施法阈值。 |
| `magic_discard` | 根据已有骰按索引选择，考虑原骰反噬与结果效应。 |
| `magic_chant` | 按剩余局势权衡现在应验、强化条件与保留仪式点。 |
| `magic_backlash` | 有时是强制结算，默认提交唯一命令并保留随后的伤害续接。 |
| `score` | 支持主动方和对手的目标／地形分配，v8 可包含回合末能力窗。须区分开门、赋权和记账。 |

| PRD 额外遗漏 | 路由建议 |
| --- | --- |
| `allocate_attacks` | v13 使用现行 `attack_id` 和已有锁存档案、槽位及目标集，候选之中禁止换武器或重掷。 |
| `aqshy_setup` | v13 官方赛季按图选择开局标记，归属和目标只能取真实请求。 |
| `aqshy_twist` | v13 赛季轮首 Twist；崩塌、地火与 coveted pair 按地图动作集处理，含计分变化和目标移除。 |
| `fight_through_the_pain` | v13 由受伤一方决定花多少 Rage，先结算 Ward，再花 Rage 削减未截断伤害，随后按剩余生命封顶并分配。留好该节点的续接。 |
| `start_of_turn` | v13 轮内回合起点的双方 Place of Power 激活／pass，独立于轮首 `start_of_round`。 |
| `place_of_power_choice` | v13 已选英雄和地形后的效果选择，采用此时的真实选项和状态。 |
| `magic_judge` | 人工或指定运行时 Judge 分流。B1/B2 严格夹具走已审核规则，遇需裁定场景报告阻塞。 |
| `ruling` | 人工裁判保留，`Engine.submit(referee=True)` 有显式许可；选手不能代发。 |

`ScriptPlayer` 取首项，`ToolAgent` 已可通过菜单编号提交常规动作及部分较新命令，并有可移动窗预览。单项且不可移动时可直接提交。现有工具只提供有限视野、菜单枚举和概率查询，B2 还要验证 v12／v13 动作族的实际可完成性。当前 `play_window` 对空菜单会拒绝非终端选手，且无 `max_attempts` 的选手被拒后可无限重试。建议 B2 明确 `forced`、`strategy`、`conservative`、`referee` 和 `unsupported` 的行为；验收拆开正常保守动作、预算截断、无合法建议、非法提交、运行错误与运行时兜底。裁判窗、强制窗及主阶段边界均零模型调用。[正式提交循环](../../arena/live.py#L721) · [ToolAgent 入口](../../arena/tool_agent.py#L129)

### 候选、模拟与评分复用

| 接口 | 可复用部分与限制 |
| --- | --- |
| `move_preview.preview` | 支持常规移动、跑／撤／Redeploy 落位、冲锋、Pile-in、Power Through。依赖 `Decision.movable` 与真实票据。它可夹限并修复航点，返回原意偏差、权威逐模路径候选和投影状态。PRD 试探坐标必须以实际逐模落点和提交后的事件验收。单独报告原生合法、修复后合法、无解或超时，不能用丢弃的结果缩小分母。阈值应包含每个固定有解案例至少一个可提交候选。 |
| `formation_solver.plan_formation` | 底盘碰撞、旋转、顺序占位、连贯、地形、Move／Fly、起落位约束沿用现有实现。绕障图只能给采样提示，椭圆扫掠、逐模顺序、陡坡、动态禁区和可见接战条件仍要验证。重设走 `warscroll_v11`，预备队走 `advanced_v9`，地道／替换／轮首布设走 `terrain_v12`。 |
| `move_preview.project` | 只按传入事件做 `apply_event`。移动预览只构造 `Moved` 和部分关闭事件，无权威 `Engine.submit` 的完整过境伤害、多池、死亡触发与续接。骰后命令可用真实的规则投影；含不确定性的枝条须显式标近似，在真实掷骰、反应方、伤害或裁判边界停止／重算。 |
| `attack_math` + `attack_v8` + `advanced_v9` | 共享有效武器档案和解析 PMF，覆盖命中／致伤／保护、v13 Anti-X、随机攻击、暴击、条件 Ward 等。显式传入 `attack_mode`／`ability_source`，用当前合法 slot、目标和已锁计数建档，条件 Ward 保留来源与 normal／mortal 区分。矩阵可预存静态档案，当前射程、交战、遮蔽、修正与 `target.health` 截断应逐状态计算。 |
| 分火与暴击 | 复用 `attack_options`、`select_weapons`、`lock_options`、`declare_attack` 和 `allocated_batches`。为每个实际 `(model_id, weapon_slot_id)` 检查互斥、去重、攻击数量及合法 Crit。各 target 的分配总额要符合实际库存。默认菜单刻意限制组合，能验证的组合比菜单丰富。先枚举少量高价值合法组合，保留可解释淘汰原因。 |
| `tactics.forecast`／`attack_distribution` | 已识别 v13 待攻分火或锁定骰，返回的伤害 PMF 把溢出折到目标当前血量。默认负载或锁骰的一对一预测不代表整场分火结果。其模拟拔模使用静态默认伤亡序，跳过 Fight Through the Pain、触发链和手工选择。报告单位击毁概率和剩余区间。期望值直接当确定性伤害会改变死亡、尾刀、连续行动和战术卡阈值，B2 应用少量代表性离散分支或在复杂触发处切断。 |
| `season_v10.contests`、`battle.score`、`card_status` | 控点函数可表示当前争夺，主分须走对应场景权威入口。官方模式要考虑 `live_objectives`、非粘性地形、实际分配、战术账本、抢先手封锁、战局专属主分及提前结束。官方 `card_status` 仅给卡阶和下一题名，原版有 `projected_met` 等丰富字段；统一投影需用受控调用 `season_v10.end_scoring` 或官方 scoring 谓词做黄金对照。采用 v10+ 目标圈的真实标记／底盘距离，绘图圆环只用于产生候选。 |

[移动预览](../../arena/move_preview.py#L118) · [排阵器](../../arena/formation_solver.py#L296) · [攻击概率](../../arena/attack_math.py#L166) · [分火与锁存](../../arena/advanced_v9.py#L131) · [ToolAgent 预测](../../arena/tactics.py#L70) · [赛季计分](../../arena/season_v10.py#L463) · [官方规则评分](../../arena/aqshy_official.py#L204)

## 性能、几何缓存与搜索预算

### 本机真实状态测量

Apple M1／macOS 15.6.1，Python 3.12.1、Pydantic 2.14.4、Shapely 2.2.0。用 `arena.replay.presentation_timeline` 读取三个已落盘 v13 场景，分别取第一段可行动的 `move` 快照。每个操作预热一次，使用 `perf_counter_ns` 和 nearest-rank P95。浅拷贝 2,000 次、稀疏更新 1,500 次、深拷贝 120 次、JSON 及几何和争夺各 100 次、菜单 8 次、同一合法走位预览 25 次、同一 `Moved` 投影 1,000 次。表中为 **中位数／P95，单位 ms**。

| 操作 | 官方金样本 33 模／6 个 Unit | 5E 验收 105 模／25 个 Unit | M5 153 模／24 个 Unit |
| --- | ---: | ---: | ---: |
| `BattleState.model_copy()` | 0.0015／0.0017 | 0.0015／0.0017 | 0.0017／0.0019 |
| 替换一个 Unit 引用后浅拷贝 | 0.0039／0.0042 | 0.0047／0.0049 | 0.0048／0.0050 |
| `model_copy(deep=True)` | 1.465／1.535 | 1.641／1.707 | 4.092／6.467 |
| JSON 序列化再解析 | 0.642／0.821 | 0.568／0.662 | 1.607／1.871 |
| 新建 `AttackGeometry` | 0.177／0.189 | 0.254／0.275 | 1.082／1.146 |
| `season_v10.contests` | 0.805／0.880 | 2.450／2.724 | 4.347／5.434 |
| 单个合法移动预览 | 5.081／5.625 | 22.420／23.054 | 14.726／15.102 |
| 单个 `Moved` 的 `project` | 1.278／1.341 | 3.924／4.170 | 5.498／5.645 |
| 完整移动菜单 `choose_actions` | 376.406／379.592 | 7,942.677／8,053.429 | 8,451.908／8,621.456 |

三个窗口的 ID 依次为 `1:1:move:35`、`1:1:move:15`、`1:1:move:33`。模型数为快照中在场存活棋模，Unit 数含快照中无棋模的实体。单合法预览取菜单的首个在场多模表示法的 Move，三个单位分别是 3 模 Palladors、5 模训练单位以及 1 模 Yndrasta。所测单动作彼此不同，耗时不能用棋模数单独外推。完整菜单包含引擎构造和审核包检查，P95 只有 8 次重复，属诊断抽样。稀疏更新只替换单个 Unit 和 units 元组，未走规则。预览、投影和菜单均为重复同一快照的热测，未测新分支缓存冷失效、BrainAgent 实现或端到端对局吞吐。[官方金样本](../../tests/fixtures/matchplay-v13-aqshy-official.jsonl) · [5E 验收局](../../output/phase5e2b1/acceptance/replay.jsonl) · [M5](../../output/stress_2000pt/m5/run/replay.jsonl)

保留 12 个分支时，`tracemalloc` 记录的 Python 当前分配约为 **115–117 KiB**（稀疏）和 **2,778–7,665 KiB**（深拷贝）。该读数包含测量期间的 Python 分配，未计 GEOS 原生内存及进程 RSS。生产搜索应使用不可变快照共享，并在确实推进时以少量更新或权威事件生成新状态。不得在共享容器上原地写入。若需要实际试投命令，单独构造分支引擎和随机源，以无副作用的持久化回调运行，真实对局 RNG、日志和命令缓存均独立。对同一随机事件的代表性离散分支应有明确概率并共享已观察结果。[引擎提交](../../arena/engine.py#L245) · [工程原有性能诊断](../feedback/p6_eval_1_answer.md)

### 缓存与 350 ms 预算建议

- **静态板缓存。** 复用 `geometry.board_polygons`／`terrain_polygons`、`formation.footprint`、`terrain_geometry.effective_board`。同图拓扑、目标圈种子按板、规则配置和目标集缓存。将被 Twist 移除的目标及动态地形作为增量图层；落点提示始终按实际快照再验证。
- **动态几何缓存。** 活跃实体足迹按 ID、真实坐标、高程、朝向、底盘尺寸、存活／进场与地形状态建键。跨分支共享几何形状时，命中、视线、接战、保护与阻挡查询仍要包含适用的规则、阶段、命令允许范围及修改器。整份 `AttackGeometry` 带快照和修正语义。可复用同一节点的宽相数据，避免把同一个实例跨枝复用。现有 planner 在预算内按 `id(state)` 等建表。扩展为跨分支预算时，需要持有对象引用或改用安全快照键来防对象 ID 复用，并限制各层缓存大小。
- **负例及测量。** 用同序号不同位姿、不同朝向／高程、显化移除、地形摧毁、伤亡拔模、Phase 切换和同位姿不同遮蔽／射程修正做冷／热等价性测试。记录 LRU 命中与逐出、每节点保留量、RSS、冷／热 P95，以及实际搜索命中或退化次数。[几何](../../arena/geometry.py) · [底盘](../../arena/formation.py) · [占位快照](../../arena/squadplay.py) · [动态地形](../../arena/terrain_geometry.py) · [AttackGeometry](../../arena/attack_v8.py#L20) · [Planner 键](../../arena/formation_solver.py#L296)
- **预算边界。** 深 6、束宽 6、每节点 5 个候选，近似上限为 `5 + 5 × 6 × 5 = 155` 个展开，350 ms 平摊约 2.26 ms／展开，尚未包括根菜单、近战分支或随机结果。小桌完整菜单的实测已超过 350 ms，M5 的一次全量争夺或事件投影也可能用尽单节点均摊。建议先有合法根候选，再用静态分、宽相和少量精算做 top-K 与自适应深度，预算告罄返回已验证的结果。将阶段菜单准备、候选生成、评分和 API 单独打点。若目标是包含菜单的 350 ms 硬截止，必须先交接 Phase 6A-1a 的性能接口并实测，或另行冻结有界菜单接口。
- **合作式限时。** `SearchBudget` 是 ContextVar 下的检查点，`preview()` 会新建自己的 85／235 ms 预算（也接受显式参数）。宿主应传播同一个绝对截止时间和剩余工作量，限制每次预览及排阵花费。已经开始的 GEOS 调用不会由合作式检查抢占。指标区分搜索软限、实际用时、超限原因、降级频次以及候选覆盖。B1 的 3 ms 评分目标可先限定 33 模热路径和冻结的评分分项，大桌单列诊断。[搜索预算](../../arena/search_budget.py) · [预览预算](../../arena/move_preview.py#L142) · [Phase 6A-1a](../specs/phase6_architecture.md#phase6a1a)

## DeepSeek V4.1 Flash 思考模式与成本

| 核查项 | 结论及建议 |
| --- | --- |
| 模型与协议 | 当前 Chat Completions 入口是项目已用的 `/chat/completions`。`deepseek-flash` 服务模型为 V4.1 Flash-1017，Flash 支持图像，官方价格表中 V4 Pro 不支持图像。记录请求 ID 与响应 `model`，联调时确认实际部署和各层能力。 |
| 开关、effort 和采样 | 使用项目当前的原生 HTTP JSON 时 `thinking: {"type": "enabled"}` 放在请求顶层。OpenAI SDK 使用 `extra_body` 传 `thinking`。显式配置 `reasoning_effort` 为受支持的 `low`／`high`／`max`，省略时默认为 high。开启思考时 `temperature`、`presence_penalty`、`frequency_penalty` 会被忽略，建议省略。Flash 的 `top_p` 仅思考模式有效，范围 0.95–1.0。 |
| JSON 和多轮 | `response_format: {"type":"json_object"}` 配合提示中的 JSON 示例。只对 `message.content` 做严格 Pydantic 及跨字段、合法 ID 校验。处理空白响应、截断、缺字段、拒绝、超时和失效计划。无原生 tools 时无需回传 `reasoning_content`。若后续使用原生 tool calling，遵守 Thinking 模式的历史 reasoning 回传要求。日志建议只存用量、最终简短解释、结构化决定和错误原因。 |
| 响应长度与视觉 | 为可见计划预留输出空间，`4096`／`2048` 等草案值要以合法 JSON 完成率和 `finish_reason` 验收。思考 Token 属输出预算，若返回 `completion_tokens_details.reasoning_tokens` 可观察，但不能再加到 `completion_tokens` 重复计费。首个获准联调顺序为纯文本 JSON、思考 + JSON、思考 + JSON + Flash PNG，图像做对照并记录质量、首响及完成耗时。文档支持单项特性，项目尚无组合调用结果。 |
| 缓存 | 可把不变的规则、军表和输出契约规范化为稳定前缀，动态地图或图像放后。L0 全矩阵适合本地检索后仅给当前相关对位。缓存取决于持久化与完整前缀匹配，冷启和不同结构跨层的命中率待测。80% 是目标，预算按零命中保守预留。 |

[模型更新](https://api-docs.deepseek.com/updates/) · [Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) · [思考模式](https://api-docs.deepseek.com/guides/thinking_mode/) · [JSON 模式](https://api-docs.deepseek.com/guides/json_mode/) · [视觉输入](https://api-docs.deepseek.com/guides/vision/) · [上下文缓存](https://api-docs.deepseek.com/guides/kv_cache/)

**保留硬预算的最坏情况预授权。** 现有 `ApiBudget` 会按 Flash、全未命中、输出上限、图像每张至多约 1,024 Token 的口径预留，并用返回用量结账。它只允许 Flash，常规 `match` 的按方调用上限也不等同于美元上限。历史均值 ×2 可用于软预测。若用它放行，长尾请求加上并发、超时后仍在执行的请求，可能穿透硬上限。建议准备每方及整场两级限额，预留全部未决请求的最大费用。为每次调用按版本化费率、文本计数加协议开销、图像上界、本次最大输出配置、失败与重试上界记账。缺失 usage 或超时结果未知时保留额度且限制重试。预算不足时缩小输入／输出、跳过 LLM 或走已验证的离线路径。付费模式显式开关，赛后独立输出真实值和未确认值。[现有预算](../../arena/tool_agent.py#L92) · [本地费用估计](../../arena/agent.py#L21) · [Token 说明](https://api-docs.deepseek.com/quick_start/token_usage/)

当前公开峰时每百万 token 的命中／未命中／输出价格，Flash 分别为 **$0.006／$0.30／$1.20**，V4 Pro 为 **$0.044／$1.32／$3.96**，谷时减半。以 Flash 每次 20,000 个未命中输入和 4,096 个输出上限举例，单次峰时最多约 **$0.01092**，8 次约 **$0.0873**，超过每方 $0.08 的提议。PRD §2 使用每方口径，而 §7 B4 写「单局」口径，规格需要同时定每方、整体与联赛总额。[官方定价](https://api-docs.deepseek.com/quick_start/pricing/) · [PRD B4](../specs/BrainAgent-PRD与架构设计.md#brainagent-milestones)

## B1–B5 建议切分与验收

| 阶段 | 建议范围 | 放行证据 |
| --- | --- | --- |
| **B1 离线工具底座** | 点数旁表及缺失来源、少量有意义的移动候选、可解释的计分／风险特征。先实现薄版 v13 评分，地图拓扑、全对位和全部战术卡平滑价值按已定用例渐进。 | 冻结双 380 分军表和两类 v13 快照。既有 339 项与 48 份回放通过，输出候选 100% 权威接受，每个指定有解例至少一个可提交解，原生/修复、偏移及失败分母可审计。安全的规则投影和期望伤害对照既有金例。33 模热路径 `V(s)` P95 <3 ms 列作待确认门槛，大桌独立报告。 |
| **B2 纯搜索选手** | B2a 先接插件式选手及全窗确定性基线，兼顾新窗的受限保守动作。B2b 再加有界束搜索，优先移动和锁骰后攻击，再选择冲锋／交替近战试点。首轮可参考深 1–2、束宽 2–4 的可测配置。 | 每个实际选手窗及裁判边界有定向案例，打满预先固定的 v13 三图互换阵营／先手对阵，非法提交、崩溃和外部请求为零。记录所有预算退化和覆盖。Phase 4 8 道原版残局在固定版本单独复验，可保留拟议 ≥7/8。对 script 记录配对胜率及 VP，100% 胜率作为待评估的效果指标。 |
| **B3 L2 协同和 API 适配** | B3a 先用离线模拟响应验证意图型别、状态过期、JSON 错误、重规划次数、最坏预算和退路。B3b 经授权再小额验证 Flash 文本，随后比较 thinking 与图像配置。旧 `ai`／`tool-ai` 路径保持独立。 | 假客户端覆盖预算并发、缺失用量、空 JSON、截断、过期意图和服务异常。再记录获准的配对小样、首响／完成时延、用量、合法率和跨单位协同行动证据。6 局只用于摸底，胜率结论留正式联赛。 |
| **B4 L1 与 Monitor** | 先实现策略优先权及触发式重规划，版本化管理记忆和触发冷却，限定每方各层的调用次数、总费用、图像开关和时延。选手日志只记已提交结果及可公开说明。 | 对 B2/B3 做同种子消融，按场景分档报端到端和 P95。先约定耗时是否含模型、菜单和 TTS。预算峰值以每方、全局分别算，TTS 协议 2 中文环回作为需用户定档的里程碑，实机验收保持独立。12 局可验证趋势。 |
| **B5 题库、联赛与受控复盘** | 先冻结固定种子、配对双方、战局、验收样本和统计口径，再扩展至 48 道题及正式联赛。调权使用训练题，冻结集仅评估。复盘建议放独立产物，审核后再纳入版本化经验库。 | 48 道盲测题按同一评分口径报告 ≥90% 目标及各类分数。正式联赛要预设互换阵营／先后手配对、平局处理、样本量和置信区间。消融报告 Search、L1、L2 的配对胜率与净 VP 差，并记录运行失败和预算。付费编排与复盘另授权。 |

据 Phase 4 原始材料，`8/8` 与 `7/8` 对应残局，旧基线臂复用，并有部分结果在终版加速前完成。初期对比应分别保存规则版本、对局起始态、军表／能力包摘要、两边版本和种子，避免用旧镜像的汇总成本或胜率代表当前 v13。12 或 6 局的比例以离散结果和区间表示，作为后续试验设计的输入。[Phase 4 实测](../../output/phase4/summary.json) · [历史交接](../history/阶段性开发指导.md#toolagent-baseline)

## B1 开工前由 PM 在规格冻结的事项

1. **排期及兼容承诺。** B1 是否可与 Phase 6 并行，首验是否采用 v13，选手的 v8–v12 是完整覆盖、仅冒烟还是延期。历史 v1–v13 复原兼容单独立项为硬门槛。v14 何时接入及依赖 6A-1a 的哪些受审接口。
2. **点数来源和用途。** 确认 B1 采用外置查表、点数 provenance 和估值口径。明确强化、辅助费、未入场／失效预备队、显化、地形、替换及零点数的处理。确认原始军表缺失或摘要不匹配的行为，以及是否延后到 v14 持久化。
3. **范围和允许改动。** 冻结 B1 只做离线知识、候选、评分与验证入口。明确是否可新增测试夹具、只读适配入口和指标旁路。写清 B2 前不加入正式 `brain` 玩家、API、TTS、回放载荷，也不把 Phase 6 的菜单重构作为 B1 隐含工作。
4. **样本、可行性和度量。** 指定首验的军表、地图、提交边界快照、代表性模型规模、固定种子、正反例，候选权威校验和超时／无解边界。冻结「修复偏差 ≤0.5″」的参照对象、分母和上限，约定评分分项、P95 冷热、机器条件和端到端计时边界。明确 `3 ms` 与 `350 ms` 分别适用哪些场景及算法层，给 105／153 模单设性能口径。
5. **规则缺口行为和跨线责任。** 固化候选动作和窗口策略覆盖 38 个选手窗的验收时点，空菜单和裁判行为如何处置，以及未来从 6A-1a 接收性能优化、目录与回放工具的责任边界。涉及 v13 哈希冻结或全局菜单重构，回报项目总对话拍板。
6. **后续里程碑权限。** 明确 B3/B4 的每方、整场、联赛预算、重试与阻断策略，B4 的 TTS 环回时间与公开中文解说风格，视图和正式模型联调的授权。B1 完成后仍按后续切片逐项获准。

**PM 归档建议。** PRD 已按交接要求原样迁移。下次修 Spec 时，将其中旧相对路径 `../arena/` 和 `../output/` 调整为 `../../arena/` 和 `../../output/`、`specs/engineering_playbook.md` 调为同级、阶段指导链接调整到 `../history/`。总索引及 Phase 6 文档的旧地址可经现有迁移入口跳转，由 PM 统一更新直接链接。[项目总索引](../INDEX.md) · [PRD](../specs/BrainAgent-PRD与架构设计.md)
