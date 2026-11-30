# 战锤推演智能体（BrainAgent）PRD 与详细技术设计书

- **文档状态**：v1.9 — **Phase B1–B3b 全部 5 切片 `✅ 已验收（25313e0，0 返工）`**；**自 B4 起路线正式升级为 Tool-First（H1–H3 → 阶段二极薄调度壳），详见现行权威开工单 [brain_harness_tool_first_spec.md](brain_harness_tool_first_spec.md)**（`llm.py` 冻结留作阶段二直用，`operational.py` / `intents.py` 暂停迭代但保持现有测试通过）
- **适用代码基线**：`tabletop-arena` `v13`（Git 根提交 `85caef7` 起；支持 AoS4 规则修订版 `v8`–`v13`，离线 B1 首验锚定 `v13`，详见 [当前工程基线](../00-project-status.md)）
- **新增模块命名空间**：`arena/brain/`（B2a 起接入 CLI 选手标识 `--red brain` / `--blue brain`；B1 保持纯离线底座）
- **默认模型选型**：`deepseek-flash`（服务模型 `DeepSeek-V4.1-Flash-1017`，按层动态开关 `thinking`，支持图像），L1 可选配置切换 `deepseek-v4-pro`（纯文本，不支持图像）

---

<a id="brainagent-handoff"></a>

## 模块交接

- **目标与本轮范围。** BrainAgent 是选手策略线。本轮完成 PRD v1.1 与代码端评估报告的契约对齐，并准备 Phase B1 离线冻结开工单。B1 严格限定为赛前外置估值旁表、几何/攻防候选采样、薄版 v13 局面评分与离线探针报告；B2 的纯引擎选手接入与有界束搜索（B2a/B2b），以及 B3–B5 的 LLM 协同、战略层与联赛属于后续切片。
- **已定边界。** 项目当前优先维护规则中间层。BrainAgent 正式动作沿用同一权威规则引擎、校验与事件链，严禁修改核心裁决语义或偷看随机流；Python 推演脱离 TTS 运行，TTS 表现层专项保持暂停；付费 DeepSeek 调用实行逐片单独授权（B1/B2a/B2b/B3a 为 **0 次付费调用**；B3b 实测已获用户授权）。**跨切片 Codex 额度治理**：每完成一个 Phase 的独立验收后，派发下一 Phase 前必须核查 Codex 5 小时剩余额度；若 `<= 10%`（且周剩余 `>= 2%`）立即触发停止红线，读取 `primary_resets_at` 并设置 `max(60, primary_resets_at - now + 90)` 秒定时闹钟，待 5 小时额度重置后自动续跑，绝不滥用重置。参见 [全局路线图](../roadmap.md)、[工程手册](engineering_playbook.md#working-rules) 与 [ToolAgent 历史基线](../history/阶段性开发指导.md#toolagent-baseline)。
- **依赖和开工状态。** Phase 6A-1a 是 `v14` 目录与回放主线，BrainAgent 不在其交付门禁中。**Phase B1 已于 2026-11-30 完成交付（`e4802f9`）并通过 PM 独立全量验收（0 返工，见 [B1 验收结论](../handoffs/brain-b1-acceptance.md)）**；下一步候选切片为 **Phase B2a（纯引擎 38 窗基线）**，B2–B5 仍须逐片冻结并获用户明确授权。
- **验收状态。** 代码端已出具 [技术评估报告](../handoffs/brain-agent-eval.md) 与 [B1 工程回执](../feedback/brain_b1_feedback.md)，PM 已完成 B1 独立验收签字（355/355 单测、48/48 回放、23/23 移动与 7/7 攻击权威合法、7/7 有解覆盖、全分母偏移均值 0.014″、10/10 缓存负例、33 模热路径 P95 0.340 ms）。

### 代码端核实结果与本版吸收摘要

| 核查项 | 代码端实证结论（见 [brain-agent-eval.md](../handoffs/brain-agent-eval.md)） | v1.1 修订动作 |
| --- | --- | --- |
| **单位点数补丁与 v13 哈希** | 内存探针证实：给 `Unit` 增加 `points=None` 会使官方 v13 金样本 `config_sha256` 前缀从 `21bcd6fc03e7` 变为 `66cec19594cc`，破坏回放头校验。 | **废止**修改 `Unit` 模型方案；改为每场**外置兵力估值旁表**，绑定 `(rules_revision, source_digest, unit_id)` 并带核价来源。 |
| **决策窗口全量核对** | 正式五轮 v8–v13 实见 **38 个选手窗 + 2 个裁判窗**（`magic_judge` / `ruling`）；`end_turn_opponent` 复用 `end_turn` 由 `Decision.side` 区分；v1.0 草案漏了 6 个 v13 窗。 | 更新 §4.2 为完整的 **38+2 路由矩阵**，路由键升级为 `(rules_revision, decision_kind, action_types, decision.side)`。 |
| **性能、拷贝与预算边界** | M1 实测：`model_copy` 仅 `0.0017 ms`、稀疏换 Unit `0.005 ms`、深拷贝 `1.5–6.5 ms`；单次移动预览 `5–23 ms`；**完整移动菜单** 33 模已达 `379 ms`，105–153 模达 `8.0–8.6 s`。 | 严禁搜索中深拷贝；B2b 首版收窄为深 1–2 / 束宽 2–4；`350 ms` 预算明确**不含完整菜单构造**；33 模与 105/153 模性能口径分档。 |
| **DeepSeek 思考模式与硬预算** | `deepseek-v4-pro` **不支持图像**；思考模式忽略 `temperature` 等参数；`reasoning_tokens` 已计入 `completion_tokens` 不可重复算；`2×历史均值` 预留可能穿透硬预算。 | 修正 §5.1 模型能力与参数表；**硬预算保留最坏情况预授权**，`2×均值` 仅作软预测；拆分每方、整场、联赛三级美元口径。 |
| **ToolAgent 基线与统计严谨度** | Phase 4 `8/8` 来自残局；镜像跑在终补丁前中间版（v8）；尚无 v12/v13 付费实战基线；6/12 局样本不足以当最终胜率定论。 | 修正 §1.2、§2.2 历史数据出处；将 B2/B3 拆分为离线子片与实测子片，6/12 局定位为摸底/趋势验证，正式胜率留 B5 联赛。 |

---

## 1. 背景与问题定义

### 1.1 现状评估
项目目前已具备完整的规则与物理底座（[model.py](../../arena/model.py)、[engine.py](../../arena/engine.py)、[formation_solver.py](../../arena/formation_solver.py)、[attack_math.py](../../arena/attack_math.py)、TTS 协议 2 增量回放），并实现了两代 AI 选手：
1. **一代 `ai`（[agent.py](../../arena/agent.py)）**：从预设编号动作中单轮盲选。
2. **二代 `tool-ai`（[tool_agent.py](../../arena/tool_agent.py)）**：每窗口至多 3 轮只读评估工具调用 + 140 字 `turn_plan` 跨窗口备忘；菜单已可提交常规动作及部分较新命令，但工具层仅提供有限视野、菜单枚举与概率查询。

### 1.2 核心痛点（基于 Phase 4 实测与代码核查）
结合 [Phase 4 汇总](../../output/phase4/summary.json)、[镜像统计](../../output/phase4/mirror-summary.json)（注：Phase 4 镜像跑在 v8 终补丁前中间版，尚无 v12/v13 付费镜像基线）与源码审计，存在四大瓶颈：
1. **用 LLM 做连续几何盲猜**：`validate_and_repair_move` 要求模型先凭 PNG 像素猜英寸坐标再校验，导致提案平均修复偏移高达 **7.45″**（最大 **17.68″**），大量工具轮次耗费在“猜合法落点”而非“比战术优劣”。
2. **扁平逐窗口短视**：五轮比赛约 80–130 个决策窗口各自独立请求，仅靠 140 字文本传递意图，缺乏跨单位协同（先削弱再集火、屏护线掩护远程、近战交替激活卡位）与五轮 VP 节奏规划。
3. **推理能力被锁死**：[tool_agent.py](../../arena/tool_agent.py) 硬编码 `thinking: {"type": "disabled"}` 与 `max_tokens: 400`，在优先权双回合抉择、全局兵力分配等高维节点无法发挥 V4.1 Flash 的推理能力。
4. **高阶规则策略覆盖不足**：`tool-ai` 虽能经菜单经过部分新窗，但缺乏对 `v9` 分火/反冲锋/掩护射击、`v10/v13` 赛季战术卡三阶推进与 Aqshy Twist/Place of Power/Rage 减伤、`v11` 战卷传送/祈祷、`v12–v13` 派系地形（Gnawhole 穿洞/替补）与锁骰后暴击/分火组合的原生战略建模。

---

## 2. 产品目标与北极星指标

### 2.1 产品愿景
打造一个**既能打出高水平桌面博弈细节（卡距、屏护、集火、CP 精算、双回合节奏），又能输出地道战锤中文解说与可审计战术轨迹**的分层智能体 `BrainAgent`，同时保持单局延迟与 API 成本可控、零破坏既有规则与回放基线。

### 2.2 量化成功指标（Success Metrics，草案目标，按阶段逐片冻结）

> [!NOTE]
> **对照基线口径**：Phase 4 的 `8/8` 为 8 道 v8 残局得分，镜像耗时与费用为 v8 终补丁前中间版读数，不可直接等同于当前 v13 表现。B3/B4/B5 正式对比时须固定规则版本、起始状态、军表/能力包摘要、双方代码版本与随机种子，同场配对测量。

| 指标维度 | 历史参考（Phase 4 v8） | `BrainAgent` 终态目标（v1.0） | 测量与审计口径 |
| --- | --- | --- | --- |
| **对抗胜率（vs `tool-ai`）** | 同版 v13 基线待建 | **≥ 70%**（B5 正式双向配对联赛） | 预设互换阵营/先后手配对、平局口径与置信区间（B3 6 局仅摸底、B4 12 局仅验趋势） |
| **场均净胜 VP** | 同版 v13 基线待建 | **≥ +8.0 VP**（赛季局配对均值） | `metrics.json` 终局主分 + 战术卡分差 |
| **战术残局题库得分** | 8/8（原版 8 道残局） | 原版 8 题离线 **≥ 7/8**（B2）；48 道盲测 **≥ 90%**（B5） | 训练集调参、盲测集冻结隔离，分维度报雷达分 |
| **走位几何精准度** | 平均修复偏移 7.45″ | **候选 100% 引擎合法，可审计修复偏移均值 ≤ 0.5″** | 单独报告原生合法、修复合法、无解与超时，严禁丢弃失败例缩小分母；固定有解例覆盖率 100% |
| **动作合法提交率** | 98.9%（含 1 次 fallback） | **100% 合法提交，0 崩溃 / 0 非法提交** | 拆分记录正常保守动作、预算截断、无合法建议与兜底频次 |
| **单局端到端耗时** | ~173s / 五轮（v8 33 模） | **分场景分项计量**：33 模 `V(s)` 热路径 P95 **< 3 ms**（B1）；搜索预算 **350 ms/窗**（不含完整菜单）；五轮端到端 ≤ 120s（B4 目标，分项报菜单/搜索/LLM） | 大桌（105/153 模）与 33 模分档报告；含菜单硬限时须依赖 Phase 6A-1a 或独立有界菜单接口 |
| **API 成本硬封顶（峰时）** | ~$0.060/方（旧均值） | **分级硬封顶**（按最坏情况预授权）：每方上限、整场上限、联赛总额上限在 B3b/B4 授权前逐项冻结（参考目标每方实际均值 ≤ $0.08–$0.10，谷时减半） | `ApiBudget` 双账本独立输出已结真实费用与超时未确认保留额 |
| **观战可解释性** | 单句随机解说 | **100% 关键动作带结构化轨迹与中文解说** | [i18n.py](../../arena/i18n.py) 术语校验 + `brain_trace.jsonl`；TTS 环回与实机排期随主线 C 决策 |

### 2.3 非目标（Non-Goals，v1.0 不做）
- **不修改核心规则裁决引擎**：不改动 `engine.py`、`battle.py`、`replay.py` 的合法性判定与历史回放契约，绝不绕过规则作弊或偷看主对局随机数流。
- **不做深度强化学习训练（RL / 神经网络权重训练）**：v1.0 采用“解析概率引擎 + 启发式价值函数 + 有界搜索 + 分层 LLM 推理 + 受控经验库”，不引入 GPU/PyTorch 训练依赖。
- **不做赛前自由构筑（List Building）**：输入为既定军表 JSON 与赛季卡组（支持赛前选战术卡与后续自动部署扩展）。
- **B1 阶段不做正式选手接线、付费 LLM 调用、TTS 改动与核心模型字段修改**。

---

## 3. 用户场景与交互体验

1. **B1 离线探针与基准诊断**（纯本地、0 API）：针对冻结的 v13 快照与军表夹具运行估值旁表、候选采样与评分探针，输出可审计的合法率、覆盖率、偏差、预测误差与冷/热 P95 报告。
2. **CLI 自动化对局与基准评测**（B2a 起可用 `pure-search`，B3/B4 起开放 LLM 模式）：
   ```bash
   .venv/bin/python -m arena match --rules 13 --battlepack aqshy-2026-27 --battleplan-id into_the_fire \
     --red brain --blue tool-ai --thinking auto --brain-profile competitive \
     --red-roster arena/fixtures/new_recruit/stormcast-380.json \
     --blue-roster arena/fixtures/new_recruit/skaven-380.json
   ```
3. **赛后复盘与决策透视**：除标准 `replay.jsonl` 外，输出 `brain_trace.jsonl`，记录每轮 `GamePlan`、每阶段 `PhasePlan`、候选 `V(s)` 分项账单、预算退化原因与重规划触发器（仅保存用量、最终简短解释、结构化决定与错误原因，严禁泄露或篡改权威日志）。
4. **TTS 观战与人机对战**（待主线 C TTS 表现专项恢复授权后联调）：在进入新大回合/阶段时通过 `Presenter.notice()` 播报简短战略状态，落子时输出官方中文术语解说。

---

## 4. 系统架构详细设计

### 4.1 四层指挥体系架构图

```mermaid
flowchart TD
    subgraph PreMatch["L0 赛前知识层 knowledge.py (纯 Python, 离线旁表)"]
        M1["外置兵力估值旁表 (不改 Unit 模型)"]
        M2["静态武器/对位档案缓存"]
        M3["单位战术角色分类器"]
        M4["静态地图拓扑: 目标圈/掩体/绕障提示"]
    end

    subgraph L1["L1 战略指挥官 strategist.py (Flash Thinking / 可选 Pro 纯文本)"]
        G1["五轮 VP 路径与战术卡排期"]
        G2["目标点兵力配属与阵型基调"]
        G3["ChoosePriority 双回合抉择与 CP 配额"]
    end

    subgraph L2["L2 阶段作战参谋 operational.py (Flash 按阶段开关 Thinking)"]
        P1["本阶段单位激活顺序"]
        P2["火力与法术分配矩阵"]
        P3["逐单位结构化战术意图 UnitIntent"]
    end

    subgraph L3["L3 战术执行与有界搜索 compiler + candidates + search (默认零 LLM)"]
        C1["几何与攻防候选采样器 candidates.py"]
        C2["意图编译器与 38 窗路由 compiler.py"]
        C3["局面价值函数 evaluator.py V(s)"]
        C4["有界期望束搜索 search.py (受 SearchBudget 保护)"]
        C5["微差裁决器 tiebreaker (B3/B4 可选 Flash)"]
        C1 --> C2 --> C3 --> C4 --> C5
    end

    subgraph Loop["监控与记忆闭环"]
        MON["Plan Monitor monitor.py (含触发冷却)"]
        MEM["版本化战局记忆与对手画像 memory.py"]
        PLAY["审核制跨局经验库 playbooks.json"]
    end

    ENG["现有权威规则引擎 live.Decision / Engine"]

    PreMatch --> L1
    PLAY --> L1
    L1 --> L2
    L2 --> L3
    C5 -->|"合法 Command + 中文解说"| ENG
    ENG -->|"Commit Events / BattleState"| MON
    ENG --> MEM
    MON -->|"战略级偏离"| L1
    MON -->|"阶段级偏离"| L2
    MEM --> L1
    MEM --> L2
```

---

### 4.2 全量决策窗口路由矩阵（对齐 `v8–v13` 实际 **38 选手窗 + 2 裁判窗**）

基于代码端对 [model.py](../../arena/model.py)、[battle.py](../../arena/battle.py)、[live.py](../../arena/live.py) 与 48 份回放的全量核对，正式五轮流程包含 **38 个可提交选手窗口 + 2 个裁判专用窗口**（短局旧 `attack`、Phase 类型 `start_turn` 与终局 `complete` 不计入选手覆盖目标）。

> [!IMPORTANT]
> **复合路由键铁律**：严禁仅凭 `decision_kind` 字符串路由！路由器必须按 **`(rules_revision, decision_kind, available_action_types, decision.side)`** 四元组分派；且 B2 起必须显式区分五类处理策略：`forced`（唯一强制动作，零 LLM 直出）、`strategy`（意图+搜索）、`conservative`（预算耗尽/未知新原语受限安全动作）、`referee`（绝不代发）、`unsupported`（明确报告阻塞，不静默重试死循环）。

| 窗口类别 | `decision_kind` 精确枚举（共 38 选手 + 2 裁判） | 处理层级与是否调 LLM | 权威语义约束与实现要点 |
| --- | --- | --- | --- |
| **优先权与开局初始化**（1） | `priority` | **仅 `ChoosePriority` 调 L1 Thinking**；其余零 LLM | 实际含三类命令：开局控点/地形分配与 `Initialize`、强制掷优先权、真正 `ChoosePriority`。仅后者做双回合与赛季抢先手推演，例行操作走 `forced`。 |
| **轮首与回合起点**（3） | `start_of_round`、`start_of_turn`、`place_of_power_choice` | L3 几何/价值评估（零 LLM） | `start_of_round`：v12+ 派系地形轮首布设，按真实菜单顺序、障碍与尺寸（拐点仅作种子）；`start_of_turn`：v13 双方 Place of Power 激活/跳过；`place_of_power_choice`：已选英雄和地形后按真实状态选效果。 |
| **Aqshy 赛季专属窗**（2） | `aqshy_setup`、`aqshy_twist` | L3 策略评分（零 LLM；`aqshy_twist` 触发目标移除后通知 Monitor） | `aqshy_setup`：按图选开局标记，归属与目标仅取真实请求；`aqshy_twist`：崩塌/地火/coveted pair 按地图动作集处理，动态目标移除同步更新拓扑增量层。 |
| **本方主阶段窗口**（6） | `hero`、`move`、`shooting`、`charge`、`combat`、`end_turn` | 阶段首可调 L2（B3+）；窗内 L3 执行 | `move` 须区分普通移动、跑/撤声明、预备队与 v12 Tunnels 原子传送（不同校验器）；`shooting` 遇 v13 `BeginAttack` 先选互斥武器组合并锁骰；`charge` 声明不锁目标（目标仅作排序提示）；`combat` 联同先/普/后攻与已激活状态；**`end_turn` 由双方依次复用（按 `Decision.side` 分流）**，覆盖 Power Through / Vermintide / Eruption of Fury / 魔法。 |
| **v13 锁骰后攻击分配**（1） | `allocate_attacks` | L3 组合优化（零 LLM） | v13 专用：基于现行 `attack_id`、已锁存随机攻击次数、合法 `(model_id, weapon_slot_id)` 槽位与目标集做最优分火与合法暴击分配；**严禁在候选内换武器或重掷**。 |
| **对手回合反应窗**（5） | `hero_opponent`、`move_opponent`、`shooting_opponent`、`charge_opponent`、`combat_opponent` | L3 边际净收益精算（B3+ 仅微差可调 Tiebreaker） | `hero_opponent`（Rally / Magical Intervention）；`move_opponent`（Redeploy 声明）；`shooting_opponent`（Covering Fire 含 CP、目标、武器组合与暴击，随机攻击可直接在反应流内结算，勿强制假定先走 `BeginAttack`）；`charge_opponent`（Counter-charge）；`combat_opponent`（近战前对手能力，保留动作类型分流，常规交替近战走 `combat`）。 |
| **空间落位子窗口**（7） | `run_place`、`retreat_place`、`redeploy_place`、`charge_place`、`pile_in`、`power_through_place`、`magic_relocate` | L3 几何候选采样 + `V(s)` 排序（零 LLM） | 均须调用对应权威校验/票据：`run_place`（Move+锁存跑骰）、`retreat_place`（估价撤退伤+v12过境伤+同目标多池）、`redeploy_place`（按反应方票据为反应方评分）、`charge_place`（逐模路线+可见 ½″ 接战+弃冲）、`pile_in`（3″ 路线+触发伤害分开估）、`power_through_place`（专属继续命令，保留接战集与续接，可不移结束）、`magic_relocate`（`warscroll_v11` 验证器，**搜索无解不等于证明无解，菜单可能为空**）。 |
| **近战前与出刀**（2） | `combat_abilities`、`fight_target` | L3 交替近战搜索（零 LLM） | `combat_abilities` 含双方权限、v12 主动能力与 v13 Emberstone；`fight_target` 为 Pile-in 后选目标/跳过（v13 随机档案可转 `allocate_attacks`），模拟下一行动方以引擎状态为准。 |
| **攻防反应与伤害结算**（4） | `reaction`、`fight_through_the_pain`、`allocate_damage`、`select_damage_pool` | L3 解析概率 / 续接求解器（零 LLM） | `reaction`：v8 总体、v9+ 按目标防御（分火逐目标预测）；`fight_through_the_pain`：v13 受伤方先结算 Ward 再花 Rage 削未截断伤害后按剩余生命封顶并续接；`allocate_damage`：**不可机械先保特职**，须综合权衡阵位、目标圈 OC、连贯性级联移除与后续合法移动；`select_damage_pool`：v9–v11 按目标键，v12+ 按 `pool_id`、owner 与显式 `continuation`（支持同目标多池）。 |
| **骰后微决策与计分**（7） | `charge_reroll`、`rally_spend`、`magic_counter`、`magic_discard`、`magic_chant`、`magic_backlash`、`score` | L3 期望公式 / 强制直出（零 LLM） | `charge_reroll`（按实际骰数/落位/反制比较）；`rally_spend`（比较回场与治疗并保连贯/武器/OC）；`magic_counter`（对手视角+共享驱散槽+施法阈值）；`magic_discard`（按索引兼顾反噬）；`magic_chant`（应验/强化/留点权衡）；`magic_backlash`（强制时 `forced` 直出并保留续接）；`score`（主方+对手目标/地形分配，区分开门/赋权/记账）。 |
| **裁判专用窗（非选手）**（2） | `magic_judge`、`ruling` | **禁止 BrainAgent 代发**（`referee`） | 由 `run_match` 分流给运行时 Judge 或人工裁判（`Engine.submit(referee=True)`）。B1/B2 严格夹具走已审核规则，若意外落入需裁定窗立即报告阻塞。 |

---

### 4.3 各模块细化规格

#### 4.3.1 L0 战局知识层与外置估值旁表（`arena/brain/knowledge.py`）
在比赛初始化阶段（或离线探针加载快照时）构建不可变 `MatchKnowledge`：

> [!CAUTION]
> **严禁修改 `Unit` 模型加 `points` 字段（v13 哈希红线）**：代码端探针已证实给 `Unit` 新增默认 `points=None` 会破坏 v13 官方金样本的 `config_sha256`（`21bcd6fc03e7 → 66cec19594cc`）。B1 严格采用**外置兵力估值旁表（`ValuationTable`）**，持久化单队点数若未来确有需要，交由项目总对话纳入 Phase 6 `v14` 目录与回放契约。

- **外置估值旁表 `ValuationTable`**：
  - 绑定键：`(rules_revision, roster_source_digest, unit_id)`，并记录目录修订与核价来源 `PointProvenance = Literal["reviewed_base", "exported", "heuristic_fallback", "unknown"]`。
  - 数据源优先级：
    1. 优先读取 `ImportedRoster.point_breakdown["units"]` 按 `side:node_id` 映射到对局单位（如双 380 表实取雷铸 `110 / 90 / 180`、斯卡文 `110 / 150 / 120`）；地形、强化与辅助累进加分另记账项，不混入单队裸价。
    2. 历史日志缺失原始军表或摘要不匹配时，显式进入 `heuristic_fallback`（按血量、保护、Ward、输出、OC、英雄/法师属性合成等效值）并标明来源，绝不静默伪装成官方点数。
  - **动态战力值口径**：
    - 常规单位按**剩余血量、存活武器档案与存活 OC**折算实时战力，区分在场、未入场预备队与失效预备队；
    - 替换单位通过 `replacement_of` 追溯原谱系，避免将半编替换队重复计为一份完整购买点数；
    - **零点数实体（显化、免费派系地形）**单列边际战术价值，真实点数为 `0` 时 `PPD`（每百点效率）记为 `None` 或单列，严禁除零。
- **静态档案与对位基线 `MatchupMatrix`**：预存满编静态武器档案与基准期望输出；动态射程、交战、遮蔽、光环修正与 `target.health` 截断一律在具体状态下调用共享引擎求值（严禁缓存过期静态结果）。
- **单位战术标签 `TacticalRole`**：自动标注主副角色（`HAMMER` / `ANVIL` / `SCREEN` / `SNIPER` / `CASTER_SUPPORT` / `SCORER`）。
- **静态板拓扑层 `BoardTopology`**：复用 `geometry.board_polygons`、`terrain_polygons`、`formation.footprint`、`terrain_geometry.effective_board`，按 `(board, rules_config, objective_set)` 缓存静态目标圈种子、掩体/遮蔽交集与绕障凸拐点提示；将 Aqshy Twist 移除的目标及动态摧毁的地形作为**增量覆盖层（delta overlay）**处理，不污染基础静态缓存。

---

#### 4.3.2 意图 DSL 与数据结构（`arena/brain/intents.py`，B3 起完整启用）
严格使用继承自 `arena.model.Data` 的冻结 Pydantic Schema，通过 JSON Schema 约束 LLM 输出（同时校验跨字段合法 ID，拒绝幻觉单位/目标）：

```python
GoalKind = Literal[
    "hold_objective",   # 占住或争夺指定目标点
    "contest_steal",    # 轻兵突入敌占点压制 OC
    "screen_unit",      # 在高价值友军与敌威胁间拉屏护线
    "stage_charge",     # 卡在敌威胁外或掩体后蓄势下轮冲锋
    "execute_charge",   # 本回合发起冲锋并接战指定目标
    "fire_lane",        # 远程单位进遮蔽/护卫位并保持射界
    "assassinate",      # 集火/法术斩首敌方关键角色
    "retreat_preserve", # 残血脱离保分/保战力
    "zone_deny",        # 封锁 9" 空降/地道/重设落点区
]

Stance = Literal["aggressive", "balanced", "protective", "all_in"]

class UnitIntent(Data):
    unit_id: str
    role: str
    goal: GoalKind
    target_objective_id: str | None = None
    target_unit_id: str | None = None
    protect_unit_id: str | None = None
    stance: Stance = "balanced"
    require_obscuring: bool = False
    require_guarded_hero: bool = False
    allow_run: bool = True

class TriggerRule(Data):
    event: Literal["charge_failed", "unit_wiped", "objective_flipped", "double_turn_taken", "vp_deficit_gt"]
    subject_id: str | None = None
    threshold: int | None = None

class GamePlan(Data):
    battle_round: int
    priority_choice_if_won: Side
    active_tactic_focus: str | None = None
    objective_plan: dict[str, Literal["secure", "contest", "ignore", "bait"]]
    cp_reserve_for_opponent_turn: Annotated[int, Field(ge=0, le=5)] = 1
    cp_priorities: tuple[str, ...] = ("all_out_defence", "covering_fire", "redeploy")
    primary_kill_targets: tuple[str, ...] = ()
    unit_roles: dict[str, GoalKind]
    replan_triggers: tuple[TriggerRule, ...] = ()
    rationale_zh: Annotated[str, Field(max_length=200)] = ""

class PhasePlan(Data):
    phase: str
    activation_order: tuple[str, ...]
    unit_intents: tuple[UnitIntent, ...]
    focus_fire_order: tuple[str, ...] = ()
    approved_cp_commands: tuple[str, ...] = ()
    commentary_theme_zh: Annotated[str, Field(max_length=100)] = ""
```

---

#### 4.3.3 几何与攻防候选采样器（`arena/brain/candidates.py`）
取代让 LLM 盲猜坐标，围绕战术意图生成少量（典型 6–12 个）**经权威校验器过滤与标注**的合法候选：

1. **权威校验器复用原则**：
   - 常规移动、跑/撤/Redeploy 落位、冲锋、Pile-in、Power Through：一律经 [move_preview.py](../../arena/move_preview.py) `preview()` 与 [formation_solver.py](../../arena/formation_solver.py) `plan_formation()`（复用底盘碰撞、椭圆旋转扫掠、顺序占位、连贯性、地形陡坡、动态禁区、可见接战与真实票据）；
   - 特殊位移与布设走专属验证器：重设走 `warscroll_v11`，预备队走 `advanced_v9`，地道/替换/轮首派系地形布设走 `terrain_v12`；
   - Visibility Graph 拐点与目标圈极角点**仅作为采样种子（hints）**，所有产出候选必须通过逐模合法性与权威提交校验。
2. **四类核心空间采样器**：
   - `sample_objective_slots`：基于真实目标 40mm 标记/底盘测距生成内缩占点位、掩体/遮蔽交集点及 `Guarded Hero` 护卫位；
   - `sample_threat_boundary`：基于敌方移动+冲锋包络线采样 `stage_charge` 安全蓄势点与 `zone_deny` 9″ 封锁展开位；
   - `sample_screen_line`：在被保护友军与最近敌方 `HAMMER` 间 `> 3.2″` 拉出横向 `spread` 屏护线；
   - `waypoints` 绕障注入：直线段遇障碍/`no_stop` 时注入 1–3 个拓扑凸拐点交由 `preview()` 精算。
3. **v9 分火与 v13 锁骰/暴击组合器（`propose_attack_allocations`）**：
   - 严格复用 [advanced_v9.py](../../arena/advanced_v9.py) 的 `attack_options`、`select_weapons`、`lock_options`、`declare_attack`、`allocated_batches`；
   - 按真实 `(model_id, weapon_slot_id)` 检查武器互斥、去重、攻击次数库存与合法 `CritChoices`；在 `allocate_attacks` 窗内严格锁定现有 `attack_id` 与骰数，禁止换武器或重掷；
   - 枚举少量高价值合法组合并保留淘汰原因（支持比默认菜单更丰富的合法分火）。
4. **可审计指标口径**：每个采样调用显式分类计数 `native_legal`、`repaired_legal`、`unsolved`、`timeout`；严禁剔除无解或超时样本来人为压低偏移均值。

---

#### 4.3.4 统一局面价值函数 $V(s)$（`arena/brain/evaluator.py`）
输出标量评分与可解释分项账单 `ScoreBreakdown`（B1 先落薄版 v13 评分，后续按用例渐进丰富）：

$$
V(s) = w_{\text{vp}} \Delta \text{VP}_{\text{real}} + w_{\text{proj}} \Delta \text{VP}_{\text{proj}}(s) + w_{\text{tac}} \Phi_{\text{tactic}}(s) + w_{\text{mat}} \Delta M(s) + w_{\text{pos}} \Phi_{\text{pos}}(s) - w_{\text{risk}} R_{\text{next}}(s) + w_{\text{cp}} \Phi_{\text{cp}}(s)
$$

各项工程口径（严格对齐 v10 原创与 v13 官方 Aqshy 差异）：
- **已得与预期主分 $\Delta \text{VP}_{\text{real}} + \Delta \text{VP}_{\text{proj}}(s)$**：统一经对应场景权威计分逻辑对照校验（[season_v10.py](../../arena/season_v10.py) `end_scoring` 与 [aqshy_official.py](../../arena/aqshy_official.py) 官方计分谓词作为黄金基准）。官方模式显式纳入 `live_objectives`、§32.3 非粘性地形控制、实际目标分配、抢先手封锁、战局专属主分与提前结束条件，使用真实 40mm 标记/底盘距离而非近似圆环。
- **赛季战术卡进度势能 $\Phi_{\text{tactic}}(s)$**：原创 v10 可读取 `card_status` 的 `projected_met` 等字段；官方 Aqshy `card_status` 仅提供当前卡阶与下一题名，须由 `evaluator.py` 对接官方谓词计算当轮可达成度，并在已定用例上渐进补充平滑几何引导分。
- **兵力价值差 $\Delta M(s)$**：读取 `ValuationTable` 的动态战力（存活模型/武器/OC、替换谱系、预备队状态与零点实体边际价值），并对压空单体/最后模型的击杀赋予折价奖励。
- **空间站位 $\Phi_{\text{pos}}(s)$ 与暴露风险 $R_{\text{next}}(s)$**：评估 `all_obscuring`、`guarded_hero`、屏护阻断与切入距离；伤害预测显式传入 `attack_mode`、`ability_source`，遵循 `target.health` 截断与条件 Ward 的 normal/mortal 分量拆分（复用 [attack_math.py](../../arena/attack_math.py)、[attack_v8.py](../../arena/attack_v8.py)、[tactics.py](../../arena/tactics.py)）。
- **CP 影子价格 $\Phi_{\text{cp}}(s)$**：结合本轮剩余阶段、潜在敌火与反应资格动态评估保留 1 CP 的边际价值。

---

#### 4.3.5 有界搜索、状态共享与缓存隔离（`arena/brain/search.py`，B2b 起实施）

基于代码端在 Apple M1 上对 33 / 105 / 153 模真实 v13 快照的性能实测（见 [brain-agent-eval.md](../handoffs/brain-agent-eval.md#本机真实状态测量)）：
- 浅拷贝 `BattleState.model_copy()` 仅 `0.0017 ms`，替换单个 `Unit` 引用约 `0.004–0.005 ms`（12 分支约 `115–117 KiB`），而 `model_copy(deep=True)` 达 `1.5–6.5 ms`（`2.8–7.7 MiB`）；
- 单次合法移动预览 `5–23 ms`，单次 `Moved` 投影 `1.3–5.6 ms`，`season_v10.contests` `0.88–5.43 ms`；
- **完整移动菜单 `choose_actions`** 在 33 模已需 `379 ms`，105–153 模达 `8.0–8.6 s`。

据此确立四条硬工程规范：
1. **零深拷贝 + 隔离试投**：搜索分支严格采用不可变稀疏共享（仅替换变更 `Unit` 与 `units` 元组，禁止对共享容器原地写入）。如需试投权威命令，构造独立分支引擎、独立 RNG 与无副作用持久化回调，绝不污染主对局随机流、日志与命令幂等缓存。
2. **明确投影近似边界**：`move_preview.project()` 仅折叠传入事件（如 `Moved`），不包含 `Engine.submit()` 的完整过境伤害、多池、死亡触发与续接；`tactics.forecast` 采用静态默认拔模序且跳过 `Fight Through the Pain` 与触发链。因此搜索枝条必须：
   - 骰后确定性命令走真实规则投影；
   - 含随机/触发不确定性的动作**严禁盲目用单一期望伤害状态替代**（会扭曲尾刀与战术卡阈值），改用少量代表性离散分支（如击毁 / 重创 / 存活，带精确概率）或在复杂反应、伤害池、裁判边界显式截断重算。
3. **务实自适应搜索深度与合作式限时**：
   - B2b 首轮采用可验证的有界配置（**深 1–2、束宽 2–4**），优先覆盖移动与锁骰后攻击，再试点冲锋双分支与 2–4 ply 交替近战 Minimax；
   - 宿主将**同一个绝对截止时间**透传给 [search_budget.py](../../arena/search_budget.py) 与 `move_preview.preview()`（避免 `preview()` 自建 85/235 ms 独立预算导致超支）；超时立即返回已验证的合法最优解，单独统计预算退化频次；
   - `350 ms` 搜索预算**不包含完整菜单构造时间**；若后续要求“含菜单 350 ms 硬限时”，须等待 Phase 6A-1a 移动菜单优化交接并实测，或另行冻结有界菜单接口。
4. **快照键动态几何缓存（严禁以 `state.version` 或无保护 `id(state)` 建键）**：
   - 动态几何缓存键必须包含实体 ID、真实坐标、高程、朝向、底盘尺寸、存活/在场状态、动态地形状态及适用的规则/阶段/修正语义；跨分支共享需用 bounded LRU 与安全快照键（防对象复用误命中）；
   - 强制配齐**冷/热等价负例测试**（同 `state.version` 不同位姿、朝向/高程变化、显化移除、地形摧毁、伤亡拔模、Phase 切换、同位姿不同遮蔽/射程修正）。

---

#### 4.3.6 Plan Monitor、版本化记忆与受控复盘（`monitor.py` & `memory.py`，B4/B5）
- **Plan Monitor（带触发冷却）**：每次引擎提交后检查 `GamePlan.replan_triggers`（抢双回合、关键单位全灭、目标失守/被 Twist 移除、VP 偏离 ≥ 阈值 → 标记 `dirty_l1`；冲锋失败、法术反制/反噬 → 标记 `dirty_l2`），并施加单回合重规划次数上限与冷却防止抖动烧预算。
- **版本化对手画像与记忆**：记录已提交结果、对手 `aggression_index` 与 `cp_hoarding_rate`，仅写入可公开信息，严禁把未公开推导污染回放。
- **审核制跨局复盘（B5）**：`python -m arena brain reflect <replay.jsonl>` 仅输出独立复盘候选产物，经人工或基准验证通过后再合并入版本化 `arena/brain/playbooks.json`，避免错误经验污染线上策略。

---

## 5. 模型与 API 层改造规范（B3 起实施，此前 0 付费调用）

### 5.1 DeepSeek V4.1 Flash 思考模式与协议对齐
基于代码端核查的 DeepSeek 官方文档，升级 `arena/brain/llm.py`（保持既有 `agent.py` / `tool_agent.py` 路径独立不破坏）：

| 调用层级 | 模型 | `thinking` 与 `reasoning_effort` | `max_tokens`（初设，实测校准） | 多模态 PNG 输入 | Prefix Cache 策略 |
| --- | --- | --- | --- | --- | --- |
| **L1 Strategist** | `deepseek-flash`（可选 `deepseek-v4-pro`） | `{"type": "enabled"}`，显式配 `reasoning_effort`（`low`/`high`/`max`） | `4096`（需验合法 JSON 完成率与 `finish_reason`） | **仅 `deepseek-flash` 支持图像**；切换 `deepseek-v4-pro` 时自动禁图走纯文本 | 稳定不变前缀（规则/军表/输出契约）置顶，动态状态与图像置尾 |
| **L2 Operational** | `deepseek-flash` | 复杂阶段 `enabled`（`low`/`high`），简单阶段 `disabled` | `2048` / `600` | B3b 对照验证后再定默认开关（先纯文本基线） | 与 L1 共用稳定 `system` 前缀；L0 矩阵本地检索后只注入相关对位 |
| **L3 Tiebreaker** | `deepseek-flash` | `{"type": "disabled"}` | `300` | 否（纯结构化候选对比表） | 同上 |

> [!IMPORTANT]
> **API 协议与硬预算铁律（修正 v1.0 草案）**：
> 1. **请求参数**：原生 HTTP JSON 路径把 `thinking: {"type": "enabled"}` 放顶层（OpenAI SDK 用 `extra_body`）。开启思考时**省略 `temperature`、`presence_penalty`、`frequency_penalty`**（官方忽略）；Flash 的 `top_p` 仅思考模式有效（`0.95–1.0`）。配合 `response_format: {"type": "json_object"}` 与提示中的 JSON 示例，只对 `message.content` 做严格 Pydantic + 跨字段合法 ID 校验；无原生 tool calling 时无需回传 `reasoning_content`。
> 2. **Token 计费防重复**：`usage.completion_tokens` 已包含思考 token（`completion_tokens_details.reasoning_tokens` 仅供观测，绝不可再次加总计费）。记录请求 ID 与响应 `model`。
> 3. **硬预算采用最坏情况预授权（禁止用 `2×均值` 放行硬上限）**：硬预算检查按**零缓存命中 + 文本与协议开销 + 图像上界（约 1,024 tok/图）+ 本次 `max_tokens` + 失败重试上界**全额预留，收到真实 `usage` 后结账；超时或缺失 `usage` 时保留预留额并限制重试，同时独立输出“已确认费用”与“未确认保留额”。`2×历史均值` 仅用于软耗时/软费用预测，不得用于放行硬上限。
> 4. **分级定价参考与上限口径**：按公开峰时费率（Flash 命中/未命中/输出 `$0.006 / $0.30 / $1.20` per 1M；Pro `$0.044 / $1.32 / $3.96`；谷时减半），Flash 单次 `20k 未命中输入 + 4096 max_tokens` 最坏上界约 `$0.01092`，8 次上界约 `$0.0873`。因此规格明确分设**每方限额**、**整场限额**与**联赛总限额**，80% 缓存命中率作为优化目标而非预留假设。
> 5. **B3b 联调递进顺序**：获准付费后严格按 **① 纯文本 JSON → ② Thinking + JSON → ③ Thinking + JSON + Flash PNG** 三步对照验证，记录首响/完成时延、合法 JSON 率与质量增益。

### 5.2 增强版战术视觉图（B3b 可选对照）
在不改动现有 `render_png` 默认输出与 TTS 的前提下，提供可选 `render_tactical_png(state, topology)` 叠加层，在 1024×768 图上标注目标 3″ 争夺圈、威胁边界与候选编号（`#1`, `#2`, `#3`），仅在 B3b 图像对照试验中开启并与纯文本对照评估收益。

---

## 6. CLI、配置与可观测性接口

### 6.1 `arena match` 新增参数（B2a 起分阶段接入 [match_cli.py](../../arena/match_cli.py)）
- `--red` / `--blue`：扩充枚举为 `("script", "terminal", "tts", "ai", "tool-ai", "brain")`（B2a 先接 `pure-search`，B3/B4 开放 LLM profile）。
- `--brain-profile`：`pure-search`（B2a 起，零 LLM 离线）| `fast`（B3/B4，全关 L2 思考）| `competitive`（B4 起，完整分层）。
- `--strategist-model`：默认跟随 `--model`（`deepseek-flash`），可单独指定 `deepseek-v4-pro`（自动关闭 L1 图像）。
- `--thinking`：`auto`（默认，按层开启）| `on` | `off`。
- **向后兼容冻结**：`arena match` 默认 `--rules` 保持 `9`、`--red/--blue` 默认 `script`、`abilities compile` 默认 `10`、`preflight` 默认 `v13`。

### 6.2 离线探针与联赛入口（`python -m arena brain ...`）
- `python -m arena brain probe ...`（B1 可选只读入口，或模块脚本）：对冻结快照运行估值、候选与评分探针，输出可审计 JSON/Markdown 报告。
- `python -m arena brain puzzles ...`（B2 验原版 8 题；B5 扩至 48 题盲测）。
- `python -m arena brain league ...`（B5，配对互换阵营/先后手联赛）。
- `python -m arena brain reflect <replay.jsonl>`（B5，输出待审核离线复盘产物）。

### 6.3 回放与指标兼容性
- `replay.jsonl`：**100% 保持现有 `v1–v13` 格式与配置哈希不变**，48 份历史回放原件/摘要/终局零变化。
- `metrics.json`：向后兼容既有字段，B2+ 新增 `brain_metrics` 块（记录各层调用数、菜单/候选/搜索/LLM 分项耗时、预算截断与退化次数、已确认与未确认费用、`reasoning_tokens`、重规划次数）。

---

<a id="brainagent-milestones"></a>

## 7. 分阶段交付路线图与验收标准（Milestones）

```mermaid
flowchart LR
    B1["B1: 离线工具底座\n(估值旁表 + 候选 + 薄版 V(s))"] --> B2A["B2a: 插件式选手\n+ 38 窗确定性基线"]
    B2A --> B2B["B2b: 有界束搜索\n(深1-2 宽2-4 + 冲锋/近战试点)"]
    B2B --> B3A["B3a: L2 意图/预算/错误\n纯离线 Mock 验证"]
    B3A --> B3B["B3b: 获准小额 Flash 实测\n(文本→Thinking→图像对照)"]
    B3B --> B4["B4: L1 战略层 + Monitor\n+ 同种子消融"]
    B4 --> B5["B5: 48 题盲测 + 正式联赛\n+ 审核制复盘"]
```

| 里程碑 | 交付模块与范围 | 放行门禁与硬性证据（DoD） |
| --- | --- | --- |
| **B1 · 离线工具底座**<br>（✅ 已验收，`e4802f9`） | `arena/brain/{__init__,knowledge,candidates,evaluator,probe}.py` + 离线探针与单测。外置估值旁表（不改 `Unit`）、少量高价值移动/攻防候选、薄版 v13 评分与缓存负例测试。 | **已于 2026-11-30 独立验收通过（0 返工）**：355/355 单测、48/48 回放、移动 23/23 & 攻击 7/7 合法、7/7 有解覆盖、偏移均值 0.014″、10/10 缓存负例、33 模热评 P95 0.340 ms。见 [B1 验收结论](../handoffs/brain-b1-acceptance.md)。 |
| **B2a · 38 窗纯引擎基线**<br>（✅ 已验收，`d24d5d5`） | `arena/brain/{compiler,player,accept_b2a}.py` + `match_cli.py` 接入 `--red/--blue brain --brain-profile pure-search`。 | **已于 2026-11-30 独立验收通过（0 返工）**：367/367 单测、48/48 回放不变、38+2 窗全覆盖、三图 6 局 4W-2L (+5.33 VP) 零非法/兜底/API。见 [B2a 验收结论](../handoffs/brain-b2a-acceptance.md)。 |
| **B2b · 有界束搜索**<br>（✅ 已验收，`5a23d56`） | `arena/brain/search.py` + `accept_b2b.py`（深 1–2 / 宽 3、冲锋双分支、交替近战 3-ply Minimax、统一 `SearchBudget` 透传）。 | **已于 2026-11-30 独立验收通过（0 返工）**：377/377 单测、48/48 回放不变、**Phase 4 原版 8 残局 8/8 满分**、12/12 局零非法/兜底/API（对 `script` 5W-1L +20.50 VP；对 B2a 2W-4L −8.50 VP 定位移动预览截断瓶颈）。见 [B2b 验收结论](../handoffs/brain-b2b-acceptance.md)。 |
| **B3a · L2 离线契约与硬预算**<br>（✅ 已验收，`fa4532a`） | `arena/brain/{intents,llm,operational}.py` + `player.py`/`search.py`/`match_cli.py` 扩展（全离线 Mock 客户端）。 | **已于 2026-11-30 独立验收通过（0 返工）**：390/390 单测、48/48 回放不变、并发 `BrainBudget` / 协议 / 异常降级 / 五轮 Mock 对局全绿、0 真实联网。见 [B3a 验收结论](../handoffs/brain-b3a-acceptance.md)。 |
| **B3b · 获准 Flash 实测**<br>（✅ 已验收，`f711b5b`） | `arena/brain/accept_b3b.py` + 截断/Schema 重试修补 + 真实 DeepSeek V4.1 Flash 三阶联调与配对摸底。 | **已于 2026-11-30 独立验收通过（0 返工）**：397/397 离线单测、48/48 历史回放 + 8/8 实盘回放无损复原、Brain 侧 0 非法/0 崩溃/0 兜底；对 `tool-ai` 完赛 2/2 胜 (+29.5 VP)，对 B2b 6 局 4W-2L (单局峰时仅 \$0.008–\$0.011)，归档 29 条协同证据。见 [B3b 验收结论](../handoffs/brain-b3b-acceptance.md)。 |
| **B4 · L1 战略层与 Monitor** | `strategist.py`, `monitor.py`, `memory.py`。接入 `ChoosePriority` 双回合推演、五轮战略计划、触发冷却、版本化记忆与分层调用/费用/时延上限。 | 同种子对 B2/B3 消融；分场景分项报端到端与 P95（拆分菜单/搜索/LLM）；每方与整场费用严格不破硬上限；12 局验趋势；TTS 环回随主线 C 决策单列。 |
| **B5 · 48 题盲测、正式联赛与复盘** | 冻结训练集与 48 题盲测集、配对联赛驱动 `league.py`、审核制离线复盘 `reflect` 与 `playbooks.json`。 | 48 题盲测 **≥ 90%**（报分项雷达）；预设样本量与置信区间的双向互换正式联赛证明 L1/L2/Search 各层正向贡献；付费编排另行授权。 |

---

<a id="b1-freeze-order"></a>

### 7.1 Phase B1 冻结开工单（✅ `已独立验收通过 · e4802f9`）

> **当前状态**：✅ **`已独立验收通过（0 返工）`** — 2026-11-30 由 `code_phaseB` 按本契约交付（commit `e4802f9`），PM 已完成独立审计签字，详见 [brain-b1-acceptance.md](../handoffs/brain-b1-acceptance.md)。以下保留原冻结契约作为审计依据。

1. **首验规则版本与固定输入集（已锁定 D1=A, D2=A）**：
   - 首验版本：**`v13`**（0 付费 API，脱离 Phase 6A-1a `v14` 独立推进；`v1–v13` 48 份既有回放 100% 不可破坏；`v8–v12` 不在 B1 扩写专有策略）。
   - 固定军表与快照：
     1. 官方 Aqshy 双 380 分夹具（`arena/fixtures/new_recruit/stormcast-380.json` vs `skaven-380.json`，对照金样本 `tests/fixtures/matchplay-v13-aqshy-official.jsonl`）；
     2. 1 份 `v13` 原创战局快照（校验原版与官方 Aqshy 双计分路径适配）；
     3. 固定小桌正反边界微场景：普通走位、绕障窄路、混合/椭圆底盘、20 模连贯性、Aqshy Twist 目标被移除、动态派系地形销毁、**同 `state.version` 不同位姿/修正的缓存隔离负例**、以及无解/超时边界用例；
     4. 大桌诊断快照（仅做性能诊断观测，不作 B1 阻断门禁）：`output/phase5e2b1/acceptance/replay.jsonl`（105 模）与 `output/stress_2000pt/m5/run/replay.jsonl`（153 模）。
2. **允许与禁止改动边界（已锁定 D4=A）**：
   - **允许**：新增 `arena/brain/{__init__.py, knowledge.py, candidates.py, evaluator.py, probe.py}`（独立离线探针以 `.venv/bin/python -m arena.brain.probe` 运行）、`tests/test_brain_b1*.py`、B1 固定快照测试夹具与离线评估报告产物（例如 `output/brain_b1/`），以及代码端按协作规则在交付后更新 `docs/00-project-status.md` 与 `docs/feedback/` 回执。
   - **严禁**：修改 `arena/model.py`（含严禁给 `Unit` 加 `points`）、`arena/engine.py`、`arena/battle.py`、`arena/replay.py`、`arena/season_v10.py` 核心回放/哈希逻辑；**严禁修改 `arena/__main__.py` 与 `arena/match_cli.py`**（正式 CLI 留 B2a）；严禁修改 `arena/tts/arena.lua` 与 `hud.xml`；严禁任何外部联网或 DeepSeek API 调用；严禁把 Phase 6A-1a 的菜单重构作为 B1 隐含工作。
3. **B1 交付物清单**：
   - `arena/brain/knowledge.py`：外置 `ValuationTable`（绑定 `(rules_revision, source_digest, unit_id)`，区分 `reviewed_base`/`exported`/`heuristic_fallback`/`unknown`，支持动态存活战力、`replacement_of` 谱系、预备队与零点实体边际价值）+ 静态板拓扑与增量覆盖层 + 静态武器档案。
   - `arena/brain/candidates.py`：少量高价值移动候选（目标圈/掩体/威胁边界/屏护线/绕障提示，经 `move_preview.preview()` 权威校验）+ v9/v13 合法分火与暴击组合枚举；全量区分报告 `native_legal / repaired_legal / unsolved / timeout`。
   - `arena/brain/evaluator.py`：薄版 v13 局面价值函数 $V(s)$ 与可解释 `ScoreBreakdown`，控点与主分对照 `season_v10.end_scoring` / `aqshy_official` 黄金谓词，伤害/暴露预测经共享 `attack_math`/`attack_v8` 显式传 `attack_mode`/`ability_source` 与条件 Ward 分量。
   - `arena/brain/probe.py`（及离线报告）：可复现执行 B1 全套固定用例（`.venv/bin/python -m arena.brain.probe`），输出合法率、覆盖率、偏差分布、控制/伤害误差、冷/热缓存等价性、33 模热路径与 105/153 模诊断 P95。
4. **B1 硬性放行门槛（DoD，已锁定 D3=A）**：
   - 既有 **339/339 单测** + 新增 B1 全套单测全绿；
   - 全部 **48/48 份 `v1–v13` 回放**原件 SHA-256、配置摘要与复原终局 100% 不变；
   - 输出候选 **100% 通过权威引擎校验**，所有固定有解案例候选覆盖率 **100%**（每例 ≥ 1 个可提交解），原生/修复/无解/超时分母全量可审计；
   - 走位修复偏移均值 **≤ 0.5″**（参照口径：采样目标锚点 vs 权威逐模落位质心；原生合法计 `0″`，严禁丢弃失败例）；
   - 静态/动态几何缓存通过全部冷/热等价负例测试（同 `state.version` 零串味）；
   - **33 模热路径单次 `V(s)` 评估 P95 < 3.0 ms**（不含完整菜单构造；标明机器与冷/热口径），105/153 模大桌独立输出诊断读数。

---

<a id="b2a-freeze-order"></a>

### 7.2 Phase B2a 冻结开工单（✅ `已独立验收通过 · d24d5d5`）

> **当前状态**：✅ **`已独立验收通过（0 返工）`** — 2026-11-30 由代码端交付（commit `d24d5d5`），PM 已完成独立审计签字，详见 [brain-b2a-acceptance.md](../handoffs/brain-b2a-acceptance.md)。以下保留原冻结契约作为审计依据。

1. **核心范围**：
   - 在 `arena/brain/` 下实现插件式选手 `BrainPlayer` 与全量 38+2 窗口确定性路由器/执行器（如 `compiler.py`、`player.py`，复用 B1 `knowledge.py` / `candidates.py` / `evaluator.py`）；
   - 在 `arena/match_cli.py` 做最小向后兼容接入：
     - `--red` / `--blue` 扩充枚举加入 `"brain"`（默认值保持 `"script"`）；
     - 新增 `--brain-profile`（B2a 支持 `pure-search`，默认 `pure-search`）；
     - `--short` 与 `brain` 互斥报错；`pure-search` 绝不调用 `read_api_key()`；
     - 在 `metrics.json` 向后兼容新增 `brain_metrics`（按 `decision_kind` 与策略分类统计窗数、重试/兜底/保守降级次数、分项耗时与 `model_calls: 0`）。
2. **全量 38 选手窗 + 2 裁判窗契约**：
   - 严格按复合路由键 `(rules_revision, decision_kind, available_action_types, decision.side)` 分派；
   - 显式追踪 5 类策略标签：`forced`（单项非移动或强制开窗/掷骰/反噬直出）、`strategy`（B1 候选+`Evaluator` 评分择优）、`conservative`（预算耗尽/未知能力安全兜底至已验证合法菜单项）、`referee`（`magic_judge`/`ruling` 严禁选手代发，若误传入明确抛 `ValueError`）、`unsupported`（空菜单等异常明确报错，绝不无限重试）；
   - 关键窗口语义必须落地：`priority` 区分 `Initialize`/`RollPriority`（`forced`）与 `ChoosePriority`（`strategy`）；`end_turn` 由双方按 `Decision.side` 复用；`allocate_attacks` 锁 `attack_id` 且禁换武器/重掷；`shooting_opponent` 支持反应流内随机攻击；`allocate_damage` 综合评估控点、连贯性与战力而非机械保特职；`select_damage_pool` 遵循 v12+ `pool_id`/owner/continuation；
   - `BrainPlayer` 须实现 `live.py:play_window()` 的 `max_attempts`、`record_fallback`、`record_accepted` 协议，无需修改 `arena/live.py`。
3. **允许与禁止改动边界**：
   - **允许**：新增 `arena/brain/{compiler,player}.py`（及必要只读辅助模块）、`arena/match_cli.py` 最小接线、`tests/test_brain_b2a*.py`、离线报告 `output/brain_b2a/report.json`、代码端更新 `docs/00-project-status.md` 与 `docs/feedback/brain_b2a_feedback.md`。
   - **严禁**：修改 `arena/model.py`、`arena/engine.py`、`arena/battle.py`、`arena/live.py`、`arena/replay.py`、`arena/season_v10.py`、`arena/agent.py`、`arena/tool_agent.py`、`arena/tts/arena.lua`、`arena/tts/hud.xml`、PM 文档 `docs/specs/*` 与 `docs/roadmap.md`；**0 付费 DeepSeek API 与 0 外部联网**。
4. **B2a 硬性放行门槛（DoD）**：
   - 既有 **355/355 单测**（含 B1 全套）+ 新增 B2a 全套单测全绿；
   - 全部 **48/48 份 `v1–v13` 历史回放**原件 SHA-256、配置摘要与复原终局 100% 不变；
   - 定向单测覆盖**全部 38 个选手窗口 + 2 个裁判窗阻断 + 空菜单/重试防死循环**；
   - 增补真实双 380 快照上**多模单位（5 模 Liberators、3 模椭圆 Palladors、20 模 Clanrats）**的走位采样验证，报告合法率与实际质心偏移；
   - 官方 v13 Aqshy **三张地图配对五轮实战**（`into_the_fire`、`bloodstained_coasts`、`avalanche_of_ash`，双 380 表，`brain(pure-search)` vs `script` 红蓝互换共 6 场固定种子全五轮对局）：**0 非法提交、0 崩溃、0 兜底窗、0 外部 API**，6 份生成 `replay.jsonl` 100% 通过 `arena.replay.restore()`，并记录配对胜率、净 VP、分项耗时与 `brain_metrics`；
   - `arena match` 默认 `--rules 9`、`--red/--blue script` 行为 100% 不变。

---

<a id="b2b-freeze-order"></a>

### 7.3 Phase B2b 冻结开工单（✅ `已独立验收通过 · 5a23d56`）

> **当前状态**：✅ **`已独立验收通过（0 返工）`** — 2026-11-30 由代码端交付（commit `5a23d56`），PM 已完成独立审计签字，详见 [brain-b2b-acceptance.md](../handoffs/brain-b2b-acceptance.md)。以下保留原冻结契约作为审计依据。

1. **核心模块与算法契约**：
   - 新增 `arena/brain/search.py` 并集成进 `BrainPlayer`（默认 `pure-search` 开启搜索，同时支持 `search=False` 开关保留 B2a 单窗确定性基线供同种子消融对比）：
     1. **统一合作式限时与预算统计**：每个决策窗创建单一绝对截止时间（默认 `0.35 s`，不含完整菜单构造），先锁至少 1 个经引擎验证的合法根候选，再将剩余时间透传给 `SearchBudget` 与 `move_preview.preview(..., seconds=remaining)`；超时立即返回当前已验证最优候选，严禁因超时触发非法提交或兜底。`brain_metrics` 记录 `search_ms`（总量/P95）、`budget_truncations`、`nodes_expanded`、`max_depth_reached`。
     2. **零深拷贝与离散代表分支**：严格采用稀疏不可变状态共享（禁止 `model_copy(deep=True)`）与独立试投引擎；对含随机伤害/冲锋结果的分支使用少量带精确概率的离散代表状态（例如击毁 / 重创 / 存活，或冲锋成功 / 失败），并在复杂反应/伤害池/裁判边界显式截断，禁止单一期望状态盲推。
     3. **三类核心搜索**：
        - **移动 / 射击 / 锁骰后 `allocate_attacks` 有界束搜索**：深度 **1–2**、束宽 **2–4**（覆盖当前及下一同阶段待激活友军协同或一层对手威胁近似）；
        - **冲锋期望双分支试点**：`begin_charge` / `charge_reroll` 展开成功（权重 $p$）与原地失败（权重 $1-p$）两分支，计入距离、目标控点、重掷 CP 机会成本；
        - **交替近战 Minimax 试点（2–4 ply）**：在 `combat`（`begin_fight`）/ `fight_target` 中复用 `combat_v8.fight_candidates` 与 `order_of` 模拟 `Strike-first → 正常交替 → Strike-last`，优先激活能抢先削弱/击杀尚未出刀敌军的交战点。
     4. **通用战术微决策升级（严禁按残局名称硬编码）**：
        - `rally`：结合 `tactics.rally_summary` / 精确期望回血与回模概率对比 CP 影子价值；
        - `move` / `begin_maneuver`（撤退 vs 守点）：权衡撤退致命伤 + 失点成本 vs 留守控点与战力；
        - `move` 候选补充：确保涵盖林地/遮蔽位、`Guarded Hero` 护卫位及绕墙航点目标位，与 `Evaluator` 联动；
        - `reaction`：综合 All-out Attack / Defence 期望伤害差与目标生存跃迁对比 CP 影子价值；
        - `choose_priority`：按双方威胁距离、控点与双回合节奏评估先/后手收益。
2. **允许与禁止改动边界**：
   - **允许**：新增 `arena/brain/{search.py, accept_b2b.py}`、更新 `arena/brain/{compiler,player,candidates,evaluator}.py`（须保住 B1 探针与 B2a 全部测试不退化）、新增 `tests/test_brain_b2b.py`、输出 `output/brain_b2b/report.json`、更新 `docs/00-project-status.md` 与 `docs/feedback/brain_b2b_feedback.md`。
   - **严禁**：修改 `arena/model.py`、`arena/engine.py`、`arena/battle.py`、`arena/live.py`、`arena/replay.py`、`arena/season_v10.py`、`arena/agent.py`、`arena/tool_agent.py`、`arena/phase4_puzzles.py`（只读复用）、`arena/tts/arena.lua`、`arena/tts/hud.xml`、PM 文档 `docs/specs/*`、`docs/roadmap.md`、`docs/handoffs/*-acceptance.md`；**0 付费 DeepSeek API 与 0 外部联网**。
3. **B2b 硬性放行门槛（DoD）**：
   - 全量单测全绿（既有 367/367 + 新增 B2b 单测，覆盖有界束搜索、冲锋双分支、交替近战 Minimax、统一预算截断零兜底、无深拷贝隔离性）；
   - 全部 **48/48 份 `v1–v13` 历史回放**与 B1 探针 100% 通过；
   - **Phase 4 原版 8 道残局（`arena.phase4_puzzles.positions()`，v8 固定版本，0 API）**：离线零模型得分 **≥ 7/8**，并逐题记录决策与理由（严禁按残局名硬编码）；
   - **官方 v13 三图配对验证（`into_the_fire`、`bloodstained_coasts`、`avalanche_of_ash`，双 380 表，固定种子 12，红蓝互换）**：
     1. **B2b vs `script`（6 局）**：6/6 打满五轮无损复原，**0 非法提交、0 崩溃、0 兜底、0 API**，记录配对胜率、净 VP、预算截断与分项耗时；
     2. **B2b（`search=True`）vs B2a（`search=False`）同种子配对消融（6 局）**：6/6 打满无损复原，输出配对胜率与净 VP 差，验证搜索层正向贡献（或诚实定位分图差异）。

---

<a id="b3a-freeze-order"></a>

### 7.4 Phase B3a 冻结开工单（✅ `已独立验收通过 · fa4532a`）

> **当前状态**：✅ **`已独立验收通过（0 返工）`** — 2026-11-30 由代码端交付（commit `fa4532a`），PM 已完成独立审计签字，详见 [brain-b3a-acceptance.md](../handoffs/brain-b3a-acceptance.md)。以下保留原冻结契约作为审计依据。

1. **核心模块与协议契约**：
   - **`arena/brain/intents.py`**：
     - 冻结 Pydantic 模型（继承 `arena.model.Data`）：`GoalKind`、`Stance`、`UnitIntent`、`PhasePlan`（及结构化校验辅助 `validate_phase_plan(plan, state, side)`）；
     - 严格跨字段与实盘状态合法性校验：拒绝幻觉 `unit_id`、`target_unit_id`、`protect_unit_id`、`target_objective_id`、非本方/已行动单位进入 `activation_order`、以及已被 Aqshy Twist 移除的目标 ID。
   - **`arena/brain/llm.py`**：
     - 独立 DeepSeek V4.1 HTTP 协议适配器（**不改动 `arena/agent.py` / `arena/tool_agent.py`**），支持可注入传输函数 `transport` 供离线 Mock 与实网复用：
       - 原生 HTTP JSON 顶层传 `thinking: {"type": "enabled" | "disabled"}`；开启思考时显式传 `reasoning_effort`（`"low" | "high" | "max"`）并**省略 `temperature`、`presence_penalty`、`frequency_penalty`**；Flash 仅思考模式允许 `top_p`（`0.95–1.0`）；
       - **视觉能力门禁**：`deepseek-flash` 允许附加图像；`deepseek-v4-pro` **禁止图像输入**（若对 Pro 请求图像，显式拒绝或安全降级为纯文本并留痕）；
       - 强制 `response_format: {"type": "json_object"}`；**仅对 `message.content` 做 JSON 与 Pydantic 校验**（不执行 `reasoning_content`）；`completion_tokens_details.reasoning_tokens` 仅记录观测，**绝不叠加到 `completion_tokens` 重复计费**；
       - 完整处理空响应、截断（`finish_reason == "length"`）、非法 JSON、Schema 校验失败、幻觉 ID、拒绝、HTTP 4xx/5xx、超时与缺失 `usage`。
     - **最坏情况预授权硬预算 `BrainBudget`**（线程安全 `Lock`）：
       - 支持**每方上限 + 整场/全局上限**（允许设为 `None` 表示无硬封顶用于已授权自由实测，但仍完整记账）及调用/重试上限；
       - 预授权按**零缓存命中 + 保守 UTF-8 文本与协议开销 + 图像上界（1,024 tok/图）+ 本次 `max_tokens`** 在公开峰时费率下全额预留；收到真实 `usage` 后按实结账；**超时或缺失 `usage` 时保留预留额不退回**，独立输出 `confirmed_peak_usd` 与 `unconfirmed_reserved_usd`；`2×历史均值` 仅作软预测字段，绝不用于放行硬上限。
   - **`arena/brain/operational.py`**：
     - 构造面向 Prefix Cache 复用的稳定 `system` 前缀（规则/军表摘要/L0 相关对位切片/`PhasePlan` JSON Schema 与示例）+ 紧凑动态阶段状态消息（可选附加战术图）；
     - 仅在本方主阶段（`hero`/`move`/`shooting`/`charge`/`combat`/`end_turn`）首次需要策略决策时调用 L2 生成 `PhasePlan`（`forced` 窗、裁判窗与反应微窗绝不调 L2）；支持 `stale_plan` 过期判定（轮次/回合/阶段切换、目标死亡或已被移除、计划单位已行动）与单阶段重规划次数上限；
     - 将有效 `PhasePlan` 编译为对 B2b `search_command` 的偏好权重/候选聚焦（引导激活顺序、`focus_fire_order`、占点/遮蔽/屏护移动偏好）并按 D5=A（硬核战术解说为主 + 少量阵营风味）生成经 `public_text` 清洗的中文解说；任何 LLM/预算/Schema/过期异常均平滑降级至已验证离线 B2b `pure-search`，**保证 0 非法提交、0 崩溃、0 兜底**。
   - **`arena/brain/player.py` & `arena/match_cli.py`**：
     - `--brain-profile` 扩充为 `("pure-search", "fast", "competitive")`，**默认仍保持 `"pure-search"`**（零误触付费 API）；新增 `--thinking`（`("auto", "on", "off")`，默认 `"auto"`）、`--brain-vision`（默认关闭，供 B3b 对照）与 `--brain-budget-usd`（可选硬封顶）；仅当任一方为 `brain` 且 profile 属于 `{"fast", "competitive"}`（且未注入离线 transport）时读取 `api_key`；
     - 在 `metrics.json` 的 `brain_metrics` 中记录 L2 调用数、`reasoning_tokens`、缓存命中率、`confirmed_peak_usd` / `unconfirmed_reserved_usd`、`llm_ms`、Schema/过期/异常降级计数，并向对局输出目录写入可复盘的 `brain_trace.jsonl`（不改动 `replay.jsonl` 格式）。
2. **允许与禁止改动边界**：
   - **允许**：新增 `arena/brain/{intents.py, llm.py, operational.py}`，更新 `arena/brain/{player.py, search.py, compiler.py}` 与 `arena/match_cli.py`，新增 `tests/test_brain_b3a.py`，更新 `docs/00-project-status.md` 与 `docs/feedback/brain_b3a_feedback.md`。
   - **严禁**：修改 `arena/model.py`、`arena/engine.py`、`arena/battle.py`、`arena/live.py`、`arena/replay.py`、`arena/season_v10.py`、`arena/agent.py`、`arena/tool_agent.py`、`arena/tts/arena.lua`、`arena/tts/hud.xml`、PM 文档；**B3a 验收全程 0 真实联网与 0 付费 DeepSeek 调用**。
3. **B3a 硬性放行门槛（DoD）**：
   - 既有 **377/377 单测**（含旧 `ai`/`tool-ai` 全套回归）+ 新增 `tests/test_brain_b3a.py` 全绿；
   - 离线假客户端单测覆盖全部异常与边界：并发 `BrainBudget` 预留与结算、超时/缺 usage 保留预留额、Pro 禁图、思考模式省略 `temperature`/惩罚项、`reasoning_tokens` 不重复计费、空/截断/畸形 JSON、幻觉 ID、过期计划失效、服务异常平滑降级至已验证 B2b 动作；
   - 端到端离线 Mock 五轮 v13 对局通过：证明 `PhasePlan` 确实引导跨单位激活顺序/集火与中文解说，生成 `brain_trace.jsonl` 且 `replay.jsonl` 经 `arena.replay.restore()` 无损复原，0 非法/0 兜底/0 崩溃/0 外部请求；
   - 全部 **48/48 历史回放**与 B1 探针继续 `PASS`，`arena match` 默认 `--rules 9`、`--red/--blue script`、`--brain-profile pure-search` 保持不变。

---

<a id="b3b-freeze-order"></a>

### 7.5 Phase B3b 冻结开工单（✅ `已独立验收通过 · f711b5b`）

> **当前状态**：✅ **`已独立验收通过（0 返工）`** — 2026-11-30 由代码端完成真实 DeepSeek V4.1 Flash 阶梯联调与配对实测（commit `f711b5b`），PM 已完成独立审计签字，详见 [brain-b3b-acceptance.md](../handoffs/brain-b3b-acceptance.md)。以下保留原冻结契约作为审计依据。

1. **核心试验设计（`arena/brain/accept_b3b.py` → `output/brain_b3b/report.json`）**：
   - **阶段一 · 三阶真实 API 协议阶梯联调**（使用 `DeepSeekClient(api_key=read_api_key())` 对固定官方 v13 双 380 快照的 `move` 与 `shooting` 窗口实测）：
     1. **Stage 1（纯文本 JSON）**：`deepseek-flash` + `thinking=False`；
     2. **Stage 2（Thinking + JSON）**：`deepseek-flash` + `thinking=True`（`reasoning_effort="low"` 与 `"high"` 对照）；
     3. **Stage 3（Thinking + JSON + Flash PNG）**：`deepseek-flash` + `thinking=True` + 附加实绘 PNG；
     - 逐次记录真实 `request_id`、`response_model`、`finish_reason`、`llm_ms`、合法 JSON/Schema/ID 通过率、`prompt_tokens`、`cached_tokens`、`completion_tokens`、`reasoning_tokens`、`confirmed_peak_usd` 与 `unconfirmed_reserved_usd`；若实网暴露协议/提示/`max_tokens` 细节问题，就地在 `arena/brain/{llm,operational}.py` 修补并补齐离线回归单测（`unittest discover -s tests` 保持 0 实网请求）。
   - **阶段二 · 官方 v13 配对五轮实测摸底**（使用阶段一验证稳定且效果最佳的 Flash 配置，固定种子 12，双 380 分表，官方 Aqshy 三图 `into_the_fire`、`bloodstained_coasts`、`avalanche_of_ash` 红蓝互换）：
     1. **6 局 `Brain(L2 Flash)` vs `tool-ai`（真实 DeepSeek Flash）**（若未改动的既有 `tool-ai` 在 v13 新窗发生不可恢复异常，严禁改动 `tool_agent.py`，诚实记录异常明细并补跑满 6 局 `Brain(L2 Flash)` vs `B2b(pure-search)`）；
     2. **至少 2 局同种子消融 `Brain(L2 Flash)` vs `B2b(pure-search)`**（例如 `into_the_fire` 红蓝互换），直接量化 L2 规划对纯搜索的净 VP、激活顺序与集火协同增量。
2. **允许与禁止改动边界**：
   - **允许**：新增 `arena/brain/accept_b3b.py`、针对实网协议发现对 `arena/brain/{llm,operational,player,search}.py` 做必要修补并补离线单测 `tests/test_brain_b3b.py`、输出 `output/brain_b3b/` 实测产物、更新 `docs/00-project-status.md` 与 `docs/feedback/brain_b3b_feedback.md`。
   - **严禁**：修改 `arena/model.py`、`arena/engine.py`、`arena/battle.py`、`arena/live.py`、`arena/replay.py`、`arena/season_v10.py`、`arena/agent.py`、`arena/tool_agent.py`、`arena/tts/arena.lua`、`arena/tts/hud.xml`、PM 文档；**严禁在 `tests/` 常规单测中发起真实外部网络请求**。
3. **B3b 硬性放行门槛（DoD）**：
   - 阶段一三阶真实 API 联调全部拿到真实回包并输出完整对照表（响应模型、耗时、token/思考 token、缓存命中率、合法率、真实费用）；
   - 阶段二所有完成对局的 `replay.jsonl` 经 `arena.replay.restore()` 100% 无损复原；Brain 侧 **0 非法提交、0 崩溃、0 兜底**；
   - `brain_trace.jsonl` 与回放日志中可核查出真实的**跨单位协同证据**（如 L2 引导的激活顺序、集火目标或保点站位 + 清洗后中文解说），并完整汇总 `confirmed_peak_usd` 与 `unconfirmed_reserved_usd`；
   - 全量离线单测全绿（390+ 项，0 实网请求），48/48 历史回放与 B1 探针继续 `PASS`，默认 CLI 与 TTS 文件零改动。

---

## 8. 风险识别与应对预案

| 风险项 | 触发场景 | 缓解措施 |
| --- | --- | --- |
| **大桌完整移动菜单耗时过长（8+ 秒）拖垮端到端耗时** | 105–153 模场景调用完整 `choose_actions` | 1. B1/B2 性能口径将菜单构造与搜索评估分离计量；<br>2. 优先复用 Phase 6A-1a 交付的 `engaged_units` AABB/局部缓存，或后续冻结有界菜单接口；<br>3. 搜索节点严格用稀疏 `model_copy`（~0.005 ms），严禁深拷贝。 |
| **缓存污染或跨分支对象复用导致幽灵几何判断** | 同 `state.version` 试探分支或 `id(state)` 复用 | 强制按真实实体位姿/朝向/高程/地形/规则修正快照建键 + 有界 LRU + B1 冷/热等价负例单测锁死。 |
| **开启 `thinking` 后长尾请求或超时穿透预算** | L1 输出大量思考 token 或网络超时未返回 `usage` | 1. 硬预算采用最坏情况全额预授权，超时保留预留额并限重试；<br>2. 设置单次超时与 L1/L2 重规划冷却，超时平滑降级由 L3 纯搜索接管当窗。 |
| **LLM 战略幻觉或非法 JSON / 过期状态** | 模型输出不存在的 ID、截断 JSON 或跨半场不可达目标 | `content` 严格 Pydantic + 跨字段 ID 校验；不可达意图由 `compiler.py` 降级为沿最短走廊的 `stage_charge`；异常时无条件回退到已验证 L3 候选。 |
| **新战卷能力（v11–v13/v14）未被 $V(s)$ 显式建模** | 新增传送、祈祷或未知原语 | L0 读取已审核能力元数据摘要供上层感知，未知/高风险窗口按 `conservative` 策略与权威校验兜底，绝不伪造动作。 |

---

<a id="brainagent-decisions"></a>

## 9. 已拍板决策记录（2026-11-30 用户确认）

| 编号 | 决策项 | 已定结论 |
| --- | --- | --- |
| **D1** | 全局排期与并行策略 | **选项 A**：立即冻结离线 B1 并授权开工（脱离 6A-1a 独立基于 v13 推进；v14 与菜单优化待 6A-1a 交付后按需对接）。 |
| **D2** | 主攻规则版本与向下兼容 | **选项 A**：首验与核心能力锚定 `v13`（官方 Aqshy 双 380 表 + 原创 v13 快照）；硬守 `v1–v13` 48 份回放 100% 不变；`v8–v12` 仅在 B2 复验 Phase 4 原版 8 残局。 |
| **D3** | B1 离线验收硬门槛 | **选项 A**：输出候选 100% 权威合法、固定有解例 100% 覆盖、全分母可审计修复偏移均值 ≤ 0.5″；33 模热路径单次 `V(s)` P95 < 3.0 ms（不含完整菜单），105/153 模单列诊断报告。 |
| **D4** | B1 最小 CLI 边界 | **选项 A**：B1 仅交付 `arena/brain/` 模块、`tests/` 与独立探针 `.venv/bin/python -m arena.brain.probe`，零改动 `arena/__main__.py` 与 `match_cli.py`（正式 CLI 接入留 B2a）。 |
| **D5** | 中文解说风格 & TTS 排期 | **选项 A + A**：解说采用“硬核战术解说为主 + 少量阵营风味”；继续保持 TTS 表现层暂缓，B4 仅验离线轨迹与术语，TTS 环回与 20 条 v13 Aqshy 字幕并入后续 TTS 重启专项。 |
| **D6** | 后续 B3b/B4 付费预算框架 | **已同意**：当前保持 0 付费；后续 B3b/B4 联调采用最坏情况预授权硬封顶，并按每方 / 整场 / 联赛三级单独审批具体美元限额。 |
