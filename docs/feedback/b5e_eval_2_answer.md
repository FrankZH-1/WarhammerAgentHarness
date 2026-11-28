**5E-1 可以冻结，建议把 `Anti-X`、`Charge (+1 Damage)` 和 `Shoot in Combat` 一并纳入。** 这三项可沿现有攻击链实现，没必要等随机攻击次数和正式 Battlepack。真正影响一次过审的风险集中在三处：混合伤害的 Ward 日志、暴击选择在所有入口的一致性，以及 v12 的能力目录校验。以下是需要写进冻结规格的修订。

## 1. `crit_choices` 用槽位键，支持显式批量默认值

建议 `DeclareAttack` 和 `CoveringFire` 共用 `CritChoices`，其中 `default` 可选，`overrides` 按 `(model_id, weapon_slot_id)` 指定。20 个氏族鼠全部选 `Crit (Mortal)` 时，一条 `default` 就够。相同武器名可能对应不同档案或装备槽，名称只用于显示。

- 默认值只覆盖本次实际分配攻击、且具有多项有效 Crit 的槽。逐槽覆盖优先。缺选、重复覆盖、选择不存在的 Crit、覆盖未参与攻击的槽，均在掷骰前拒绝。只有一项 Crit 时自动使用，命令无需填写。
- 校验后把选择展开并按稳定顺序写入 `AttackDeclared`、`PendingAttack` 和对应的 `WeaponRolls.selected_crit`。单目标与分火共用。终端、脚本和 AI 合法动作生成器也要使用同一套选择逻辑，避免 `Filth-crust` 生效后只剩跳过攻击可选。
- 5E-1 按每次攻击能力的模型武器槽锁定一次选择，分火到不同目标时沿用。§20.0 明确要求攻击序列前选一项，未规定必须在宣告阶段提交。现有反应不会改变可用 Crit 集合，因此可以提前锁定，无需新增窗口。这个槽位粒度应写成当前协议约定。 [攻击声明与分火](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/advanced_v9.py) · [GW 核心规则 §20](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf#page=24)

## 2. v13 敌方技能选靶与祈祷边界

Magic §7.0 和 Terrain §1.5 都允许把敌方显化、敌方派系地形作为明确选靶的敌方能力目标。11 月勘误对静态档案的阶段限制涉及移动、交战和布设，英雄阶段仍可选靶。`Covering Fire` 有单独的明文排除。 [GW 核心规则 Magic §7.0、Terrain §1.5](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [GW 2026-11 更新，第 8–10 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=8)

| 能力 | 敌方显化 | 敌方派系地形 | 结算要求 |
|---|---|---|---|
| `Bile-torrent`、`Wither` | 可选 | 可选，含静态地形 | 13″ 内且可见。`Bile-torrent` 按存活模型计骰。单体 Gnawhole 按 1 颗是项目对单体地形档案的计数约定，我未在 11 月 FAQ 中找到这项专门裁定。 |
| `Lightning Blast` | 可选 | 可选 | 先排除本回合已被该能力选过的目标，再从全部合法可见候选中取最近，等距可选。 |
| `Thundershock` | 可选 | 可选 | 12″ 内且可见。减值影响目标实际发起的攻击，无武器地形受此效果无实际收益。 |
| `Warpgale` | 可选 | 可选 | 18″ 内且可见。`Strike-last` 只改变原本有资格近战激活的单位顺序，不能赋予无武器地形攻击资格。 |
| `Starfall` | 仍须有 `INFANTRY` 或 `CAVALRY` | 同左 | 保留 18″、可见和关键词过滤。当前相关显化和地形档案不满足该关键词条件。 |

现有通用法术选择器已经会让部分派系地形进入候选，但会排除显化，并使用通用模型几何。v13 应统一走真实地形足迹、驻扎测距和技能视线，再应用各能力限制。显化现用可复用的 `reserve:<id>`，开放 `Thundershock` 后还要清理移除实例的临时修正，防止下次召唤继承旧减益。v10–v12 的选靶与折叠保持原行为。 [法术选靶](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/magic.py) · [驻扎测距](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/attack_v8.py)

另外确认三点：

- **`Bless Weapons` 可以自选。** 祭司自身满足雷铸步兵条件时可作普通目标。12+ 群体仍保留可见和整队范围条件，去掉步兵限制。`Filth-crust` 的 `Unlimited` 放开军队同回合限次，同一祭司每阶段使用同一祈祷的限制仍适用。 [GW 核心规则 Magic §5.0](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf)
- **Loreseekers 的移动校验要分开检查扫掠和终点。** 两者共享几何精度，但只测扫掠相交面积会漏掉边界终点。起步豁免逐拥有者独立计算。普通 `SUMMON` 施法先判天然失控，再合算修正。兼容弃骰路径时须保留 `Warpstone Shards` 自身禁止修正的规则。 [GW 2026-11 更新，第 68 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf#page=68)
- **`Bile-torrent` 零成功直接发 `AbilityDamage(amount=0, rolls=dice)`。** 重新核对后，现有调度器会为零值 `PendingDamage` 开池，因此应在祈祷效果出口绕过该调度入口。 [伤害调度](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/damage_v12.py)

## 3. 三项武器能力纳入 5E-1，审计口径同时冻结

`Anti-X` 与 `Charge` 在实掷和预测共用的有效武器档案中求值。`Anti-Charge` 查目标，`Charge` 查攻击方。`Anti-Manifestation` 使用同一个显化分类入口，避免导入关键词、攻击与 Ward 各自理解一套。`Charge` 对每次实际造成的伤害加一次，包含 `Crit (Mortal)`，固定值与现有 `D3`／`D6` 足够覆盖 5E-1。`Shoot in Combat` 补导入识别与接战回归，`Covering Fire` 仍要求射手未接战。未知 `Anti` 条件继续报缺口，不能靠字符串前缀直接标为已支持。 [导入器](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/new_recruit.py) · [GW 2026-11 更新，第 6、9 页](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

**Ward 分量明细应对所有 v13 伤害写出。** 同池两种门槛只是最容易发现错误的案例。每个分量记录伤害类型、来源、入池量、Ward 是否允许、实际门槛、原骰和抵消量。无 Ward 或禁止 Ward 时，门槛为空、骰列为空。实掷、概率预测和日志统一按该点适用的最低门槛计算，池后仍只走一次分伤。尤其要覆盖过境延迟池：它在选池时才掷出实际伤害，届时必须同时构造正确的来源分量。 [实掷入口](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/engine.py) · [伤害调度](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/damage_v12.py)

验收用两份原始导出的 v13 合并预检证明 **`0 unresolved / 0 unhandled weapon traits`**。原始导入器的 `deferred` 同时列出待编译能力，因此应按稳定能力 ID 与编译结果对账。按这条范围推进，我判断一次过审约 **七到八成**，预留 **6–9 个额度百分点**，属于工程估计。三项武器能力不会显著降低把握。随机 `Attacks`、复合骰式和正式 Battlepack 仍留 5E-2。

## 4. v12 兼容要同时冻结三道边界

1. **配置摘要。** 按提案冻结全部 v12 嵌套字段与旧线格式。除五份真实摘要外，用夹具补测金样本没有覆盖到的 `ReserveSpec`、可选地形档案和旧武器骰式。
2. **目录与读取校验。** `PrimitivesBattleHeader` 会调用 `validate_pack()`，它又把日志中保存的 `AbilitySpec` 与当前 `REVIEWED` 即时生成的对象比较。修改同一能力 ID 的选靶或模型默认值，即使摘要没变，也有可能让旧头拒绝加载。v12 必须继续按 v12 审查目录、档案身份与规格校验，v13 走显式的新目录视图。`terrain_v12.validate_initial()` 也依赖该能力目录来确认 Gnawhole 和军队特质。
3. **写出、折叠与版本门禁。** `append_record()` 目前只省略一部分旧头字段。新增的 `crit_choices`、Ward 明细、伤害分量、`ReserveSpec` 字段和修正联合，需要在旧版头、命令与嵌套事件的写出路径明确省略，并让旧回放拒绝实际携带 v13 专用语义的内容。`engine.apply_event()` 继续按已落盘事件折叠，保留旧窗口和旧池行为。CLI 与编译入口的共享能力门槛才改 `>= 12`，头版本校验保持精确相等。另补 `arena compile-abilities --rules 13` 的参数与本地编译门禁检查。 [回放读写](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py) · [能力目录校验](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/primitives_v12.py) · [地形初始校验](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/terrain_v12.py)

建议兼容验收同时覆盖 **37 份原样读取、v12 新写出的旧线格式，以及旧版拒绝 v13 字段／事件**。三项各自能发现不同的回归。

## 5. 5E-2 的 Battlepack 最小约束

- **Battlepack 管赛季，Battleplan 管单图。** 前者固定赛季、书本版次、勘误、点数版本、战术卡和赛季机制。后者独立保存双方部署区与领地、目标几何、地图专属计分和事件。实际八块地形可以作为独立场景输入，记录足迹、位置和规则属性。地图不得自动镜像推导另一方。
- **规则引用带类型和版本。** 用稳定规则 ID 加受校验参数挂接明确的结算时点，覆盖部署、先手／劣势方、轮初、回合末、伤害前和战术计分。未知规则严格预检失败。回放嵌入已解析配置和摘要，避免未来目录更新改变历史解释。
- **五张图优先用同一赛季。** 若目标是首次建立正式专项，建议当前军表、点数、战术卡与五张图统一锁定同一口径。选 Aqshy 就把 Fury／Rage 和相关伤害窗口列为验收条件。数据模型支持 Ghyran 与 Aqshy 两个包，但首次专项无需同时实现两套机制。每张图须有可核实的书页和勘误引用，坐标、计分与事件时点各有定向用例。 [GW GHB 2025–26 规则介绍](https://www.warhammer-community.com/en-gb/articles/btvsaldb/season-of-war-on-the-generals-handbook-rules-battle-tactics-and-battle-plans/) · [GW GHB 2026–27 规则介绍](https://www.warhammer-community.com/en-gb/articles/yb8viq2m/head-to-aqshy-with-the-new-generals-handbook/)

按以上修订冻结 5E-1。默认对局保持 v9，TTS 只跑既有回归。本轮未修改或新建文件，未调用付费 API。