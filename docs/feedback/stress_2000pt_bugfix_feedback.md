# 5 × 2000 分专项审计 · Codex 3 项核心规则修补汇报

- 来源文件：`stress_bugfix_result.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

三项 v13 缺陷已修复。M2、M4、M5 的 **7 个实战违例**均用原日志中的状态和命令复验。6 条命令被拒绝，M4 seq 302 只保留了仍在射程内的 2 次标枪攻击。

| 修补 | 定向回归覆盖 |
|---|---|
| **Aqshy 遮蔽** | 仅在官方 Aqshy 战局启用。覆盖全队 1″ 判定、3″ 接战范围边界、友方可见性、单位豁免、`Cover`、法术与祈祷选靶、战术卡视线及分火。验证射程先减半向下取整，再应用加值，且 `AttackGeometry.reach`、攻击菜单、引擎与战术预测结果一致。 |
| **驱散额度** | `Banish` 只消耗一个共享槽位。验证 `WIZARD (1) + PRIEST (1)` 的四种合法组合及第三次动作拒绝，并覆盖纯巫师、纯祭司、临时驱散权限与 v12 旧行为。 |
| **Execute the Plan** | 敌方领地没有活动目标点时不得分。覆盖零目标、只控部分目标和全部控制三种情况。 |

**全量验证**共 **339/339 项单测通过**，含 9 项新增测试，耗时 14.255 秒。逐份复原了 **48/48 份回放**，其中包括要求的 37 份 v1–v12 历史回放、4 份 v13 金样本和本次 5 场 2000 分专项日志。回放原件 SHA-256、已有配置摘要及复原终局均与修补前一致。

新增 [obscuring.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/obscuring.py) 和 [test_aqshy_audit.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/tests/test_aqshy_audit.py)。修改 [attack_v8.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/attack_v8.py)、[squadplay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/squadplay.py)、[magic.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/magic.py)、[primitives_v12.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/primitives_v12.py) 和 [aqshy_cards.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/aqshy_cards.py)。

默认 `--rules` 仍为 `9`。`arena.lua` 和 `hud.xml` 的 SHA-256 均未变化。外部联网与 DeepSeek 调用均为 0。
