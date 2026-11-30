# 战锤推演引擎全局演进路线图（Global Roadmap）

- **维护角色**：PM / Architect（跨线排期与契约统筹）
- **更新日期**：2026-11-30
- **代码基线**：`v13` + BrainAgent B1–B3b + **H1–H2**（提交 `29136718`；离线单测 `431/431`、历史回放 `48/48`、Phase 4 8 残局 `8/8`、B3b 实网回放 `8/8`、5×2000 分双审计 `0 findings`，详见 [当前工程基线](00-project-status.md)）
- **关联入口**：[项目总索引](INDEX.md) · [工程手册与主线台账](specs/engineering_playbook.md#main-ledger) · [Phase 6 总架构](specs/phase6_architecture.md) · [BrainAgent PRD](specs/BrainAgent-PRD与架构设计.md) · [Tool-First 新路线规格 (H1–H3)](specs/brain_harness_tool_first_spec.md)

---

## 1. 三线并行总览

本项目按三条正交主线演进，均共享同一权威规则内核（`arena/engine.py`、`arena/battle.py`、`arena/replay.py`），互不破坏既有 `v1–v13` 回放契约：

```mermaid
flowchart LR
    BASE["已验收基线: v13 Aqshy\n339 单测 · 48 回放 · 5×2000pt 0-Bug"]

    subgraph E["主线 A · 引擎规则线 (Phase 6)"]
        E1["6A-1a: v14 目录/补丁/回放冻结 + 移动优化\n(🧊 已冻结，待授权)"]
        E2["6A-1b: debug explain/sandbox + 独立审计器\n(🧊 已冻结，依赖 6A-1a)"]
        E3["6A-2a/2b/2c: 通用原语 + 3 项异族早反证"]
        E4["6A-M: 补齐余 7 张 Aqshy 战局 (12/12)"]
        E5["6B/6C: 雷铸 63 + 斯卡文 43 双试点"]
        E6["6D→6F: 公共显化/RoR → 余 23 族 → 跨阵营压测"]
        E1 --> E2 --> E3 --> E4 --> E5 --> E6
    end

    subgraph B["主线 B · BrainAgent 智能线 (B1–B3b → Tool-First H1–H3)"]
        B1["B1: 离线估值旁表 + 候选采样 + V(s)\n(✅ 已验收 · e4802f9)"]
        B2["B2a ✅ (d24d5d5) → B2b ✅ (5a23d56)\n8/8 残局 · 12/12 五轮零非法"]
        B3["B3a ✅ (fa4532a) → B3b ✅ (f711b5b)\n真实 Flash 联调 + 8/8 实盘复原"]
        H1["H1: 无状态会话协议 arena session\n(✅ 已验收 · 89d38d0)"]
        H2["H2: 6 类冠军级测算/落位工具\n(✅ 已验收 · 29136718)"]
        H3["H3: 极薄 MCP Server + 三端 SKILL.md\n(🧊 已冻结开工 · 0 付费 API)"]
        S2["阶段二: 极薄专用对局调度壳\n(复用 llm.py + H1/H2 工具)"]
        B1 --> B2 --> B3 --> H1 --> H2 --> H3 --> S2
    end

    subgraph T["主线 C · TTS 表现线 (⏸️ 暂缓)"]
        T0["既有基线: 协议 2 增量 / 中文 HUD / 33&120 模实机\n(仅保回归，arena.lua & hud.xml 冻结)"]
        T1["重启后专项: 补 20 条 v13 Aqshy 字幕\n+ M2 五轮实机 + BrainAgent 观战解说"]
        T0 -.->|"待用户恢复授权"| T1
    end

    BASE --> E1
    BASE --> B1
    BASE --> T0
    E1 -.->|"可选交接: v14 原生点数 & 移动菜单优化"| B2
    S2 -.->|"解说与回放协议对接"| T1
```

---

## 2. 三条主线现状与里程碑矩阵

### 主线 A · 引擎规则与数据底座线（当前最高优先级中间层）

> 权威规格：[Phase 6 总架构](specs/phase6_architecture.md) · [主线台账](specs/engineering_playbook.md#main-ledger)

| 阶段 | 状态 | 核心范围 | 依赖与放行红线 |
| --- | --- | --- | --- |
| **Phase 1–5E（`v1–v13`）** | ✅ 已验收 | 2.5D 多模移动排阵、AoS4 核心战斗/魔法/反应/分火/预备队、强类型原语、派系地形、Aqshy 5 图 6 卡、5×2000 分审计修补 | `339/339` 单测、`48/48` 回放、`0 findings` |
| **Phase 6A-1a（`v14` 底座 + 移动优化）** | 🧊 规格已冻结，待用户授权 | `arena/catalog/` 自包含快照、有序 `RulesPatchOverlay`、双格式 `ResolvedRoster`、冻结 `v13` 哈希投影、只解析读接口、`engaged_units` AABB/局部缓存、`ScriptPlayer` 拒首项快速失败 | 保全 48 份旧回放、`v14` 脱目录无损复原、移动优化逐动作等价 + M5 基准加速 |
| **Phase 6A-1b（调试与独立审计）** | 🧊 规格已冻结，待前置与授权 | `arena debug explain/sandbox`（按需 trace sink）+ 真·独立 `arena audit-replay [--strict] [--bisect]` | 依赖 6A-1a 独立验收；5 场 2000 分 + v14 金样本全绿 + 篡改负例自证 |
| **Phase 6A-2a / 2b / 2c** | 📋 路线已排定，待细化冻结 | 动态战损档位、随机 Move、武器直出致命伤、4 类有限反应续接帧、延迟队列、骰池/Token、复合几何与承载 + 3 项异族早反证 | 依赖 6A-1a；引擎零单位名硬编码，每片独立反证与回归 |
| **Phase 6A-M** | 📋 路线已排定，待细化冻结 | 补齐 GHB 2026–27 剩余 7 张官方战局至 12/12 | 按共享 Twist 分组验收，零污染既有 5 图与旧回放 |
| **Phase 6B / 6C / 6D–6F** | 📋 路线已排定，待按批授权 | 雷铸 63 战卷（4 批）→ 斯卡文 43 战卷（3 批）→ 公共显化/RoR 与三异族终审 → 余 23 族 → 跨阵营矩阵压测 | 每族 5 道认证门禁 + 3 场 2000 分 `audit-replay 0 findings` |

---

### 主线 B · BrainAgent 智能选手线

> 权威规格：[Tool-First 新路线规格 v1.1 (H1–H3)](specs/brain_harness_tool_first_spec.md) · [BrainAgent 原 PRD v1.9](specs/BrainAgent-PRD与架构设计.md) · [技术评估](handoffs/brain-agent-eval.md) · [B1](handoffs/brain-b1-acceptance.md) · [B2a](handoffs/brain-b2a-acceptance.md) · [B2b](handoffs/brain-b2b-acceptance.md) · [B3a](handoffs/brain-b3a-acceptance.md) · [B3b](handoffs/brain-b3b-acceptance.md)

| 阶段 | 状态 | 核心范围 | 依赖与放行红线 |
| --- | --- | --- | --- |
| **v1 `ai` / v2 `tool-ai`** | ✅ 历史基线 | 单轮盲选 + 3 轮只读战术工具（Phase 4 残局 8/8；B3b 实测暴露旧 `tool_agent.py:208` 空消息超时 `IndexError`） | 作为后续对照臂保留独立路径 |
| **B1 · 离线工具与评估底座** | ✅ **已验收（0 返工，`e4802f9`）** | 外置兵力估值旁表（不改 `Unit` 模型）、权威校验移动/攻防候选、薄版 v13 评分 $V(s)$ 与独立探针 `python -m arena.brain.probe` | **0 付费 API**；355/355 单测、48/48 回放不变；移动 23/23 & 攻击 7/7 合法、7/7 有解覆盖、全分母偏移均值 0.014″；10/10 缓存负例；33 模热评 P95 0.340 ms（105/153 模单列诊断） |
| **B2a · 38 窗纯引擎基线** | ✅ **已验收（0 返工，`d24d5d5`）** | 插件式 `pure-search` 选手 + 全 38 选手窗确定性基线、2 裁判窗阻断、多模实盘采样与三图 6 局配对 | **0 付费 API**；367/367 单测、48/48 回放不变；6/6 五轮零非法/兜底/崩溃，4W-2L (+5.33 VP vs `script`) |
| **B2b · 有界束搜索** | ✅ **已验收（0 返工，`5a23d56`）** | `search.py` 有界束搜索（深 1–2 / 宽 3）、冲锋双分支、交替近战 3-ply Minimax、统一 `SearchBudget` 透传、Phase 4 8 残局 | **0 付费 API**；377/377 单测、48/48 回放不变；**Phase 4 8 残局 8/8 满分**；12/12 局零非法/兜底/崩溃（对 `script` 5W-1L +20.50 VP） |
| **B3a · L2 离线契约与硬预算** | ✅ **已验收（0 返工，`fa4532a`）** | `intents.py`、`llm.py`（`BrainBudget` 原子最坏预授权）、`operational.py`、CLI 扩展与 `brain_trace.jsonl` | **0 付费 API**；390/390 单测、48/48 回放不变；`llm.py` 冻结留作阶段二直用，`operational.py` 暂停迭代 |
| **B3b · 真实 Flash 阶梯实测** | ✅ **已验收（0 返工，`f711b5b`）** | 真实 DeepSeek V4.1 Flash 三阶协议对照（文本/Thinking/PNG）+ 截断/Schema 重试修补 + 官方 v13 配对五轮摸底实测 | 397/397 离线单测、48/48 历史回放 + 8/8 实盘回放复原；Brain 侧 0 非法/0 崩溃/0 兜底；对 `tool-ai` 完赛 2/2 胜 (+29.5 VP)，对 B2b 4W-2L（单局峰时仅 \$0.008–\$0.011），归档 29 条协同证据 |
| **H1 · 无状态持久化会话协议** | ✅ **已验收（0 返工，`89d38d0`）** | `arena/brain/session.py` + `arena session {start,state,tool,commit}` + 私有 PRNG/WAL 崩溃恢复 + 窗口所有者停靠状态机 + `probe.py` 48 回放白名单保护 | **0 付费 API**；415/415 单测 & 48/48 回放无损；五轮 v13 CLI 完赛且 `restore()` 一致；0 `seed`/RNG 泄露（见 [H1 验收](handoffs/brain-h1-acceptance.md)） |
| **H2 · 6 类冠军级测算与落位工具** | ✅ **已验收（0 返工，`29136718`）** | `arena/brain/tools.py`（`intel_brief` / `evaluate_strike` / `design_screen` / `design_hold_or_stage` / `simulate_double_turn_risk` / `evaluate_micro_and_cp`） | **0 付费 API**；431/431 单测 & 48/48 回放无损；33 模与 105 模计算 P95 全过门槛；7″ 冲锋/屏护/双连动冲突与减损反证全绿（见 [H2 验收](handoffs/brain-h2-acceptance.md)） |
| **H3 · 极薄 MCP 壳 + 三端战术 Skill** | 🧊 **已冻结开工（已获用户授权）** | `arena/brain/mcp_server.py`（stdlib stdio JSON-RPC 2.0，8 工具）+ `.agents/skills/warhammer-commander/{SKILL.md,scripts/arena_cli.sh}` | **0 付费 API**；MCP 全量环回通过 + 五轮 v13 端到端实打验证 + Antigravity / Codex / dsh 三端挂载清单 |
| **阶段二 · 极薄专用调度壳 & 联赛（原 B4/B5 升级）** | 📋 待第一阶段棋力验证后立项 | 复用 H1/H2 工具 + B3a `llm.py` 硬预算，补 300–500 行快慢双脑调度壳、快照刷新与正式联赛 | 不重写引擎或工具层；直连 `live.Player` / TTS 观战 |

---

### 主线 C · TTS 表现与观战线（当前暂缓）

> 历史交接：[TTS 交接](history/阶段性开发指导.md#tts-handoff) · [工程基线](00-project-status.md#已知未决事项)

| 阶段 | 状态 | 核心范围 | 说明与边界 |
| --- | --- | --- | --- |
| **3C3 已验收基线** | ✅ 维护态 | 协议 2 增量同步、墓地托盘（含替换谱系预留槽）、中文 HUD 与暂停/单步/调速控件；33 模五轮与 120 模实机播通；M2 开局 138 物件校准 | 当前阶段仅保 `tests/test_tts.py` 回归不坏；**严禁触碰 `arena/tts/arena.lua` 与 `hud.xml`** |
| **TTS 表现重启专项** | ⏸️ 暂缓，待用户恢复授权 | 1. 补齐 `playback.cues()` 缺失的 **20 种 v13 Aqshy 事件中文字幕**；<br>2. M2 等 2000 分对局完整五轮实机播放验证；<br>3. BrainAgent 思考态 `Presenter.notice()`、公开解说/嘲讽与协议 2 实机观战联调；<br>4. 后续视觉表现与真人面板优化 | 严格区分“TCP 环回通过”与“本机真实 TTS GUI 实机通过”两类证据 |

---

## 3. 跨线依赖与解耦原则

1. **B1 与 Phase 6A-1a 零强耦合**：B1 采用**外置兵力估值旁表**而非修改 `Unit` 模型，完全绕开 `v13` 哈希投影脆性（见 [brain-agent-eval.md](handoffs/brain-agent-eval.md#点数兵力估值和回放)），因此 B1 可独立离线推进，不阻塞也不强依赖 6A-1a。
2. **B2b / B4 大桌性能与 6A-1a 协作点**：实测 M5（153 模）单次完整移动菜单需 8.4–8.6 秒、小桌（33 模）需 376 ms。在 6A-1a 交付 `engaged_units` AABB 宽相与局部查询缓存（或后续冻结有界菜单接口）之前，BrainAgent 的 `350 ms` 搜索预算**不包含完整菜单构造时间**，且大桌性能单列诊断。
3. **v14 目录接入节奏**：BrainAgent 首验锚定 `v13`；待 6A-1a 验收并交付 `ResolvedRoster` 与 `CatalogSnapshot` 后，BrainAgent 估值旁表可直接消费 v14 目录原生审核点数，避免重复造轮子。
4. **三条全局硬治理门禁**：
   - **零付费 DeepSeek 默认纪律**：在用户对具体试验切片（如 B3b/B4/B5）给出明确授权前，所有开发、测试与验收保持 **0 次付费 API 调用**；获准付费实测时完整记账已确认与未确认费用。
   - **回放与默认 CLI 向后冻结**：任意主线改动不得破坏既有 `v1–v13` 48 份回放原件/摘要/终局；`arena match` 默认 `--rules 9`、`abilities compile` 默认 `--rules 10`、`preflight` 默认 `v13`、`--brain-profile` 默认 `pure-search` 保持不变。
   - **每完成一个 Phase 必查 Codex 额度与自动定时续跑（严格执行）**：
     1. 每完成一个 Phase（如 B1 / B2a / B2b / B3a / B3b）的独立验收后，开工下一 Phase 前**必须**执行 `codex_cmd.py status --thread <THREAD_ID>` 检查 `primary_remaining_percent`（5 小时剩余额度）与 `secondary_remaining_percent`（周剩余额度）；
     2. 若 **5 小时剩余额度 `<= 10%`** 且 **周剩余额度 `>= 2%`**：**立即触发停止红线，严禁继续派发 Codex 开发或请求重置**；读取 `primary_resets_at`（5 小时窗口重置时间戳），计算 `DurationSeconds = max(60, primary_resets_at - now + 90)` 设定一次性定时唤醒闹钟，待额度重置后自动唤醒并继续开工下一 Phase；
     3. 当且仅当 **周剩余额度 `< 2%`** 时，按 [工程手册 §一](specs/engineering_playbook.md#working-rules) 执行周额度重置流程。

---

## 4. 决策状态清单

1. **BrainAgent 路线升级为 Tool-First（H1–H3 已获用户授权开工）**：B1–B3b 全部 5 切片已 0 返工验收结项；原 B4（重型自研 L1/Monitor）升级为 [Tool-First 新路线规格 v1.1](specs/brain_harness_tool_first_spec.md)（第一阶段 **H1 → H2 → H3** 纯本地 0 付费 API，支持 Antigravity / Codex / dsh 三端挂载；第二阶段再基于同一工具层与 B3a `llm.py` 补极薄专用调度壳）。已完成与代码端 5 个关键工程点的只读对齐，**H1 现已冻结开工**，并将按“单切片独立验收 → 查 Codex 额度 → 冻结下一切片”节奏推进 H1–H3。
2. **Phase 6A-1a（`v14` 目录与移动优化）**：规格已冻结，保持暂停，待 Tool-First H1–H3 完成后由用户决定重启时机。
3. **TTS 表现线重启时机（继续暂缓 ⏸️）**：待 Phase 6A-1 / BrainAgent 阶段二完成后统一开启表现专项。
