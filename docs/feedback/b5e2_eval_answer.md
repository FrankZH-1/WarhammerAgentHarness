**建议冻结两个切片，继续使用 v13。** 5E-2a 交付随机攻击、真实军表导入和可复验部署。5E-2b 交付 Aqshy 赛季规则与五张战局，内部再设两道验收门。正式开局的共同红线是，军表、战局和计分规则的阻塞项全部清零。

本轮只读。仓库内核实到 **37 份 v1–v12 回放**和两份 380 分原始导出，10 份 2000 分原始导出与五张战局的机器可读配置尚未入库。以下部署判断基于源码，尚未用实表测量耗时。本轮未修改或新建文件，未调用付费 API。

## 1. 版本边界

**保留 `v13 / aos4-2026-11-matchplay-foundation`，但兼容门槛从 5E-2a 开始设，不等 5E-2b 收官。**

- 固定现有 v13 基础战局的配置投影、默认行为和事件折叠。新增随机档案、Battlepack、窗口与事件均由配置显式启用。新字段缺省时，已有 v13 基础战局的摘要和行为保持兼容。
- Aqshy 配置单独携带 `battlepack_id`、配置版本、规则资料版本及内容摘要。回放头嵌入实际使用的快照，复盘时不重新加载当前目录里的战局和军表。现有 v13 摘要整块序列化若干嵌套模型，直接增加默认值会改变摘要。 [配置投影](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/season_v10.py) · [回放头](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py)
- 5E-2a 固定一个 5E-1 基础回放样本和一个随机攻击样本。5E-2b 再加入 Aqshy 样本。37 份旧回放原件及 SHA-256 继续锁定。扩大 `Weapon` 验证范围后，旧版头和事件仍须拒绝旧规则不支持的骰式。默认 `arena match` 继续 v9。

如果后续确实需要同一份无 Battlepack 的 v13 输入在新代码下改判，再升 **v14**。目前的范围可以通过显式启用避免这类冲突。

## 2. 随机攻击与分火

**存储层保留受限 `int | str`，计算层解析为不可变的 `(count, sides, flat)`。** 整数继续写整数，`"D3"`、`"D6"` 继续原样写。只接收本批列出的合法形式，为骰数和偏移设上界。复合骰用真实卷积分布，`2D6` 不能按 `2…12` 等概率处理。随机伤害每次造成伤害时独立生成，记录各颗骰面。GW §§16、26、27 支持在宣告攻击能力时按模型生成攻击次数，生成后应用特征修正，再完成此项宣告的目标分配。 [GW 核心规则 §§16–17、26–27](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf)

| 入口 | 冻结行为 |
|---|---|
| **固定攻击次数** | 保留现有一步 `DeclareAttack`，无需额外窗口。 |
| **随机射击／Fight** | `BeginAttack` 先校验参战武器、合法目标和互斥武器选择，随后按 `(model_id, weapon_slot_id)` 一次生成并锁存攻击次数。Fight 在 pile-in 完成后进入这条路径。`AttackCountsRolled` 记录稳定 `attack_id`、原骰、修正与最终次数。 |
| **攻击分配** | 窗口只接受当前 `attack_id` 的 `DeclareAttack`。允许单目标快捷方式或分火，逐槽总数必须守恒，并校验 `CritChoices`。声明完成后才进入反应和攻击骰。非法重提、恢复及重复命令继续使用原骰。窗口内不得撤销换单位或结束阶段。 |
| **Covering Fire** | 先校验最近合法目标、并列选择、CP 和暴击选择。目标已锁定，同一提交内生成次数、分配到该目标并扣费一次。保留反应窗口，无需额外分配窗口。 |

当前 `attack_options()` 按目标生成批次，随机次数不能放进这条循环。未锁存时，预测应对每个可能的攻击次数加权汇总伤害分布。已锁存后，按实际次数与分配计算。2a 同时给攻击结算传入明确的攻击类型和能力来源，避免 2b 的回合末近战被 `phase == "combat"` 判断成射击。 [分火与攻击批次](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/advanced_v9.py) · [概率分布](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/attack_math.py)

**次元闪电炮需要单列预检。** GW 公开过的档案中，它的 `2D6` 武器限打同一目标，命中直接造成致命伤。档案还包含可能带来自伤的强化。应以锁定版本的现行战卷确认这些条款。若仍适用，须实现对应分火限制、伤害路径与延迟自伤，才能让包含该炮的军表通过正式预检。 [GW Skaven Faction Pack](https://www.warhammer-community.com/wp-content/uploads/2024/07/4VkQYYs8GQli8mnX.pdf)

## 3. 混合底盘、预检与整军部署

当前 `ModelGroup.base_variant` 已有承载能力，但 New Recruit 导入总是生成默认变体。部署器用每个单位的最大底盘尺寸铺方格、按军表顺序先到先放，并对蓝方套用 180° 坐标变换。它还在普通军队落位之后配置派系地形。混合底盘的小模型可能被排得失去连贯，40 模块可能找不到适合的行列，而 160 mm 底盘需要的连续空间可能已经被占掉。 [军表导入](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/new_recruit.py) · [现有部署器](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/squadplay.py) · [装载顺序](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/demo.py)

建议冻结为三层：

1. **目录与编制校验。** 用版本化官方目录覆盖 45 项档案，按稳定单位和模型组 ID 绑定底盘，逐组核对角色、数量、加强规则和点数。`Ward (X+)` 仅导入明确的常驻特保，条件特保仍走能力规则。另有一个必须查清的真实差异：11 月 `Plaguepack` 单位规模列 **5**，底盘栏却列出 **6 个底盘**。旧版 GW 战卷把 Skritter 记作 token。应核对本赛季战卷和导出节点，再决定其身份与底盘归属，不能把底盘数直接当战斗模型数。预检也须覆盖 11 月新增的辅助单位累进附加分。 [GW 11 月 Battle Profiles](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_battle_profiles-zkklb3imsv-mdlgxppjam.pdf) · [GW 旧版 Skritter 战卷](https://assets.warhammer-community.com/eng_01-04_aos_other_rules_legends_compendium-ayxvpdwbhd-op9l85twi1.pdf) · [GW 11 月勘误 p.25](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=25)
2. **确定性全军规划。** 直接读取双方世界坐标下的 `MultiPolygon`，按有效部署顺序预留固定地形和派系地形。先规划候选最少的大底盘与大队，再排其余单位。对每个连通区尝试多种方向与行列比例，按真实底盘逐模检查净空、角度和连贯性。有限回溯只撤销尚未提交的规划。最终以官方部署顺序逐步提交，手工部署走同一验证器。分裂领地可以容纳不同单位，同一单位跨区仍须符合连贯性。
3. **严格预检。** 输出可定位到军表节点的 JSON 问题清单，覆盖能力、武器、底盘、点数、编制、战局与部署。区分 `invalid`、`unsupported`、`timeout`，不能把搜索超时当作无合法部署。2a 可报告「部署验证通过、赛季机制待接入」，此时正式对局入口仍须返回非零。

## 4. Aqshy 最容易出错的结算点

- **Fight Through the Pain 在 Ward 后、分伤前。** §18 把 Ward 定为第 1 步、分伤定为第 2 步，赛季能力触发于分伤前。FAQ p.25 另明确 Rage 骰一次性花完。冻结顺序为 `选池 → Ward → 对剩余伤害一次性选花费或跳过 → 分伤／拔模`。现有 `roll_ward()` 提前按剩余生命截断，必须把截断推迟到减伤之后。测试例：Ward 后剩 8 点、目标剩 3 血、Rage 移除 4 点，结果仍应致死。显化、派系地形和空池不弹窗口。 [GW 核心规则 §18](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf#page=20) · [GW 赛季能力原文](https://www.warhammer-community.com/en-gb/articles/yb8viq2m/head-to-aqshy-with-the-new-generals-handbook/) · [GW 11 月 FAQ p.25](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=25)
- **Eruption of Fury 需要独立的回合末续接。** 保持 `end_turn`，复用近战攻击与合法反应，攻击次数由 Rage 花费给定。保留自然 6／1，但关闭 Crit。按宣告时的接战集合和 FAQ 资格形成敌方池，全部结清后才结算不可 Ward 的自伤，再回到原回合末窗口。不能误发普通 `FightFinished` 或提前计分。公开规则写的是在伤害序列之后直接分配自伤。建议用一个明确的直接分配标记，避免通用池路径误开 Ward 或 Rage。FAQ 对“设置时已分配伤害”的回答可作旁证，Eruption 自伤与减伤的交互应单列裁定测试。 [GW 赛季能力原文](https://www.warhammer-community.com/en-gb/articles/yb8viq2m/head-to-aqshy-with-the-new-generals-handbook/) · [GW 11 月 FAQ p.25](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=25)
- **Avalanche of Ash 保留原始地图，事件移除活动目标。** 现有 `Board.objectives` 至少要求一个目标点，计分又直接遍历它。建议新增 `ObjectiveRemoved` 和活动目标视图，折叠时清理当前控制与分配，保留历史快照和原始地图摘要。必须测到 **1 点、0 点及地形控制兜底**。`Into the Fire` 也需要共享正式地形控制，而现有战局主要围绕目标点计分。 [Board 模型](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/model.py) · [现有计分](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/season_v10.py)
- **部署、轮初、回合初、回合末分别落盘。** hideout 由对手在其领地选，fugitive 可选预备队 Hero，二者都在部署后、首回合决定前。先冻结启动时序，再接 `Simmering Rage`、Twist 和双方 `Activate Place of Power`。`Dizzying Rage` 只授予临时反制／驱散权限。战术账本记录实际分配伤害及其阶段、回合初控制与接战、击杀来源和每张卡的进度。不能沿用原创战局的四张卡、主分上限和双回合惩罚作为 Aqshy 默认设置。 [GW 战术与 Place of Power](https://www.warhammer-community.com/en-gb/articles/ilauiwfp/threshold-tactics-on-the-new-generals-handbook/)
- **五张图各有独立验收。** BP1 验证 PoP 控制触发和领地外加值。BP2 区分第 1／2 轮计分及回合初归属。BP3 验证逐点折叠和归零。BP5 验证奇偶轮配对与互换。BP7 锁定 12″ 约束的原文量词，并验证同时邻近多块燃烧地形时的伤害次数。距离一律绑定所测实体的几何基准。未公开的图面和战术全文以总指挥核验过的原始资料为输入。

## 5. 切片验收与额度

| 切片 | 放行红线 | 额度粗估 |
|---|---|---:|
| **5E-2a** | 五组原始军表先完成结构化缺口盘点。随机攻击、分火、断线恢复、混合底盘、40 模加强与 160 mm 大底盘通过定向用例。至少用一组真实大表跑整军自动部署及手工复验，并报告耗时。 | **5–8 个百分点** |
| **5E-2b** | 内部先验赛季窗口和伤害续接，再验五图及六卡。五张图的几何和规则用例全绿，至少一场 **100+ 模真实军表**完成 Aqshy 五轮，其恢复状态与终局一致，全链路正式预检为零阻塞。 | **9–15 个百分点** |

这些是工程估计。实表入库并完成盘点后，2a 有较高把握一次过审。2b 若把赛季状态机和五图六卡放在同一道验收门，把握明显更低。**以周剩余 10% 计，建议本周只承诺 2a。** 两段都保留全量测试、37 份旧回放原件校验、0 付费 API 和零 TTS 改动。