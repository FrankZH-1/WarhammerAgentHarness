# 战锤推演智能体（BrainAgent）PRD 与详细技术设计书

- **文档状态**：草案 v1.0（待评审）
- **适用代码基线**：`tabletop-arena`（支持 AoS4 规则修订版 `v8`–`v13`）
- **新增模块命名空间**：`arena/brain/`（CLI 选手标识 `--red brain` / `--blue brain`）
- **默认模型选型**：`deepseek-flash`（即 `DeepSeek-V4.1-Flash-1017`，按层动态开关 `thinking`），支持配置切换 `deepseek-v4-pro`

---

<a id="brainagent-handoff"></a>

## 模块交接

- **目标与本轮范围。** BrainAgent 是选手策略线。本轮限 PRD 评审、依赖核对和验收拆分。B1 草案集中在赛前知识、几何候选和局面评分，B2 的纯搜索五轮验收以及 B3–B5 的模型、策略和联赛属于后续里程碑。
- **已定边界。** 项目目前优先维护规则中间层。AI 走同一套引擎命令与规则校验，Python 推演可以脱离 TTS，TTS 表现层专项保持暂停。付费 DeepSeek 需单独授权。Phase 4 的试验额度仅覆盖当时试验。参见[项目手册](specs/engineering_playbook.md#working-rules)与 [ToolAgent 验收基线](阶段性开发指导.md#toolagent-baseline)。
- **依赖和开工状态。** Phase 6A-1 是目录与回放主线，BrainAgent 不在其交付门禁中。现有 v13 工件可供 B1 离线评审。若要使用 v14 目录或拓展决策窗，须等相应接口交接后另行验收。是否以 v13 起步、与 Phase 6 并行还是顺序实施，由用户决定。**B1 尚未获准开工。**
- **验收状态。** 正文的模型、走位偏移、耗时、胜率、成本和 TTS 指标是草案提议。进入 B1 前先确认测试输入、候选合法性检查及 P95 计法。API 峰时上限和 TTS 环回的验收阶段另定，现阶段没有 BrainAgent 工程结果。
- **接手第一步。** 对照[第 7 节](#brainagent-milestones)、[第 9 节](#brainagent-decisions)和 [Phase 4 实测及遗留项](../output/phase4/summary.json)，提交一页离线 B1 范围与验收建议。先让代码 Agent 核对单位点数来源、候选／窗口 API 和预测覆盖，避免直接把草案中的输入假设转成改动。

### 待核实的工程口径

| 草案出处 | 接手时需核对 |
| --- | --- |
| §1 与 §2 的 ToolAgent 交互和指标 | 历史镜像、8 道残局和 v13 当前菜单分别取证。`8/8` 来自残局，最终补丁同版本付费镜像仍待验收。用代码 Agent 回执核对窗口和动作支持，避免把“以 v8 机制起步”当成当前覆盖结论。 |
| §5 的 API 参数和预算预留 | 模型能力、价格和可用参数须在获准联调时核实。按历史均值预留的提案是否能防止最坏情况下超出硬预算，待工程验证。 |
| §6 与 Phase 6 的 v14 契约 | 旧回放格式继续读取。v14 是否纳入 BrainAgent 首验、训练或对局矩阵仍待决定。 |
| §7 B1 点数补丁、B4 TTS 环回 | B1 是否需要新增单位点数入口由代码 Agent 核实并提交方案。B4 的环回要求与既有表现层暂停分开，由用户决定验收安排。 |

## 1. 背景与问题定义

### 1.1 现状评估
项目目前已具备完整的规则与物理底座（[model.py](../arena/model.py)、[engine.py](../arena/engine.py)、[formation_solver.py](../arena/formation_solver.py)、[attack_math.py](../arena/attack_math.py)、TTS 协议 2 增量回放），并实现了两代 AI 选手：
1. **一代 `ai`（[agent.py](../arena/agent.py)）**：从预设编号动作中单轮盲选。
2. **二代 `tool-ai`（[tool_agent.py](../arena/tool_agent.py)）**：每窗口至多 3 轮只读评估工具调用 + 140 字 `turn_plan` 跨窗口备忘。

### 1.2 核心痛点（基于 Phase 4 实测数据）
从 [mirror-summary.json](../output/phase4/mirror-summary.json) 与代码审计可见四大瓶颈：
1. **用 LLM 做连续几何盲猜**：`validate_and_repair_move` 要求模型先凭 PNG 像素猜英寸坐标再校验，导致提案平均修复偏移高达 **7.45″**（最大 **17.68″**），大量工具轮次耗费在“猜合法落点”而非“比战术优劣”。
2. **扁平逐窗口短视**：五轮比赛约 80–130 个决策窗口各自独立请求，仅靠 140 字文本传递意图，缺乏跨单位协同（如先法术减甲再集火、屏护线掩护远程、近战交替激活卡位）与五轮 VP 节奏规划。
3. **推理能力被锁死**：[tool_agent.py](../arena/tool_agent.py) 硬编码 `thinking: {"type": "disabled"}` 与 `max_tokens: 400`，在优先权双回合抉择、全局兵力分配等高维节点无法发挥 V4.1 Flash 的推理能力。
4. **规则演进断代**：`tool-ai` 停留在 `v8` 交互假设，尚未原生利用 `v9` 分火/反冲锋/掩护射击、`v10` 赛季战术卡三阶推进、`v11` 战卷传送/祈祷、`v12–v13` 派系地形（Gnawhole 穿洞/替补）与暴击专精选择。

---

## 2. 产品目标与北极星指标

### 2.1 产品愿景
打造一个**既能打出高水平桌面博弈细节（卡距、屏护、集火、CP 精算、双回合节奏），又能输出地道战锤中文解说与可视化战术意图**的分层智能体 `BrainAgent`，同时保持单局延迟与 API 成本可控。

### 2.2 量化成功指标（Success Metrics）

| 指标维度 | 现有 `tool-ai` 基线 | `BrainAgent` 目标值（v1.0） | 测量方式 |
| --- | --- | --- | --- |
| **对抗胜率（vs `tool-ai`）** | 50%（镜像基准） | **≥ 70%**（双向镜像 ≥ 20 局） | v10/v13 三张赛季地图先后手交叉对局 |
| **场均净胜 VP** | -0.5 ~ +0.5 VP | **≥ +8.0 VP**（赛季局满分节奏） | `metrics.json` 终局主分 + 战术卡分差 |
| **战术残局题库得分** | 8/8（基础题） | **≥ 90%**（扩充至 48 道进阶残局） | 含屏护、分火、反冲锋、卡 3″ 圈、双回合题 |
| **走位几何精准度** | 平均修复偏移 7.45″ | **平均修复偏移 ≤ 0.5″**（候选原生合法） | 引擎提交落点与意图采样点偏差 |
| **动作合法提交率** | 98.9%（含 1 次 fallback） | **100% 合法，0 fallback** | 50 局压力回归 |
| **单局端到端耗时** | ~173 秒 / 五轮 | **≤ 120 秒 / 五轮**（P95 窗口 ≤ 4.0s） | 多数窗口走本地毫秒级搜索，仅阶段首调 LLM |
| **单局 API 成本（峰时）** | ~$0.060 / 方 | **≤ $0.080 / 方**（谷时 ≤ $0.040） | `ApiBudget` 账本统计（含思考 token） |
| **观战可解释性** | 单句随机解说 | **100% 关键动作带意图解说 + TTS 字幕兼容** | [i18n.py](../arena/i18n.py) 术语校验与 TTS 环回 |

### 2.3 非目标（Non-Goals，v1.0 不做）
- **不修改核心规则裁决引擎**：不改动 `engine.py`、`battle.py` 的合法性判定逻辑，绝不绕过规则作弊或偷看随机数种子 `Random(seed)`。
- **不做深度强化学习训练（RL / 神经网络权重训练）**：v1.0 采用“解析概率引擎 + 启发式价值函数 + 分层 LLM 推理 + 跨局经验文本/参数调优”，不引入 PyTorch GPU 训练依赖。
- **不做赛前自由构筑（List Building）**：输入仍为既定军表 JSON 与赛季卡组（但支持赛前选战术卡与自动生成部署方案）。

---

## 3. 用户场景与交互体验

1. **CLI 自动化对局与基准评测**
   ```bash
   .venv/bin/python -m arena match --rules 13 --battleplan-id diagonal-breakthrough \
     --red brain --blue tool-ai --thinking auto --brain-profile competitive \
     --red-roster arena/fixtures/new_recruit/stormcast-380.json \
     --blue-roster arena/fixtures/new_recruit/skaven-380.json
   ```
2. **TTS 真人挑战高智商 AI（带解说与嘲讽）**
   真人通过 TTS 面板操作，`BrainAgent` 在进入新大回合或阶段时通过 `Presenter.notice()` 播报简短战略思考状态（如 `蓝方 [Brain] 正在推演第 2 轮双回合收益...`），落子时输出贴合当前战略意图的官方中文解说。
3. **赛后复盘与决策透视**
   除标准 `replay.jsonl` 外，输出 `brain_trace.jsonl`，完整记录每轮 `GamePlan`、每阶段 `PhasePlan`、每个窗口 Top-3 候选的 `V(s)` 分项得分与重规划原因，便于开发者调试“AI 为什么这么走”。

---

## 4. 系统架构详细设计

### 4.1 四层指挥体系架构图

```mermaid
flowchart TD
    subgraph PreMatch["L0 赛前知识层 knowledge.py (纯 Python, <100ms)"]
        M1["单位点数与内在价值表"]
        M2["全军对位期望伤害矩阵"]
        M3["单位战术角色分类器"]
        M4["静态地图拓扑: 掩体/隘口/目标圈"]
    end

    subgraph L1["L1 战略指挥官 strategist.py (V4.1 Flash 开启 Thinking)"]
        G1["五轮 VP 路径与战术卡排期"]
        G2["目标点兵力配属与阵型基调"]
        G3["双回合抢先手阈值与 CP 配额"]
    end

    subgraph L2["L2 阶段作战参谋 operational.py (V4.1 Flash 轻量推理)"]
        P1["本阶段单位激活顺序"]
        P2["火力与法术分配矩阵"]
        P3["逐单位结构化战术意图 UnitIntent"]
    end

    subgraph L3["L3 战术执行与搜索器 compiler + candidates + search (默认零 LLM)"]
        C1["几何候选采样器 candidates.py"]
        C2["意图编译器 compiler.py"]
        C3["局面价值函数 evaluator.py V(s)"]
        C4["阶段级期望束搜索 search.py"]
        C5["微差裁决器 tiebreaker (可选 Flash)"]
        C1 --> C2 --> C3 --> C4 --> C5
    end

    subgraph Loop["监控与记忆闭环"]
        MON["Plan Monitor monitor.py"]
        MEM["战局记忆与对手画像 memory.py"]
        PLAY["跨局经验库 playbooks.json"]
    end

    ENG["现有规则引擎 live.Decision / Engine"]

    PreMatch --> L1
    PLAY --> L1
    L1 --> L2
    L2 --> L3
    C5 -->|"Proposal(Command, 中文解说)"| ENG
    ENG -->|"Commit Events / BattleState"| MON
    ENG --> MEM
    MON -->|"战略级偏离"| L1
    MON -->|"阶段级偏离"| L2
    MEM --> L1
    MEM --> L2
```

---

### 4.2 全量决策窗口路由矩阵（对齐 `BattleState.decision_kind`）

基于 [model.py](../arena/model.py) 中全部 `decision_kind` 分支，明确每一类窗口在 `BrainAgent` 中的处理层级，做到**零遗漏、不滥调 LLM**：

| 窗口类别 | `decision_kind` 具体枚举 | 处理方式 | 是否调 LLM | 核心算法 |
| --- | --- | --- | --- | --- |
| **优先权与双回合** | `priority` | L1 战略评估 + 两分支两步推演 | **是（L1 Thinking）** | 对比“我先手压制” vs “让先手防对手下轮双回合 + 拿劣势方加成”的 $\Delta V(s)$ |
| **轮首能力/摆洞** | `start_of_round` | L3 几何评分采样 | 否 | 对 Gnawhole 候选坐标计算与敌距离、友军穿洞覆盖度与目标圈切线价值 |
| **本方主阶段窗口** | `hero`, `move`, `shooting`, `charge`, `combat`, `end_turn` | 阶段首调 L2 生成 `PhasePlan`；窗口内 L3 束搜索执行 | **仅阶段首次调 L2** | 按 `PhasePlan.activation_order` 依次把 `UnitIntent` 编译为动作并搜索最优解 |
| **对手回合反应窗** | `hero_opponent`, `move_opponent`, `shooting_opponent`, `charge_opponent`, `combat_opponent`, `end_turn_opponent` | L3 反制价值精算（Redeploy / Covering Fire / Counter-charge / 法术干预） | 仅分差 < $\epsilon$ 时 | 计算 `ΔV(s) - cp_shadow_price * cp_cost`，低于 CP 保留门槛直接关闭窗口 |
| **空间落位子窗口** | `run_place`, `retreat_place`, `redeploy_place`, `charge_place`, `pile_in`, `power_through_place`, `magic_relocate` | L3 几何候选采样 + `V(s)` 排序 | 否 | 围绕当前 `UnitIntent` 采样 8–16 个合法位姿，评估控点、接触敌模数、反击暴露 |
| **近战前能力与选目标** | `combat_abilities`, `fight_target` | L3 交替近战博弈树（2–4 ply） | 否 | Minimax 搜索双方先攻/普攻/后攻交替激活序列，优先砍尚未激活的高威胁敌军 |
| **攻防指令反应** | `reaction` | L3 解析概率净收益判断 | 否 | 调用 `attack_math` 算 All-out Attack / Defence 的期望减员差与目标存活率跃迁 |
| **伤亡与伤害池分配** | `allocate_damage`, `select_damage_pool` | L3 贪心保值求解器 | 否 | 永远先保勇士/旗手/乐手/特殊武器，并在拔模时优先维持目标圈 OC 与连贯性 |
| **骰后微决策** | `charge_reroll`, `rally_spend`, `magic_counter`, `magic_discard`, `magic_chant`, `magic_backlash`, `score` | L3 期望最大化公式 | 否 | 精确计算重掷后成功率增量、集结复活 vs 回血的期望价值、目标分配最大化 VP |

---

### 4.3 各模块细化规格

#### 4.3.1 L0 战局知识层（`arena/brain/knowledge.py`）
在比赛第 0 秒基于初始 `BattleState` 一次性构建不可变 `MatchKnowledge`（耗时 < 80 ms）：

> [!NOTE]
> **代码现状对齐补丁**：目前 [new_recruit.py](../arena/new_recruit.py) 只把总分写入 `RosterSource.points`，而 `Unit` 模型未保存单队点数。设计上采用**双轨制**：在 `Unit` 增加可选字段 `points: NonNegative | None = None`（由 `new_recruit.py` 导入时填入，旧回放默认为 `None` 完全兼容）；当 `unit.points is None` 时，L0 自动用属性公式合成**等效点数**：
> `intrinsic_value = max_health * (7 - save) * ward_factor * 2.2 + max_dpr * 6.5 + total_oc * 3.0 + (25 if is_hero or is_wizard else 0)`。

- **全对位矩阵 `MatchupMatrix`**：对每对 `(friendly_unit, enemy_unit)` 预计算满编状态下的远程/近战单轮期望伤害 `E[dmg]`、期望击杀模型数、`PPD`（每百点输出效率）以及反手交换比 `trade_ratio`。
- **单位战术标签 `TacticalRole`**：自动为双方每个单位打上主副标签：
  - `HAMMER`（高近战爆发）、`ANVIL`（高血高甲驻点）、`SCREEN`（低点多模屏障，如 20 模氏族鼠）、`SNIPER`（远程高穿甲，如次元抬枪）、`CASTER_SUPPORT`（法师/祈祷/增益英雄）、`SCORER`（高机动夺点/侧翼游走）。
- **静态地图语义层 `BoardTopology`**：利用 Shapely 预提取：
  - 每个目标点的争夺圆环多边形（v10 为 40mm 标记外扩 3″，旧版为 `radius`）；
  - 与目标圈相交的 `cover` / `obscuring` 地形交集区（黄金驻点位）；
  - 障碍物绕行关键拐点（Visibility Graph 凸顶点），直接供 L3 自动生成绕墙航点 `waypoints`，彻底解决绕墙盲猜问题。

---

#### 4.3.2 意图 DSL 与数据结构（`arena/brain/intents.py`）
严格使用继承自 `arena.model.Data` 的 Pydantic Schema，通过 JSON Schema 约束 LLM 输出：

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
    active_tactic_focus: str | None = None          # v10 当前主攻战术卡 ID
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

#### 4.3.3 几何候选采样器（`arena/brain/candidates.py`）—— 解决“盲猜坐标”的核心
取代让 LLM 拍脑袋填 `[x, y]`，针对每个 `UnitIntent` 生成 6–12 个**经过物理校验与战术标注**的候选动作：

1. **目标圈黄金点采样（`sample_objective_slots`）**：
   - 在目标争夺圈边缘向内 `0.35″`（最大化向外卡位或贴靠掩体）按极角每 `30°` 取点；
   - 若与 `cover`/`obscuring` 地形有交集，额外采样交集质心及面向敌军方向的地形内缩点（确保全员满足 `all_obscuring`）；
   - 若英雄需要 `Guarded Hero`，在友军步兵底盘外扩 `2.5″` 与目标圈的交集中采样。
2. **威胁边界卡距采样（`sample_threat_boundary`）**：
   - 计算敌方主力近战单位的“最大移动 + 期望冲锋（如 7″ 或 9″）”包络线；
   - `stage_charge` 在包络线外 `+0.25″` 且距我方下轮目标最近的弧线上采样；
   - `zone_deny` 以我方后场空隙中心布置 `spread` 阵型，使 9″ 排斥圆完全覆盖侧翼与后方目标圈。
3. **屏护线几何求解（`sample_screen_line`）**：
   - 连接 `protect_unit` 与最近敌方 `HAMMER` 的质心连线，取垂直平分方向，在被保护单位前方 `3.2″`（大于 3″ 交战范围，防止敌军连带卷入 Pile-in）用 `formation="spread"` 生成横向展开落位。
4. **Visibility Graph 自动绕障航点**：
   - 当直线段穿过 `Obstacle` 或 `no_stop` 高台陡坡时，自动从 `BoardTopology` 注入 1–3 个凸拐点作为 `waypoints`，交由现有 `move_preview.preview()` 生成精确 `Proposal`。
5. **v9 分火与 v13 暴击最优组合器（`propose_attack_allocations`）**：
   - 当单位拥有多种武器或溢出伤害明显（如高伤打残血 1 血小队）时，枚举把远程/近战不同武器槽分配给 1–2 个合法目标的组合，并在 `v13` 下自动遍历 `Crit (Mortal)` / `Crit (2 Hits)` / `Crit (Auto-wound)` 选期望杀伤最高项。

---

#### 4.3.4 统一局面价值函数 $V(s)$（`arena/brain/evaluator.py`）
对任意假设状态 $s$（相对于本方 `side`）在 **< 3 ms** 内给出标量评分与可解释分项账单 `ScoreBreakdown`：

$$
V(s) = w_{\text{vp}} \Delta \text{VP}_{\text{real}} + w_{\text{proj}} \Delta \text{VP}_{\text{proj}}(s) + w_{\text{tac}} \Phi_{\text{tactic}}(s) + w_{\text{mat}} \Delta M(s) + w_{\text{pos}} \Phi_{\text{pos}}(s) - w_{\text{risk}} R_{\text{next}}(s) + w_{\text{cp}} \Phi_{\text{cp}}(s)
$$

各项精确定义如下：
- **已落袋与当轮预期主分 $\Delta \text{VP}_{\text{real}} + \Delta \text{VP}_{\text{proj}}(s)$**：当前已得分差 + 按当前站位结算回合末主分（`season_v10.contests(s)` 或 `battle.score(s)`）的净胜期望，并按剩余轮数乘以守点稳固度系数（OC 净胜余量 $\ge 5$ 为稳固）。
- **赛季战术卡进度势能 $\Phi_{\text{tactic}}(s)$**（v10+ 激活）：读取 `season_v10.card_status(s, side)`，不仅对本回合已达成阶给满分（+5 VP），还对“距离达成下一阶仅差一次移动/冲锋”的连续几何进度赋予平滑引导分（0.0 ~ 3.5 VP 等效值），消除稀疏奖励断层。
- **兵力价值差 $\Delta M(s)$**：双方在场及可入场预备队的有效点数差。残血多模单位按存活模型占比计分；单体巨兽/英雄引入**击杀折价奖励**（压空敌方单位最后 1 点血额外奖励该单位 25% 基础价值，因为死人没有输出和 OC）。
- **空间站位奖励 $\Phi_{\text{pos}}(s)$**：
  - 远程/法师处于 `all_obscuring` 或 `guarded_hero` 的安全加分；
  - `SCREEN` 单位成功阻挡敌军冲锋通道的屏障加分；
  - 近战单位预留目标圈切入距离的机动加分。
- **下回合暴露风险 $R_{\text{next}}(s)$**：对敌方尚未行动或下回合可行动的单位，按 `E[敌射击伤害] + P(敌冲锋成功) × E[敌近战伤害]` 折算我方预期战损点数。
- **CP 影子价格 $\Phi_{\text{cp}}(s)$**：根据本回合剩余阶段与敌方潜在火力动态定价 1 CP 的保留价值（例如敌方主力尚未开火且我方主力无掩护时，保留 1 CP 用于 `All-out Defence` 的影子价值高于盲目 `All-out Attack`）。

---

#### 4.3.5 阶段级期望束搜索（`arena/brain/search.py`）
不做慢速随机 MCTS，采用贴合战锤确定性几何 + 解析骰子分布的 **Expectimax Beam Search**：

1. **普通阶段束搜索（Move / Shooting / Hero）**：
   - 搜索树深度 = 本阶段待激活友军数（通常 3–6 层），束宽 $B = 6$；
   - 每层展开当前单位的 Top-$K$（$K=5$）候选动作，用 `move_preview.project()` 推进状态（对于射击/法术，用期望伤害折算后的确定性代表状态推进，避免组合爆炸）；
   - 阶段叶节点附带**一层对手最优反击近似**（计算 $R_{\text{next}}(s)$），选出使阶段末 $V(s)$ 最大的首步动作。
2. **冲锋与交替近战专项搜索（Charge & Alternating Combat）**：
   - **冲锋序列规划**：冲锋成败高度二元化。对冲锋成功率 $p \in (0.15, 0.90)$ 的动作同时展开 `成功分支 (权重 p)` 与 `失败原地停留分支 (权重 1-p)`，自动学会“先冲稳点或先冲诱饵骗出对手反冲锋/全力防御，再冲主力锤子”。
   - **近战交替激活 Minimax（深度 4 ply）**：模拟 `Strike-first -> 正常交替选单位 -> Strike-last` 的完整顺序（复用 `combat_v8.order_of`）。AI 会自然涌现出桌面高手的核心技巧：**永远优先激活那些“敌方尚未挥刀且能被我方这一刀砍残/砍死”的交战点**，而不是去砍已经行动过的敌军。
3. **时间护栏**：全量接入现有 [search_budget.py](../arena/search_budget.py)，单窗口搜索硬上限默认 `350 ms`；超时立即返回当前已评估的最优合法候选，保证零超时崩溃。

---

#### 4.3.6 Plan Monitor、战局记忆与跨局经验库（`monitor.py` & `memory.py`）
- **Plan Monitor 重规划判定**：
  - 每次引擎推进状态后对比 `GamePlan.replan_triggers`：
    - 若发生**对手抢双回合**、**关键单位全灭**、**主攻目标点失守**或**实际 VP 落后计划 ≥ 6 分** → 标记 `dirty_l1 = True`，下一本方窗口重调 L1 `Strategist`；
    - 若发生**某单位冲锋掷骰失败**或**法术被驱散/反噬** → 标记 `dirty_l2 = True`，仅重排当前阶段剩余单位的 `PhasePlan`（例如冲锋失败后，后手单位自动改为跟进补位屏护）。
- **对手画像（Opponent Modeling）**：实时统计对手本局的 `aggression_index`（冲锋风险偏好）、`cp_hoarding_rate`（是否习惯留 CP 打反冲锋/掩护射击），注入 L1/L2 提示词。
- **跨局复盘库（`arena/brain/playbooks.json`）**：提供离线 CLI 子命令 `python -m arena brain reflect <replay.jsonl>`，用开启思考的模型分析失分回合，提炼不超过 3 条结构化对阵守则（按 `我方阵营 vs 敌方阵营 + 地图 ID` 索引），下局 L1 自动检索最多 5 条高胜率守则注入 System Prompt。

---

## 5. 模型与 API 层改造规范

### 5.1 开启 DeepSeek V4.1 Flash 思考模式
针对 [agent.py](../arena/agent.py) 与新模块 `arena/brain/llm.py` 做以下升级：

| 调用层级 | 模型 | `thinking` 配置 | `max_tokens` | 多模态 PNG 输入 | Prefix Cache 策略 |
| --- | --- | --- | --- | --- | --- |
| **L1 Strategist** | `deepseek-flash`（可选 `deepseek-v4-pro`） | `{"type": "enabled"}` | `4096` | 首轮或重规划时附带全局标注战术图 | 共享静态规则 + 军表 + L0 矩阵前缀（预计命中率 > 80%） |
| **L2 Operational** | `deepseek-flash` | 复杂阶段 `enabled`，简单阶段 `disabled` | `2048` / `600` | 仅在 `move` / `charge` 阶段附带一次 | 与 L1 完全共用同一 `system` 前缀，最大化缓存复用 |
| **L3 Tiebreaker** | `deepseek-flash` | `{"type": "disabled"}` | `300` | 否（纯结构化候选对比表） | 同上 |

> [!IMPORTANT]
> **API 兼容与成本预留修正**：
> 1. DeepSeek 开启 `thinking` 时，响应体包含 `message.reasoning_content` 与 `message.content`，且不允许随意固定极端 `temperature`（开启思考时不传 `temperature` 或按官方兼容规范处理）。`brain_trace.jsonl` 需保存 `reasoning_content` 摘要供复盘，但只对 `content` 做 Pydantic JSON 校验。
> 2. `usage` 中的 `completion_tokens` 包含了思考 token。`ApiBudget.reserve()` 不能直接按 `4096 * $1.20 / 1M` 全额冻结额度导致误停，改为：**按历史平均输出 token 的 2.0 倍做动态预留，收到回包后在 `settle()` 按真实 `completion_tokens` 精确多退少补**。

### 5.2 增强版战术视觉图（可选叠加层）
在不破坏 TTS 和现有 `render_png` 默认输出的前提下，为 L1/L2 提供 `render_tactical_png(state, topology)` 可选开关：在 1024×768 图上用半透明虚线画出目标 3″ 争夺圈、敌方主力威胁圈边界与候选落点编号（`#1`, `#2`, `#3`），让多模态模型实现“看编号选点”而非“看刻度尺猜坐标”。

---

## 6. CLI、配置与可观测性接口

### 6.1 `arena match` 新增参数（[match_cli.py](../arena/match_cli.py)）
- `--red` / `--blue`：扩充枚举为 `("script", "terminal", "tts", "ai", "tool-ai", "brain")`。
- `--brain-profile`：`competitive`（默认，最大化胜率）| `fast`（全关 L2 思考，极速对局）| `pure-search`（零 LLM 纯 L0+L3 离线模式，零 API 成本）。
- `--strategist-model`：默认跟随 `--model`（`deepseek-flash`），可单独指定 `deepseek-v4-pro`。
- `--thinking`：`auto`（默认，按层开启）| `on` | `off`。

### 6.2 新增基准与联赛入口（`python -m arena brain ...`）
- `python -m arena brain puzzles --profile competitive`：运行 48 道分类战术残局并输出分类得分雷达表。
- `python -m arena brain league --rounds 12 --maps all`：运行双向先后手自动联赛，输出胜率置信区间、场均 VP 差、偏移均值与每局美元成本。
- `python -m arena brain reflect <replay.jsonl>`：赛后复盘提炼经验条目。

### 6.3 指标与回放兼容性
- `replay.jsonl`：**100% 保持现有 v8–v13 格式不变**，所有历史回放回归清单（`replay-regression.json`）与 TTS 实机播放零改动直通。
- `metrics.json`：向后兼容现有字段，新增 `brain_metrics` 块（记录 L1/L2/L3 各层调用数、`reasoning_tokens`、重规划次数、束搜索剪枝率、平均评估耗时）。

---

<a id="brainagent-milestones"></a>

## 7. 分阶段交付路线图与验收标准（Milestones）

```mermaid
flowchart LR
    B1["Phase B1: L0 知识层 + 候选采样 + V(s)"] --> B2["Phase B2: L3 期望束搜索与纯 Python 选手"]
    B2 --> B3["Phase B3: 意图 DSL + L2 阶段参谋"]
    B3 --> B4["Phase B4: L1 战略层(开思考) + Monitor"]
    B4 --> B5["Phase B5: 48 题残局库 + 联赛调优与经验闭环"]
```

| 里程碑 | 交付模块 | 关键改动 | 硬性验收门槛（DoD） |
| --- | --- | --- | --- |
| **B1 · 几何采样与评估底座** | `knowledge.py`, `candidates.py`, `evaluator.py` + `new_recruit.py` 单队点数补丁 | 实现对位矩阵、绕障采样点生成、$V(s)$ 分项评分；单测全覆盖 | 1. 现有单元测试 + 历史回放 100% 通过；<br/>2. 采样候选合法率 100%，平均修复偏移 **≤ 0.5″**；<br/>3. 单次 $V(s)$ 评估 P95 **< 3 ms**。 |
| **B2 · 纯引擎战术执行器** | `compiler.py`, `search.py` + `--brain-profile pure-search` | 完成全 28 类 `decision_kind` 零 LLM 处理器与近战 Minimax | 1. **零 API 调用**下五轮打满 v10/v13 三张地图零报错；<br/>2. 对 `script` 胜率 **100%**；<br/>3. 现有 8 道 Phase 4 残局零 LLM 得分 **≥ 7/8**。 |
| **B3 · 意图编译与 L2 协同** | `intents.py`, `operational.py`, `llm.py`（含思考模式与预算结算） | 阶段首调 V4.1 Flash 生成 `PhasePlan`，驱动集火、屏护与激活顺序 | 1. 对现有 `tool-ai` 双向镜像 6 局胜率 **≥ 65%**；<br/>2. 日志中可验证出现先削弱后集火、残血保点等跨单位协同。 |
| **B4 · L1 战略规划与重规划** | `strategist.py`, `monitor.py`, `memory.py` + `match_cli.py` 集成 | 接入五轮战略规划、双回合推演、CP 跨回合配额与偏差触发器 | 1. 对 `tool-ai` 双向 12 局胜率 **≥ 70%**，场均净胜 **≥ +8 VP**；<br/>2. 单局峰时成本 **≤ $0.08**，单局耗时 **≤ 120s**；<br/>3. TTS 协议 2 环回含中文解说验收通过。 |
| **B5 · 题库扩建与自进化闭环** | `brain_puzzles.py`（48 题）, `league.py`, `playbooks.json` | 建立六大维度残局库、CMA-ES / 网格权重寻优与赛后复盘 | 1. 48 道进阶残局得分 **≥ 90%**；<br/>2. 消融实验证明 L1、L2、Search 各层均有正向净胜率贡献。 |

---

## 8. 风险识别与应对预案

| 风险项 | 触发场景 | 缓解措施 |
| --- | --- | --- |
| **`BattleState.model_copy` 在束搜索中成为 CPU 瓶颈** | 60–120 模大桌多单位深层展开时 Python 对象拷贝与 Shapely 多边形重建偏慢 | 1. 复用现有 `AttackGeometry` 空间包围盒缓存；<br/>2. 搜索中间层只拷贝变更的 `Unit` 元组引用（`BattleState` 其余不可变元组零拷贝共享）；<br/>3. 严格受 `SearchBudget(0.35s)` 保护，超时平滑退化为贪心 Top-1。 |
| **开启 `thinking` 后单次 LLM 思考过长拖慢实时观战** | L1 在复杂残局输出 3000+ 思考 token 耗时 8–12 秒 | 1. L1 每大回合仅触发 1 次（全场比赛仅 5–7 次），且通过 `Presenter.notice` 在 TTS 顶栏实时提示观众；<br/>2. 设置 L1 单次超时 25s，超时自动降级由 L2/L3 接管当轮，绝不断局。 |
| **LLM 战略幻觉（下达物理不可能的目标）** | L1/L2 要求移速 5″ 的步兵一回合跨半场抢敌方基地点 | `compiler.py` 编译意图时若发现目标最短路径需 > 2 回合，自动降级转换为沿最短走廊的 `stage_charge` / 推进航点，并在 `monitor` 中向下一轮反馈实际可达进度。 |
| **新战卷能力（v11–v13）效果未被 $V(s)$ 显式建模** | 新增传送、祈祷积点或特殊被动 | L0 读取 `AbilityPack` 元数据摘要传给 L1/L2，利用 LLM 的规则文本理解力下发 `ActivateAbility` / `Relocate` 意图，L3 负责落点几何合法性与基础安全性评分。 |

---

<a id="brainagent-decisions"></a>

## 9. 待确认决策项（进入开发前拍板）

1. **主攻规则版本**：B1–B4 的默认验收基准是否直接定在最新的 **`v13`（含 `v10` 赛季地图战术卡 + `v11` 战卷 + `v12` 派系地形 + `v13` 暴击选择）**，同时向下兼容 `v8–v12`？
2. **解说风格偏好**：在 TTS 观战时，`BrainAgent` 的公开解说（`commentary`）与嘲讽（`taunt`）你更倾向于**硬核战术解说风**（如“解放者卡 3″ 圈进林地遮蔽，留 1 CP 防反冲”），还是**战锤阵营角色扮演风**（雷铸神兵/斯卡文鼠人台词口吻）？
3. **是否立即启动 Phase B1**：确认后即可在 `arena/brain/` 下开始实现 B1（`Unit` 点数补丁 + L0 `knowledge.py` + 几何采样 `candidates.py` + 评估函数 `evaluator.py` 及配套单测）。
4. **与 Phase 6 的排期和 B1 验收范围**。是否允许离线 B1 并行，还是等待指定 Phase 6 里程碑。首验指标、后续付费上限和 TTS 验收安排分别确认。
