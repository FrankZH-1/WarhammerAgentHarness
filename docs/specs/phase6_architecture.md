# 阶段 6 总架构蓝图、冻结契约与抗注意力稀释开发范式（AoS 4th 全规则全单位 0-Bug 覆盖）

> 状态：**🧊 阶段 6 总架构已双轮对抗评估收敛，Phase 6A-1（`6A-1a` / `6A-1b`）正式冻结，按用户要求暂缓开工待审阅**  
> 编制与定稿时间：2026-11-28（两轮只读评估见 [Round 1](../feedback/p6_eval_1_answer.md) 与 [Round 2](../feedback/p6_eval_2_answer.md)）  
> 适用范围：**纯中间层架构（规则引擎 / 几何 / 目录快照 / 热修覆盖层 / 调试器 / 独立审计器）**；TTS 表现层调优按用户指示暂缓，待用户回来后专项推进。  
> 权威版本锚点：GW **Core Rules** + **Rules Updates (November 2026)** + **Battle Profiles (November 2026)** + **General's Handbook 2026–27 (The Aqshy Season)**。

---

## 模块交接

| 模块 | 目标、本轮范围与已定决定 | 状态、验收与接手第一步 |
| --- | --- | --- |
| **6A-1a** | 建立 v14 自包含目录、补丁和回放底座，一次编译接双格式军表。移动菜单优化和脚本首项拒绝保护各自验收。保持 `match` 默认 9、`preflight` 默认 v13，保全 48 份旧回放。 | **冻结，待授权。** 按[第六节 A](#phase6a1a)验收。接手第一步是核对 339 项既有测试基线、48 份回放清单和 v14 混合输入样例。基线实测与新增实现由代码 Agent 交接。 |
| **6A-1b** | 按需调试、微沙盒和独立审计。使用 A 片交付的只解析接口、快照与来源标识，分别识别规则违例、证据缺失和检查器缺失。 | **冻结，待 A 片独立验收和本片授权。** 按[第六节 B](#phase6a1b)验收。接手第一步是用五场 v13 日志列出覆盖矩阵和篡改负例，再对照 A 片的 v14 金样本与接口交接。 |
| **后续原语、赛季和种族** | 原语分三片，余七场官方战局单开 6A-M，雷铸 63 战卷分四批、斯卡文 43 战卷分三批。命运骰替代与死亡前拦截在 6A-2b 反证，飞艇承载在 6A-2c 反证，6C 末／6D 入口联合复验。 | **路线已排定，待各片授权。** 按[路线图](#phase6-roadmap)的样例、回放与独立规则审计放行。接手第一步是确认依赖的解释器、快照字段与已有验证证据。 |

**待决事项**包括何时解除 6A-1a 暂停，以及是否安排 [BrainAgent B1](../BrainAgent-PRD与架构设计.md#brainagent-handoff) 并行。BrainAgent 有自己的验收。若获准先做现有 v13 离线样例，v14 兼容可在目录接口验收后单独安排。TTS 表现层继续暂缓，API 与额度边界见[主线手册](engineering_playbook.md#working-rules)。

## 一、规模评估与核心战略（为什么必须先定型内核再扩 25 族）

根据已核对的 GW `Battle Profiles — November 2026`（75 页目录），现行 AoS 4th Matched Play 全量体量为：
- **4 大阵营联盟、25 个正式种族**：
  - **Order（9）**：Cities of Sigmar, Daughters of Khaine, Idoneth Deepkin, Kharadron Overlords, Khazalite Holds, Lumineth Realm-lords, Seraphon, **Stormcast Eternals（63 战卷）**, Sylvaneth
  - **Chaos（7）**：Blades of Khorne, Disciples of Tzeentch, Hedonites of Slaanesh, Helsmiths of Hashut, Maggotkin of Nurgle, **Skaven（43 战卷）**, Slaves to Darkness
  - **Death（4）**：Flesh-eater Courts, Nighthaunt, Ossiarch Bonereapers, Soulblight Gravelords
  - **Destruction（5）**：Gloomspite Gitz, Ironjawz, Kruleboyz, Ogor Mawtribes, Sons of Behemat
- **公共内容**：12 张 GHB 2026–27 官方战局（已落地 5 张，余 7 张）、6 张官方战术卡（已 100% 落地）、Universal Manifestation Lores、Regiments of Renown、Scourge of Aqshy 赛季增补，以及 GW 每季度持续发布的 Battlescroll / Errata / 分数与战卷调整。

### 核心战略：**“v14 快照隔离底座 + 裁剪版正交原语内核 + 双试点定型（雷铸 63 + 斯卡文 43）+ 三项异族早期反证 + 声明式工厂”**
1. **从 `6A-1a` 起正式建立 `v14` 回放头与 `CatalogSnapshot` 契约**（冻结 `v1–v13` 48 份历史回放及递归哈希投影零风险不动，`arena match` 默认 `--rules` 仍为 `9`，`preflight` 默认仍保持 `v13` 行为）。
2. **双试点（雷铸 63 + 斯卡文 43 = 106 战卷）+ 3 项异族反证用例**共同定型内核：
   - 不盲信“双试点天然覆盖 90%+”，在 `6A-2b/2c` 就地用微场景合成夹具提前反证，并在 `6C` 末 / `6D` 入口用已核验官方规则联合复验以下 **3 项跨阵营硬骨头**，全部通过后才向其余 23 族铺开：
     1. **Tzeentch 命运骰替代**（带骰面/来源/消费权限的骰池，非简单整数计数器）；
     2. **死亡前拦截（Would Be Destroyed）**（在死亡事实发布前裁定，杜绝污染击杀账本与替身复活）；
     3. **Kharadron 飞艇承载（Embark / Carry / Destroyed Disembark）**（乘员离场占位、随船联动位移、船毁后强制落位与空间冲突）。
3. **性能优化前置到 `6A-1a`**。M5（153 模）整局约 1,120 秒。`cProfile` 探查的四个移动菜单各耗时 5.6–18.2 秒，其中 `engaged_units()` 累计占约 52%–83%，单窗约 7.7 万–14.2 万次几何距离调用。全局耗时分摊和优化后的收益待实测。A 片独立交付同快照接战查询缓存与保守 AABB 剔除。 [Round 1 性能记录](../feedback/p6_eval_1_answer.md#5-m5-的-1120-秒怎么花掉)

---

## 二、阶段 6 分层架构（经双轮对抗评估修订）

```mermaid
flowchart TD
    A["权威静态目录 (arena/catalog/)\n自有稳定 ID + SourceBinding 映射外部导出"] --> B["有序热修覆盖层 (RulesPatchOverlay)\nbase_sha256 + expected_old + 有序操作"]
    B --> C["统一编译与预检 (ResolvedRoster)\n双格式入口: 目录原生 JSON / New Recruit JSON\ncurrent / accepted_stale / unresolved 三态门禁"]
    C --> D["v14 回放头 (CatalogBattleHeader)\n内嵌完整依赖闭包 CatalogSnapshot + kernel_profile\n脱离外部目录 100% 自洽复原"]
    D --> E["裁剪版强类型原语内核 (Typed Rules Kernel)\nPydantic 判别联合 · 0 脚本 DSL · 0 单位名硬编码"]
    E --> F["只解析读接口 + 按需溯源调试器 + 真·独立离线审计\narena catalog / arena debug / arena audit-replay"]
```

### 1. 版本边界与历史零污染契约（`v1–v13` 冻结，`v14` 独立演进）
- **历史冻结**：`season_v10.config_projection()` 与 `aqshy.content_digest()` 均锁定 `v1–v13` 历史投影，避免后续任何嵌套 Pydantic 默认字段破坏既有 48 份回放的摘要；`v1–v13` 继续使用原 `reviewed_catalog(revision)` 与旧导入适配器。
- **`v14` 能力三层解耦注册**：**回放格式（`format_version=14`）**、**运行解释器（`kernel_profile`）**、**启用规则集合（`enabled_rule_ids`）** 分开注册；同一 `kernel_profile` 的解释语义一旦冻结永不静默漂移，新切片新增原语通过新的 `kernel_profile` 或显式 `enabled_rule_ids` 启用，旧 v14 基础对局绝不会随下一切片静默获得新能力。
- **核心规则勘误只允许选择已审核解释器模式**（禁止自由组合任意布尔开关产生未经测试的规则矩阵）。

### 2. 数据主键与双格式统一绑定（`arena/catalog/`）
- **项目自有稳定 ID 为主键**：`faction_id` / `warscroll_id` / `ability_id` / `weapon_profile_id`（同一战卷不同装备与模型组各有稳定 ID）；New Recruit 的 `entryId`、能力 `profile.id` 与 `accepted_digests` 存放在 `SourceBinding` 映射表中；本局单位实例标识继续使用 `node.id`（确保同一战卷入表 3 次仍保留 3 个独立实例与独立能力所有者）。
- **双格式统一编译为 `ResolvedRoster`**：
  - 顶层含 `"format": "arena_catalog_roster_v1"` → 目录原生适配器；
  - 顶层含合法 New Recruit `roster` 对象与导出标识 → New Recruit 适配器；
  - 同时命中两类、显式 `format` 未知、目录参数用于旧版本均直接报错；红蓝双方可混用两种格式；`preflight --rules 14` 与 `match --rules 14` 消费同一份编译结果，`v14` 下生效 `AbilityPack` 由目录编译产生，与外部 `--ability-pack` 互斥。
- **三态漂移门禁（先有序叠补丁，再绑定导出）**：
  - `current`：ID、所有者、选择与摘要完全匹配当前有效快照 → 直接放行；
  - `accepted_stale`：命中已审旧摘要且补丁**明示可迁移** → 采用当前有效值，重算点数并重验模型数/装备/编制，输出完整差异报告；无法无歧义迁移则阻塞；
  - `unresolved`：未知摘要、来源碰撞或所有者不符 → 报结构化路径并阻塞开局，直至文本与执行语义双审核通过。

### 3. 裁剪后的阶段 6A-2 通用原语体系 + 4 类跨阵营补充机制
结合 Codex 对过度抽象与重入死锁的严格裁剪，6A-2 拆为三个正交子切片交付：

| 子切片 | 模块与精确边界 | 明确规避的工程陷阱 |
|---|---|---|
| **6A-2a · 档案、随机移动、武器与动作权限** | 1. 有效档案查询（战损档位按模型伤势/指定健康值动态读取，明示攻击宣告后锁定字段）；<br>2. 随机 Move（`2D6+3″`/`D6+5″`）在规定时点投一次并锁存（重提与预测复用）；<br>3. 连贯距离配置（接入既有 `coherency_distance` 支撑 `2″`）；<br>4. 武器结算模式（命中直出致命伤+超载自伤各进独立伤害池、`Crit (D6 Hits)` 实掷与条件分布预测统一在 `hit_kind()`/`AttackBatch` 收口）；<br>5. 动作权限（跑/撤退后射击或冲锋资格查询）。 | 禁止按 `unit.id` 单独缓存依赖伤势/阶段/来源的动态属性；预测不支持的复杂交互必须显式标出，不得静默近似。 |
| **6A-2b · 有限反应续接、延迟队列与类型化账本** | 1. **有限反应时点与续接帧**（严格限定 4 类时点：声明后抗性、分伤前转移、将被摧毁前拦截、立即后续 Fight；每帧带 `parent_ability_id / resume_point / acting_side / used_ledger`）；<br>2. **延迟效果队列**（按完成的能力实例收集，同触发点按主动方→对手排序并记录选择顺序，与 `DamagePlan` 清晰隔离）；<br>3. **最小类型化资源与绑定账本**（保留 CP/Rage/仪式点专用扣费；骰池如命运骰用带骰面/来源/权限的专用类型；持久化绑定定义死亡/替换/离场/重入生命周期；非战斗 Token 作为标记实体零质量/连贯/占点）。<br>4. **跨阵营机制补充**：逐来源保留 Strike-First/Strike-Last 再统一判抵消、Once-per-battle 冷却作用域、多选一能力窗口、控制分覆写/下限/免疫降低、复活原模型/回场/生成替换单位三区分、祈祷仪式点分档与命运骰替代。 | 严禁任意事件回调总线；严禁在 `model.py:1125` 的 `decision_kind` 上继续叠加跨窗口优先级猜测；严禁 `DamagePlanOpened` 重入；分伤转移拒绝循环；免死必须在死亡事实发布前裁定。<br>**早期反证**：命运骰替代 + 死亡前拦截微场景。 |
| **6A-2c · 广义布设、复合几何与承载关系** | 1. `SetupSpec`（复用 `PlacementSpec`：双单位联合空降对同一最终局面原子联合校验、孤立目标距离例外、预备队可用被动）；<br>2. 复合几何分开记录**构件实体、受击/测距足迹、规则跨越区域、承载关系**（凸包仅作宽相，除非规则明示）；<br>3. 最小承载关系（平台与飞艇：上下载具、联动位移、摧毁后强制落位与空间冲突）。 | 启发式布设求解超时必须与“全局无解”严格区分；缓存键必须含构件位姿、足迹角色与有效承载关系。<br>**早期反证**：Kharadron 飞艇承载微场景。 |
| **6A-M · 剩余 7 张 GHB 2026–27 战局** | 补齐至 12/12 官方战局，按共享 Twist 分组验收。 | 与内核原语解耦，独立切片零混杂。 |

---

## 三、规则更新 & 单位更新：第一公民级热修与调试接口

1. **声明式热修覆盖层（`RulesPatchOverlay`）**：
   - `RulesPatchOverlay(schema_version, patch_id, base_sha256, source_refs, operations)`，操作为冻结判别联合 `PatchOperation = SetPoints | SetBase | SetProfile | PatchWeapon | ReplaceAbility`；
   - 每条操作强制携带 `expected_old`（预期旧值或旧摘要），严格按显式应用顺序串行验证（不依赖日期排序），任一冲突直接报错拒绝。
2. **目录校验与差异对比（`arena catalog`）**：
   - `arena catalog validate --faction <id> [--patch <overlay.json> ...]`
   - `arena catalog diff --old <snapshot.json> --new <snapshot.json>`
3. **按需溯源调试器与确定性微沙盒（`arena debug`）**：
   - `arena debug explain --replay <jsonl> --seq <N> [--unit <id>] [--command <json>]`：明确定义 `--seq N` 为第 `N` 个事件之前（若位于某提交中段，额外输出对应命令及提交前状态）；通过现有有效档案求值器的**按需 trace sink** 输出完整属性溯源（正常对局路径零分配）；默认输出合法菜单，指定 `--command <json>` 时输出权威拒绝理由；旧日志缺补丁信息标 `unavailable`。
   - `arena debug sandbox --case <json> [--patch <overlay.json> ...]`：接受受限强类型 `SandboxCase(schema_version, initial_snapshot, dice, commands, assertions)`，非法命令不消耗骰子，禁止默认人工裁定，输出接受/拒绝、事件与状态差分、骰消耗与断言明细。
4. **真·独立离线规则审计器（`arena audit-replay`）**：
   - `arena audit-replay <replay.jsonl> [--strict] [--bisect]`；
   - 基于 `6A-1a` 冻结的**只解析回放读接口**（不调用 `apply_event()`），独立重建各域投影（姿态/伤亡/资源/魔法/窗口/目标与地形控制/主分/战术账本）并独立验算核心规则与 Aqshy 规则公式；
   - 报告明确区分**已检查规则次数、规则违例、缺少日志证据、适用规则尚无检查器**；`--strict` 对后三者均失败；`--bisect` 流式扫描直达首个违例输出 `(seq, command_id, rule_id, expected, actual, evidence)`；必须配故意篡改回放的负例测试自证检查器确实会抓错。
5. **种族 5 道认证门禁（`arena verify-faction <faction>`）**：
   - (1) 与官方 Battle Profiles 100% 一致；(2) `0 unresolved`、`0 unhandled weapon traits`、`0 engine.py 单位名硬编码`；(3) 全战卷/战团/法术/祈祷/显化/强化/地形正反边界单测全绿；(4) 至少 3 套真实多流派 2000 分五轮实战通过 `arena audit-replay` `0 findings`（并明示已触发与未触发规则覆盖率）；(5) 全量历史回放 + 热修插拔回归全绿。

---

## 四、抗注意力稀释通用开发范式（永久纪律，同步见 `engineering_playbook.md`）

1. **切片预算纪律**：单切片单一正交职责（内核原语 ≤ 2–3 组；战卷录入每批 ≤ 15–20 战卷，雷铸 63 拆 4 子批、斯卡文 43 拆 3 子批），单轮 Dev 5h 额度控制在 15%–30%（由 6A-1a 首片实测校准），绝不把内核改动与大批量战卷录入混在同一轮。
2. **五步闭环（Eval ≤ 2 轮只读 → 冻结 → Dev → Commander 独立审计 / Rework ≤ 1 轮 → 文档双写归档 `docs/`）**。
3. **10 条永久架构不变量**：见 [engineering_playbook.md](file:///Users/zhaoyifei/Documents/ChatGPT/战锤/docs/specs/engineering_playbook.md)（含阶段 6 新增的 #8 引擎零单位名硬编码、#9 版本快照与热修隔离、#10 实战日志独立审计闭环）。
4. **双写归档与 SSOT**：所有需求规格、架构蓝图自动双写至 `docs/specs/`，所有 Codex 评估与修补反馈转可读 Markdown 归档至 `docs/feedback/` 并同步 `docs/INDEX.md`。
5. **额度与红线不变**：5h 剩余 `<= 10%`（周 `>= 2%`）禁重置并 `schedule` 至 `primary_resets_at + 90s`；当且仅当周 `< 2%` 触发一次重置；全程 0 付费 DeepSeek API、0 TTS 修改。

---

<a id="phase6-roadmap"></a>

## 五、阶段 6 全景路线图（已定稿）

| 批次 | 核心范围 | 放行红线 |
|---|---|---|
| **Phase 6A-1a** | `v14` `CatalogBattleHeader` / `CatalogSnapshot`、历史投影冻结、只解析读接口、`arena/catalog/`（雷铸/斯卡文/Aqshy 已审子集 + 样本补丁）、双格式 `ResolvedRoster` + `catalog validate/diff` + `match/preflight --rules 14` + 移动菜单接战缓存/AABB 窄优化 + `ScriptPlayer` 拒首项快速失败保护。 | 339+ 既有单测 + 48 份旧回放原件/摘要/终局 100% 不变；脱离外部目录的 v14 金样本复原；红蓝混用双格式端到端通过；移动优化逐项等价 + M5 基准加速实测。 |
| **Phase 6A-1b** | `arena/debug.py`（`explain` 按需 trace sink + `sandbox`）与 `arena/audit/`（真·独立状态投影 + 分域断言 + 覆盖报告 + `--strict`/`--bisect` + 篡改负例自证）。 | 5 场 2000 分实战日志 + v14 金样本全量审计通过；负例全部精准捕获；正常对局路径零 trace 分配开销。 |
| **Phase 6A-2a** | 有效动态档案（战损档位）、随机 Move 锁存、2″ 连贯、武器结算模式（直出致命伤+超载/`Crit(D6)`）、跑撤后射击/冲锋权限。 | 越档位/重提不重掷/固定骰与预测一致；历史回放全绿。 |
| **Phase 6A-2b** | 4 类有限反应续接帧、`DelayedEffectQueue`、类型化资源/骰池/绑定/Token 账本、Strike-First/Last 逐来源抵消、控制分与替换单位原语 + **早反证微场景（命运骰替代 + 死亡前拦截）**。 | 四类反应与延迟队列无重入、断点复原、两项异族微场景通过。 |
| **Phase 6A-2c** | 广义 `SetupSpec`（双单位联合空降/孤立例外）、复合几何（构件/足迹/跨越/承载）+ **早反证微场景（飞艇承载与毁灭落位）**。 | 双单位原子失败/重连/销毁清理、超时与无解可区分、飞艇微场景通过。 |
| **Phase 6A-M** | 剩余 7 张 GHB 2026–27 官方战局（达 12/12），按共享 Twist 分组验收。 | 12/12 战局 `preflight` 与五轮对局全通过 `audit-replay`。 |
| **Phase 6B（4 子批）** | 试点 1：**Stormcast Eternals 全 63 战卷**（每批 ≤ 20 战卷：基础编制+常规部队 / 精英与骑兵 / 英雄与反应链 / 显化+`Stormreach Portal`+整合）+ 4 战团 + 强化 + Scourge of Aqshy。 | 通过 `verify-faction stormcast_eternals` 全部 5 道门禁 + 3 场多流派 2000 分 `audit-replay` 0 违例。 |
| **Phase 6C（3 子批）** | 试点 2：**Skaven 全 43 战卷**（部队与炮兵含 `WLC` / 英雄与大魔含 `Doom-Flayers`/`HPA`/`Vizzik` / `Warp-Grinder` 地下空降 + `Warp Lightning Vortex` + `Plaguepack` + `Gnawhole` + 整合）+ 4 战团 + 强化 + Scourge of Aqshy。 | 通过 `verify-faction skaven` 全部 5 道门禁 + 3 场多流派 2000 分 `audit-replay` 0 违例。 |
| **Phase 6D** | Universal Manifestation Lores + Regiments of Renown 跨阵营隔离 + **3 项异族官方规则联合终审门禁** + 自动化批量 `verify-faction` 管道。 | 公共显化、RoR 与 3 项异族联合复验全绿，正式解锁 23 族工厂扩张。 |
| **Phase 6E** | 剩余 23 个种族按机制复杂度分组波次上线（Order 8 / Chaos 6 / Death 4 / Destruction 5），每族 1–3 子批（≤ 20 战卷/批）+ 5 道门禁。 | 累计达到 25/25 种族全覆盖，每族 0 违例且全量回归绿。 |
| **Phase 6F** | 全 25 族 × 12 战局固定种子跨阵营 2000 分矩阵压测 + 模拟季度 Battlescroll 热修演练 + 性能基准报告（交接给后续 TTS 专项调优）。 | 矩阵 `audit-replay` 0 违例、0 崩溃、100% 回放一致、热修无损切换。 |

---

## 六、🧊 已冻结施工规格：Phase 6A-1a & Phase 6A-1b

> **状态：已冻结，等待用户确认后按 `6A-1a → 独立审计 → 6A-1b → 独立审计` 顺序开工。**

<a id="phase6a1a"></a>

### A. Phase 6A-1a 冻结契约（`v14` 目录/补丁/回放底座 + 移动优化）

1. **目录与模型骨架（冻结、`extra="forbid"` Pydantic 模型）**：
   - 新增模块：`arena/catalog/{__init__,schema,loader,bindings}.py`
   - 初始静态数据：`arena/catalog/core/`、`arena/catalog/factions/{stormcast_eternals,skaven}/`（覆盖当前雷铸、斯卡文、Aqshy 已审核子集，含自有稳定 ID 与 New Recruit `SourceBinding`）以及 1 份 2026-11 真实勘误样本补丁 `arena/catalog/patches/2026-11-sample.json`。
   - 核心模型：
     - `FactionPack(schema_version, faction_id, source_refs, warscrolls, weapon_profiles, abilities, bindings)`
     - `SourceBinding(provider, provider_revision, external_id, canonical_id, accepted_digests)`
     - `RulesPatchOverlay(schema_version, patch_id, base_sha256, source_refs, operations)`
     - `PatchOperation = SetPoints | SetBase | SetProfile | PatchWeapon | ReplaceAbility`（均强制含 `expected_old`）
     - `ResolvedRoster`（双格式统一产物，同时保留原始导出摘要与规范化选择摘要，区分 `current / accepted_stale / unresolved`）
     - `CatalogSnapshot` 冻结最小闭包字段：
       - `schema_version`、`canonical_encoding_version`
       - `kernel_profile`（首版固定注册如 `"aqshy-2026-27-v14-base"`）、`enabled_rule_ids`
       - `base_sha256`、`applied_patches`（有序 `(patch_id, sha256)` 元组）
       - `warscrolls`、`weapon_profiles`、`abilities`（仅收集本局合法可达闭包：已选单位 + 规则可召唤/替换/布设对象）
       - `reserves`、`faction_terrains`、`battlepack_rules`
       - `provenance`（有效定义到来源 ID、导入绑定、补丁操作及受影响字段的映射，供 6A-1b 调试器直接溯源）
     - `CatalogBattleHeader(format_version=14, initial, catalog_snapshot, catalog_sha256, config_sha256)`
2. **规范化哈希与历史冻结**：
   - `catalog_sha256` 采用强类型校验后 JSON：`sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False`，拒绝重复键，无序集合序列化前按稳定 ID 排序，以无 BOM、无尾换行 UTF-8 字节算 SHA-256；`config_sha256` 同时绑定 `catalog_sha256` 与本局配置。
   - 冻结 `v1–v13` 在 `season_v10.config_projection()` 与 `aqshy.content_digest()` 中的历史投影；旧回放头拒绝 v14 专用字段；`v14` 复原时校验快照完整性、引用闭包、已注册 `kernel_profile` 及两个摘要，**不回读外部目录或 `V13_REVIEWED`**。
3. **只解析的回放读接口（交接给 6A-1b 独立审计）**：
   - 在 `arena/replay.py` 新增纯解析读接口（如 `read_journal()` / `iter_commits()`），产出已校验头、JSONL 行号、原始命令与有序事件，保留 `command_id`、`seq` 与提交边界，**严禁调用 `apply_event()`**。
4. **CLI 契约（向后兼容不变）**：
   - `arena match` 默认 `--rules` 仍为 `9`；`arena preflight` 默认仍为 `v13` 行为；
   - `arena match --rules 14` 与 `arena preflight --rules 14` 共享 `--red-roster`、`--blue-roster`、`--catalog <path>`（缺省用内置目录）、可重复 `--patch <overlay.json>`（严格按出现顺序应用），自动识别 `"format": "arena_catalog_roster_v1"` 与 New Recruit 导出并支持红蓝混用，与外部 `--ability-pack` 互斥；
   - 新增 `arena catalog validate --faction <id> [--patch <overlay.json> ...]` 与 `arena catalog diff --old <snapshot.json> --new <snapshot.json>`。
5. **窄性能优化 + `ScriptPlayer` 故障保护（独立子验收）**：
   - `squadplay.engaged_units()` 增加保守安全余量的单位层 + 模型层 AABB 宽相剔除，精判保持原底盘距离、墙体视线、`EPSILON` 与遍历顺序；
   - `live.choose_actions()` 建立单次决策局部查询上下文，供 `battle.movement()` 与对手射击复用接战结果（键含快照作用域、单位、接战距离、`nearby` 过滤，决策结束即丢弃；`Engine.submit()` 仍走权威校验；`SearchBudget` 保持原行为）；
   - `live.play_window()` 中 `ScriptPlayer` 首项被拒时直接停局报错（含 `seq`、窗口、候选与拒绝原因），状态与随机流不变、绝不静默跳过或伪造提交（终端与 AI 选手重试机制不变）。
6. **6A-1a 放行门禁**：
   - 全量既有 339 项单测 + 新增 6A-1a 单测全绿；
   - 全部 48 份既有 `.jsonl` 回放原件 SHA-256、已有摘要与复原终局 100% 不变；
   - 新增至少 1 份 `v14` 金样本回放（红蓝混用 New Recruit 与目录原生格式），将外部目录移走/屏蔽后仍 100% 无损复原；
   - 违规补丁、冲突 `expected_old`、未审文本漂移、未知 `kernel_profile`、旧头混入 v14 字段、目录参数用于旧版本均严格拒绝；
   - 移动优化等价测试（逐动作标签/顺序/参数一致 + 固定种子完整对局归一化提交/骰面/事件/终局一致）+ M5 `seq 33/139/513/932` 无 profiler 预热后交错计时前后对比报告；
   - `arena/tts/arena.lua` 与 `arena/tts/hud.xml` 零改动，0 外部联网与 DeepSeek 调用。

<a id="phase6a1b"></a>

### B. Phase 6A-1b 冻结契约（按需溯源调试器 + 真·独立离线审计器）

1. **新增模块与 CLI**：
   - `arena/debug.py`：`arena debug explain --replay <jsonl> --seq <N> [--unit <id>] [--command <json>]`、`arena debug sandbox --case <json> [--patch <overlay.json> ...]`；
   - `arena/audit/`：`arena audit-replay <replay.jsonl> [--strict] [--bisect]`；
   - 由 `arena/__main__.py` 接入。
2. **核心验收红线**：
   - `explain` 依托 `6A-1a` 冻结的 `provenance` 与有效档案求值器**按需 trace sink**（正常路径零分配），完整展示基础值、步骤顺序、生效/被过滤来源、封顶与最终结果，指定 `--command` 给出权威拒绝理由；
   - `sandbox` 执行受限 `SandboxCase`，非法命令不消耗骰，禁止默认人工裁定，支持叠加候选 `--patch` 对比差分；
   - `audit-replay` 基于 `6A-1a` 只解析读接口独立重建状态投影与分域规则验算（不借 `apply_event()` 自证清白），输出结构化 `AuditFinding(seq, command_id, rule_id, expected, actual, evidence)` 与规则覆盖率/未触发项统计；通过全部 5 场 2000 分 v13 实战日志与 v14 金样本核验，且通过故意篡改回放（可见性/少扣 CP/伤害池顺序/空集计分/伪造摘要等）的负例测试集。
