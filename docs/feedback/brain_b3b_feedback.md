# BrainAgent Phase B3b 工程回执

以冻结提交 `c27df57` 为基线。实测使用用户授权的 DeepSeek 付费账户和峰时预留账本。核心引擎、旧 AI、CLI、TTS 与 PM 文档通过 Git 比对。[B3b 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b3b-freeze-order) · [B3a 验收](../handoffs/brain-b3a-acceptance.md)

## 三阶 API 联调

固定双 380 Aqshy v13 快照 `1:1:move:35` 和 `1:2:shooting:85`。14 次请求均收到供应商回包，响应字段为 `deepseek-flash`。官方模型名映射为 V4.1 Flash。表中合法比例含首次失败及修复复测，命中率按提示 token 加权。逐请求 ID、窗口、首个 HTTP 正文字节耗时、总耗时、完成原因和 token 明细均在报告。首个 HTTP 正文字节来自非流式请求，口径与流式首 token 不同。[DeepSeek 定价与模型映射](https://api-docs.deepseek.com/quick_start/pricing/) · [阶梯逐请求记录](../../output/brain_b3b/ladder.json)

| 配置 | 回包 | JSON / Schema / 状态 ID 合法 | 总耗时中位数（秒） | 缓存命中率 | 思考 token | 确认峰时 USD |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| 纯文本 JSON | 2/2 | 2/2 · 2/2 · 2/2 | 2.44 | 30.1% | 0（字段未提供） | 0.001170312 |
| Thinking low | 4/4 | 3/4 · 2/4 · 2/4 | 20.23 | 60.0% | 5,691 | 0.009939816 |
| Thinking high | 3/3 | 2/3 · 2/3 · 2/3 | 22.12 | 50.3% | 4,797 | 0.007016064 |
| Thinking low + 实绘 PNG | 5/5 | 4/5 · 2/5 · 2/5 | 12.39 | 85.5% | 5,016 | 0.007514676 |

移动窗首次 Thinking low 和 high 各把 2,048 个输出 token 全用在思考上，返回 `finish_reason=length`。加到 4,096 后 high 通过。low 复测时模型复述了含 `roster`、`schema` 的上下文。PNG 的初次回包同样通过 JSON 解析但未通过 Schema。针对 Schema 失败仅在动态消息尾补输出约束，保留缓存前缀与 PNG。针对截断，单次重试可翻倍输出上限至 8,192，重试再次预授权。最终四种配置的两个窗口均取得合法计划。纯文本 600 token 是首次两窗均合法且延迟最低的配置，主对照与补跑均采用此配置。主对照启动于最终提示重试修补之前，真实报告保留原始降级计数。

## 真实配对五轮

官方三图、双 380 表、种子 12，每图红蓝互换。净 VP 按 Brain 方计算。两侧调用超时设为 60 秒。旧 `tool-ai` 通过其既有预算注入点接到共享 `BrainBudget`，保留原提示、动作和 fallback 策略。

| 地图 | Brain 方 | 对 tool-ai 红:蓝 VP / 净 VP | 对 B2b 红:蓝 VP / 净 VP |
| --- | --- | --- | --- |
| `into_the_fire` | 红 | 中止 `3:5:start_of_turn:186` | 15:47 / −32 |
| `into_the_fire` | 蓝 | 中止 `2:4:move:123` | 12:15 / +3 |
| `bloodstained_coasts` | 红 | 30:16 / +14 | 36:15 / +21 |
| `bloodstained_coasts` | 蓝 | 中止 `2:3:hero:111` | 29:34 / +5 |
| `avalanche_of_ash` | 红 | 中止 `2:4:hero:133` | 15:50 / −35 |
| `avalanche_of_ash` | 蓝 | 5:50 / +45 | 15:48 / +33 |

`tool-ai` 完成两场，Brain 两胜、平均净 VP +29.50。完赛样本中的旧选手发生 36 次 fallback，胜率仅描述这两个完赛样本。四场原样运行的旧选手因 `IndexError: list index out of range` 中止，最后请求停在 `pending`，耗时 55.78 至 58.14 秒。四帧均另用空消息 `TimeoutError()` 离线复现，定位到 `tool_agent.py:208` 的 `str(error).splitlines()[0]`。实网原始异常上下文未写入，定位依据为复现、请求时间与窗口记录。[四帧离线复现](../../output/brain_b3b/tool-timeout-repro.json)

补跑 B2b 六场，涵盖 `into_the_fire` 红蓝互换消融。Brain 四胜两负、场均净 VP −0.83。分图配对净 VP 合计分别为 −29、+26、−2。L2 对照中 84 次可核对的计划激活有 81 次顺序一致，另有 5 次申报攻击命中计划集火目标。同回合多单位攻击同一目标的事件，Brain 计 1 次、B2b 计 4 次。本样本支持计划影响动作排序，集火及场均得分没有测得正增量。

两场旧选手完赛加六场 B2b 完赛，共 **8/8 打满并无损复原**。全部 12 局尝试中 Brain 侧非法提交、崩溃和实盘兜底均为 0。LLM 级计划降级仍记录在各局 `brain_trace.jsonl`。

## 跨单位协同摘录

- 对 B2b 的 `into_the_fire` 红方局，计划 `1:1:move:31` 指定 Palladors → Liberators。回放 `1:1:move:31` 提交骑兵移动，`1:1:move:32` 提交解放者机动。两条既有解说字段均保留清洗后的原文「帕拉多冲O1，解放者占O2，法骑护右翼」。该段证明激活顺序与计划一致。
- 对 B2b 的 `bloodstained_coasts` 蓝方局，计划 `2:4:move:187` 指定 Clanrats → Warplock Jezzails。回放 `2:4:move:187` 和 `2:4:move:188` 依次提交两队移动，解说「守住优势目标，保存灰先知，火力压制雷铸先锋。」与轨迹相同。

完整报告记录 **29 条**可按窗口对回放核查的双单位激活证据。[对局与轨迹目录](../../output/brain_b3b/matches-209jcp1n)

## 费用与回归

709 次已预留请求中有 566 次返回可结算 usage，143 次保持未确认预留。按官方费率，确认用量折算峰时 **$0.304451232**、谷时 **$0.152225616**。独立未确认保留额为 **$1.541949900**，包括超时和缺 usage。预留金额为无缓存上界，实际扣款以供应商账单为准。已结算峰时费用分拆为阶梯 $0.025640868、主对照 $0.225047472、B2b 补跑 $0.053762892。[完整报告](../../output/brain_b3b/report.json) · [DeepSeek 分时费率](https://api-docs.deepseek.com/quick_start/pricing/)

```bash
.venv/bin/python -m arena.brain.accept_b3b --ladder-only
.venv/bin/python -m arena.brain.accept_b3b --matches-only
.venv/bin/python -m arena.brain.accept_b3b --retry-ladder
.venv/bin/python -m arena.brain.accept_b3b --repair-ladder
.venv/bin/python -m arena.brain.accept_b3b --summarize-only
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe --replay-before output/brain_b1/replay-before.json
.venv/bin/python -m arena match --help
```

前四个选项使用真实付费接口，复跑须指定新的 `--root` 并按阶段执行。`--summarize-only` 读取本地证据。全量离线单测 **397/397** 通过，含 B3b 新增 7 项，耗时 69.075 秒。B1 探针 **PASS**，48/48 历史原件、摘要、复原终局一致。CLI 与 TTS 保护路径逐项通过 Git 比对。
