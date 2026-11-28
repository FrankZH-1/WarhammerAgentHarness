# Batch 1 · Codex 评估反馈

- 来源文件：`b1_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

建议按官方口径修订这批需求。**保留椭圆旋转计距、自动排阵试朝向、无预设目标冲锋。连贯性继续只量水平距离，同队模型继续逐个移动并互相阻挡，冲锋声明去掉固定距离门槛。** 本轮仅做只读评估，未修改项目文件。已用当前读取器各抽验一份 v1–v6 现有回放，六份均读到了末尾。

## 规则核对

| 项目 | 结论与实现要点 |
|---|---|
| **1. 底盘旋转计距** | §15.0 限制的是底盘上**同一个物理点走过的全程长度**，再取所有点中的最大值。严格口径下，实际旋转的圆盘也受这条约束。11 月新增 §15.5 单独允许为避让突出部件调整姿态，前提是底盘占位相同，圆盘可任意转、椭圆盘可转 180°。建议把这种调整与实际移动路线区分。攀爬按实际升降累计。§15.2.1 的跳下是独立动作，落地即结束该模型移动。 [核心规则 §§15.0–15.2.1](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误 §15.5](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **2. 连贯性** | §15.1 明确忽略高度差。现有 `coherency_graph` 的水平测量正确，部署、落位、拔模和回场都应沿用。默认 ½″，7 模及以上每模至少两个邻居，整队必须连成一组。另有两个值得核对的调用点：当前部署距离可配置，战中多处写死 ½″，要统一处理 Warscroll 例外；11 月 §22.0 要求回场模型用本阶段之前就在场的模型凑邻居，`magic.return_slots` 目前会把刚回场的模型也加入候选。 [核心规则 §15.1](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误 §§18.3、22.0](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **3. 同队重排与普通移动** | §15.0 要求逐模移动，沿途不得穿过其他模型，同队也算。可以经过**已腾空**的旧位置。建议保留 `movement_order`，让自动求解记录实际验证通过的逐模顺序，并让目前忽略队友占位的 `group_motion` 快速路径也经过顺序校验。普通移动全程检查交战：§7.0 是**水平 3″、垂直不限，加可见性**。当前代码扫掠只查水平距离，会把全程被墙挡住的敌人也当作交战阻挡。`FLY` 可跨越交战范围，普通飞行移动仍受终点条件约束。 [核心规则 §§7.0、14.1、15.0](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月 FAQ §15.4](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |
| **4. 自动对齐椭圆底盘** | 可做。`grid` 按候选朝向计算占位宽度，`assign` 把转角计入代价与预算预筛，路线确定后再验全程距离、旋转扫掠和平台落位。至少保留原朝向与对齐 `bearing` 两套候选，避免最低代价的朝向被墙挡住后，求解器漏掉另一套合法方案。 |
| **5. 无预设目标冲锋** | §14.3 声明时检查未交战、本回合未 `Run` 或 `Retreat`，随后掷 2D6，**没有 12″ 声明门槛**。当前 `12 + ½″` 检查也应从声明中移除。落位时至少一模与某个合资格、此时可见的敌模底盘相距 ≤½″，距离和可见性须由同一个敌模满足。可同时接战多队，可以穿越敌方交战范围，仍须避开底盘实物并保持连贯性。另需区分成功和放弃，当前两者都只记 `ChargeFinished`。11 月还给移速为 0″ 的敌方显化单列了冲锋终点例外。 [核心规则 §§2.1、14.3](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [11 月勘误 §§6.0、14.3、15.6 及显化规则](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf) |

旋转计距建议沿用当前扫掠的位姿插值。对第 \(i\) 段，设底盘中心沿直线 \(c_i(t)\) 移动，朝向 \(\theta_i(t)\) 匀速改变。底盘局部点 \(p\) 的全程平面距离为 \(\sum_i\int_0^1\left\|\frac{d}{dt}[c_i(t)+R(\theta_i(t))p]\right\|dt\)。**先按同一点累加各段，再在椭圆外缘求最大值**。逐段取最大再相加会高估，只检查长短轴四端会漏判。纯原地旋转可用 \(a|\Delta\theta|\) 验算，其中 \(a\) 是半长轴、角度用弧度。数值求解要有明确误差界，并与碰撞检查使用同一条位姿轨迹。

## 涉及文件、回放和测试

- **移动与排阵** · `arena/formation.py`、`geometry.py`、`formation_solver.py`、`squadplay.py`。`casualties.py`、`magic.py` 一并核对连贯性调用。定向测试覆盖纯旋转与平移加旋转、多段路径预算边界、旋转扫墙、平台与地面高度差超过 3″ 时仍可连贯、同队直接换位被拒绝但绕行或先腾位可通过，以及普通移动中途进入可见敌人的 3″ 范围后再离开仍失败。`test_formation_play.py` 的门洞用例保留绕墙和回放断言，并验证记录的逐模顺序确实可执行。
- **冲锋与回放** · `arena/model.py`、`battle.py`、`live.py`、`replay.py`、`tts/playback.py`，以及 `engine.py` 中共用的交战入口。测试覆盖距敌 12″ 以上仍可声明、掷骰不足时无位移、绕墙后才看见敌人、恰好 ½″、最近敌模被遮挡时可选择另一队，以及单次冲锋接战两队。**建议新对局写 v7，并标明规则版本。** `BeginCharge.target_id` 和 `PendingCharge.target_id` 可选，v1–v6 继续读取原字段并按已记录事件播放。兼容测试逐版本比较事件与最终状态，v7 加一份无目标冲锋往返测试，确认不重新寻路或掷骰，也检查字幕不会显示 `None`。

## 需要你拍板

1. **是否保留项目自定义宽松玩法。** 推荐默认按官方规则执行。若你希望同队穿越、实际圆盘旋转免费，或连贯性加 3″ 高差门槛，建议将这些明确标成可选房规。
2. **本批 2.5D 的实现边界。** 建议保留现有 `no_stop` 和全底盘平台落位约定，先用地图中已标注的墙体做逐模视线，并把跳下作为独立路线动作。如果本批还要求判断半底盘支撑、跨层模型的实体穿越或真实三维遮挡，地图和路线协议也需要一起扩展。 [11 月勘误 §15.2 FAQ](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)
3. **旧接口的显式 `target_id`。** 推荐在新对局把它当作求解器优先搜索的提示，允许最终接战其他敌军。若还要支持从 v3–v6 的待冲锋状态**续打**并保留原锁定语义，则需要单独的旧规则执行入口。单纯复盘已经可以按原事件还原。
