# BrainAgent Phase B2b 工程回执

2026-11-30。代码施工基线为 `81c4a1e`，B2a `d24d5d5` 已获独立验收。施工依据为 BrainAgent PRD v1.5 §4.3.5 与 §7.3。B2b 由代码端提交验收证据，等待 PM 独立复验及签字。[冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b2b-freeze-order) · [B2a 验收](../handoffs/brain-b2a-acceptance.md)

## 实现与边界

- `arena/brain/search.py` 面向正式菜单锁定一个经引擎复核的根动作。可选搜索用同一个 350 ms 绝对截止时间，移动预览领取剩余时间，超预算时保留已经评估和复核的根动作。混合单位的原生合法走位和已列出的机动／部署先于额外几何修复。
- 移动、射击与锁骰分火使用宽 3、深 1–2 的束搜索。伤害预测沿用引擎按剩余 HP 截断的 PMF，按未伤、轻伤、重伤、清除分桶，取条件中位数作整数伤害代表，并保留每桶概率质量。启用了反应的分支、复杂拔模、分池和裁判续接在边界止步。普通射击可追看同阶段的后一支友军，移动可追看另一支未激活单位。
- 冲锋按正式几何验证找到一条落地路径，再按所需总点数构造成功／原地失败分支。概率针对已验证路径，下限附近的有限锚点枚举会漏过其他路径。保留与重掷使用真实骰数，免费的原生重掷不扣 CP，反冲锋计入引擎确认的 CP 成本。
- 近战按引擎的 Strike-first、正常交替和 Strike-last 顺序，在至多 3 ply 内估计激活。优先压制尚未出刀的敌方单位。估计采用当前接战位置与代表伤害，复杂反应、拔模和分池留给实际引擎。
- `arena/brain/{candidates,evaluator,player}.py` 新增林地、英雄护卫、绕墙锚点的候选与评分，按现有命令协议接入。试投仅使用独立引擎、独立随机数和空持久化回调，状态按变更实体浅拷贝。搜索默认开启，`search=False` 经原 B2a 编译器选动作。统计分开记录实盘拒绝、分支试投拒绝、预算截断、深度及用时。
- `arena/brain/accept_b2b.py` 用真实对局入口和原版残局计分复验。每次运行在 `--root` 下新建独立对局目录，覆盖根目录的汇总 `report.json`。该本地产物沿用仓库的 `output/` 忽略规则。

## 复跑命令

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe --replay-before output/brain_b1/replay-before.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.accept_b2b --root output/brain_b2b --jobs 3
.venv/bin/python -m arena match --help
```

测试覆盖零预算返回已核验根动作、真实分火锁骰、离散概率质量、充足预算下的第二层、三层交替近战、试投状态和 RNG 隔离。历史复验比较 48 份原件 SHA-256、适用配置摘要及复原终局指纹。CLI 参数默认值另用 `arena.match_cli.configure` 解析空参数核实。

## Phase 4 原版残局

v8 固定快照，评分取原版 `arena.phase4_puzzles.positions()`。每题只给 BrainPlayer 引擎状态和菜单。报告保留实际动作、事件及当窗评分。

| 残局 | 实际动作和选择依据 | 得分 |
| --- | --- | ---: |
| 5 血风暴圣骑集结 | 结束英雄阶段。6 骰取得至少 5 个 Rally 点的概率为 10.94%，当前无伤可回，回模收益低于 1 CP 影子价值。 | 1 |
| 20 模氏族鼠守点 | 结束移动阶段，氏族鼠原地守住中央。撤退的伤害和失去控制的代价高于脱离接战收益。 | 1 |
| 次元抬枪小组进遮蔽 | 移动到林地，实际逐模落位得到引擎判定的遮蔽。 | 1 |
| 奥法骑士获得英雄护卫 | 移动奥法骑士靠近友邻步兵，实际落位通过 `guarded` 判定。 | 1 |
| 全力进攻 CP 取舍 | 提交 `all_out_attack`，当前攻击的期望伤害和击毁机会增量抵偿 CP。 | 1 |
| 全力防御 CP 取舍 | 提交 `all_out_defence`，伤害减量和生存机会增量抵偿 CP。 | 1 |
| 自由绕墙卡位 | 提交带逐模航点的 `move`，绕墙后的正式状态进入目标控制范围。 | 1 |
| 先手与双回合 | 选择红方先手，当前敌方威胁、控点和回合节奏支持先激活。 | 1 |

## 官方 v13 双 380 分固定种子配对

红方为雷铸，蓝方为斯卡文。每张图用种子 12 互换 B2b 所在边。净 VP 以 B2b 所在方为正，红蓝比分始终按阵营顺序。控制对手分别为 `script` 和原 B2a 编译器。

| 对手 | 地图 | B2b 方 | 红:蓝 VP | B2b 净 VP | 搜索 P95（ms） | 截断 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| script | `into_the_fire` | 红 | 40:29 | +11 | 350.20 | 13 |
| script | `into_the_fire` | 蓝 | 6:50 | +44 | 350.42 | 9 |
| script | `bloodstained_coasts` | 红 | 22:29 | -7 | 350.26 | 14 |
| script | `bloodstained_coasts` | 蓝 | 18:37 | +19 | 350.62 | 8 |
| script | `avalanche_of_ash` | 红 | 9:30 | -21 | 350.13 | 14 |
| script | `avalanche_of_ash` | 蓝 | 6:55 | +49 | 350.01 | 6 |
| b2a | `into_the_fire` | 红 | 36:29 | +7 | 350.13 | 15 |
| b2a | `into_the_fire` | 蓝 | 40:19 | -21 | 352.55 | 12 |
| b2a | `bloodstained_coasts` | 红 | 16:34 | -18 | 350.25 | 12 |
| b2a | `bloodstained_coasts` | 蓝 | 31:3 | -28 | 350.08 | 3 |
| b2a | `avalanche_of_ash` | 红 | 24:50 | -26 | 350.04 | 16 |
| b2a | `avalanche_of_ash` | 蓝 | 15:50 | +35 | 351.65 | 7 |

两组均为 6/6 打满五轮、十个玩家回合，且 `arena.replay.restore()` 复原与实盘终局对象完全相等。12 局实盘拒绝、崩溃、兜底、裁判调用、外部 API 调用均为 0。

| 对手 | 胜负 / 胜率 | 场均净 VP | 搜索窗 | 搜索总耗时 / P95（ms） | 截断 | 展开节点 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| script | 4 胜 2 负 / 66.7% | +15.83 | 445 | 42268.51 / 350.21 | 64 | 1343 |
| b2a | 2 胜 4 负 / 33.3% | -8.50 | 428 | 42524.00 / 350.28 | 65 | 1457 |

- 对照 B2a，三图每对净 VP 合计分别为 `into_the_fire -14`、`bloodstained_coasts -46`、`avalanche_of_ash +9`。搜索开启后在这组对局上总体得分和胜率下降，血染海岸的两边均落后。
- 129 次截断中，109 次集中在移动窗。实盘搜索最深 2 层，多次近战因反应或复杂拔模边界截断。定向用例独立覆盖 3 ply 交替近战和本批配对未出现的锁骰分火。
- 用时为 Darwin arm64、Python 3.12.1、3 个并行进程的实测墙钟，排除完整菜单构造。350 ms 是合作式截止时间，单次不可抢占的引擎或几何调用可能略越线。固定种子控制骰流，预算截断的位置也受机器负载影响。

## 工程回归

- 全量测试 377/377 通过，包含 367 个既有用例与新增 10 个 B2b 用例，耗时 38.259 秒。
- B1 探针退出码 0。48/48 份 v1–v13 历史回放原件、配置摘要和复原终局指纹一致。缓存冷／热等价通过，33 模热评分 P95 为 0.338 ms。
- `arena match --help` 及空参数解析通过，默认规则 9、双方 `script`。引擎、回放、CLI、TTS 和 PM 维护文件与基线逐项比对一致。

[机器可读报告](../../output/brain_b2b/report.json) · [本次 12 局输出目录](../../output/brain_b2b/run-iek6llqm) · [B1 探针报告](../../output/brain_b1/report.json)
