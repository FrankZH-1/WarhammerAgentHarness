# 战锤 AoS 4th 推演项目 · 批次 5B / 5C 待办规划

> 更新时间：2026-11-28 13:09 CST  
> 当前状态：**5B（`v10`）与 5C（`v11`）已验收通过**；**批次 5D（`v12 / aos4-2026-11-formations-terrain`）已完成 2 轮严格只读挑刺评估并冻结架构规格与全量重构清单**（见 `batch_5d_spec.md`），5 小时 Codex 剩余额度 **81.0%**（0 付费 DeepSeek 调用），待用户确认清单后启动 5D-1 → 独立审计 → 5D-2 → 独立审计。

---

## 阶段一：批次 5B（`v10 / aos4-2026-11-season`，已验收通过）

### 1. 版本与规则核心
- [x] 新增 `v10 / aos4-2026-11-season` 回放头与独立规则模块 `arena/season_v10.py`，保持无参数 `arena match` 默认 v9，`--rules 8/9/10` 及全部 31 份 v1–v9 历史回放零破坏兼容。
- [x] 拆分轮初时序：`RollPriority` → `ChoosePriority`（`PriorityDecided`）→ `UnderdogDetermined` → `CpChanged`（双方 4 CP + 生效劣势方 1 CP，轮末清零）。
- [x] 落地 `Seize the Initiative`（主动双回合）可配置策略：上轮后手赢先手主动先打且落后不足 11 VP（可配置，显式标为原创赛季配置）时，本回合禁战术分、对手持续视为劣势方直至对手主动抢先手；被迫双回合无惩罚。
- [x] 落地 v10 标准目标点几何（40 mm 标记 + 3″ 水平边缘距，等价中心 `≤ 3.7874″`，忽略高度差与视线），保留 v1–v9 旧 `radius` 语义；部署后立刻产出首个 `ObjectivesResolved`（定归属、0 VP）。
- [x] 拆分回合末计分时序：回合末能力及伤害 → `AllocateObjective` → `ObjectivesResolved`（平分保旧主）→ `PrimaryScored` + `BattleTacticCompleted`。

### 2. 原创对称 Battleplan（3 张，60″ × 44″）与三阶战术卡（4 张）
- [x] 3 张 180° 旋转对称竞技地图（各配 8 处成对地形、领地与部署区约束、净空与 20 模通道校验）：
  - **横谷争夺**（水平领地、5 点、Hold 1/2+/More 封顶 6 VP；验收 14:17）
  - **双翼要塞**（纵向领地、4 点、Hold 1/2+/More + 敌方领地点 封顶 6 VP；验收 23:9）
  - **斜线突破**（斜向领地、5 点、含劣势方从敌方夺取中立点 +1 VP 效果，封顶 6 VP；验收 30:22）
- [x] 4 张 100% 确定性自动核验的三阶战术卡（战前选 2 张，**Affray → Strike → Domination** 各 5 VP，每回合每卡至多 1 阶、禁串阶、单回合战术上限 10 VP，12 阶全有正反定向单测）：
  - **中线推进** / **两翼穿插** / **接战夺地** / **纵深防守**

### 3. 380 分军表能力补齐与跨模块协同
- [x] 接入 **`Stalwart Defenders`**（解放者，争夺完全位于友方领地目标点时控制分 `+3`，验收触发 10 次）与 **`Warpstone Snipers`**（次元抬枪小组，未移动且未布置／重设时射程 `+6″` 至本回合末，验收触发 15 次，引擎与 ToolAgent 共用有效射程）。
- [x] 将本地能力编译器中已由引擎原生处理的 `Champion`（×4）、`Standard Bearer`（×2）标为原生已覆盖（`native_rules`），防重复加成。
- [x] 同步更新 `render.py`（领地／部署区／40mm+3″ 圈／主分与战术分／卡进度）、`prompt.py`、`tactics.py`（区分预测控点与已结算归属）、`i18n.py`、`tts/scene.py`、`tts/playback.py`（兼容现有 `TS_Save_3C3.json` / `TS_Save_1503.json` 场景协议 2）。

### 4. 5B 离线验收与独立审计（0 付费 API 调用）
- [x] 定向单元测试覆盖全部先手／双回合／劣势覆盖／CP 顺序／40mm+3″ 边界／三阶战术卡与 2 条新能力（162/162 通过）。
- [x] 3 张地图各跑通 5 轮固定种子离线脚本验收 + 31 份 v1–v9 与 3 份 v10 回放全复原 + TTS TCP 环回（1,071 事件、重连、去重、中文解说、播放控件兼容；本机真实 TTS GUI 待用户复核）。
- [x] 总指挥独立审计代码、单测、回放与 3 张 2D 态势图一次性通过（0 返工）。

---

## 阶段二：批次 5C（`v11 / aos4-2026-11-warscrolls`，已验收通过）

- [x] **仅评估回合完成**（1 轮收敛、零文件改动）。
- [x] **独立升级至 `v11 / aos4-2026-11-warscrolls`**：继承 v10 全部地图／战术卡／计分，冻结 `V10_PACK_FIELDS` / `V10_PLAN_FIELDS` 哈希投影，全部 **34 份 v1–v10 历史回放 + 1 份新 v11 回放（共 35 份）**零破坏复原（默认 `arena match` 保持 v9，`--rules 8/9/10/11` 均可用）。
- [x] **原子重设／传送原语**：`Skitterleap`（13″ `wholly within` 友方 `SKAVEN HERO`）与 `Translocation`（12″ 友方 `STORMCAST ETERNALS`，8+ 强化受攻命中 `-1` 至大轮结束并与掩体共封顶 `[-1, +1]`）；成功后独立 `PlaceRelocated` 窗口、仅重设存活模型并排除自身旧底盘、严格 `> 9″` 敌距（含静态显化／零移动派系地形／驻守例外）、全桌可证无解时原子不生效；写入 `set_up_this_turn` 与 `TurnLedger.setup_units` 并同步封禁移动阶段普通 `Move`。
- [x] **治疗祈祷与看骰后仪式点选择**：`Healing Storm`（4+ 单体 `Heal (D3)`，8+ 改为 12″ 内全部可见且整队在内的合格友军各自独立掷 D3 治疗，溢出舍弃绝不复活）；v11 祈祷先掷 D6（天然 1 掉 D3 点），再开 `ResolveChant` 窗口看骰决定积存或应验。
- [x] **高复杂度战卷骰制与历史追踪**：
  - **`Warpstone Shards`**（每英雄阶段一次：3D6 不可修正／重掷；弃骰前 ≥2 颗天然 1 立即失控；原始总和 13 自动成功、不可反制，等传送或目标人工拔模窗口完全结清后再独立 `ResolveBacklash` 结算自身 D3 致命伤与特保；否则 `DiscardCastDie(index)` 选弃 1 颗继续）。
  - **`Ride for Vengeance`**（基于 `UnitDestroyed` 实际销毁历史：友方 `WARRIOR CHAMBER` 曾被销毁 → 普通与反冲锋均开 `ResolveChargeReroll` 窗口最多重掷整组一次 + 冲锋成功获同回合 `Strike-first` 且可与 `Strike-last` 抵消）。
  - **`Starfall`**（CV 7，18″ 敌方 `INFANTRY`/`CAVALRY`，至施法方下回合开始前普通冲锋与反冲锋均少掷 1 骰、最少 1 骰；`tactics.py` 冲锋概率同步支持可变骰数与重掷且零 RNG 消耗）。
- [x] **61 模容量样本五轮离线验收与 TTS 协议 2 环回**：`斜线突破` 五轮脚本局（红 10:20 蓝、352 事件，实录 3 次重设、3 次治疗、1 次预备队空降、2 次延迟反噬、事件 45 战士军团全灭→事件 79 复仇重掷→成功冲锋入先攻队列）；TTS TCP 环回通过待落位重连、同 ID 跳转、治疗血量刷新、中文解说与重复帧去重（全量快照最大 19,107 B / ACK 15,300 B；增量最大 2,333 B / ACK 1,797 B；`arena.lua`/`hud.xml` 零改动，本机真实 TTS GUI 待复核）。
- [x] 总指挥独立审计代码、179/179 单测、35 份全量回放与 2D 终局图一次性通过（0 返工）。

---

## 阶段二续：批次 5D（`v12 / aos4-2026-11-formations-terrain`，拆为 5D-1 与 5D-2 独立验收）
- [x] **2 轮严格只读挑刺评估与全量重构清单冻结**（详单见 [batch_5d_spec.md](file:///Users/zhaoyifei/.gemini/antigravity/brain/672cd47a-1774-4596-9847-a9f39d141735/batch_5d_spec.md)）。
- [ ] **5D-1（规则原语 + 伤害调度 + 9 项重构 + 两项战团）**：递归冻结 `v10`/`v11` 配置摘要、`TargetFilter`/`SpatialConstraint`/`WeaponFilter`/`PassiveControlRule`、统一 `v12` 已审目录、带 `pool_id` 与显式恢复点的 `DamagePlan`、9 项 `v1–v11` 能力重构 + `Champion`/`Guarded Hero` 修正、`Claw-picked` 与 `Synchronised Strikes`；36 份 `v1–v11` 回放与全量单测验收。
- [ ] **5D-2（派系地形 + Gnawhole + 替换单位 + TTS）**：活体动态地形投影与快照键缓存、Terrain §1.5 动作资格封堵、`Volatile Ground`（全 5 类移动碰撞 + 飞行 + `tactics.transit_hazards`）、`Tunnels Through Reality`、`The Endless Vermintide`（§24.2 `Clanrats`/`Jezzails` 替换与谱系重绑）、`Splinters of the Vermindoom`（显式 `ArmyTraitGrant` 轮初布洞）、合成 `Stormreach Portal` 通用性验证、TTS 协议 2 墓地槽预留与销毁移除（`arena.lua`/`hud.xml` 零改动）、60 模 5 轮 `v12` 验收局与 120 模容量检查。
- [ ] **后续留存（DEFER）**：`Indomitable Loreseekers`、4 项祭司祈祷（`Bless Weapons` / `Bile-torrent` / `Filth-crust` / `Rabid-tough`）、真实 1000/2000 分导出验收。

---

## 阶段三：ToolAgent 战术调优与外围展示（5B/5C 之后）

- [ ] 基于 5B/5C 新增的多地图、领地、三阶战术卡与进阶指令，将残局题库从 8 题扩充至 16–24 题并更新 `ToolAgent` 战术工具（支持战术卡进度评估、分火收益模拟、预备队空降与反制指令决策）。
- [ ] 在最终版引擎上重跑 `tool-ai` vs `ai` 双向付费镜像对照并迭代调优。
- [ ] 可选长尾：真实 3D 模型映射（`model_id ↔ GUID`）、双客户端 TTS 联机观战验收、TTS 真人面板分火／高阶操作 UI。

---

## 总指挥执行纪律（继续生效）
1. 绑定本地 Codex 线程 `01a21b15-084f-7241-9c4e-54fa540dc7d9`，固定 `model="gpt-6.2-sol"`、`effort="high"`。
2. 每批次严格 **先评估（≤2 轮，只读）→ 再开发 → 独立审计（返工 ≤1 轮）**，超限立即停手汇报。
3. 每次调用 Codex 前后检查 5 小时剩余额度，**低于 10% 立即熔断停止并交接给用户**。
