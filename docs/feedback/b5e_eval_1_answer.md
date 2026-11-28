**建议升到 `v13 / aos4-2026-11-matchplay-foundation`，拆成 5E-1 和 5E-2。** 五项能力可以收齐，但真实 2000 分专项目前还有三道硬门槛：混合伤害的 Ward 结算、随机攻击次数与分火时序、官方 Battlepack 加载。单个 40 模单位已经能在三张内置地图上合法部署，整军部署和五轮运行仍需用真实军表验收。

本轮只读检查了源码、两份导出和官方规则。未修改或新建文件，付费 API 调用为 0，未重跑全量测试。

## 一、五项剩余能力

实际编译结果是 **18 项已接入、5 项 `unresolved`**。`Bless Weapons` 在导出中的真实 ID 是 **`a212-6778-13b7-6956`**，任务单写成了 `…9656`。审查目录应按真实 ID、文本摘要和所有者校验。覆盖率以两份固定导出的已审能力和武器特性为分母，导出未携带的军队特质、显化档案与赛季规则另行核验。现有两表均无祭司，四项祈祷需要合成祭司档案作定向测试。 [雷铸导出](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/stormcast-380.json) · [斯卡文导出](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/skaven-380.json)

| 能力 | 建议冻结的规则与落点 |
|---|---|
| **Indomitable Loreseekers** | 三个正交原语。① 敌方显化移动时，逐个活体奥法骑士判断：只有本次移动起步就在**该骑士**水平 3″ 交战范围内，才可穿过或停在这个范围内。无额外视线门槛，飞行也检查完整投影扫掠。召唤、重设属于布设，仍执行各自落位规则。用活体几何快照与空间索引筛附近光环，优化器与引擎共用校验。② 仅 `SUMMON` 的施法骰 `+1`，另给 `Banish +1`，与场上额外敌方显化的加值相加。`SummonEffect` 可为已审档案提供能力标签。③ 仅来自显化的致命伤享有条件 `Ward (4+)`。 |
| **Bless Weapons** | 6+ 声明需要一个可见、整队在 12″ 内的友方雷铸步兵目标。12+ 用符合距离与视线的**全部友方雷铸单位**替换原目标列表，包含非步兵，原目标只处理一次。近战 `Attacks +1` 至施法方下回合开始，跳过 `Companion`。 |
| **Filth-crust** | 4+／`Unlimited`。单一可见、整队在 13″ 内的友方斯卡文步兵，近战致伤 `+1`。8+ 再授予近战 `Crit (Mortal)`，两项均跳过 `Companion`，至施法方下回合开始。若武器有多项 Crit，攻击方须在攻击序列开始前选一项并落盘，不能用代码优先级替代选择。 |
| **Rabid-tough** | 5+ 沿同类友方选靶，所有打向该单位的攻击 `-1 Wound`，包括 `Companion`。8+ 再给目标 `+1 Save`，均至施法方下回合开始。现有 `attack_math.batches()` 没走统一 `RuleModifier` 的 Save 查询，需要补上，并与全力防御、Rend 合算后只封顶净正修正 `+1`。 |
| **Bile-torrent** | 4+ 选择可见、**在** 13″ 内的敌军，无须整队进入射程。结算时按目标当前存活模型数逐模投 D6，普通 `5+`、强化 `4+`，每颗成功造成 1 点致命伤。骰面落盘，汇成一个目标池，零成功直接结清。显化与派系地形按这项能力自己的合法选靶条件检查，避免通用筛选器将两类目标一律排除。 |

这里还要补两条已有路径。`magic.summoned_unit()` 当前把显化的 `Move` 固定为 0，不能用现状证明可移动显化受光环约束。验收至少要有一个可移动、可飞行的显化档案。`hit_kind()` 当前先判命中失败，再判 Crit。11 月 FAQ 明确，若骰面达到暴击条件但修正后未命中，即时 `Crit (Mortal)` 仍可触发，`Crit (Auto-wound)` 和 `Crit (2 Hits)` 则无效果。需要把**暴击资格**和**命中成功**分开计算。 [魔法实现](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/magic.py) · [GW 核心规则 §§17–20](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf#page=19) · [GW 2026-11 更新，第 3、5、8、68 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

### Ward 保留一池，按伤害分量结算

现在 `Engine.roll_weapon_batches()` 先把普通伤害与暴击致命伤合并成整数。`AttackPool` 只携带总量，`DamagePoolV12.source` 是字符串，后续 Ward 已无从还原伤害类型。**建议保留同一能力对同一目标的一个逻辑池，在池内记录 `DamageComponent(amount, kind, source)`。** 来源冻结单位 ID、类别和能力 ID，足以判断显化来源，也能在来源离场后复盘。分量还应支持明确的禁止 Ward 标记，供确有此条款的能力使用。

所有目标的攻击骰掷完后，仍按现有 `DamagePlan` 选择池。每点伤害只投一次，取对该点适用的最低 Ward 门槛。例如目标原有 5+ Ward，显化造成的普通伤害用 5+，其致命伤用 4+。若目标原有 3+，两者都用 3+。Ward 后合并未抵消伤害，再进一次该池的分伤、拔模流程。实掷、概率预测和日志必须共享条件判定。 [伤害调度](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/damage_v12.py) · [攻击数学](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/attack_math.py) · [GW 核心规则 §§17.2、18.1](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf#page=20)

## 二、2000 分专项的实际阻塞

| 项目 | 源码结论与放行条件 |
|---|---|
| **通用武器特性** | `hit_kind()` 尚未实现 `Crit (2 Hits)`。一次符合条件的命中骰产生两次独立的致伤、保护与伤害流程，预测也要对这两个命中做条件卷积。`Anti-X` 查**目标**关键词或状态，`Anti-Charge` 查目标本回合是否成功冲锋。不同 `Anti` 条件可累计，同名重复去重。`Charge (+1 Damage)` 查**攻击方**本回合是否成功冲锋。两份 380 表已含 `Anti-Manifestation`、`Anti-Infantry` 和 `Charge`，所以这三项也关系到 380 表完整验收。`Shoot in Combat` 已在选靶生效，`HANDLED_TRAITS` 尚未纳入，应补导入认可和接战回归。 [导入器](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/new_recruit.py) · [GW 核心规则 §20](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf#page=24) |
| **随机攻击与分火** | `Weapon.attacks` 和分火守恒仍依赖固定整数，现有伤害表达式也有窄限制。按 §16／§26，每次宣告攻击能力时，先按模型及武器槽确定随机攻击次数，再分给各目标。建议用有限骰式支持 `D3`、`D6`、`2D6` 和常数偏移，先掷档案再加修正，按每次造成伤害独立生成随机伤害。需要一个带稳定 ID 的候选分配窗口，锁存原骰与总次数，非法重提和断线恢复复用原值。五套对阵中只要有随机攻击武器，这项就必须在专项前完成。 [分火实现](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/advanced_v9.py) · [GW 核心规则 §§16、26–27](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf#page=26) |
| **军表加载与 40 模** | 常驻 `Ward (X+)` 未从导出进入 `Unit.ward`。随附底盘目录只有 **7 个档案**，真实导入还要逐表核验点数版本、加强编制、模型数、装备互斥及巨兽／战争机器档案。只读探针用合成的 40 模氏族鼠在三张空内置图上完成单队部署，约 **54–118 ms**，一次无障碍整队平移约 **69 ms**。当前自动部署用规则网格和贪心顺序，蓝方依赖 180° 旋转。应先锁定派系地形与正式部署顺序，再验整军拥挤场景。自动搜索超时单独报告，保留手工合法部署入口。 [部署逻辑](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/new_recruit.py) · [排阵求解](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/formation_solver.py) · [GW 2026-11 Battle Profiles](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_battle_profiles-zkklb3imsv-mdlgxppjam.pdf) |
| **真实 Battleplan** | `Board` 并未锁死 4／5／6／8 个目标点。阻塞在赛季装载和计分：CLI 在赛季版本拒绝自定义 `--board`／`--battleplan`，预设只有三张原创地图，战术卡 ID 和完成判定也内置。建议新增版本化 Battlepack 加载，显式记录双方领地与部署区、目标点、八块地形的足迹与属性、主分、战术、先手／劣势方和赛季机制。GW 已确认 2026–27 有 12 张战局及 Fury／Rage 机制。若专项选用该赛季，须用能核实的具体战局与规则资料，单凭公开预告无法还原精确地图和计分。 [CLI](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/match_cli.py) · [赛季校验与计分](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/season_v10.py) · [GW GHB 2026–27 官方介绍](https://www.warhammer-community.com/en-gb/articles/yb8viq2m/head-to-aqshy-with-the-new-generals-handbook/) |

仓库目前只有两份 380 分导出。专项开局前应对五组真实配对做**严格预检**，生成能定位到军表节点的缺口报告，包含未支持的能力、武器、底盘或战局条件。任何会影响实际结算的未支持项都应阻止该场被纳入正式审计。五轮跑完只能证明流程走通，逐事件正确性还要核对宣告、原始骰、修正、分池、减员、控点和 VP 的因果链。

## 三、版本、拆分与验收

**先冻结 v12 的递归哈希，再动模型。** 当前 v12 配置投影对 `units` 等分支仍整树序列化，`Weapon` 新增默认字段、把旧 `"D3"` 转成对象，或扩展地形与档案嵌套模型，都可能让 `output/phase5d/acceptance/replay.jsonl` 加载失败。应冻结 v12 的字段与旧线格式，覆盖单位、逐模档案、底盘、武器、动态地形档案、`army_traits` 和军表来源。用现有 **3 份 v10、1 份 v11、1 份 v12** 摘要作金样本，同时验证新增默认字段保持旧摘要、旧受保护值遭篡改必被拒绝。默认 `arena match` 继续 v9，v13 显式启用，37 份历史回放保持原件并全部走 CLI 复验。 [配置投影](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/season_v10.py) · [v12 验收回放](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/phase5d/acceptance/replay.jsonl)

| 切片 | 冻结交付与验收 |
|---|---|
| **5E-1 · 伤害和能力** | v12 哈希冻结、v13 日志边界、伤害来源与条件 Ward、四祈祷及 Loreseekers、Crit 选择与 `Crit (2 Hits)`。以混合伤害多目标、人工拔模、原骰与修正分别落盘、显化起步在一个光环内又进入另一个光环等用例验收。 |
| **5E-2 · 真实军表和战局入口** | 补 `Anti`／`Charge`／`Shoot in Combat`、随机攻击分火、Ward 导入、底盘目录、正式 Battlepack 与多单位部署。对五组配对逐份预检，再用具备 40 模加强队与大底盘的 80–150 模样本离线跑一场五轮，并核验回放。完整五场留给随后专项。 |
| **阶段 6** | 扩到五组军表和已选战局以外的单位、战团、显化及其他规则变体。专项实际用到的能力或计分机制须在放行前覆盖。 |

以当前证据，我给**合并成一轮且一次过审约三成**的工程判断。最容易返工的是随机攻击窗口重投、混合 Ward 误用，以及官方战局用项目计分跑完却被计作正式验收。额度只宜作规划，粗估 5E-1 约 **5–8 个百分点**，5E-2 约 **8–14 个百分点**，后者取决于五组军表和战局资料。以通报的周剩余 **17%**，建议先冻结 5E-1，并行完成资料的只读预检，再锁定 5E-2 实现范围。两段均使用离线测试，TTS 只保留既有回归。