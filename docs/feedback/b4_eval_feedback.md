# Batch 4 · Codex 评估反馈

- 来源文件：`b4_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

建议批次 4 首版采用 **方案 B：结构化 JSON 工具循环，接入现有 `Player` 接口**。模型可以自由给坐标、航点和阵型。Python 在限定范围内寻找最接近原意的合法走位，模型确认后再由 `Engine.submit()` 正式提交。现有 `--red ai` / `--blue ai` 可以继续作为 A/B 基线。

本轮只读核对了仓库、现有实战指标和 DeepSeek 官方文档。项目文件未改动，未调用付费 API，未复跑单测或 TTS 实机。

## 1. 架构与文件规划

- **`arena/tool_agent.py`** 新增 `ToolAgentPlayer` 和严格 Pydantic 协议。模型每轮可返回 `call_tool`（最多两个调用）或 `commit`（编号选项或 `proposal_id` 二选一）。每方维护独立的 ≤140 字 `turn_plan`，在动作通过终检后更新，随下一窗口的动态消息发送。
- **`arena/move_preview.py`、`arena/tactics.py`** 分别负责移动预检与只读战术计算。`MoveProposal` 绑定对局、阵营、`window_id` 和 `state_version`，保存原提案、已验证命令与落位。窗口关闭后失效。
- **`arena/live.py`、`arena/prompt.py`、`arena/match_cli.py`** 增加自由走位窗口描述、按选手区分的稳定提示词、`tool-ai` 模式及预算和指标。**只有一个菜单选项仍可能有合法自由走位**，例如只列出“放弃冲锋”。快速直通须同时确认没有自由走位入口。现有 `run_match()` 先生成菜单再调用选手，大桌测试也要计入这段搜索耗时。 [选手与窗口接口](arena/live.py) · [现有提示词](arena/prompt.py) · [CLI](arena/match_cli.py)

状态、窗口和行动方由本机注入。首版保留以下五个工具。

| 工具与入参 | 返回 |
|---|---|
| `validate_and_repair_move(unit_id, destination, waypoints=[], formation="auto", pile_target=None)` | `status`、`violations`、`offset_inches`、实际质心/路径/阵型、`proposal_id`；附控点变化、攻防条件、可攻击目标和主要冲锋威胁 |
| `assess_threat_map(unit_ids=[], proposal_id=None)` | 双方单位的底盘边缘距、视线、逐对 `Cover` / `Obscuring` / `Guarded Hero`、各目标点双方 OC 与差值、射击威胁和 7″/9″ 冲锋威胁。默认摘要，指定单位可展开 |
| `simulate_combat(attacker_id, target_id, mode="auto", all_out_attack=False, all_out_defence=False, proposal_id=None)` | 可攻击性、期望实际伤害、期望减员、全灭概率、双方各花 1 CP 的边际收益及可用条件；近战另报考虑先手减员后的条件反击期望。假设走位只接受已验证提案 |
| `evaluate_charge_and_rally(unit_id, proposal_id=None)` | 2D6 概率表、已验证路线所需点数、当前实掷点数；`Rally` 的可用条件、6/7 骰分布、按治疗优先或复活优先计算的期望治疗量及复活 ≥`k` 模概率 |
| `compare_retreat_vs_hold(unit_id, retreat_proposal_id=None)` | 留守时的接战、控点和换血；撤退时的 Ward 后伤害、减员、控点变化及禁射/禁冲。未给合法撤退提案时，撤退落位收益标为待定 |

优先把**前后态对比**做进现有工具，共用同一个 `proposal_id`。例如“奥法骑士走过去后能否获得英雄护卫、还能否踩点”，一次落位校验就应给出答案。

## 2. 两个核心技术难点

### 就近修复与百毫秒目标

1. **先验原案。** 用 `Decision.move()` 构造现有命令，再按窗口复用 `movement()`、`charge_move()`、`maneuver_event()` 或 `pile_in_event()`。单位、阵营、窗口或涌入目标不合法时直接报错。冲锋与机动的修复使用当前窗口已掷出的预算。 [移动与冲锋](arena/battle.py) · [机动与涌入](arena/combat_v8.py)
2. **先筛候选，再做完整校验。** 按距请求落点由近到远，尝试末段缩短、沿墙切向微移、退回合法台面、冲锋贴近可见敌模等候选。优先保留原航点和明确指定的阵型。先用包围盒、剩余路径长度与旋转下界剪枝，再交给求解器逐模检查。回报实际落点、偏移和改动内容。“最近”指**限定搜索范围内最近的已验证候选**。 [路径与旋转校验](arena/formation.py) · [阵型与逐模顺序](arena/formation_solver.py)
3. **把预算放进求解器。** 当前求解器会遍历多种阵型、朝向和绕障路线，单次顺序搜索还可能访问 256 个状态。仅在外层设超时，无法及时停掉已开始的搜索。建议窗口内复用底盘、障碍索引和失败路线缓存，在 `assign()`、排阵和顺序搜索中加可选的工作量与时限检查。普通调用目标 **P95 ≤100 ms**，20 模氏族鼠和椭圆窄口的复杂修复上限建议 **250 ms**。耗尽预算返回 `search_exhausted`，模型可改提案。落位反馈先给控点、接战和近邻威胁，全表按需查询。时延指标须用 33/60/120 模实测确认。

对后续分析和最终提交，优先复用已验证的逐模路径和顺序，避免再搜索一遍。正式提交仍重验扫掠、旋转、平台全底盘落位、连贯性、3″ 可见交战与冲锋接触条件。

### 工具协议与 PNG 缓存

| 维度 | 原生 `tools` + `image_url` | 结构化 JSON 循环 |
|---|---|---|
| DeepSeek 兼容性 | Flash 官方支持图像和函数调用。图像、多轮回填的组合需做一次实测 | 可沿用本仓库的 Chat Completions JSON mode。应用层仍要处理空响应、截断和参数校验 |
| 缓存 | 工具定义保持稳定时可复用前缀，动态修改工具清单可能打断 | 固定工具 schema、规则和军表，后续轮次只追加调用与结果，便于复用和测量 |
| 图像 | 同一窗口保留原图所在消息，后续请求仍需携带历史或图片引用 | 同样保留首条 `user` 消息中的 PNG；工具结果只追加文本 |
| 跨模型 | GPT、Claude、Gemini 分别适配工具声明、调用 ID 和回填消息 | 参数、结果、预算与兜底可共用，只适配图片载荷和结构化输出 |

建议首版使用 **B + `deepseek-flash` 非思考模式**。空间窗口只渲染一次 PNG，放在首条动态 `user` 消息末尾并固定其字节；后续追加文本工具结果，下一窗口重建短历史。DeepSeek 接口是无状态的，重传同一张图仍应预留输入预算。`file_id` 可节省上传带宽，实际缓存与计费以 `usage` 为准。 [Vision](https://api-docs.deepseek.com/guides/vision/) · [Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/) · [JSON Output](https://api-docs.deepseek.com/guides/json_mode/) · [Context Caching](https://api-docs.deepseek.com/guides/kv_cache/) · [Responses API](https://api-docs.deepseek.com/guides/responses_api/)

预算建议为 **强制窗口 0 次 API**，常规窗口最多 1–2 轮工具，关键窗口默认 3 轮、上限 4 轮，并预留最后一次提交请求。超限时走该窗口明确指定的合法默认动作。`metrics.json` 分开统计 API 请求、合法工具调用、最终提交合法率、修复距离、搜索超时、兜底次数、工具与窗口 P95、缓存及成本覆盖率。现有“请求数减窗口数”的重试算法不能直接用于 ToolAgent，正常工具轮次会被算成重试。

## 3. 规则对齐与兼容验收

- **战斗概率共用引擎的计算口径。** `attack_v8.attack_profiles()` 已提供逐模攻击资格和地形修正，命中、致伤、穿甲、特保与 `Companion` 的逻辑仍在 `Engine._roll_model_attack()`。建议提取引擎和工具共同调用的纯计算部分，工具用有限分布卷积，减员复用 `damage_events()`。反击按本次伤亡后仍能合法激活的单位计算，并标注激活顺序、拔模策略与 CP 假设。 [攻击资格](arena/attack_v8.py) · [掷骰结算](arena/engine.py) · [拔模与连贯](arena/casualties.py)
- **区分精确概率与路径估计。** 7+、9+ 的裸 2D6 概率分别是 `21/36`、`10/36`。绕墙和排阵会改变实际所需点数；有完整合法路线才可报告对应路线的精确骰率。`Rally` 复用 `return_slots()`，校验存活乐手、单模复活费用、回场位置和阶段前在场的连贯锚点。`Retreat` 在掷骰前按 D3 分布计算，已进入落位窗口时按已记录点数和 Ward 条件计算。 [通用指令](arena/combat_v8.py) · [回场校验](arena/magic.py)
- **保持 v8。** 正式日志仍写现有命令和已提交事件，工具轨迹与备忘录进指标旁表。开发验收复跑现有 101 项、v1–v8 历史回放与中文 TTS 暂停／单步／调速测试。新增定向覆盖圆盘和椭圆旋转、20 模逐模移动、禁停区、隔墙 3″、多航点、提案过期、超时兜底，以及工具调用前后状态和对局随机数一致。 [回放](arena/replay.py) · [中文映射](arena/i18n.py) · [TTS 控制测试](tests/test_tts.py:79)

## 4. 建议拍板的三项

1. **修复权限与时延。** 建议默认最多修正 **1″**，并回报实际偏移。保留明确给出的阵型和涌入目标。需要改阵型、改目标或偏移超过 1″ 时，让模型重新提案。认可 **100 ms P95 / 250 ms 复杂调用上限**作为首版验收口径。
2. **协议实测和考题。** 采用 B，先做 PNG → 工具 → 提交的短实测，再跑 **8 道固定残局**，两组使用同模型与同视觉条件。覆盖满血单骑空集结、氏族鼠撤退丢点、次元抬枪小组进遮蔽、奥法骑士拿英雄护卫、攻防 CP 取舍、绕墙卡位等。按局面结果给分，记录走位收益、CP 效率、时延与兜底。合计最多 **48 次请求，硬上限 $0.20**。
3. **镜像对局。** 首轮做 **2 场 380v380 五轮**，交换 ToolAgent 执掌的军表，固定部署、种子和模型配置。相同种子可复现各自对局，分支后骰流会随动作变化。预计 **330–450 次请求、$0.25–$0.75**，硬上限 **500 次、$1.75**。按 Flash 峰时价预留请求预算，缓存只在返回用量后抵扣。报告分开列战术考题分数、VP、CP、耗时和费用，两场作为接入验收及趋势观察。 [DeepSeek 现行价格](https://api-docs.deepseek.com/quick_start/pricing/)
