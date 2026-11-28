# Batch 5B · Codex 评估反馈

- 来源文件：`b5b_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

**建议 5B 升级到独立的 `v10 / aos4-2026-11-season`。首轮交付 3 张原创对称地图、4 张三阶战术卡、赛季计分与先手权账本，以及两项能在现有 380 分军表里实际触发的能力。** 这套范围可以在一轮开发内收敛。传送、特殊施法骰和官方阿克夏赛季专属机制适合单独放到 5C。

本轮只读检查了源码、两份军表、能力包和官方公开资料。未修改文件、未重跑测试，DeepSeek 调用为 **0**。

## 1. 官方规则核对

| 核对项 | 结论 |
|---|---|
| **两张卡与三阶进度** | 两季都在编军时选两张卡，每张按 **Affray → Strike → Domination** 依次完成。2026–27 官方公开说明确认，每个己方回合每卡最多完成一阶，通常共两阶。2025–26 官方 FAQ 确认符合条件时必须在回合末计分。5B 原创卡采用同样的自动核验，无需回合初宣告。2026–27 有两张官方卡另需战前指定藏身处或目标英雄，属于卡片自己的设置。 |
| **每阶分数与上限** | GW 公开了 2026–27 的 Affray、Strike 各值 **5 VP** 的实例。公开一手资料未覆盖全部卡面及 Domination 分值。5B 原创卡明确设为 **5／5／5 VP**，因此战术分每回合最多 **10 VP**、每军每局最多 **30 VP**。分值写入每个卡阶，便于以后录入经核实的官方卡。 |
| **双回合与主动抢先手** | 11 月官方 FAQ 确认，被规则迫使获得双回合的玩家不受主动抢先手的惩罚。两季 §2.0 建议按同一口径建模：上轮后手赢得先手权并自行选择先打，且落后不足 **11 VP** 时，才记为 `Seize the Initiative`。触发后仅该回合禁战术得分，对手持续被视为劣势方，直到对手主动抢先手。**11 VP 门槛和持续覆盖的两季条文仍需拿官方手册原页签核**，因此先作为原创包的明确配置，不宣称完成了两季官方认证。 |
| **劣势方与 CP** | 核心顺序为**确定先后手 → 确定劣势方 → 发放 CP**。常规按轮初总 VP 判定，落后一方为劣势方，同分无劣势方。双方各得 **4 CP**，当轮生效的劣势方另得 **1 CP**，轮末清零。若启用赛季抢先手覆盖，先算覆盖再发 CP。双回合没有独立扣 CP，变化来自劣势方身份。 |
| **目标点与领地** | 默认是 **直径 40 mm 的圆形标记**，用模型底盘到标记**边缘**的水平距离判定 `≤3″`，无需视线，忽略高度差。等价于底盘到标记中心 `≤3.7874″`。领地的 `within` 检查任一底盘与区域相交，`wholly within` 检查所有底盘完整落在区域内。部署区是战局另设的落位约束，可为领地子集。边界目标点可视为处于两侧领地内，同时不满足任一侧的 `wholly within`。 |

依据：[AoS 核心规则 §§2、7、9、12、32 与指挥规则 §1.1](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [2025–26 官方战术卡介绍](https://www.warhammer-community.com/en-gb/articles/smdux6ly/scourge-of-ghyran-day-4-fanatic-fantastic/) · [2025–26 官方计分 FAQ](https://assets.warhammer-community.com/eng_aos_core%26key_rules_updates_july_2025-vvvbke9cje-x3sjsqlsco.pdf) · [2026–27 官方战术卡示例](https://www.warhammer-community.com/en-gb/articles/ri4x59d9/start-an-aqshian-crusade-with-the-new-generals-handbook/) · [2026–27 战前设置说明](https://www.warhammer-community.com/en-gb/articles/ilauiwfp/threshold-tactics-on-the-new-generals-handbook/) · [2026 年 11 月更新，第 3、14、25、71 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

## 2. 数据模型与回放边界

当前 v9 在 `RollPriority` 时发 CP，用 `Scored` 同时更新控点与 VP。现有 `Objective.radius` 还沿用**到目标点中心的带高度测距**。这些都有历史行为依赖，适合在 v10 单独切换。建议保留无参数 `arena match` 默认 v9，用 `--rules 10 --battleplan-id …` 显式进入赛季包，并保留 `--rules 8/9`。规则版本要在加载部署前选定，才能让自动摆位和手动摆位共用区域校验。 [battle.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/battle.py) · [match_cli.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/match_cli.py) · [replay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py)

| 结构 | 建议字段与用途 |
|---|---|
| `Battleplan`、`Territory`、`DeploymentZone` | 战局 ID／版本、地图、领地多边形、部署区多边形、先手政策、主分条件和封顶、劣势方效果。中立区域由全桌减去双方领地派生。v10 目标点独立保存 `marker_diameter_mm=40` 与 `contest_range_inches=3`，保留旧 `radius` 的历史语义。 |
| `BattleTacticCard`、`CardProgress` | 卡 ID／版本、固定三阶、每阶 VP、受限判定类型及参数。双方战前锁定两张不同卡。回合末从**回合开始时已解锁的阶**各判一次，避免同回合串阶。 |
| `RoundLedger`、`TurnLedger` | 轮账本记录上轮先后手、决策方、选定先手、双回合原因、开轮 VP、持续覆盖与本轮劣势方。回合账本记录开局控点归属、使用 `MOVE` 的单位、布置／重设过的单位、成功冲锋、实际伤害与最后一模阵亡的来源。区域位置从结算时底盘求得。 |
| v10 事件 | 建议新增 `PriorityDecided`、`UnderdogDetermined`、`ObjectivesResolved`、`PrimaryScored`、`BattleTacticCompleted`。继续使用 `CpChanged`。回放头嵌入本局锁定的地图、计分配置、卡定义与能力包，附版本和内容哈希。重播依记录事件恢复，规则包更新后仍能离线重播。 |

首个 `ObjectivesResolved` 在部署能力全部结束后发生，**只定归属，不发 VP**。随后每回合按 **双方回合末能力及伤害完成 → 争夺分配 → 控点结算 → 主分与战术分** 执行。控点平分保留旧主。分配只限制控点结算，战术条件若问“是否有单位正在争夺该点”，仍查原始几何。380 分验收使用已验证的固定部署和先手决定方，完整交替分团部署另排。 [2026 年 11 月更新 §32.1–32.2](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

## 3. 原创战局与战术卡

以下均为**基于 AoS 四版及 GHB 2026–27 战术框架设计的原创对称竞技战局**。桌面为 `60″ × 44″`，坐标单位为英寸。蓝侧区域与地形由红侧绕桌心旋转 180° 得出。`d = x/60 + y/44`。表中的主分按己方回合末累计，独立于战术分。

| 战局 | 红方领地／部署区 | 目标点中心 | 主分 |
|---|---|---|---|
| **横谷争夺** | `y≤16`／`y≤13` | `(30,10)`、`(30,34)`、`(12,22)`、`(30,22)`、`(48,22)` | 控至少 1 点 **2**、至少 2 点 **2**、多于对方 **2**。封顶 **6**。 |
| **双翼要塞** | `x≤23`／`x≤19` | `(12,22)`、`(48,22)`、`(30,12)`、`(30,32)` | 控至少 1 点 **2**、至少 2 点 **1**、多于对方 **2**、控敌方领地点 **1**。封顶 **6**。 |
| **斜线突破** | `d≤0.78`／`d≤0.67` | `(17,12)`、`(43,32)`、`(18,26)`、`(42,18)`、`(30,22)` | 控至少 1 点 **2**、至少 2 点 **2**、多于对方 **1**。本轮劣势方若本回合夺取原属对方的中立点，再得 **1**。封顶 **6**。 |

每图八处地形，由**掩体 `4×3`、遮蔽 `6×4`、可越过但禁停的高地 `4×3`、带不通行窄墙的平整高台组合**各一对组成。先固定几何和朝向，再做 180° 对称校验、目标标记净空校验，以及大底盘和 20 模单位的部署／通道验收。第三张图的劣势加分提供一个可验证的战局效果，无需新增回合中改图的窗口。 [GW 对 44″ × 60″ 匹配赛桌与八处地形的建议](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf)

下表均在己方回合末核验。位置条件只计存活在场的普通单位，明确要求“争夺”时须有实体底盘在范围内，单靠保留归属不满足。

| 原创卡 | Affray | Strike | Domination |
|---|---|---|---|
| **中线推进** | 争夺一个己方控制的中立点 | 控制两个中立点，由两支不同友军分别争夺 | 同时控制一个中立点和一个敌方领地点，两点均有友军实际争夺 |
| **两翼穿插** | 一支友军完全位于中立区，且本回合未被布置或重设 | 两支满足同样条件的友军，分别完全位于不同桌面象限 | 两支本回合未被重设的友军均完全离开己方领地，底盘分别距两个不同桌角 `≤9″`，并由另一支友军争夺己方控制的中立点 |
| **接战夺地** | 一支本回合成功冲锋的存活友军正在争夺一个目标点 | 本回合夺取一个原属对方的点，且一支本回合成功冲锋的友军正在争夺该点 | 一支本回合成功冲锋的友军以近战攻击消灭一支敌军，同时己方控制点数多于对方 |
| **纵深防守** | 己方领地点由友军实际争夺，并保持控制 | 己方领地点与一个中立点均从回合开始保持己方控制，由不同友军争夺，且无敌军争夺这两点 | 满足 Strike 的条件，并在本回合新夺取第三个目标点 |

## 4. 380 分军表能力筛选

两份导出各为 **380 分**。旧能力包有 **5 条已编译、21 条 unresolved**，其中红方 11 条、蓝方 10 条。下表按仓库导出的能力文字盘点，下一步应锁定来源版本与哈希。 [雷铸军表](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/stormcast-380.json) · [鼠人军表](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/skaven-380.json) · [能力包](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/batch2-v8/ability-pack.json)

| 范围 | 条目与理由 |
|---|---|
| **5B 纳入** | **`Stalwart Defenders`**：单位争夺的目标标记完全位于友方领地时，单位控制分 `+3`。直接复用新领地和控点评估器。**`Warpstone Snipers`**：己方射击阶段可发动，本回合未使用 `MOVE` 能力、也未被布置或重设时，仅抬枪档案射程 `+6″`，持续到回合结束。引擎选靶和 ToolAgent 共用同一个有效射程入口。 |
| **5B 清理标记** | `Champion` 四条、`Standard Bearer` 两条属于本地已有机制。标为已由引擎处理，复验 v10 火力与控点结果，避免能力包重复加成。 |
| **5C 优先** | **`Healing Storm`**：祈祷值 4，单体治疗 D3，8+ 转为逐合格单位治疗。两份样本均无祭司，适合用独立祭司档案同时验收普通与强化效果。**`Skitterleap`／`Translocation`** 共用原子重设入口，验证 `>9″`、全底盘落位及重设标记，后者还需强化祈祷效果。**`Ride for Vengeance`** 涉及阵亡历史、可选冲锋重掷及先攻，**`Warpstone Shards`** 涉及 3D6 选弃、总和 13 的特殊分支及反制时序。 |
| **继续 `deferred`** | `Indomitable Loreseekers`、`Synchronised Strikes`、`Bless Weapons`、`Starfall`、`Claw-picked`、`Bile-torrent`、`Filth-crust`、`Rabid-tough`。`Gnawhole` 的地形、传送和替补单位生命周期单独处理。 |

## 5. 跨模块改动与验收

| 范围 | 改动及验收 |
|---|---|
| **规则、部署、回放** | 新增 `season_v10.py` 和赛季预设数据。修改 `model.py`、`battle.py`、`engine.py`、`demo.py`、`squadplay.py`、`live.py`、`replay.py`。定向覆盖首轮先手、平骰、主动／被迫双回合、分差 10／11、劣势覆盖跨轮及倒转、CP 发放顺序、部署后首次控点、40 mm／3″ 边界和高台、跨区椭圆、平分保留归属、两卡同回合得分与禁止串阶。 |
| **能力、AI 与 2D** | `judge.py`、`attack_v8.py` 接两条白名单能力。`render.py` 显示领地、部署区、目标标记与争夺圈、主分／战术分和卡进度。`prompt.py` 将地图和卡定义放稳定前缀，动态传下一阶和缺失条件。`tactics.py` 复用纯控点评估，分别返回已结算归属和当前落位预测。用脚本及模拟选手验证工具无副作用、提示前缀稳定、原菜单编号兼容。 |
| **TTS 与中文** | `tts/scene.py`、`tts/playback.py` 使用协议 2 现有字段投影新地图、得分和进度字幕。旧 Lua 用 `radius` 画圈，Python 为 v10 下发**展示半径**，规则测距留在引擎。`i18n.py` 延续已有简中术语，原创卡用项目命名。TCP 环回覆盖快照、增量得分、断线重连、重复包及原暂停／单步／调速流程。当前工作区未找到 `TS_Save_1503.json`，可用仓库协议 2 和 [中文存档样本](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/phase3c3/TS_Save_3C3.json) 验证兼容，1503 这一份实物存档仍需单独复核。 |
| **端到端** | `match_cli.py` 保留 `--rules 8/9`，新增 v10 地图和卡组选择。计划跑全量单测、复验 **31 份 v1–v9** 历史回放、三张地图各跑一场固定种子五轮脚本局，确保每张卡三阶都在定向用例中实际完成。对照逐事件比分、终局状态、2D 图及 TTS 环回结果。验收入口禁用付费选手和 Judge，**0 次 API 调用**。 |

## 6. 体量与放行建议

**一轮开发的关键路径是部署与控点几何 → 先手及 CP 账本 → 回合末评分 → 回放和观战。** 三张地图、四张卡和两条能力都复用这条链，可在一次开发中完成。最大风险是把实时威胁图的预测控点、回合末确认的归属和历史回放的 `radius` 混用。应先用边界和回放用例钉住三者，再接地图内容。

建议从 5B 切出两组工作：

1. **5C 补完整官方赛季包**。拿到官方手册原页后核签 11 VP 条款及卡面，再考虑怒火／怒气骰、官方地图专属效果和完整部署流程。
2. **5C 补复杂军表能力**。优先做传送重设、治疗祈祷和 `Warpstone Shards`。这些会新增真实决策窗口或骰制分支，适合各自拥有端到端验收。
