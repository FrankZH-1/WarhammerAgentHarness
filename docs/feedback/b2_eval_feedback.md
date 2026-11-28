# Batch 2 · Codex 评估反馈

- 来源文件：`b2_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

建议做 **v8**，分两步交付。先接移动、Fight 和四个指令的决策窗口，再接逐模射击、地形与样本能力。**本轮只做了条文和代码核对，未修改项目文件。**

## 规则核对

| 机制 | AoS 4 与 2026 年 11 月口径 |
|---|---|
| **Run / Retreat** | `Run` 由未交战单位声明，反应结束后掷 D6，最多移动 `M + D6`，沿途不得进入交战。`Retreat` 由已交战单位声明，产生 D3 致命伤，可穿过交战范围，最多移动 `M`，终点须离开全部敌方交战范围。D3 先入池，按 §18.0 在能力效果结束后结算 Ward 和分配伤害。11 月 FAQ 明确，底盘相贴后径直撤开恰好 3″ 可以脱离。`Shoot`、`Charge` 查的是**本回合是否使用过带 `RUN` 或 `RETREAT` 关键词的能力**。`Normal Move`、`Run`、`Retreat` 共用每单位每阶段一次的 `CORE` 限额。 [核心规则 §§5、14、18](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月 FAQ §§7、26](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **Pile-in** | 已交战时，从**任一已交战敌军**中选定目标。每模最多移动 3″，终点到该目标单位的距离不得增加，全队须保持与**所有**原已交战敌军的交战，也须保持连贯。成功冲锋过但当前未交战的单位仍可声明 `Fight`，随后可向任意方向涌入，最后按新位置选攻击目标。11 月把 `Fight` 的交叉引用修正为 §15.3。 [核心规则 §§14.4、15.3](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **Guarded Hero** | 非 `MONSTER`、非 `WAR MACHINE` 的 `HERO`，位于友方非英雄单位的交战范围内时，受到射击的命中 −1。`INFANTRY` 英雄才额外获得 12″ 保护，11 月明确由**每个射手模型**分别判断。两个样本英雄都有 `HERO` 和 `INFANTRY`，满足邻近友军条件时即可生效。同一射击单位可以有部分模型能打、部分不能打。 [核心规则 §25](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误 §25](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **Strike-first / Strike-last** | 同时拥有时抵消。双方用完非 `FIGHT` 的战斗阶段能力后，确定已交战的先攻单位。先攻打完，**主动方重新选下一次激活**。进入后攻时，**延续正常交替顺序**，由上一位选手的对方先选有资格的后攻单位。后攻是否被挡，检查仍在交战且尚未 Fight 的非后攻单位。现有“两次跳过就结束近战”要改为按实时资格推进。 [核心规则 §§13.1、19](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误与 FAQ §19](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **All-out Attack / Defence** | 各 1 CP。进攻方在自己声明 `ATTACK` 后使用，**仅本次攻击能力**命中 +1，明确适用于 `Companion` 武器。防守方在对手声明 `ATTACK` 后，由被选中的单位使用，保护 +1 **持续到本阶段结束**。反应由声明能力的一方先选，双方连续放弃才关闭。指令每阶段**每军每种一次、每单位总计一次**。11 月 FAQ 确认反应能力也受 Rule of One 约束。 [高级规则 Commands §§1.2、6–7](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误 §§5.2–5.3](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **Rally / Redeploy** | `Rally` 为任意英雄阶段、1 CP，选未交战友军。投 6D6，有至少一名存活乐手时**可额外投一骰**，多名乐手也只加一骰。每个 4+ 得一点，可混用治疗与回场。回一模按单位的 Health 特性付点，代码中应取**单模** `max_health`，并检查 §22.0 的原有邻居与接战限制。`Redeploy` 为**对手移动阶段内**、1 CP，主动方用完该阶段的能力后、切入射击阶段前执行。未交战友军可用，**没有 9″ 门槛**。移动至多 D6″，不能穿过或停在敌方交战范围。它带 `RUN` 关键词，这颗 D6 不属于具名的 `run roll`。 [高级规则 Commands §§2–3、Command Models §2](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误 §22、Commands FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **Cover / Obscuring** | `Cover` 对位于地形后方或整队完全在地形上的目标施加命中 −1，射击、近战都可触发，目标本回合成功冲锋或有 `FLY` 时豁免。同名 Cover 不叠加。`Obscuring` 在同样的地形位置条件下，阻止**位于目标交战范围外的敌军单位**选择它为射击目标，目标有 `FLY` 时豁免。成功冲锋只豁免 Cover。判定 `behind` 时忽略**攻击模型**交战范围内的地形部分，须独立于地图墙体的通用视线判定。2025–26 赛季的 1″ 遮蔽规则属于另一套战包。 [高级规则 Terrain §§1.1–1.2](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月通用地形勘误](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |

## 建议交付范围

1. **先交付阶段窗口、移动和指令。** 分开记录每阶段 `CORE` 使用、每阶段指令使用、本回合 `RUN` / `RETREAT` 和成功冲锋。复用 v7 的逐模路线校验，为普通移动、撤退、Redeploy、Pile-in 分别传入路径和终点约束。Fight 按「选择单位 → 可选 Pile-in → 选攻击目标 → 反应 → 结算」推进。Rally 将掷骰和花点分开，退回非法选择时保留原骰值。
2. **随后交付逐模射击、地形和两个样本法术。** 当前本地与 DeepSeek 能力包都只有 3 项通过、27 项待处理。建议加 `Thundershock` 和 `Warpgale`。前者在红方导出里是施法值 6、可见敌军 12″、致伤 −1，持续到**施法方下次回合开始**，现有回合末过期逻辑不够。后者在蓝方导出里是施法值 6、可见敌军 18″、本回合余下时间 `Strike-last`，可直接验收优先级机制。Guarded Hero 与乐手走本地通用规则，避免能力包重复执行。 [红方导出](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/stormcast-380.json) · [蓝方导出](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/skaven-380.json) · [当前能力包](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/phase3c2/abilities-local.json)

**建议升 v8。** 新增的阶段窗口、首次反应方、指令账本和效果期限都会改变事件含义。尤其是旧日志的 `AttackDeclared` 默认防守方先反应，`guard` 只对本次攻击生效。v8 应显式记录新语义，v1–v7 按原事件还原。

## 文件、测试与拍板项

- **预计文件** · `model.py`、`battle.py`、`engine.py`、`live.py` 管状态与决策窗口。`geometry.py`、`formation_solver.py`、`squadplay.py` 管移动、地形和逐模攻击。`magic.py`、`judge.py` 管回场与能力编译。`replay.py`、`tts/playback.py` 管历史还原和字幕。
- **定向测试** · Run 后禁射禁冲、同阶段重复 Core；Retreat 恰好 3″、Ward 与拔模；Pile-in 选非最近敌军、逐模不远离、保留多队接战、冲锋后脱战再涌入；先攻结束切回主动方、后攻延续交替、双标签抵消；混合 12″ 的逐模射击、Cover 叠加与豁免、Obscuring 内外边界；反应先手、Defence 跨两次攻击、两层限次与 CP；Rally 六骰或七骰及回场、Redeploy 在 9″ 外可用；v1–v7 回归与 v8 无重掷复盘。
- **两项需要拍板。** 第一，建议 v8 正式对局同步改用官方 CP 账本，每轮双方各 4 CP、落后方另加 1、轮末清零。当前测试战役默认每轮各发 1 CP，会明显压低四个指令的使用频率。第二，建议本批保留现有**单次攻击选一个目标单位**的接口，仍做逐模合法性和修正。若要求完整支持同一次 Fight 或 Shoot 拆分多个目标，应列为独立切片，因为它还会改变反应窗口、伤害池和拔模结算。 [高级规则 Commands §1.1 与核心规则 §§16–18](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf)
