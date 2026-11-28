# 阶段 6 总架构收敛与 6A-1a / 6A-1b 冻结确认 · Codex 评估反馈（Round 2 终轮）

- 模型：`gpt-6.2-sol` / `effort=high`
- 额度：`5h remaining 38.0% → 36.0%` | `weekly remaining 90.0%`

---

**建议按 `6A-1a → 6A-1b` 冻结。** 两片可以单向交付。6A-1a 定死回放线格式、快照和命令边界，6A-1b 消费这些契约。移动优化和脚本故障保护各自验收，便于定位行为差异。

### 1. 两片之间的交接契约

6A-1a 提前定死四项接口：

- **版本与读写门禁**。冻结 v13 配置摘要和 Aqshy Battlepack 摘要的递归投影。旧回放继续用原目录和解释语义。v14 的执行定义全部来自内嵌快照，代码只负责按 `kernel_profile` 提供已注册的解释器。旧头拒绝 v14 专用字段，未知解释器或无法解析的规则引用直接拒绝。
- **只解析的回放读接口**。输出已校验的头、JSONL 行号、原始命令和有序事件，保留 `command_id`、`seq` 及提交边界。此接口不调用 `apply_event()`。当前 `presentation_timeline()` 已经折叠事件，适合调试器取状态，不能直接作为独立审计的状态输入。 [replay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/replay.py:180)
- **稳定来源标识**。定死规则、战卷、武器档案、装备槽、补丁及其操作的标识，并保存有效定义到来源的关联。6A-1b 据此追踪“哪条规则、哪条补丁、影响哪个槽”。逐次求值的 trace sink 和拒绝理由格式留在 6A-1b。
- **验收交接**。6A-1a 交付 48 份旧回放的原件、已有摘要与终局一致性，以及一份断开外部目录后仍能复原的 v14 金样本。6A-1b 用五场 v13 实战日志验证独立审计，用 v14 金样本及故意篡改的负例验证新读取路径。`--strict` 区分规则违例、缺少证据与适用规则尚无检查器。

### 2. 军表 CLI 定稿

`match --rules 14` 和 `preflight --rules 14` 共享同一组 `--red-roster`、`--blue-roster`、`--catalog <path>`、可重复的 `--patch <overlay.json>`，以及同一编译与布设校验入口。省略 `--catalog` 使用内置目录。补丁严格按参数出现顺序应用。**`match` 默认仍为 9，`preflight` 默认保持当前 v13 行为。**

分派规则冻结如下：

- 顶层有 `"format": "arena_catalog_roster_v1"`，进入目录原生适配器。
- 顶层有合法的 New Recruit `roster` 对象及导出标识，进入 New Recruit 适配器。
- 同时命中两类、显式 `format` 未知、目录专用参数用于旧版本，均直接报错。旧部署清单仍按旧入口处理。
- 红蓝两边可混用两种格式。每份原始输入只读一次，合流为 `ResolvedRoster`。编译同时保留原件摘要和规范化选择摘要；等价测试比较选中档案、模型、装备和能力，允许来源记录与实例 ID 有差异。
- `current / accepted_stale / unresolved` 按受审映射判定。`accepted_stale` 必须由补丁明示可迁移，重算点数并重验装备、模型数和编制。v14 的生效 `AbilityPack` 由编译结果产生，外部 `--ability-pack` 与目录模式互斥。

当前两条 CLI 各自导入、编译，且官方开局有硬编码 `rules_revision=13`。6A-1a 要让两条 v14 路径共享解析结果，尤其要用一红一蓝两种不同格式做端到端验收。 [match_cli.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/match_cli.py:202) · [preflight.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/preflight.py:69)

### 3. `CatalogSnapshot` 最小字段

| 字段 | 冻结内容 |
|---|---|
| `schema_version`、`canonical_encoding_version` | 快照结构与摘要编码版本。 |
| `kernel_profile`、`enabled_rule_ids` | 明确本局解释器和启用规则。旧 v14 基础局不会随下一切片自动获得新能力。 |
| `base_sha256`、`applied_patches` | 基线摘要及有序的 `(patch_id, sha256)`。恢复直接读有效快照，无需重跑补丁。 |
| `warscrolls`、`weapon_profiles`、`abilities` | 本局选中以及规则允许生成的档案，包含模型变体、实际装备、已编译原语与必要的前置引用。 |
| `reserves`、`faction_terrains`、`battlepack_rules` | 可部署或召出的档案、可动态出现的地形、本局地图及所选战术所需的规则定义。场上初始几何和单位实例由 `initial` 保存，快照用稳定 ID 关联。 |
| `provenance` | 入包定义的来源摘要、必要的导入绑定、补丁操作与受影响字段的对应关系。 |

闭包按**合法可达引用**收集，包含开局未出现、但本局可以召唤、替换或布设的对象。缺引用直接拒绝。无需打包未选战术、其他种族或完整的 New Recruit 映射表。

**确认编码**采用强类型校验后的 JSON，`sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False`，以无 BOM、无尾换行的 UTF-8 字节计算 SHA-256。拒绝重复 JSON 键，固定各字段的数值类型和缺省值写出。语义有序数组保序，无序集合在序列化前按稳定 ID 排序。`catalog_sha256` 覆盖有效快照，`config_sha256` 同时绑定该摘要与本局配置。四份 v13 金样本继续用原摘要算法。

### 4. 移动优化与脚本故障门禁

- **`squadplay.engaged_units()`** 做 AABB 宽相。边界附近留安全余量，原模型底盘距离、墙体视线、`EPSILON` 和遍历顺序继续作精判。驻守单位使用原函数选择的地形足迹。用单位层包围盒筛一次，必要时再筛模型对。
- **`live.choose_actions()`** 为每次决策建立局部查询上下文。`battle.movement()` 及对手射击通过同一查询入口复用接战结果。键包含当前快照作用域、查询单位、接战距离、`nearby` 过滤；决策结束即丢弃。`Engine.submit()` 仍走权威校验。带 `SearchBudget` 的路径先保持原有工作量扣减与超时行为。 [squadplay.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/squadplay.py:42) · [battle.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/battle.py:122) · [live.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/live.py:378)
- **等价验收**逐项比较候选动作的顺序、标签和参数。固定种子完整对局逐条比较提交、骰面、事件与终局，仅归一化随机生成的命令 ID 及其引用。用 M5 `seq 33/139/513/932` 做预热后交错计时，报告前后 `median` 和精确距离调用次数，另加对手射击窗口作回归。性能计时使用无 profiler 的运行。
- **`play_window()` 对 `ScriptPlayer` 首项被拒直接停局并报错**，带 `seq`、窗口、候选和拒绝原因。合法首项照常一次提交。当前首项来自引擎生成的合法菜单，自动换下一项会掩盖菜单与权威校验的不一致。定向用例确认拒绝后状态和随机流不变，也没有伪造提交。终端和模型选手的重试保持现有行为。 [live.py](/Users/zhaoyifei/Documents/ChatGPT/战锤/arena/live.py:721)

### 5. 路线图与异族反证

确认主线 **`6A-1a → 6A-1b → 6A-2a → 6A-2b → 6A-2c → 6A-M → 6B（4 批，63）→ 6C（3 批，43）→ 6D → 6E → 6F`**。

三个异族用例采用**早期反证、末尾联合门禁**。6A-2b 用命运骰替代和死亡前拦截验证骰消费权限、续接和击杀账本。6A-2c 用飞艇承载验证乘员离场、随船移动与船毁后的落位。微场景可使用明确标注的合成夹具，避免提前录入整族。**6C 末／6D 入口**再用已核验的异族规则跑三项联合复验，通过后才向 23 族铺开。

本轮只读核对源码与规范，未修改或新建文件。
