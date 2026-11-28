# Batch 5A · Codex 评估反馈

- 来源文件：`b5a_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

建议把 5A 做成独立的 **v9 核心规则切片**。有三处需要修正原需求：**同一模型的同一武器也可按攻击次数分火；强行突破的 Ward 和拔模在可选移动之后；部署时进入预备队的单位在第 4 轮开始时销毁。** 本轮仅核对条文和代码，未修改项目文件、未运行对局、未调用付费 API。

## 1. 官方规则口径

- **多目标分火，核心规则 §§16–18。** 射击宣告时分配攻击。近战先完成群殴移动，再分配攻击。每项分配按攻击模型、武器档案和目标验证射程、视线及接战资格。11 月勘误要求同一个敌模同时满足距离与可见性。合法可用的武器须纳入攻击，允许把同一武器的攻击次数拆到多个目标。一次全力进攻覆盖整项攻击能力，包括 `Companion`。防守方可指定一个被攻击单位使用全力防御，保护 +1 持续本阶段。**先完成所有目标的攻击掷骰并形成独立伤害池，再由各目标的指挥官选结算顺序，逐目标做 Ward、分配伤害及拔模。** 若两军均有伤害池，主动方先结算自己的单位。 [官方规则 §§5.2、16–18 及 Commands §§6–7](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)
- **Covering Fire／掩护射击，1 CP。** 在敌方射击阶段，由非主动方在主动方用完阶段能力后使用。射手须未接战、当回合未用 `RUN`，且有合法射击档案。先排除所有不可选目标，再按最近底盘边缘距排序。同距由使用者选。若 `Obscuring`、逐射手 12″ `Guarded Hero`、射程或视线排除了所有射击档案，就跳过该敌方单位。只打一个目标，命中 −1，适用于 `Companion`。射手已消耗本阶段指令名额，防守方仍可用全力防御。显化及普通阵营地形排除。若地形代替其上驻扎单位测距与视线，按 FAQ 的驻扎例外处理。另需拆分现有 `ran_or_retreated` 标记，11 月这条指令明确检查 `RUN`，其中包括带 `RUN` 关键词的 `Redeploy`。 [11 月勘误与 FAQ，页 9–10](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=9)
- **Counter-charge／反冲锋，2 CP。** 在敌方冲锋阶段对手窗口，未接战友军复用普通冲锋资格与流程。本回合用过 `RUN`／`RETREAT` 的单位仍受普通冲锋限制。掷 2D6，无预绑目标，最终须有模型落在同一个可见合法敌模的 ½″ 内。成功写入 `charged_units`，失败仍扣 CP。移动型显化也不能自行使用通用指令，除非其 warscroll 明载。四项指令共用两层账本，每军每阶段同名一次、每单位每阶段总计一次。主动与对手窗口共享同一阶段账本。 [官方规则 §14.3、Commands §§1.2、5](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月显化 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=11)
- **Magical Intervention／法术干预，1 CP。** 在敌方英雄阶段对手窗口，与 `Rally` 共存。允许巫师用一个已知 `SPELL` 或祭司用一个已知 `PRAYER`，掷骰 −1。带相应关键词的召唤法术或祈祷可用，`Banish` 不可用，地点能力授予的驱散也不例外。施法修正后达到施法值才开反制窗口。30″ 内有剩余额度的敌方巫师可 `Unbind`，掷骰须严格超过修正后的施法结果。祈祷的原骰 1 仍扣仪式点，原骰 2 经修正为 1 时走正常祈祷分支。 [官方规则 Commands §2、Magic §§1–4](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误与 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=9)
- **Power Through／强行突破，1 CP。** 任意回合末，主动方先用能力，再轮到对手，随后才分配控点并计分。使用者本回合须成功冲锋，且指定一个与其接战、**warscroll 的 Health 属性严格更低**的敌方单位。比较使用单位级 Health 属性，当前剩余血量和全队 HP 总和均不参与。对真正异质且缺少单位级属性的档案，官方通用条文未给出取最大值或最小值的规则。效果先产生 D3 致命伤池，再可选移动至多 `Move`，**整项能力结束后才做 Ward 和拔模**。移动可穿过、也可停在**移动开始时已经接战**的任意敌军交战范围内，也可完全脱战。新敌军的交战范围禁止进入，`FLY` 的通用越过规则须单独处理，仍不能在新敌军交战范围内落脚。普通底盘不能穿过目标模型本体。移动型显化或阵营地形可被选作目标，仍须满足接战和 Health 条件。 [官方规则 §§15.4、18、29、31 及 Commands §8](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月 FAQ，页 10、58](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=10)
- **预备队，核心规则 §§24、24.1。** 预备队由具体能力准许进场。`>9″` 与己方移动阶段是常见能力条件，适合做本项目默认配置。纯水平测距是项目的 2.5D 约定，通用条文按最近底盘点测距。进场须一次放齐全队，落位后禁止使用**该回合移动阶段的所有 `MOVE` 能力**，之后仍可射击和冲锋。通过 `DEPLOY` 进入预备队且仍未进场的单位，在**第 4 大回合开始**销毁。三轮对局若已经结束，不生成该事件。战中被其他能力送入预备队的单位按来源能力处理。 [官方规则 §§2.1、15.1、24](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [官方阵营空降示例](https://assets.warhammer-community.com/ageofsigmar_factionpacks_stormcasteternals_eng_24-cxtpmnmzx4.pdf)

## 2. 数据模型与窗口

| 改动 | 设计 |
|---|---|
| `model.py`、`engine.py`、`attack_math.py`、`attack_v8.py`、`casualties.py` | `DeclareAttack(attacker_id, target_id)` 保留为快捷形式。分火增加 `allocations[(model_id, weapon_slot_id, target_id, attack_count)]`，两种输入互斥。武器使用稳定槽位 ID，校验每一槽攻击次数守恒。`React` 增加防御目标。拆开攻击宣告、攻击掷骰／伤害池、选伤害池、Ward 和拔模，结算期间不重算已宣告攻击的资格。 |
| `battle.py`、`combat_v8.py`、拟新增 `advanced_v9.py`、`magic.py`、`formation_solver.py` | 扩展 `shooting`／`charge` 对手窗口并复用现有 CP 账本。法术干预通过明确的施法上下文修改本次掷骰，无需翻转 `active_side`。强行突破锁定移动开始时的接战集合，走现有逐模扫掠校验。v9 回合末先关双方能力窗口，再处理目标点分配，避免突破后沿用失效的控点选择。 |
| `model.py`、部署导入、`geometry.py`、`squadplay.py`、`tts/scene.py` | 增加预备队来源、进场规则和部署状态。`SetUpReserve` 一次提交逐模坐标与朝向，复用全底盘落位及连贯校验。统一场上单位筛选，覆盖攻击、法术、交战、占位与计分。`SceneLayout` 按完整名单预留墓地槽位，`project()` 隐藏未进场单位，部署事件通过协议 2 的 `upserts` 创建棋子。未进场即销毁只播字幕，进场后的阵亡使用原槽位。 |
| `replay.py`、`live.py`、`match_cli.py`、`agent.py`、`prompt.py`、`tactics.py`、`move_preview.py`、`tts/playback.py`、`i18n.py` | 新增 `v9 / aos4-2026-11-advanced`，新五轮对局默认写 v9。逐一审计 `== 8`／`!= 8`，把共享能力条件迁到 `>= 8` 或明确能力谓词。**回放头版本校验、v7 特例和 v8 的旧事件折叠保留精确版本判断。** ToolAgent 保留单目标工具接口并识别 v9 窗口，脚本与终端支持完整分火和布阵。TTS 字幕使用稳定英文键映射中文。官方简中资料已核实「掩护射击」，其余名称待核对后再标为官方译名。 [GW 简中勘误](https://assets.warhammer-community.com/rules-downloads/age-of-sigmar/aos-rules-updates-v2---september-2024/ageofsigmar_corerules%26keydownloads_battleprofiles_chn_30.09.16.pdf) |

## 3. 验收设计

- **定向规则测试**覆盖同一武器按次数分火、混合档案、全力防御单目标、所有攻击骰先于第一个 Ward、逐目标人工拔模与连贯移除。四项指令覆盖 CP 不足、两层限次和窗口错误。重点验证掩护射击跳过受遮蔽或护卫的最近敌军、冲锋失败仍扣 CP、法术干预的施法／祈祷／驱散边界、强行突破移动期间目标底盘仍占位。
- **预备队测试**覆盖恰好 9″ 拒绝、禁停区、椭圆底盘平台、7 模双邻、同移动阶段禁 `MOVE`、后续射击与冲锋可用，以及部署预备队在第 4 轮开始销毁。
- **端到端**用固定骰流脚本跑完五轮，在单场中断言三类新增机制均实际触发。终端验证分火、目标伤害池顺序和逐模落位。复跑全部单测和 30 份历史回放，再验证 v9 各窗口可从事件原样恢复。将同一份 v9 日志送入 TTS 环回，核对空降 `upserts`、阵亡进预留槽位、分火与指令字幕、重连和去重。

## 4. 需要拍板的三项

1. **预备队默认值。** 建议仅对配置了进场能力的单位开放，默认己方移动阶段、水平底盘边缘距 `>9″`。部署来源默认第 4 轮开始销毁，战役例外由 `Battleplan` 显式覆盖。
2. **特殊档案边界。** 建议 Health 优先读取单位 warscroll，齐质单位允许从单模值推导，缺权威值的异质单位须配置。驻扎式阵营地形用专门测距钩子，首版验收用明确测试档案覆盖。
3. **真人输入范围。** 建议终端提供完整攻击次数分配、伤害池顺序和逐模部署。TTS 本批验收观战、回放及现有快捷菜单，多目标分火编辑器留作独立 UI 切片。
