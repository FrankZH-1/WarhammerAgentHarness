# 阶段 6 总架构与 Phase 6A-1 契约 · Codex 评估反馈（Round 1）

- 模型：`gpt-6.2-sol` / `effort=high`
- 额度：`5h remaining 44.0% → 38.0%` | `weekly remaining 90.0%`

---

## 1. 版本边界 — 选 B，从 6A-1 建立 v14

**6A-1 就冻结 v14 回放头和目录快照契约。** 首份 v14 金样本只使用已实现的规则，锁定一套明确命名的基础规则语义。后续切片通过显式能力集合启用新原语。`arena match` 默认继续为 `9`。

真实代码有四个兼容风险：

- **v13 摘要仍依赖当前 Pydantic 默认字段。** `season_v10.config_projection()` 在 v13 使用递归序列化加省略表，`aqshy.content_digest()` 又对整份 Battlepack 序列化。新增嵌套字段可能同时破坏两个摘要。6A-1 应冻结两套历史投影，分别验证摘要与旧格式写出。 [season_v10.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/season_v10.py:187) · [aqshy.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/aqshy.py:31)
- **回放仍依赖运行时审查目录。** v13 头会调用 `validate_pack()`，运行时也通过 `reviewed_catalog(revision)` 取语义。只在 v13 头追加 `catalog_sha256` 无法固定恢复时读到的定义。v1–v13 应锁定原 resolver 和目录。v14 必须从回放内嵌快照取本局语义。 [replay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py:107) · [primitives_v12.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/primitives_v12.py:305)
- **把版本字面量扩到 `14` 仍无法开局。** `run_match()` 会把 v14 送去 v12 头，CLI 的输出目录表也缺 v14。两处 Aqshy 判定精确等于 v13，机械改成 `>=13` 又会隐式启用规则。应分别注册**回放格式、运行规则配置、战局能力**。 [live.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/live.py:666) · [match_cli.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/match_cli.py:160) · [aqshy_official.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/aqshy_official.py:22)
- **恢复与继续对局的契约需要分开。** 现有 `restore()` 折叠已记录事件。它可以证明既有终局复原一致。若未来要从历史局面续打，还要保存随机流、命令幂等索引及未完成窗口。6A-1 的验收止于离线复原。

v14 头应同时钉死 `kernel_profile`、有效目录摘要、补丁顺序和对局配置摘要。**同一个 v14 头可以承载多套显式规则语义，但同一个 `kernel_profile` 的解释必须冻结。** 快照能固定数据，解释器仍要按版本保留。

## 2. 目录主键、New Recruit 和补丁漂移

**项目自有的稳定 ID 做主键。** 目录使用 `faction_id / warscroll_id / ability_id / weapon_profile_id`，同一战卷的不同装备和模型组各有稳定 ID。New Recruit 的 `entryId`、能力 `profile.id` 与目录修订号进入来源映射。`node.id` 继续做本局单位实例标识。这样同一战卷入表三次，也能保留三个独立实例及其能力所有者。

当前 `judge.source_rules()` 取的是能力 `profile.id` 和特征字段摘要，所有者来自军表节点。另一条导入链仍用名称归一化查底盘，`preflight` 还靠能力名称与 `" / "` 字符串过滤部分诊断。这些行为应冻结在旧导入适配器中。新目录构表和 v14 New Recruit 导入统一产出同一种 `ResolvedRoster`，由同一编译入口检查装备选择、能力所有者、阵营、战团和军团。预检和开局消费同一份解析结果，避免两次读原始文件产生差异。 [judge.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/judge.py:20) · [new_recruit.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/new_recruit.py:305) · [preflight.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/preflight.py:70)

补丁先按**显式顺序**生成有效快照，再拿导出绑定快照。补丁必须声明基线摘要和预期旧值或旧摘要。两个补丁改同一字段时，后一个必须以先前结果为前置条件。生效日期用于展示，不能替代依赖顺序。

| 导出状态 | 处理 |
|---|---|
| ID、所有者、选择及摘要匹配当前目录 | 直接通过，记录 `current`。 |
| 命中已审旧摘要，且补丁明确声明该旧导出可迁移 | 使用当前有效值，报告 `accepted_stale`，列出差异与补丁。涉及模型数、装备槽或编制变化时重新校验，无法无歧义迁移就阻塞。 |
| 未知摘要、来源碰撞或所有者不符 | 按结构化路径报 `unresolved`。文本审批和执行语义审批都通过后才放行。 |

校验应同时保留原始导出摘要和规范化选择摘要。**点数变化可以重算，旧名单是否合法由当前编制及点数上限重新判定。** `--patch` 只能选择已注册的强类型数据操作。核心规则勘误只能选取已实现、已审核的解释器模式，任意布尔开关会产生未测试的规则组合。

## 3. 八组原语逐项裁剪

| 原语 | 建议边界与主要风险 |
|---|---|
| `DynamicProfile` | 拆为**有效档案查询、随机移动锁存、连贯距离配置**。战损阈值读取当前模型伤势或规则指定健康值，攻击宣告后哪些量锁定要明确。随机 Move 在规定时点投一次，重提及预测复用锁存。现有 `coherency_distance` 已有入口，2″ 优先接配置。涉伤势、阶段和来源的值不能只按 `unit.id` 缓存。 |
| `WeaponResolutionMode` | 拆为武器结算模式、暴击产生额外命中、动作权限三部分。跑撤后射击或冲锋属于资格查询。炮击直出致命伤与超载走显式结算阶段，普通伤害和自伤各进各自的池。`Crit (D6 Hits)` 的实掷和预测共用同一结算描述，预测对额外命中数及多次独立致伤做条件分布。现有 `hit_kind()` 和 `AttackBatch` 是收口点。 [attack_math.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/attack_math.py:15) |
| `ReactionBus` | 建有限的**反应时点与续接帧**。声明后抗性、分伤前转移、将被摧毁前拦截、立即后续 Fight 是四类时点，禁止用一个任意事件订阅回调处理。每个帧要有父能力 ID、恢复点、行动方和已用账本。连锁 Fight 重新核验阶段、资格及目标。分伤转移固定处理点并拒绝循环转移。免死在死亡事实发布前裁定，否则击杀账本、继任与替换都会被污染。 |
| `DelayedEffectQueue` | 队列按**完成的能力实例**收集延迟效果。同一时点按主动方与对手各自排序，记录选择顺序。`DamagePlan` 继续负责伤害、Ward、Pain、人工分伤。现在 `DamagePlanOpened` 会拒绝已有池，直接挂公开回调容易重入。先给延迟队列明确所有权和挂起续接，再迁移 `Warpstone Shards`、`Eruption`、过境伤害。 [damage_v12.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/damage_v12.py:81) |
| `DeepStrikeSpec` | 泛化为有限的 `SetupSpec`，复用已有 `PlacementSpec`。双单位空降对同一最终局面联合校验，全部合法才提交。孤立目标例外明确写入对指定敌人的距离例外及对其他敌人的完整限制。预备队可用被动独立建模。启发式求解超时不能当成全局无解。 |
| `CounterAndLinkStore` | 共享有类型的账本和关系生命周期，保留 CP、Rage、仪式点的专用扣费规则。命运骰是有骰面、来源和消费约束的池，单个整数计数器表达不了。持久绑定要定义死亡、替换、离场与重新入场后的状态。非战斗 Token 属于标记实体，无模型质量、连贯或占点资格。 |
| `CompositeGeometry` | 分开记录**构件实体、受击/测距足迹、规则跨越区域、承载关系**。凸包可做宽相筛选，只有规则明确指定时才能当真实区域。平台承载需要处理上下载具、联动位移、摧毁后的落位与空间冲突。缓存键须包含构件位姿、足迹角色及有效承载关系。 |
| `ArmyCompositionValidator` | 放在目录编译及开局校验层。分别校验军团带队资格、`0–1`、Unique、加强、强化、辅助、RoR 和阵营规则继承。现有点数审计和部署组完整性可以复用。单位阵营、所属军队和 RoR 获得哪些规则必须分别记录。 [preflight.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/preflight.py:70) |

还有四类机制需要明确登记。**第一，移动与布设的语义差异**，英雄阶段移动可以复用移动权限和扫掠，传送走布设，载具乘员需要新的占位状态。**第二，计分与生命周期**，复活原模型、重回战场、生成替换单位是三个不同操作。Control 覆写、下限、免疫降低应扩展既有按目标点读取的评估器。**第三，触发与选择**，地形依赖被动可沿用空间谓词，Rampage、每局一次及多选一能力需要时点、冷却作用域和选择续接。Strike-first/last 应逐来源保留，再统一判抵消，避免来源消失后顺序出错。**第四，骰和阶段规则**，命运骰替代、强制弃选、仪式点分档，以及额外激活与跳过阶段，分别需要受限的骰操作和调度规则。

蓝图里的 **“两个种族覆盖 90%+”尚无机制清单支撑**。扩到其余 23 族前，至少用飞艇承载、命运骰替代、死亡前拦截三个异族用例反证当前抽象。源码中 `decision_kind` 同时依赖多个可并存字段，反应总线尤其不能继续叠加跨窗口优先级判断。 [model.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/model.py:1125)

## 4. `patch`、`debug` 与独立审计的契约

- **`debug explain`** 明确定义 `--seq N` 为第 N 个事件之前。如该事件位于同一提交的中段，额外报告对应命令及命令提交前状态。属性标签用现有有效档案求值器的**按需 trace sink**记录，正常路径不分配追踪记录。保留基础值、各步骤顺序、参与或被过滤的来源、封顶、最后结果；Ward、视线、射程带攻击者、武器槽和目标上下文。默认给出合法菜单。具体拒绝理由用 `--command <json>` 校验指定提案，任意坐标的非法动作无法穷举。旧日志缺补丁或来源信息时标记 `unavailable`。
- **`debug sandbox`** 输入为受限的 `SandboxCase`，包含版本化初始快照或受信目录引用、少量单位、明确的骰面序列、有界命令列表和类型化断言。输出为接受或拒绝、事件及状态差分、骰消耗、断言结果。非法命令默认不消耗骰。禁止默认启用人工裁定。`50 ms` 可以是简单样例性能目标，不能当复杂几何的固定正确性门槛。
- **`audit-replay`** 分成格式完整性、独立状态投影、分域规则断言。现有两份专项脚本都用 `apply_event()` 更新状态，并复用部分待核验的规则查询。可以移植规则案例，不能把当前复用路径直接包装成独立认证。独立层可共享线模型、纯骰式解析和几何库，关键公式及状态归因独算。按域重建姿态、伤亡、资源、窗口、目标和战术账本。双跑比较可以加一层验收。 [replay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py:180)
- **审计报告**必须列每条规则的检查次数和未覆盖原因。覆盖攻击槽及原骰、暴击、Ward/Pain、移动预算与扫掠、落位与连贯、指令和法术消耗、优先权、Twist、目标与地形控制、战术和胜负。先用故意篡改的回放证明检查器会报错，例如错误可见性、少扣 CP、池顺序错或空集计分。`--strict` 对适用但无实现或日志证据不足的检查失败。`--bisect` 先做**一次流式扫描定位首错**，输出 `seq`、命令、规则 ID、实值与期望值。以后只有在缓存包含完整独立状态和悬挂窗口时，才值得做前缀二分。

## 5. M5 的 1,120 秒怎么花掉

我从 M5 原回放取多个状态，仅在内存用 `cProfile` 跑 `choose_actions()`。以下是带采样开销的单窗口时间。

| 回放状态 `seq` | 移动菜单 | 逐候选调用 `movement()` | `engaged_units()` 累计 |
|---:|---:|---:|---:|
| 33 | 9.57 s | 166 次 | 7.13 s |
| 139 | 18.21 s | 207 次 | 9.48 s |
| 513 | 7.20 s | 203 次 | 5.94 s |
| 932 | 5.61 s | 171 次 | 4.56 s |

**最先应优化的是菜单枚举里的重复接战查询。** 每支单位每个目标点最多试四档距离，`movement()` 每次又重查同一个起始站位的接战关系。四个窗口分别做了约 7.7 万到 14.2 万次几何距离计算。首个移动窗口的排阵求解累计另外用了 2.42 秒。`ScriptPlayer` 只取第一项，当前仍先构造全菜单。首个射击窗口约 0.034 秒，其中 11 次重建 `AttackGeometry`。首个对手射击窗口约 0.366 秒，其中约 0.326 秒花在接战查询。采样支持上述热点优先级，**无法从这些窗口精确分摊全局 1,120 秒**。`Tactics` 未进入这条脚本路径，`behind` 和 `occupied_models` 缓存淘汰也没有证据表明是首要开销。 [live.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/live.py:437) · [battle.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/battle.py:122) · [squadplay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/squadplay.py:42)

**6A-1 可以纳入一项窄优化**。在一次决策内复用相同快照、单位、距离及敌军过滤条件的接战结果，并用保守的包围盒宽相排除必定过远的模型对。精判保留原底盘距离、墙体视线、边界与遍历顺序。验收逐项比较动作及顺序、固定种子的归一化提交和事件、终局、已有回放哈希。共享 `AttackGeometry` 可作为下一项测量后的优化。惰性菜单涉及候选顺序和失败回退，单独切片。目前 `play_window()` 对无限重试的 `ScriptPlayer` 会重复选择被拒绝的首项，建议加故障定位用例，避免把这种挂起当作性能退化。 [live.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/live.py:528) · [live.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/live.py:722)

## 6. 开发切片与放行红线

| 切片 | 交付与前置 | 放行红线 |
|---|---|---|
| **6A-1** | v14 基础快照、目录绑定、离线工具、审计首版。 | 48 份历史回放、两种输入等价、负例能抓错。移动优化独立提交和验收。 |
| **6A-2a** | 前置 6A-1。有效档案、随机 Move 锁存、武器结算及动作权限。 | 越阈值档位、非法重提不重掷、固定骰与精确预测一致；预测不支持的交互显式标出。 |
| **6A-2b** | 前置 2a。反应续接、延迟队列，以及它们需要的最小类型化账本。 | 抗性、保镖、免死、立即 Fight 各有确定性微场景；反应期间断点恢复；同目标双池与延迟排序无重入。 |
| **6A-2c** | 前置 2a，产生后续伤害的布设能力依赖 2b。联合布设、复合足迹、最小承载关系。 | 双单位布设原子失败、重连、销毁清理、无法落位与搜索超时可区分。 |
| **6B-1 / 2 / 3** | 雷铸依次做基础编制与常规战卷、英雄和反应链、显化地形与跨能力整合。 | 各批递增预检覆盖；末批完成 63 战卷和三套真实名单审计。按每批 ≤20 条的手册上限，至少一批需再拆成独立审核小批。 |
| **6C-1 / 2** | 斯卡文先做部队、炮击和普通英雄，再做地下空降、特殊英雄、复合显化、地形与资源整合。 | 末批完成 43 战卷和三套名单审计；同样至少需要一个额外小批才能守住 ≤20 条。 |

**余下七张 GHB 图单开 `6A-M`，按共享 Twist 分组验收。** 基础编制校验先随 6B-1 落地，RoR 跨军队继承留到 6D。6E 按机制差异排种族，6F 跑固定种子跨阵营矩阵。实际 5 小时额度消耗要由首片实测校准。认证应报告已核对战卷、已覆盖交互、未触发规则及审计结果，`0 findings` 的含义限定在这些已检查项目。

## 7. 建议冻结的 6A-1 施工单

**目录与回放。** 新增 `arena/catalog/{schema,loader,bindings}.py`，以现有雷铸、斯卡文和 Aqshy 中的已审核子集起步。修改 `model.py`、`replay.py`、`season_v10.py`、`aqshy.py`、`match_cli.py`、`live.py` 及旧版载荷门禁。v14 尊重目录快照中的规则能力和来源。通过适配器接 `new_recruit.py`、`judge.py`、`preflight.py`，保持旧导入路径的在线行为和线格式。

**模型骨架。** 建议使用冻结且禁止额外字段的 Pydantic 模型。

```text
FactionPack(schema_version, faction_id, source_refs, warscrolls, bindings)
SourceBinding(provider, provider_revision, external_id, canonical_id, accepted_digests)
RulesPatchOverlay(schema_version, patch_id, base_sha256, source_refs, operations)
PatchOperation = 判别联合[SetPoints, SetBase, SetProfile, PatchWeapon, ReplaceAbility]
CatalogSnapshot(schema_version, kernel_profile, base_sha256, applied_patches, effective_definitions)
CatalogBattleHeader(format_version=14, initial, catalog_snapshot,
                    catalog_sha256, config_sha256)
SandboxCase(schema_version, initial_snapshot, dice, commands, assertions)
AuditFinding(seq, command_id, rule_id, expected, actual, evidence)
```

快照嵌入当前对局所需的**完整依赖闭包**，含已启用的战局规则、公开的可生成单位与其能力。补丁操作带预期旧值；`catalog_sha256` 编码格式必须显式固定。读取 v14 时校验快照、引用、解释器能力和配置摘要。未知语义直接拒绝。

**工具与文件。** 新增 `arena/debug.py`、`arena/audit/`，从 `arena/__main__.py` 接入。测试分为目录与补丁、版本冻结、调试器、独立审计四组，负例用内存变异或独立测试夹具。

```text
arena catalog validate --faction <id> [--patch <overlay.json> ...]
arena catalog diff --old <snapshot.json> --new <snapshot.json>
arena debug explain --replay <jsonl> --seq <N> [--unit <id>] [--command <json>]
arena debug sandbox --case <json> [--patch <overlay.json> ...]
arena audit-replay <replay.jsonl> [--strict] [--bisect]
arena match --rules 14 --catalog <catalog.json> [--patch-set <id>]
```

**最终门禁**为 339 项现有测试继续通过，48 份回放原件、已有摘要、复原终局一致，新增 v14 金样本脱离目录文件也能复原，旧头拒绝 v14 字段，违规补丁与未审文本阻塞，五场 2000 分日志按明示覆盖范围通过独立审计。8 组新原语、余下七张图和全量战卷录入留在上述后续切片。

本轮只读检查了规范、源码、现有日志，并执行了内存性能采样。没有新建、编辑或删除文件。
