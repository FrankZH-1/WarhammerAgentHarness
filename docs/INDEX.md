# 战锤推演项目交接入口

更新于 2026-11-28。新对话先读本页，再读对应模块规格和[主线台账](specs/engineering_playbook.md#main-ledger)。模块对话负责本线的需求与评审，项目总对话协调跨线取舍。冻结规格、开发授权、工程交付、独立验收分别记录。

## 当前工作线

| 模块 | 状态与依赖 | 接手入口与第一步 |
| --- | --- | --- |
| **Phase 6A-1a · v14 目录、双格式军表、补丁、回放与移动性能** | 中间层主线。契约已冻结，暂缓开工。 | [6A-1a 冻结规格](specs/phase6_architecture.md#phase6a1a) · [Round 2](feedback/p6_eval_2_answer.md)。先核对 48 份基线和正反验收清单，等待本片授权。 |
| **Phase 6A-1b · 调试与独立日志审计** | 契约已冻结，暂缓开工。依赖 6A-1a 的只解析读取、快照与溯源标识，并须等待 6A-1a 独立验收。 | [6A-1b 冻结规格](specs/phase6_architecture.md#phase6a1b) · [Round 1 审计设计](feedback/p6_eval_1_answer.md)。先列五场日志覆盖矩阵及篡改负例，等 6A-1a 工程交接。 |
| **Phase 6 后续 · 原语、赛季地图、种族扩展** | 依赖 6A-1。路线已排定，各开发切片待单独授权。 | [Phase 6 路线图](specs/phase6_architecture.md#phase6-roadmap)。先按当前前置版本细化下一切片的样例和验收。 |
| **BrainAgent · 选手策略与战术搜索** | PRD 草案，B1 未授权。复用现有引擎和 ToolAgent 基线。与 Phase 6 的实施先后、是否并行及首验版本待用户决定。 | [BrainAgent PRD 与交接](BrainAgent-PRD与架构设计.md#brainagent-handoff) · [ToolAgent 基线](阶段性开发指导.md#toolagent-baseline)。先评审离线 B1 的范围、输入和验收，不预设付费或 TTS 工作。 |
| **v13 Aqshy · 军表、规则回归与 2000 分审计基线** | 5E 与专项已验收结项。实际 2000 分输入为 New Recruit 格式夹具，原始网页导出兼容证据待补。 | [专项总案及终验](specs/stress_2000pt_dossier.md) · [5E 工程回执](feedback/v13_engineering_baseline.md) · [三项修补](feedback/stress_2000pt_bugfix_feedback.md)。复用时先确认实际预检军表、回放与对应验收批次。 |
| **TTS · 实时与复盘** | 现有回归维护。表现层专项暂缓，等待用户恢复授权。 | [TTS 交接](阶段性开发指导.md#tts-handoff)。遇到问题先区分 TCP 环回和本机实机证据，记录回归范围。 |
| **对话接入与模块分线** | 本轮授权止于文档交接。 | [App Server 对接说明](Codex-当前对话对接说明.md)。新模块对话先从本页和模块规格接手，历史线程协议用于查证旧决定。 |

## 需要用户决定

1. **Phase 6A-1a 是否解除暂停并开工。** 6A-1b 在前片独立验收及工程交接后单独确认。
2. **BrainAgent B1 的排期和权限。** 选择继续只读评审、与主线并行做离线 B1，或等哪个里程碑后启动。同步确认首验用现有 v13，还是将 v14 纳入首验，以及向下兼容范围。
3. **BrainAgent 的产品验收取舍。** 确认 B1 的离线指标。后续涉及模型、联赛和反思功能时，另定调用及预算上限。解说风格和 TTS 验收安排见 [PRD 待确认项](BrainAgent-PRD与架构设计.md#brainagent-decisions)。
4. **何时恢复 TTS 表现层专项。** 现有回归继续按手册维护。BrainAgent 草案中的观战目标随同这个决定排期。

工程实现、测试结果和技术限制见代码 Agent 回执及其产物。需求记录与工程记录存在出入时，保留两边出处，在[主线台账](specs/engineering_playbook.md#main-ledger)标注待核实。当前已归档既有基线回执，尚未收到 6A-1a、6A-1b 或 BrainAgent 的新工程交接。

## 已变更的旧要求

| 旧要求或提议 | 当前口径与依据 |
| --- | --- |
| 聊天曾要求同时做 3A3；曾考虑本地下载模型权重 | 用户随后把 3A 缩回 **3A1 和 3A2**，并指定使用 DeepSeek API 测试。现阶段仍沿用零付费默认，历史测试授权按批次结清。 [早期开发记录](阶段性开发指导.md) · [额度与 API 规则](specs/engineering_playbook.md#working-rules) |
| 批次 1 初稿提议连贯增加 3″ 垂直门槛、允许穿过未让位的队友、冲锋声明绑定单一目标 | 后续开发指令改为 **½″ 水平连贯、逐模顺序占位、无预设目标冲锋**。普通移动以可见交战判定，TTS 只消费权威落点。 [批次 1 评估](feedback/b1_eval_feedback.md) · [实际规则基线](../README.md#v7--移动连贯性与冲锋) |
| 早期优先扩大 TTS 表现和真人界面；曾通过运行时 Judge 处理规则 | 自 5E 起集中在中间层，TTS 专项暂停。当前 Phase 6 的目录采用已审核定义，非法或未知规则走预检门禁。早期 Judge 与 TTS 设计作为旧版本依据保留。 [现行手册](specs/engineering_playbook.md#working-rules) · [6A-1a 冻结规格](specs/phase6_architecture.md#phase6a1a) |
| Phase 6 Round 1 拟合并底座、调试器与审计器，早期蓝图曾把余七图并入原语切片 | Round 2 收敛为 **6A-1a → 6A-1b**，原语分片，余七图单列 6A-M。已冻结规格，等待用户指令开工。 [Round 2](feedback/p6_eval_2_answer.md) · [现行路线](specs/phase6_architecture.md#phase6-roadmap) |

## 历史证据与替代关系

| 资料 | 当前用法 |
| --- | --- |
| [阶段性开发指导](阶段性开发指导.md) · [README](../README.md) | 保留 3A–5C 的演进和运行方法。当前主线、开工状态和阶段 6 验收以[手册](specs/engineering_playbook.md)及[冻结规格](specs/phase6_architecture.md)为准。早期文中出现的 v8 默认、待开发能力及 TTS 先行顺序属于对应历史批次。 |
| [Phase 6 Round 1](feedback/p6_eval_1_answer.md) · [Round 2](feedback/p6_eval_2_answer.md) | 保留诊断和取舍依据。Round 1 的合并施工范围已拆为 6A-1a 和 6A-1b，以冻结规格第六节执行。 |
| [5E 规格](specs/batch_5e_spec.md) · [5E-1 Round 1](feedback/b5e_eval_1_answer.md) · [Round 2](feedback/b5e_eval_2_answer.md) · [5E-2 评估](feedback/b5e2_eval_answer.md) | v13 历史决策。5E-2b 的正式交付见[工程回执](feedback/v13_engineering_baseline.md)，地图条文来源见 [Aqshy 核验底稿](specs/aqshy_2026_27_sources.md)。专项三项规则修补以[修补回执](feedback/stress_2000pt_bugfix_feedback.md)为准。 |
| [5D 规格](specs/batch_5d_spec.md) · [Round 1](feedback/b5d_eval_1_answer.md) · [Round 2](feedback/b5d_eval_2_answer.md) | v12 的战团、派系地形、替换和伤害计划历史契约。 |
| [5B / 5C 路线](specs/roadmap_5b_5c.md) · [5A](feedback/b5a_eval_feedback.md) · [5B](feedback/b5b_eval_feedback.md) · [5C](feedback/b5c_eval_feedback.md) | v9–v11 的规则演进。旧版额度与暂停措辞由现行工程手册接替。 |
| [批次 1](feedback/b1_eval_feedback.md) · [批次 2](feedback/b2_eval_feedback.md) · [批次 3](feedback/b3_eval_feedback.md) · [批次 4](feedback/b4_eval_feedback.md) | 早期核心机制、TTS 和 ToolAgent 的评估记录。过期试验预算和实现建议保留作历史依据。 |

## 新对话启动词

> 你接手战锤项目的【模块名】，项目根目录是 `/Users/zhaoyifei/Documents/ChatGPT/战锤`。先读 `docs/INDEX.md`、`docs/specs/engineering_playbook.md` 的主线台账，以及索引中本模块链接的规格和最近评估或工程交接。你这轮负责本模块的需求、范围、依赖、验收和待拍板问题。第一步按模块规格开头的“接手第一步”，列出已定事项、需向代码 Agent 核实的工程事实、需用户决定的问题，并附出处。工程状态以代码 Agent 回执为依据。当前开工权限按索引及用户明确指令执行。涉及其他模块的取舍回报项目总对话。
