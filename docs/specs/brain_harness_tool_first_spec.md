# BrainAgent 新路线规格与开工单：工具优先（CLI / MCP）+ 现成 Harness → 极薄对局调度壳

- **文档状态**：**v1.1（已完成代码端只读技术对齐）** — **切片 H1 `Frozen（已对齐可开工）`** · 切片 H2 / H3 `已对齐，待前一切片独立验收并查额度后逐片冻结`
- **更新日期**：2026-11-30
- **代码基线**：`v13` + BrainAgent B1–B3b 已验收基线（Commit `25313e0`，397/397 单测、48/48 历史回放 + 8/8 实网回放无损复原）
- **关联文档**：[全局路线图](../roadmap.md) · [当前工程基线](../00-project-status.md) · [BrainAgent 原 PRD](BrainAgent-PRD与架构设计.md)

---

## 1. 路线切换结论与背景

### 1.1 为什么切换路线
在 B1–B3b 全部验收结项后，项目正处于 **Phase B4（L1 战略层）** 的分叉口。复盘 B3a/B3b 实盘架构可见两个核心规律：
1. **单轮无工具参谋 + 软偏置（B3a 模式）无法发挥强模型的真正智力**：高水平战锤决策（如“先算 VP 与双连动风险 → 用工具测算发现 7″ 冲锋只有 58.33% 太赌 → 推翻初稿改派 100 分炮灰贴 3.1″ 卡位、后排留 4″ 防涌入 → 留 2~3 CP 给对手回合”）本质上是**多轮 Think → Calculate → Revise 循环 + 硬约束执行**，单轮盲拍和小数软偏置无法自然涌现这种阳谋。
2. **不要在前期从零重写复杂的自研 Agent 编排框架**：强规则、重几何游戏的核心壁垒永远是 **「权威对局状态接口 + 确定性测算/落位工具」**。现成 Harness（Antigravity / Codex / dsh 等）已经白送了多轮 Tool Calling、错误自愈、战术 `SKILL.md` 注入与完整日志追踪。

### 1.2 两步走总体战略（零沉没成本）
- **第一阶段（当前立即开工 · 工具优先 + 现成 Harness，H1–H3）**：把对局平台读写接口与 6 类确定性测算/落位工具做成**无状态、精简 JSON 输出的 CLI（并在 H3 包一层极薄 stdlib MCP Server）**，挂载仓库统一战术 `.agents/skills/warhammer-commander/SKILL.md` 直接接入 Antigravity / Codex / dsh 上桌实打，快速验证工具集完备度与真实棋力上限。
- **第二阶段（第一阶段验证棋力后立项 · 极薄专用对局调度壳）**：不重写工具层，只在第一阶段同一套工具外包 300–500 行专用循环，解决通用 Coding Harness 对战真人的 4 个水土不服问题：
  1. **单步慢（40–60s）** → 快慢双脑分层（慢脑每回合初 1 次定计划，快脑/纯算法 1–3s 执行与反制）；
  2. **上下文爆炸与旧坐标幻觉** → 按阶段刷新干净快照上下文（只留最新棋盘快照 + 当前回合战略备忘录 + 合法工具，丢弃旧回合历史）；
  3. **高频反制窗口别扭** → 事件驱动自动监听闭环（对接 `live.run_match` / TTS 事件流）；
  4. **成本与预算管控** → 直接启用 B3a 已验收的 `arena/brain/llm.py`（`BrainBudget` 硬预算 + Thinking 适配）。

---

## 2. 现有仓库资产复用与冻结清单

本路线**100% 复用**现有引擎与 B1/B2 核心资产，**不删除任何已验收代码**，严守既有 397 项单测与 48 份历史回放基线：

| 资产分类 | 涉及文件 | 处置策略 | 在新路线中的定位 |
| --- | --- | --- | --- |
| **权威规则与回放/TTS 底座** | `arena/{model,engine,battle,live,replay,geometry,formation_solver,move_preview,attack_math,combat_v8,advanced_v9,season_v10,warscroll_v11,primitives_v12,terrain_v12,rules_v13,aqshy*,obscuring}.py`、`arena/tts/*`（`arena.lua` / `hud.xml` 严禁触碰）、`arena/{render,visuals,i18n}.py` | **100% 复用，零改动** | 唯一权威规则裁决、物理排阵、回放与观战底座 |
| **B1 确定性知识/采样/评估与探针** | [knowledge.py](../../arena/brain/knowledge.py)、[candidates.py](../../arena/brain/candidates.py)、[evaluator.py](../../arena/brain/evaluator.py)、[probe.py](../../arena/brain/probe.py)、[tactics.py](../../arena/tactics.py) | **复用并受控扩展**（H1 仅放行 `probe.py` 48 回放白名单保护；H2 必要时扩展 `candidates.py` 屏护走廊采样） | 直接作为 Harness 调用的战前情报、几何采样与概率评估内核 |
| **B2a/B2b 路由与局部微操搜索** | [compiler.py](../../arena/brain/compiler.py)、[search.py](../../arena/brain/search.py) | **100% 复用（两用）** | ① 拆分 `minimax`/`charge`/`rally`/`reaction`/`retreat` 暴露为测算工具；② 在会话接口中自动秒过 `forced` 与 `--auto-micro` 白名单机械窗；③ `pure-search` 作为零成本陪练沙包 |
| **B3a 自研 LLM 客户端与硬预算** | [llm.py](../../arena/brain/llm.py) | **暂时冻结，阶段二直用** | 阶段一走现成 Harness 暂不调用；阶段二做薄调度壳时直接复用其 `BrainBudget`、Thinking 参数与熔断机制 |
| **B3a 阶段软偏置参谋** | [operational.py](../../arena/brain/operational.py)、[intents.py](../../arena/brain/intents.py)、[player.py](../../arena/brain/player.py)（`fast`/`competitive`） | **暂时搁置（停止迭代）** | 不再继续向旧版单轮 L2 软偏置投入精力；保留代码与现有测试通过 |
| **早期基线 AI** | [agent.py](../../arena/agent.py)、[tool_agent.py](../../arena/tool_agent.py) | **永久冻结只读** | 仅作历史回归与对照对手 |

---

## 3. 第一阶段冻结技术设计（H1 → H2 → H3，全本地 0 付费 DeepSeek API）

以下规格已与代码端（Tech Lead）基于 `HEAD = 25313e0` 完成逐项源码只读对齐，吸收了 PRNG 崩溃恢复、窗口所有者停靠、多草案足迹碰撞、屏护无解判别、冲锋词条折叠与 48 回放白名单保护等全部工程修正。

---

### 切片 H1：`Frozen（已对齐可开工）` — 无状态持久化对局会话协议（`arena/brain/session.py` + `arena session`）

#### 3.1.1 会话目录结构与原子/崩溃恢复契约（如 `output/sessions/<session_id>/`）
1. **`replay.jsonl`**（唯一权威对局状态源）：
   - 开局复用原生 `MatchplayBattleHeader(initial=..., config_sha256=config_digest(...))` 与 `append_record(..., revision=13)`，严格保持 100% 原生兼容 `arena.replay.restore()`；严禁靠偷跑整局 `match` 初始化。
   - 显式支持 `--battlepack`（如 `aqshy-2026-27`）、`--battleplan-id`、`--red-roster`、`--blue-roster`、`--ability-pack`、`--choose-casualties`（默认关闭，验收拔模窗时显式开启），保留军表/能力包校验与摘要绑定。
2. **`session.json`**（严格白名单公开元数据）：
   - 仅记录：`session_id`、`rules_revision`、`battlepack`、`battleplan_id`、`seat`、`opponent_kind`、`auto_advance_default`、`auto_micro`、`choose_casualties`、`roster_paths`、`ability_pack_path`、当前 `window_id`、`state_version`、`status`。
   - **零泄露硬红线**：严禁包含 `seed`、PRNG 内部状态、私有账本路径或试投骰流。
3. **私有 PRNG 状态与两阶段崩溃恢复（`.engine_rng.json` + `.engine_wal.json` + `.session.lock`）**：
   - `.session.lock`：独立持久锁文件（`fcntl.flock`，永不被原子替换覆盖），串行协调所有写入、提案回写、提交与崩溃恢复。
   - `.engine_rng.json`（`0600` 权限，独立于 `session.json`）：以版本化 JSON 保存 `Engine._rng.getstate()`（加载后严格校验结构并 `setstate()`），并绑定 `(replay_byte_offset, event_count, last_commit_sha256)`。正式会话省略 `--seed` 时由引擎内部随机生成种子；显式 `--seed N` 仅用于受控测试与同指令流复现。
   - **两阶段提交与恢复**：在 `Engine.submit()` 持久化回调内，先耐久写入 `.engine_wal.json`（含 `rng_after`、`prev_offset`、`record_sha256`、`request_id`）并 `fsync` → 追加原生 `Commit` 到 `replay.jsonl` 并 `fsync` → 原子更新 `.engine_rng.json` → 清理 WAL。重启时若存在 WAL：完整尾记录匹配摘要则补齐 `.engine_rng.json`；撕裂尾部则截断回 `prev_offset`；遇到中段损坏或摘要不符立即停止并返回 `status: "recovery_required"`。
   - **隔离口径说明**：在同 UID 本机运行 Coding Harness 时，隐藏文件 + `0600` 权限减少误读并辅以 `SKILL.md` 禁读规则；H1 强制验收 **0 `seed`/RNG/私有路径/试投骰流泄露到 `session.json` 或任意 CLI/MCP 响应**，以及正常提交、非法提交、两类崩溃注入点恢复、固定指令序列跨进程与连续运行逐事件等价。
4. **`proposals.json`（含当前窗口菜单绑定与幂等请求表）**：
   - 严格绑定 `(session_id, side, window_id, state_version)`；窗口一推进旧提案即失效。
   - 保存当前窗口权威菜单的稳定编号动作映射（确保 `--option N` 复用同一窗口保存的动作，避免重建菜单生成新 UUID 导致漂移），并支持可选 `--request-id` 跨进程幂等防重复提交。
   - 同目录临时文件写入 + `os.replace` 原子替换；工具可在锁外计算，回写前必须重取 `.session.lock` 并复核 `(session_id, side, window_id, state_version)`；`commit` 提交前必须经权威引擎复验。
5. **`latest.png`**（按需通过 `--render-png` 复用 `arena/render.py` 生成）。

#### 3.1.2 精确自动推进与停靠状态机（基于 `BattleState.window_id` / `decision_kind` / `choose_actions(engine).side` / `route_window(decision)`）
按优先级从高到低判定：

| 优先级 | 条件 | 冻结行为与返回 `status` |
| --- | --- | --- |
| 1 | `state.phase == "complete"` | 停止，返回 `status: "complete"`，菜单为空，附终局 `vp`、`primary_vp`、`tactic_vp`、`glorious_victory` 与 `recent_events`。 |
| 2 | `decision_kind in {"ruling", "magic_judge"}` | 停止，返回 `status: "referee_required"`（附 `window_id`、`state_version`、`decision_kind`、`reason`）；普通席位无裁判提交权。 |
| 3 | 未开启 `--auto-advance` | `state` 严格只读不推进；`commit` 仅提交 1 个动作后立即返回新窗口状态（通常为 `awaiting_action`）。 |
| 4 | 确认属于真 `forced` 窗 | 开启 `--auto-advance` 时可跨双方推进；必须核验动作确实唯一且**不属于允许自由落位的单菜单项移动窗**，否则仍停靠。 |
| 5 | `--opponent manual` | 即使开启 `--auto-advance` / `--auto-micro`，也**仅推进 `forced` 窗**；任一方所有非强制窗一律停靠（`status: "awaiting_action"`），供双 Harness 或人机协同轮流提交（`commit` 支持可选 `--seat red|blue` 校验当前行动席位）。 |
| 6 | 己方机械窗（`Decision.side == seat` 且开启 `--auto-micro`） | **仅允许**自动代走：`allocate_damage`、`select_damage_pool`、以及 `rally_spend` 中的普通 `spend_rally`；一旦菜单出现 `cache_emberstone` 或未知选项立即停靠交回主帅。 |
| 7 | 其余己方策略/反制窗（`Decision.side == seat`） | **一律停靠**，返回 `status: "awaiting_action"`（包含 `reaction`、全部 5 个 `*_opponent`、`fight_through_the_pain`、`magic_counter`、`redeploy_place` 等，绝不越权花掉预留 CP 或 Rage 骰）。 |
| 8 | 对手窗（`Decision.side != seat`，`opponent in {"pure-search", "script"}`） | 逐窗调用 `BrainPlayer(profile="pure-search")` 或 `ScriptPlayer` 的 `choose` 并经权威提交（不直接调用 `live.play_window()`，防止无上限重试）；强制配置单批最大步数与墙钟上限，遇到 `unsupported`/空菜单/异常立即停靠并返回结构化原因；每步后重新判定所有者。 |

#### 3.1.3 4 个无状态 CLI 子命令（`arena/__main__.py` 新增 `session` 兄弟子命令，严守 `match` / `abilities` / `preflight` 原有默认值）
所有输出均为严格 JSON 到 `stdout`（诊断日志仅走 `stderr`）：
1. **`arena session start`**:
   - 参数：`--dir <DIR> [--rules 13] [--battlepack <PACK>] --battleplan-id <ID> --seat red|blue --opponent pure-search|script|manual --red-roster <PATH> --blue-roster <PATH> [--ability-pack <PATH>] [--seed N] [--auto-micro] [--choose-casualties] [--no-auto-advance]`
   - 行为：写入原生 v13 `replay.jsonl` 头、白名单 `session.json` 与私有 `.engine_rng.json`；默认推进至首个停靠窗口并返回状态 JSON。
2. **`arena session state <DIR> [--render-png] [--auto-advance | --no-auto-advance]`**:
   - 返回精简白名单 JSON：`status`、`session_id`、`seat`、`active_side`、`decision_side`、`window_id`、`state_version`、`battle_round`、`turn`、`phase`、`decision_kind`、`vp`、`primary_vp`、`tactic_vp`、`cp`、`underdog`、`tactics_status`、`units`、`objectives`、`legal_actions`（带稳定 `option`、`action_type`、`label`）、`movable_units`、`recent_events`、`png_path`（可选）。
3. **`arena session tool <DIR> <TOOL_NAME> --args '<JSON>'`**:
   - H1 建立标准 CLI 路由、参数校验、只读快照加载与加锁提案落盘骨架（H1 可先内置最小连通性/未注册工具清晰报错，H2 挂入全部 6 个战术工具）。
4. **`arena session commit <DIR> --window-id <WID> (--option N | --proposal-id <PID>) [--seat red|blue] [--request-id <RID>] [--commentary "..."] [--taunt "..."] [--auto-advance | --no-auto-advance]`**:
   - 强校验 `window_id`、当前行动席位、`--request-id` 幂等性与提案/菜单有效性；通过权威 `Engine.submit()` 经两阶段 WAL 持久化，清空旧 `proposals.json`；若开启 `--auto-advance` 则推进至下一停靠窗并直接返回最新 `state` JSON。

#### 3.1.4 H1 允许改动边界与硬性 DoD
- **允许改动/新增文件**：
  - 新增 `arena/brain/session.py`、`tests/test_brain_session.py`；
  - 最小修改 `arena/__main__.py`（挂载 `session` 子命令分发）；
  - 最小修改 `arena/brain/probe.py`（当传入 `--replay-before` 时严格按其 48 条路径作白名单校验，发现模式亦排除 `output/sessions`，确保 48 份历史回放基线不受新会话干扰）。
- **严禁触碰**：`arena/{model,engine,battle,live,replay,season_v10,agent,tool_agent}.py`、`arena/tts/{arena.lua,hud.xml}`、任何历史回放原件。
- **H1 验收门禁（0 付费 DeepSeek API）**：
  1. 既有 **397 项单测 + 新增 `test_brain_session.py`** 100% 通过；`probe.py --replay-before output/brain_b1/replay-before.json` 保持 **48/48 PASS**；
  2. 通过 CLI 驱动完至少 1 场完整五轮 `v13` 对局（如 `into_the_fire`，`red` vs `pure-search`），生成 `replay.jsonl` 经 `arena.replay.restore()` 终局完全一致；
  3. 完整覆盖单元测试：过期 `window_id`、非法 `proposal_id`、越权席位、`--request-id` 幂等防重、对手回合触发己方反应窗必停、`--auto-micro` 白名单与 `cache_emberstone` 停靠、`--choose-casualties` 拔模窗、`--opponent manual` 双侧停靠、`ruling`/`magic_judge` 返回 `referee_required`、两类崩溃注入点 WAL 恢复与中段损坏返回 `recovery_required`、固定指令序列跨进程与连续运行逐事件一致、以及 `session.json`/全部输出 JSON **0 `seed`/RNG/私有路径/试投骰流泄露**。

---

### 切片 H2：`已对齐，待 H1 验收后冻结` — 6 类冠军级无状态测算与落位工具（`arena/brain/tools.py`）

所有工具严格满足：**纯确定性（0 LLM）**、**精简白名单 JSON**、**几何落位经权威引擎验证并落盘返回 `proposal_id`**。

| 工具名 | 底层复用 / 扩展 | 核心入参与契约修正 | 返回核心字段与边界声明 |
| --- | --- | --- | --- |
| **`intel_brief`** | 复用 `knowledge.MatchKnowledge` | `side`（可选） | 双方单位估值旁表、战术角色、全对位满编期望伤 Top-2、目标圈/地形摘要 |
| **`evaluate_strike`** | 复用 `attack_math` + `evaluator.damage_forecast` + `tactics` + `validate_charge`/`charge_move` | `unit_id`, `target_id`, `mode="auto"`, `after_move=true`, `move_proposal_id`（可选） | 区分 `estimated_after_move`（`probability_upper_bound`）与已见证落地（`witnessed_route_probability`）；冲锋接战分支在独立快照折叠 `Moved` + `ChargeFinished(succeeded=True)` 写入 `charged_units` 激活 v13 `Charge (+1 Damage)` 等词条（失败/纯射击分支不享此加成）；按时序拆分 `failed_charge_exposure` 与 `succeeded_charge_exposure`（严格校验 `Shoot in Combat` / 2 CP 反冲合法性）与期望净交换比 |
| **`design_screen`** | 扩展 `candidates.py` 屏护走廊采样 + `formation_solver` + `move_preview` | `screen_unit_id`, `block_enemy_id`, `protect_unit_id`, `min_back_gap=4.0`, `formation="spread"` | 先沿 `protect → enemy` 做几何走廊粗筛，并优先保底缓存 1 个权威合法候选再限时搜严格解（33 模合作预算 ~300 ms，剩余期限向下透传）；严格分离 `spacing_met`（`enemy_gap > 3.0″` 且 `back_gap >= min_back_gap`）与 `anti_pile_in_safe`（仅在排除敌方 3″ pile-in + 3″ 接战威胁包络时标 `true`）；无解或超时返回 `feasible: false`、`reason`（`corridor_infeasible` \| `no_verified_landing` \| `search_budget_exhausted`）及尽力降级合法 `proposal_id`（无合法解时为 `null`）与实际 `achieved_enemy_gap` / `achieved_back_gap` |
| **`design_hold_or_stage`** | 复用 `candidates.propose_moves` + `evaluator.tactical_cover` + `obscuring` | `unit_id`, `objective_id` / `behind_ally_id`, `min_gap=3.5`, `require_obscuring`, `require_guarded_hero`, `deny_9_inch` | Top-3 权威合法落位（每项含 `proposal_id`、控点 OC 变化、是否全遮蔽/护卫、被冲锋威胁、9″ 封锁覆盖） |
| **`simulate_double_turn_risk`** | 复用 `move_preview.project` + `occupied_models` + `season_v10.contests` + `evaluator` | `draft_proposal_ids`（最多 4 个同窗普通移动提案，每单位至多 1 个）, `cp_reserve` | 先做逐模平面足迹两两碰撞检测（`intersection.area > EPSILON`），若重叠返回 `conflicts`（含双方 `proposal_id`、单位/模型 ID、`min_planar_gap_inches`、`overlap_area`）且不输出无效组合风险分；无碰撞则对照原位与草案在固定“对手下轮先动”条件（单列是否构成真双连动）下，输出 `approximate: true`、`validation_mode: "landing_only"`、`caveats`（未结算穿行伤/反应链/完整对手走位）、`lost_objectives_delta`、Top-3 暴露单位、期望战损与合法单次 `All-out Defence` 减伤收益（区分失点数与 VP） |
| **`evaluate_micro_and_cp`** | 复用 `tactics` + `search.Planner.{rally,reaction,retreat,minimax}` | `kind: "combat_order" \| "reaction" \| "rally" \| "retreat" \| "split_attack"`, `unit_id` 等 | 近战交替激活顺序收益对比、All-out Attack/Defence 净增减伤、集结回血/复活期望、撤退 vs 原地收益、v9/v13 最优分火/暴击推荐与 `proposal_id` |

#### H2 性能分层门禁（计算耗时与 Python 启动/`restore()` 端到端耗时分项计量）
| 工具 | 33 模（双 380pt）计算 P95 硬门禁 | 60+ 模诊断目标（非阻断） |
| --- | ---: | ---: |
| `intel_brief` | ≤ 50 ms | 100–250 ms |
| `evaluate_strike` | ≤ 120 ms | 250–500 ms |
| `design_screen` | ≤ 350 ms | 500–900 ms |
| `design_hold_or_stage` | ≤ 350 ms | 500–900 ms |
| `simulate_double_turn_risk` | ≤ 180 ms | 300–600 ms |
| `evaluate_micro_and_cp` | ≤ 180 ms | 300–650 ms |

---

### 切片 H3：`已对齐，待 H2 验收后冻结` — 极薄 MCP Server + 三端统一战术 Skill

1. **纯 stdlib 极薄 MCP Server（`arena/brain/mcp_server.py`）**：
   - 采用换行分隔 UTF-8 JSON-RPC `2.0` over `stdio`（`stdout` 仅协议报文，诊断日志走 `stderr`），协议版本以 `2025-03-26` 为最小基线并按 `initialize` 协商；
   - 实现 `initialize`、`notifications/initialized`（通知不回包）、`ping`、`tools/list`、`tools/call`；
   - 暴露 8 个工具：`session_state`、`session_commit` + H2 全部 6 个测算工具（`session start` 保留宿主 CLI 权限）；工具返回值采用文本内容封装严格 JSON，区分 JSON-RPC 协议错误与工具业务 `isError: true`。
2. **三端共享战术 Skill 单一信源（`.agents/skills/warhammer-commander/`）**：
   - `.agents/skills/warhammer-commander/SKILL.md`（带标准 YAML frontmatter `name` + `description`）；
   - `.agents/skills/warhammer-commander/scripts/arena_cli.sh`（按脚本自身路径解析仓库根目录，使用绝对 `<repo>/.venv/bin/python`，固定 `PYTHONDONTWRITEBYTECODE=1`，参数原样转发）；
   - 固化冠军级 SOP（**含修正后的连续提交链路**）：
     - **Step 1（看分与风控）**：回合初调 `intel_brief` / 看 VP 与战术卡进度，识别对手下轮先手/双连动最危险的 2 个威胁；
     - **Step 2（算账与修正）**：拟定接战先调 `evaluate_strike`；成功率 `< 70%` 或交换比亏损且暴露主力时推翻原案，改调 `design_screen` 或 `design_hold_or_stage`；
     - **Step 3（CP 预算红线）**：默认保留 ≥ 1–2 CP 给对手回合防御/反冲锋，非必杀或关键保点禁止花光 CP；
     - **Step 4（沙盘联合校验 → 逐一提交并刷新窗口）**：先对多单位草案调用 `simulate_double_turn_risk` 验证无足迹碰撞且主力暴露可控；**提交第 1 步后，其余旧 `proposal_id` 立即随 `window_id` 推进作废**——必须读取返回的新 `state`（若触发反应或伤害池优先处理），再以剩余计划为提示在**新窗口**重新生成并提交下一支单位的合法提案；
     - **公平纪律**：严禁读取会话目录中 `.engine_*` 隐藏文件或篡改 `replay.jsonl`。

---

## 4. 三端 Harness（Antigravity / Codex / dsh）统一接入方案

采用**「一处仓库单一信源（CLI + Skill + MCP）→ 三端极薄挂载」**：

| Harness | 技能加载方式（SSOT：`.agents/skills/warhammer-commander/`） | 工具调用通道 | 接入说明 |
| --- | --- | --- | --- |
| **Antigravity** | **原生自动发现**工作区 `.agents/skills/warhammer-commander/SKILL.md` | **MCP 优先**（备选 CLI） | 在 `~/.gemini/config/mcp_config.json` 注册 `warhammer-arena`（`command: "<repo>/.venv/bin/python"`, `args: ["-m", "arena.brain.mcp_server"]`, `env: {"PYTHONDONTWRITEBYTECODE": "1"}`） |
| **Codex** | 软链接至 `~/.codex/skills/warhammer-commander` | **MCP 优先**（备选 CLI） | `codex mcp add warhammer-arena --env PYTHONDONTWRITEBYTECODE=1 -- <repo>/.venv/bin/python -m arena.brain.mcp_server` |
| **dsh（`~/.dsh/`）** | 软链接至 `~/.dsh/skills/warhammer-commander`（启用 `skill-filesystem` / `tool-skill`） | **CLI + `tool-bash`**（dsh 当前桌面配置未启用 MCP 插件） | 通过 `.agents/skills/warhammer-commander/scripts/arena_cli.sh` 无状态调用 `arena session ...`，天然契合 `compaction-tool-result-pruner` 与 `/compact` |

> [!NOTE]
> 三端真实客户端的自动发现、软链接跟随与 MCP 握手需在 H3 交付后于本机各端逐一实测签收，不以单端测试替代三端实机验证。

---

## 5. 第二阶段预留演进蓝图（待第一阶段验证棋力后立项）

当第一阶段通过现成 Harness 验证完**“工具够用、棋力能稳赢普通玩家与 B2b”**后，若需要面向真人玩家提供**低延迟、低成本、不串坐标的丝滑对局体验**，进入第二阶段——**不重写任何引擎或工具代码**，只在 H1/H2 外包一层约 300–500 行的专用调度壳（`arena/brain/loop.py`）：
1. **快照刷新上下文（Sliding Snapshot Context）**：每进入新回合/新阶段丢弃旧对话历史，仅喂入 `session state` 最新快照 + 1 份极简 `TurnDirective` 备忘录，彻底消灭长局旧坐标幻觉。
2. **快慢双脑分层**：慢脑每回合 1 次（复用 `llm.py` + `BrainBudget` + Thinking）循环调用 H2 工具输出硬约束 `TurnDirective`；快脑（1–3s/步）按指令执行绑定落位，高频反制与拔模走 B2b 或快模型秒回。
3. **事件监听闭环**：封装回 `arena.live.Player` 协议，无缝直连 `arena match --tts` 与真人同桌实时对弈。

---

## 6. 分切片验收门禁（DoD）与治理纪律

| 切片 | 状态 | 允许改动边界 | 硬性验收门禁（0 付费 DeepSeek API） |
| --- | --- | --- | --- |
| **H1 · 会话协议** | 🧊 **Frozen（可开工）** | 新增 `arena/brain/session.py`、`tests/test_brain_session.py`；最小修改 `arena/__main__.py`、`arena/brain/probe.py` | 1. 既有 **397 项单测 + 新增单测**全绿、`probe.py --replay-before` **48/48 PASS**；<br/>2. CLI 跑通完整五轮 `v13` 对局，`replay.jsonl` 经 `arena.replay.restore()` 终局完全一致；<br/>3. 过期 `window_id`、非法提案、幂等重放、反应窗必停、`--auto-micro` 白名单、`--opponent manual`、`referee_required`、WAL 两类崩溃恢复、跨进程逐事件等价与 **0 `seed`/RNG 泄露**全部测通。 |
| **H2 · 6 类测算工具** | 📋 待 H1 验收后冻结 | 新增 `arena/brain/tools.py`、`tests/test_brain_tools.py`；必要时扩展 `arena/brain/candidates.py` 并接线 `arena/brain/session.py` | 1. 6 工具在 `v13` 33 模与 60+ 模夹具单测全绿、满足 33 模计算 P95 硬门禁；<br/>2. **定向冠军战术反证用例**：构造“7″ 冲锋 58.33% 高暴露 + 炮灰前贴 >3″/后留 ≥4″ 屏护”局面，验证 `evaluate_strike` 正确量化冲锋词条与暴露风险、`design_screen` 产出合法 `proposal_id` 并通过权威提交、`simulate_double_turn_risk` 检验冲突碰撞并量化屏护前后战损下降；<br/>3. 拥挤棋盘无解/超时优雅降级不崩溃。 |
| **H3 · MCP 壳与战术 Skill** | 📋 待 H2 验收后冻结 | 新增 `arena/brain/mcp_server.py`、`.agents/skills/warhammer-commander/{SKILL.md,scripts/arena_cli.sh}`、`tests/test_brain_mcp.py` | 1. MCP `stdio` JSON-RPC 2.0 握手、`ping`、`tools/list`、`tools/call`（8 工具）与错误语义全量本地环回通过；<br/>2. 通过 MCP/CLI 驱动至少 1 场完整五轮 `v13` 端到端对局（0 非法、回放无损复原、含多步提交刷新验证）；<br/>3. 提供 Antigravity / Codex / dsh 三端开箱挂载命令与复验清单。 |

> [!IMPORTANT]
> **跨切片治理红线**：严格沿用 [全局路线图 §3](../roadmap.md) 的 **Codex 额度停止门禁**——每完成 H1 / H2 / H3 任一切片独立验收后、派发下一切片前必查 `codex_cmd.py status`；若 5 小时剩余额度 `<= 10%`（且周剩余 `>= 2%`），立即暂停派发并按 `primary_resets_at` 设定一次性定时唤醒，待 5 小时重置后自动续跑。
