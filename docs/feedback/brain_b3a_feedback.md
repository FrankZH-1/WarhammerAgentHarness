# BrainAgent Phase B3a 工程回执

2026-11-30。施工基线为 `8a3ac6b`，B2b `5a23d56` 已通过 PM 独立验收。B3a 使用注入 transport 验收，真实网络访问及付费 API 调用均为 0。B3b 实网阶梯使用已预留的同一协议入口，启动条件见冻结开工单。[B2b 独立验收](../handoffs/brain-b2b-acceptance.md) · [B3a 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b3a-freeze-order)

## 交付

- `arena/brain/intents.py` 定义冻结的 `UnitIntent` 与 `PhasePlan`。验证阶段、本方未行动单位、活体敌军和护卫友军、当前有效目标点及条目重复。
- `arena/brain/llm.py` 提供原生 HTTP JSON、thinking 参数、Flash PNG、Pro 禁图及 `message.content` 严格校验。请求和响应 ID、输出 token、缓存命中、思考 token 与完成原因有审计字段。
- `BrainBudget` 把每方、全场或跨场共用上限放在同一把锁下检查。每次实际发送前按保守 UTF-8 文本、协议开销、每图 1,024 token 和 `max_tokens` 全额预留峰时无缓存成本。回包有可信 usage 时按实结算，缓存命中字段缺失时按零命中结算。超时与缺失 usage 保留预留。输出 token 已涵盖思考 token。若供应商上报超出已预留的 token 边界，结算确认金额并停止账本继续放行。已在途请求仍按各自预留记账。
- `arena/brain/operational.py` 生成稳定的规则、军表、L0 对位和 Schema 前缀，配合动态阶段快照。仅从本方主阶段首次策略窗发起 L2。后续窗口可消费有效计划，每阶段默认一次失败重试、一次失效重规划，各次发送独立经过硬预算。按序完成的单位从计划中消费，目标失效、单位抢序及阶段切换可审计。
- `arena/brain/{player,search}.py` 将计划用于候选排序和评分偏好。优先试探计划中的移动单位，按占点、遮蔽、护卫或屏护收益调整评分。任何提交仍由 B2b 试投和正式引擎核验。模型、预算、Schema 或计划失效的降级与实盘兜底分开统计。
- `arena/match_cli.py` 在既有回放旁写入 `brain_trace.jsonl`，在 `brain_metrics` 增加 L2 调用、用时、缓存、费用和降级数据。已确认及未确认费用字段按当场实际调用汇总，跨场账本可用 `BrainBudget.snapshot()` 查询。解说走既有 `Proposal.commentary` 字段并经 `public_text` 清洗。

## 离线复跑

```bash
BRAIN_B3A_OUTPUT=output/brain_b3a/pm-audit PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
.venv/bin/python -m arena match --help
```

`BRAIN_B3A_OUTPUT` 指向新的本地目录时会保留测试对局资产，省略时使用临时目录。五轮测试通过真实对局入口，禁止 API 取密钥、HTTP transport 与 socket 连接。使用默认 `render_png` 输出 PNG，经同一 HTTP 请求序列化通路交给 Mock。

## B3b 接口

- CLI 使用 `--red brain` 或 `--blue brain` 加 `--brain-profile fast` 或 `competitive`。阶梯依次使用 `--thinking off`、`--thinking on`、`--thinking on --brain-vision`，并选 `--model deepseek-flash`。可用 `--brain-budget-usd` 设置全场峰时美元上限，`--call-limit` 控制每方调用次数。默认仍为 `pure-search`。在 `auto` 模式下，`fast` 关闭思考，`competitive` 仅在移动、射击、冲锋、近战开启 L2 思考。
- Python 对局入口为 `await arena.match_cli.match(args, brain_transport=..., brain_renderer=..., brain_budget=...)`。transport 接收 `(urllib.request.Request, timeout)`，返回已解码 JSON。renderer 接收 `BattleState` 并返回 PNG 字节，可接战术叠加层。复用同一 `BrainBudget(per_side_usd=..., total_usd=...)` 可控制跨场上限。
- 单请求阶梯可直接用 `build_request(system, dynamic, thinking=..., reasoning_effort=..., png=...)` 与 `DeepSeekClient.phase_plan(data, state, side, budget, operation=..., audit=...)`。真实客户端由 `DeepSeekClient(api_key=...)` 启用，复跑同一任务重试时用同一 `operation` 键。B3a 验收覆盖协议和本地记账，实网模型可用性、真实 usage 与 PNG 表现由 B3b 测量。

## 实跑结果

- 全量单测 **390/390**，既有 377 项与新增 13 项全部通过，耗时 67.218 秒。并发预留及结算、HTTP 异常、缺 usage、无效计划、重规划和 B2b 降级均有离线断言。
- B1 探针 **PASS**。历史回放 48/48 的原件 SHA-256、配置摘要及复原终局一致。CLI 解析默认 v9、双方 `script`、`pure-search` 与 `thinking=auto`。
- 固定种子 12，Aqshy `into_the_fire` 双 380 分表，蓝方 `competitive` 对红方 `script`，完成五轮十回合。红蓝 VP 为 12:50，终局版本 572，落盘回放经 `arena.replay.restore()` 恢复后的对象与实盘一致。实盘非法、崩溃、兜底及外部请求均为 0。
- 第五轮蓝方移动重规划后，先激活次元抬枪小组，随后激活氏族鼠。第六、第八、第十玩家回合记录三次计划内集火及清洗后的中文解说。双射手定向用例对照 B2b 选出了不同的首个攻击者，并在真实伤害续接后由第二个射手继续集火同一目标。
- 21 次 Mock L2、21 份有效计划、1 次过期降级并重规划。Mock 回包报告 630 个思考 token、75% 缓存命中率，峰时确认记账为 0.00120834 美元、未确认预留为 0 美元。Mock 调用 P95 为 2.72 ms，实际付费为 0 美元。

[五轮回放](../../output/brain_b3a/acceptance-current/replay.jsonl) · [计划与动作轨迹](../../output/brain_b3a/acceptance-current/brain_trace.jsonl) · [指标](../../output/brain_b3a/acceptance-current/metrics.json) · [B1 探针](../../output/brain_b1/report.json)
