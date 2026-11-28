# Batch 5C · Codex 评估反馈

- 来源文件：`b5c_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

**建议 5C 升级到 `v11 / aos4-2026-11-warscrolls`，继承 v10 的地图、战术卡与计分，交付 6 项能力和一场约 60 模的离线五轮验收。** 将战团多目标增益、显化专项规则和 Gnawhole 套件留到 5D。5C 最大的风险在于几个跨命令的结算窗口，以及 v10 配置哈希的历史兼容。

本轮只读核对了两份 New Recruit 导出、现有引擎和官方资料。未修改文件、未重跑测试，未调用 DeepSeek。

## 1. 规则核对与范围

### 5C 必做

| 能力 | 核对结论与实现边界 |
|---|---|
| **`Skitterleap`** | 施法值 6，`UNLIMITED`。声明时选一支可见、**全队底盘完全在 13″ 内**的友方 `SKAVEN HERO`。这是鼠人法术学派的法术，灰先知是样本中的施法者。施法成功且未被反制后，才让施法方选重设坐标。`UNLIMITED` 允许其他合资格巫师使用，同一巫师每阶段仍受同名能力限次和施法次数约束。 |
| **`Translocation`** | 祈祷值 4，声明时选一支可见、全队底盘完全在 12″ 内的友方 `STORMCAST ETERNALS`。祈祷应验后开同一个重设窗口。**8+ 强化针对打向该单位的攻击**，命中 `−1` 持续到**本大轮结束**，与掩体等修正共同参与命中封顶。导出没有 `UNLIMITED`。 |
| **`Healing Storm`** | 祈祷值 4，`UNLIMITED`，声明仍须选一个合格目标。普通效果对目标治疗 D3。8+ 时改为对**每支**可见且完全在 12″ 内的合格友军各执行一次 `Heal (D3)`，原目标符合条件时只处理一次。按卡面逐单位执行的语义，建议每单位**独立掷 D3 并落盘**。未找到对此卡掷骰粒度的单独官方 FAQ。核心 §18.2／21 规定治疗移除单位当前分配的伤害点，多模型单位通常只有一个存活模型承载未满伤害池，治疗从这里扣除，溢出舍弃。阵亡模型走独立回场规则。 |
| **`Warpstone Shards`** | **每名灰先知每个己方英雄阶段一次**，依据导出的时机和核心 Rule of One。激活后只替换本阶段下一次施法掷骰。3D6 不可修正或重掷。**弃骰前已有两个或以上的天然 1，立即施法失控**，这是 11 月 FAQ 的明确裁定。原始总和 13 自动成功、不可反制，等法术完整结算后再承受 D3 致命伤。其他结果由玩家看完骰面后选弃一颗，保留两颗走阈值和反制流程。 |
| **`Ride for Vengeance`** | 友方任一 `WARRIOR CHAMBER` 单位曾被销毁后，风暴圣骑可在看完冲锋骰后、落位前选择重掷**整组**，只能重掷一次。历史必须来自实际销毁事件，减员、离场传送和仍在预备队都不能误触发。只有成功完成冲锋才取得同回合 `Strike-first`。用实时派生条件接现有近战排序，双方用完非 `FIGHT` 能力后再确定先攻序列，并和 `Strike-last` 按既有规则抵消。 |
| **`Starfall`** | 雷铸法术，施法值 7，指定 18″ 内可见的敌方 `INFANTRY` 或 `CAVALRY`。到施法方下次回合开始前，目标冲锋少掷一颗、最少一颗。普通冲锋与反冲锋共用骰数入口。11 月 FAQ 明确**改变骰数不属于点数修正**，若同时可以重掷，就重掷调整后实际使用的骰数。 |

依据：[Skaven 官方阵营档案](https://www.warhammer-community.com/wp-content/uploads/2024/07/4VkQYYs8GQli8mnX.pdf) · [Stormcast 官方法术与祈祷档案](https://assets.warhammer-community.com/ageofsigmar_factionpacks_stormcasteternals_eng_24-cxtpmnmzx4.pdf) · [风暴圣骑官方战卷预览](https://www.warhammer-community.com/en-gb/articles/PllTiC7s/stormcast-eternals-reinforcements-the-stormstrike-palladors-and-the-stormreach-portal/) · [AoS 核心与进阶规则](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [2026 年 11 月更新，含 Skaven FAQ 第 68 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

**传送有两个需要提前锁定的边界。** 第一，声明检查目标阵营、关键词、全底盘射程和视线，坐标由成功后的玩家窗口提交。复用项目现有的 2.5D 严格水平 `>9″` 敌距。英雄阶段的静态显化、无移动力的普通派系地形，与敌方实际驻守单位要分别判定。驻守单位使用既有驻守地形测距钩子。是否构成实体落点阻挡另查净空和地形规则。第二，只重设全部**存活**模型，保留原 ID、伤势与持续效果。排除本队旧底盘后一次验证全队净空、高度、朝向与连贯性。确实无法完成强制重设时，整项效果不生效。单次搜索预算耗尽应记录为搜索未决，仍可提交其他候选，不能当作无解。 [核心 §§5.2、15.1、24.0、28 与 11 月显化／派系地形更新](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

**现有代码有两处必须一起收口。** `magic.eligible_targets()` 现在用“某一对模型在射程且可见”，不足以表达 `wholly within`。另外，`set_up_this_turn` 已拦截奔跑、撤退和重新部署，但普通 `Move` 依赖当前阶段的 `acted_units`。英雄阶段传送后进入移动阶段时，该集合会清空。v11 必须让菜单、预检和权威提交共用移动阶段禁用判定，同时保留后续射击和冲锋资格。祈祷也建议按核心 Magic §3 改为**看完原骰再决定积存或使用仪式点**，保留天然 1 的独立失败分支。 [magic.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/magic.py) · [battle.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/battle.py) · [combat_v8.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/combat_v8.py)

### 明确切到 5D

| 条目 | 延后理由 |
|---|---|
| **`Claw-picked`、`Synchronised Strikes`** | 前者是己方近战阶段、每军每回合一次，选 1–3 支本回合成功冲锋的 `VERMINUS`，近战 Rend `+1` 至回合末。需要批量选靶和武器属性修正。后者是实时光环，要对同一支合格友军作全底盘 12″ 检查。当前导出明确排除 `HERO`、`BEAST` 和 `WARRIOR CHAMBER` 锚点，旧公开阵营包未列 `BEAST` 排除，应以经核实的当前战卷版本锁定。两者都需单测 `Companion` 是否受益。 |
| **`Indomitable Loreseekers`** | 召唤施法和驱散各 `+1`，`Ward (4+)` 只覆盖**显化造成的致命伤**。敌方显化的路径限制还带“从圈内起步”例外。需要贯通伤害来源、施法和驱散修正、逐模路径三条链。 |
| **`Gnawhole` 全套** | `Volatile Ground` 对敌方过境单位掷 D3，**1 无伤，2／3 才造成对应致命伤**，飞行单位也会触发。`Tunnels Through Reality` 要求未交战目标从一个友方洞口 `wholly within 6″` 离开，并在另一洞口 `wholly within 6″`、距敌 `>9″` 重设。`The Endless Vermintide` 是己方回合末 1 CP，半数向上取整的**替补单位**在友方洞口 6″ 内重设，敌距严格 `>3″`。替补需要新单位和模型 ID、独立阵亡区槽位，并遵守原单位只可替补一次、替补单位不能再次替补的限制。11 月另更新了洞口生成净距，值得独立验收整个生命周期。 |
| **其余祭司祈祷** | `Bless Weapons`、`Bile-torrent`、`Filth-crust`、`Rabid-tough` 分别带攻击次数改写、按敌模数建伤害池、临时赋予暴击词条、跨回合攻防修正。5C 用 `Healing Storm` 和 `Translocation` 验证普通／强化祈祷、仪式点和逐单位效果，已覆盖通用入口。 |

依据：[雷铸军表原始导出](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/stormcast-380.json) · [鼠人军表原始导出](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/fixtures/new_recruit/skaven-380.json) · [11 月官方更新与 Gnawhole FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

## 2. v11 版本与状态设计

建议新增 **`WarscrollBattleHeader` 和 `--rules 11`**，保留默认 v9 及显式 v10 入口。v11 有新的骰后选择、变长冲锋骰和跨伤害窗口延迟效果，独立版本更容易审计。当前 `season_v10.is_season()` 只认 `==10`，部署、计分、Prompt、渲染与 TTS 的**共享能力判断**应覆盖 v11。回放头仍逐版本校验。尤其要**冻结 v10 哈希序列化**：现有实现会对 `AbilityPack` 全字段 `model_dump`，即使只增加带默认值的字段，也可能令三份原 v10 回放哈希失配。优先把 v11 新能力数据放进独立扩展结构，并保留 v10 原始哈希投影。 [replay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py) · [season_v10.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/season_v10.py)

| 流程 | 建议新增数据 |
|---|---|
| 法术／祈祷 | `PendingMagic` 增加弃骰、仪式点选择、重设三个有明确归属方的窗口。命令可用 `DiscardCastDie(index)`、`ResolveChant(choice)`、`PlaceRelocated(positions)`。事件记录原骰、弃骰索引、强化结果、最终逐模位姿与实际治疗量。只有重设成功才同时写入 `set_up_this_turn` 和 `TurnLedger.setup_units`。 |
| 延迟伤害 | 总和 13 分支保存待应用的反噬。等法术的反制、重设或目标伤害／人工拔模窗口全部结清后，再开独立的自身 D3 致命伤结算。当前 `Engine.submit()` 对尾部伤害事件有专门处理，应避免把两笔伤害简单拼进同一批事件。 |
| 冲锋与全灭 | `PendingCharge` 记录可变长度骰组、最终使用骰组和是否已重掷。新增 `ResolveChargeReroll` 与重掷事件。战局保留 `UnitDestroyed` 历史，记录单位、阵营、关键词、原因和事件顺序。`Starfall` 使用施法方下回合开始到期，`Translocation` 强化使用轮末到期。 |

## 3. 跨模块落点

- **`judge.py` / `magic.py`**：按导出档案 ID 和文本哈希编入白名单。区分战卷绑定与军队学派，同一退出版本内让白名单能力由 Python 裁定。复用 `heal_unit()` 前先封顶实际治疗，避免旧单模的伤害值被扣成负数。新增 `wholly within` 和关键词资格检查。
- **`battle.py` / `advanced_v9.py` / `combat_v8.py` / `live.py`**：抽出预备队和传送共享的纯落位校验，连接普通冲锋、反冲锋、重掷和先攻。终端支持逐模重设，脚本和快捷菜单使用已通过完整校验的候选。
- **`attack_math.py` / `tactics.py` / `prompt.py`**：向共享攻击批次加入**受攻命中修正**。工具用实际骰数和可用重掷计算冲锋概率，区分估算距离和已验证路线。Prompt 在动态状态展示原骰、可弃索引、剩余仪式点及待落位窗口。预检保持零副作用和零 RNG 消耗。
- **`i18n.py` / `tts/scene.py` / `tts/playback.py`**：增加中文版窗口和字幕，传送通过协议 2 对同一 `model/<id>` 原地更新至权威位姿，治疗仅更新血量。Lua 与 XML 可沿用 3C3 存档。仓库可核对 `TS_Save_3C3.json`，当前工作区未找到 `TS_Save_1503.json`，后者需要用实际文件单独复核。 [中文 TTS 存档](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/phase3c3/TS_Save_3C3.json)

## 4. 验收与体量

| 验收层 | 建议放行标准 |
|---|---|
| **定向单测** | 覆盖整队射程、墙后失靶、恰好 9″拒绝、静态／可移动显化及驻守、受损小队原 ID 重设、全队无解原子失败、传送后普通移动和重新部署拒绝、射击和冲锋仍可用。祈祷覆盖积存、答应、天然 1、普通及 8+ 分支、独立 D3、溢出和无复活。骰制覆盖 3D6 双 1、13 不可反制及延迟特保、索引弃骰、反冲锋少骰、重掷一次和先攻取得／抵消。 |
| **约 60 模五轮** | 在斜线突破用固定种子跑一场继承 v10 赛季规则的 v11 脚本局。包含祭司、灰先知、预备队、20 模单位和椭圆骑兵。主局必须实际触发重设、治疗、预备队进场、`WARRIOR CHAMBER` 全灭及后续重掷／先攻。低概率的原始 13 和 8+ 分支用固定骰测试覆盖。仓库目前只有两份 380 分导出。若使用合成扩容阵容，报告标明“约 60 模容量样本”，1000 分按经过核对的实际军表另行确认。 |
| **回放和 TTS** | 全量单测及 **34 份 v1–v10 历史回放**全过，额外保留 v7 测试夹具。新 v11 回放逐事件恢复一致。真实 TCP 环回检查待落位重连、同 ID 跳转、中文骰面和字幕、治疗血量、墓地与重复帧去重，并记录 60 模快照／ACK 字节数。TTS 实机复核单列，DeepSeek 调用为 **0**。 |

**建议按这六项开工。** 开发顺序是先锁住 v10 哈希和历史回放，再做传送／祈祷，再接施法弃骰与冲锋重掷，最后跑 60 模整局。这个范围可以在一轮验收内收敛。把 Gnawhole 或全套武器修正同时纳入，会新增动态地形、替补身份和跨模块伤害来源，适合独立做 5D。
