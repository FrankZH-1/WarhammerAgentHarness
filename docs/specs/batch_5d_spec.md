# Batch 5D（`v12 / aos4-2026-11-formations-terrain`）冻结架构规格与全量重构清单

> 评估完成时间：2026-11-28 13:08 CST  
> 评估轮次：2 轮严格只读挑刺评审（Commander ↔ Codex `gpt-6.2-sol / high`，零文件改动，0 付费 API 调用）  
> 当前 Codex 5 小时剩余额度：**81.0%**（已用 19%；熔断线 `< 10%`）  
> 执行策略：**拆为 5D-1 与 5D-2 两段独立开发审计，共享 `v12 / aos4-2026-11-formations-terrain`**，5D-2 通过后统一对外发布 `v12`（默认 `arena match` 维持 `v9`）。

---

## 一、两轮严格挑刺评审揪出的 6 个高危隐患（全已在设计期封堵）

| # | 隐患 / 规则误区 | 来源 | 冻结解决方案 |
|---|---|---|---|
| 1 | **Terrain §1.5 静态派系地形在 Charge 阶段是否算接战** | 双方交叉核验 GW 2026-11 PDF 第 9–10 页 | 第 1 轮误判为 Charge+Combat 均接战，第 2 轮逐字核对 11 月 PDF **第 9 页勘误**纠正：仅 **Combat 阶段**视为单位参与交战，同时保留冲锋可结束在敌方派系地形 **½″** 内。保留现有 `squadplay.combat_enemies()` 与 `battle.charge_enemies()` 分流，禁止回归。 |
| 2 | **`combat_v8.fight_candidates()` 会强拉无武器 `Gnawhole` 出刀并允许 Pile-in 3″ 死锁** | [combat_v8.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/combat_v8.py#L46-L89) | `v12` 在 `fight_candidates`、先攻名单、`BeginFight`、`PileIn`、`Move`/`Charge`/`Maneuver`/`Rally` 统一校验派系地形武器与移动资格：仅带近战武器的地形可 Fight，静态地形永不移动或 Pile-in（只能跳过）。 |
| 3 | **`attack_v8.guarded()` 未排除空置友方派系地形，导致 `Gnawhole` 给 `Grey Seer` 提供 `Guarded Hero`** | [attack_v8.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/attack_v8.py#L74-L88) | `v12` 显式排除空置派系地形充当非英雄护卫，并补定向正反单测。 |
| 4 | **多来源伤害池碰撞 & Pile-in 提前结束 Fight** | [advanced_v9.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/advanced_v9.py#L355-L362)、[engine.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/engine.py#L192-L202) | 现有按 `target_id` 删池会把 Retreat+Volatile Ground 同目标双池一并删光；池清空看到 `state.fight` 会提前把未出刀的 Fight 关闭；`Engine.submit` 只给 `effects[-1]` 开人工拔模窗。`v12` 升级为带稳定 `pool_id`、来源与显式恢复点（`continuation`）的 `DamagePlan` 调度器。 |
| 5 | **`v10` / `v11` 配置摘要未做递归字段冻结** | [season_v10.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/season_v10.py#L115-L128) | `v10` 只切顶层字段，`v11` 直接传 `include=None`；给任何嵌套 Pydantic 模型加默认字段都会破坏历史 `config_sha256`。`v12` 为 `v10`/`v11` 建显式**递归历史投影**，并用 4 份历史摘要金样本 + 36 份 `v1–v11` 回放锁定。 |
| 6 | **TTS 替换单位首死缺墓地槽 & 大体积地形撑爆墓地间距** | [scene.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/tts/scene.py#L41-L92) | `SceneLayout.build()` 按可替换原单位谱系预留 `ceil(N/2)` 槽位（按谱系+槽序键解耦所选模型）；活体地形走可删除 actor、销毁直接 `remove_keys` 且不参与墓地 `pitch` 计算；**`arena.lua` / `hud.xml` 零改动**。 |

> [!NOTE]
> 同步发现一处现有测试兼容点：[test_new_recruit.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/tests/test_new_recruit.py#L42) 明确断言默认导入将 `Faction terrain: Gnawhole` 放入 `deferred` 且锁定 6 支单位。冻结 `import_roster(..., include_faction_terrain=False)` 保旧，仅 `v12` 显式传 `True` 走独立地形清单。

---

## 二、`v1–v11` 全部已有能力 & 5D 新能力完整重构清单（共 28 项）

### A. `REFACTOR_IN_5D`（9 项 — 本阶段收口至统一 `v12` 原语，旧回放保留兼容路径）

| 能力 / 模块 | 当前硬编码落点 | 5D 重构后复用的统一原语 & 消除的硬编码 |
|---|---|---|
| **Thundershock** | [judge.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/judge.py#L62-L66)、`magic.py`、`attack_math.py` | 统一带来源/到期/Companion 策略的出攻 `wound_roll -1` 修正（保留施法方下回合开始到期与对 Companion 生效的负面规则）。 |
| **Warpstone Snipers** | [season_v10.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/season_v10.py#L220-L225)、[squadplay.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/squadplay.py#L58-L62)、`ActivateSnipers` | 统一 `ActivateAbility` + 回合账本条件（未用 `MOVE` 且本回合未布置/重设）+ `WeaponFilter` 射程修正 `+6"`。`v12` 不再读写 `sniper_units` 或派发 `ActivateSnipers`。 |
| **Skitterleap** | [warscroll_v11.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/warscroll_v11.py#L53-L90) | 统一 `TargetFilter` + `SpatialConstraint(wholly_within 13", visible)` + `PlacementSpec(>9" 敌距)`；绕开 `warscroll_v11.special_target()`。 |
| **Translocation** | [warscroll_v11.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/warscroll_v11.py#L55-L90)、`RelocationProtected`、`incoming_hit_penalties` | 同上共享落位；8+ 强化落地后写入大轮到期的受攻命中修正 `-1`。`v12` 不再依赖专用 `incoming_hit_penalties` 列表。 |
| **Starfall** | [warscroll_v11.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/warscroll_v11.py#L61-L90)、`ChargeDiceReduced`、`charge_dice_penalties` | 统一 `TargetFilter` + 带到期边界的冲锋骰数修正（最低 1 骰在冲锋入口统一执行）。`v12` 去掉专用减骰列表依赖。 |
| **Stalwart Defenders** | [season_v10.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/season_v10.py#L246)（硬编码 `STALWART`） | 声明式 `PassiveControlRule` 按 `(unit, objective)` 上下文求值（条件：标记完整位于友方领地 → `+3` 控制分），消除 `contests()` 硬编码 ID 且不污染其他目标点预测。 |
| **Ride for Vengeance（条件与效果查询）** | [warscroll_v11.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/warscroll_v11.py#L233-L237)、[combat_v8.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/combat_v8.py#L41)、`tactics.py` | 重构为 `DestroyedFriendlyUnit("WARRIOR CHAMBER")` 战局条件 + 强类型效果 `ChargeReroll`、`ConditionalStrikeFirst(requires_charged=True)`；`order_of()`、冲锋掷骰与 `tactics` 概率共查同一规则（地形销毁不计作单位全灭）。 |
| **Healing Storm（选靶层）** | [warscroll_v11.py](file:///Users/zhaoyifei/Documents/ChatGPT/%E6%88%98%E9%94%A4/arena/warscroll_v11.py#L72-L90) | 声明与 8+ 强化群体筛选全部收口至 `TargetFilter` + `SpatialConstraint(wholly_within 12", visible)`，彻底消除 `v12` 中的 `warscroll_v11.special_target()` 分支（保留逐单位独立 D3 治疗结算）。 |
| **统一 `v12` 已审能力目录** | 分散于 `judge.py`、`season_v10.py`、`warscroll_v11.py` | 合并为单一 `v12` 审查目录，按 `(rule_id, source_hash, owner_scope, required_selection)` 校验阵营、战团选择、所有者与文本摘要；文本漂移降级为 `unresolved`（`v10`/`v11` 编译路径原样保留）。 |

### B. `NEW_IN_5D`（7 项 — 本阶段全新落地）

| 项目 | 切片 | 核心规则与原语落点 |
|---|---|---|
| **Claw-picked**（Skaven 战团 `Claw-horde`） | **5D-1** | 己方 Combat 阶段 `fight_tier == "pre"`，每回合全军一次，原子命令 `ActivateAbility` 选 1–3 支本回合成功冲锋的己方 `VERMINUS` 单位，近战武器 `Rend +1` 至本回合末（不含 `Companion`；Rend 无 ±1 上限，护甲总修正仅封正向 +1）。 |
| **Synchronised Strikes**（Stormcast 战团 `Thunderhead Host`） | **5D-1** | 被动光环：己方 `WARRIOR CHAMBER` 单位整队完全位于**至少 1 支单一**合格锚点（己方 `STORMCAST ETERNALS`，非 `HERO`、非 `BEAST`、非 `WARRIOR CHAMBER`、非显化/地形）12″ 内 → 近战攻击 `+1 hit`（不含 `Companion`，多锚点不叠加，不能拼合双锚点凑整队）。注：原 380 分红方 3 支均带 `WARRIOR CHAMBER`，单测同时验证原表不触发 + 显式标明的合成合格锚点生效。 |
| **Volatile Ground**（`Gnawhole` 被动） | **5D-2** | 活体动态地形（`pass_across=True, no_stop=True, cover=True, height=0`）：步行/飞行均按逐模完整 2D 扫掠求交（相交面积 `> EPSILON`）；敌军完成过境移动每洞掷 1D3，2+ 受等量致命伤，走 `DamagePlan` 调度；`tactics.validate_and_repair_move` 返回 `transit_hazards` 期望伤亡。 |
| **Tunnels Through Reality**（`Gnawhole` 移动技） | **5D-2** | 己方 Movement 阶段，每座存活 Gnawhole 每阶段一次；原子命令 `UseTunnels(source_terrain_id, target_unit_id, dest_terrain_id, positions)`：选未接战且整队在起点洞 6″ 内的友方 `SKAVEN`，重设到**另一座**友方活洞整队 6″ 内且严格 `> 9″` 敌距，写入 `set_up_this_turn` 与布置账本。 |
| **The Endless Vermintide**（`Gnawhole` 1 CP 指令） | **5D-2** | 己方回合末，1 CP，全军每回合一次（由发令存活 Gnawhole 占指令位）；原子命令 `UseVermintide(source_terrain_id, target_unit_id, dest_terrain_id, selected_model_ids, positions)`：选真实全灭、未替换过的友方非 `HERO` `SKAVEN INFANTRY`（验 `Clanrats` 与 `Warplock Jezzails`），以 `ceil(N/2)` 满血模型新建替换单位（§24.2 新 ID、清旧修正、按谱系重绑战卷能力、不可再次替换），落于任意友方活洞整队 6″ 内且 `> 3″` 敌距；全队位姿合法才原子扣 CP。 |
| **Splinters of the Vermindoom**（Skaven 轮初战斗特质） | **5D-2** | 因 New Recruit 未导出 Army Battle Traits，通过 `v12` 显式配置 `ArmyTraitGrant(side, reviewed_rule_key)` 启用并纳入 `config_sha256`。轮初时序 `Priority → Underdog → CP → 轮初窗口（仅当有合格能力时开启）→ TurnStarted`。原子命令 `PlaceFactionTerrain(rule_key, position, yaw)`：活洞 `< 3`、距敌 `> 9″`、目标标记边缘 `> 3″`、其他地形 `> 1″`（11 月 FAQ 取消友军 1″ 间隔，仅禁重叠）。 |
| **第二种合成派系地形（`Stormreach Portal` 风格）** | **5D-2** | 显式标注为测试夹具（不混入官方导出编译器），验证 `Impassable + Cover`（地面挡路、飞行可越过、全员禁停）+ 单洞发起全桌 `> 9″` 传送，证明派系地形原语跨种族通用。 |

### C. `KEEP_SPECIALIZED`（13 项 — 保持专用逻辑，拒绝过度抽象）

- **法术 / 祈祷 / 回场**：`Lightning Blast`（最近可见+跳过已选目标，伤害接入 v12 调度）、`Wither`（已有数据路径，伤害接入 v12 调度）、`Warpgale`（`Strike-last` 战斗标签）、`Seething Swarm`（§22 原单位原模型 ID 回场，与 §24.2 替换分离）、`Healing Storm` 的独立 D3 治疗与溢出舍弃、`Ride for Vengeance` 的重掷窗口、`Warpstone Shards`（3D6 弃骰前双 1 / 原和 13 不可反制 / 结清后独立反噬，反噬接入统一伤害调度）。
- **核心角色与地形规则**：
  - `Champion`（**5D-1 顺手修错**：`v12` 补齐导出原文中 `BEAST` 单位队长对 `Companion` 武器也加 `+1 Attacks` 的例外，分火/实掷/预测共用）；
  - `Standard Bearer`、`Musician`、`Cover`、`Obscuring`（后两者接入活体地形动态几何投影）；
  - `Guarded Hero`（**5D-1/5D-2 顺手修错**：排除空置友方派系地形充当护卫）。

### D. `DEFER`（5 项 — 留待后续祭司 / 显化批次）

- `Indomitable Loreseekers`（召唤/驱散修正 + 按伤害来源判 4+ Ward + 显化起步例外）、`Bless Weapons`、`Filth-crust`、`Rabid-tough`、`Bile-torrent`（380 分军表无祭司，且含条件 Ward / 暴击特质覆盖 / 按模型数掷骰；新原语已为其中大部分铺好地基，留后续批次逐项审计）。

---

## 三、冻结的 2 项项目裁定（非 FAQ 逐字条文，代码与文档显式标注）

1. **一次移动同时穿过两座不同敌方 `Gnawhole`**：按每座地形独立来源分别掷 1D3（2+），各生成独立伤害池；同一次移动多枚模型穿过同一座洞只触发一次。
2. **跨能力与延迟触发结算顺序**：能力本体效果优先（如 Retreat 自伤 / Power Through 目标伤害），再结算过境触发的 `Volatile Ground` 延迟伤害；同能力内按 §18 主动方先处理己方池、各指挥官按 `pool_id` 选自己单位的池，多延迟触发按 §30 排序。

---

## 四、5D-1 / 5D-2 分片交付契约与验收计划

| 切片 | 核心交付与触及文件 | 独立审计验收门槛（0 付费 DeepSeek 调用） | 预计额度 |
|---|---|---|---|
| **5D-1**<br>规则原语 + 伤害调度 + 重构 + 两项战团 | `model.py`, `replay.py`, `season_v10.py`, `judge.py`, 新增原语与伤害调度模块，`magic.py`, `warscroll_v11.py`, `engine.py`, `advanced_v9.py`, `combat_v8.py`, `squadplay.py`, `attack_math.py`, `live.py`, `tactics.py`, `prompt.py` | • 递归冻结 `v10`/`v11` 哈希投影 + 4 份历史金样本<br>• 9 项 `REFACTOR_IN_5D` + `Champion`/`Guarded Hero` 修正<br>• `Claw-picked` 与 `Synchronised Strikes` 实战/预测/边界全测（含原红表不生效、合成锚点、双锚点半覆盖失败、`Companion` 排除）<br>• 注入双池定向覆盖 5 类移动恢复、人工拔模、Pile-in 不误关 Fight、Shards 延迟反噬<br>• 新增 ~24–32 单测 + 全量回归 + **36 份 `v1–v11` 回放全通过** | ~25–30%<br>（余 ~51–56%） |
| **5D-2**<br>派系地形 + Gnawhole + 替换单位 + TTS | `new_recruit.py`, `demo.py`, `battle.py`, `geometry.py`, `formation.py`, `formation_solver.py`, `attack_v8.py`, `move_preview.py`, `match_cli.py`, 派系地形与替换模块，`render.py`, `i18n.py`, `tts/scene.py`, `tts/playback.py` | • 活体动态地形投影（销毁即无掩体/无阻挡/无过境）+ 快照键几何缓存 + 静态地形动作封堵<br>• `Volatile Ground`（步行/飞行/擦边/双洞/全 5 类移动碰撞）+ `tactics.transit_hazards`<br>• `Tunnels`、`Vermintide`（`Clanrats` + `Jezzails` 替换与谱系重绑 + 替换后再全灭）、`Splinters`（1→2→3 洞 + 销毁再生）、合成 `Stormreach Portal`（`Impassable+Cover` + 单锚全桌传送）<br>• 60 模固定种子 5 轮 `v12` 验收局 + 2D 态势图 + 协议 2 TCP 环回（销毁移除/墓地槽/重连/去重，`arena.lua`/`hud.xml` 零改动）+ 120 模容量检查<br>• 新增 ~30–42 单测 + 全量回归 + **36+1 份 `v1–v12` 回放全通过** | ~25–35%<br>（余 ~16–30%，触 `<10%` 即停） |

> [!IMPORTANT]
> 请确认以上 **全量重构清单、2 项项目裁定、纳入 `Splinters of the Vermindoom` 以及 5D-1 / 5D-2 分片方案**；确认后我将立刻按总指挥模式启动 **5D-1 开发 → 独立全量审计 →（检查额度 ≥ 10%）→ 5D-2 开发 → 独立全量审计**。
