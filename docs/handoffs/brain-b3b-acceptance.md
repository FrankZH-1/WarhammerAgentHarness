# BrainAgent Phase B3b 独立验收结论

- **验收角色**：PM / Architect（独立审计与签字）
- **验收日期**：2026-11-30
- **被验交付**：Commit `f711b5b`（分叉执行线程 `01a22b2c-72b1-7ea3-88df-875af3cb0692` / Turn `01a22b6f-900f-7431-92d1-f360808b3a5f`）
- **对照契约**：[BrainAgent PRD v1.7 §7.5 B3b 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b3b-freeze-order) · [工程回执](../feedback/brain_b3b_feedback.md) · [全局路线图](../roadmap.md)
- **验收结论**：✅ **通过放行（0 返工）**

---

## 1. 变更边界与代码质量审计

经独立执行 `git show --stat f711b5b`、`git diff fa4532a..f711b5b -- arena/brain/llm.py arena/brain/operational.py` 与通读 `tests/test_brain_b3b.py`：

- **允许改动清单核对**：仅涉及 6 个授权文件——`arena/brain/{accept_b3b,llm,operational}.py`、`tests/test_brain_b3b.py`、`docs/00-project-status.md`、`docs/feedback/brain_b3b_feedback.md`。
- **禁止改动红线核对**：
  - 核心引擎/模型/回放/CLI/旧 AI（`agent.py`/`tool_agent.py`）与 PM 文档 **0 改动**；
  - `arena/tts/arena.lua`（`c4e6561ac4f52bd7...`）与 `arena/tts/hud.xml`（`e31107efab811503...`）**字节完全一致**；
  - 新增 7 项 B3b 回归单测全部使用 Mock，**`unittest discover -s tests` 保持 0 外部联网**；
  - 实网发现的两处关键协议修补（`retry_output_budget` 截断翻倍至最高 8,192 且重过硬预算、`retry_phase_contract` 仅在动态用户消息尾补契约约束而不破坏缓存前缀与 PNG）设计克制、无副作用。

---

## 2. 独立复验命令与实测结果

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
# + 逐份独立调用 arena.replay.restore() 复原 B3b 全部 8 场完赛真实回放
```

| 冻结门禁（DoD） | 阈值要求 | PM 独立复验结果 | 判定 |
| --- | --- | --- | --- |
| **全量离线单测** | 既有 390 + 新增全绿，0 联网 | **397/397 OK**（67.572s，含新增 7 项 B3b 离线单测） | ✅ 通过 |
| **48 份历史回放与 B1 探针** | 100% 不变且 `PASS` | **48/48 一致**，B1 探针 `PASS` | ✅ 通过 |
| **三阶真实 DeepSeek Flash 联调** | 纯文本 → Thinking → Thinking+PNG 均拿到真实回包并制表 | 14 次真实请求全返回 `deepseek-flash`：纯文本 2/2 合法（中位 2.44s）；Thinking low/high 暴露 2,048 截断与复述上下文，经重试修补后全部合法（缓存命中 50%–60%）；Thinking+PNG 经重试修补后合法（**缓存命中 85.5%**、中位 12.39s） | ✅ 通过 |
| **真实配对五轮与回放复原** | 所有完赛回放 100% 复原，Brain 侧 0 非法/崩溃/兜底 | PM 逐份独立调用 `arena.replay.restore()` 验证 **8/8 完赛回放 100% 复原一致**（`tool-ai` 完赛 2 局 + `B2b` 补跑 6 局）；12 局尝试中 Brain 侧 **0 非法、0 崩溃、0 兜底** | ✅ 通过 |
| **真实表现与跨单位协同** | 记录胜率、净 VP、协同证据与完整费用账单 | 1. 对 `tool-ai` 完赛 2/6 局 **Brain 2 胜 0 负（+29.50 VP）**；另 4 局定位到未改动旧 `tool_agent.py:208` 在空消息 `TimeoutError()` 下的 `IndexError` 并已离线复现；<br>2. 对 `B2b(pure-search)` 补跑 **6/6 完赛**：**Brain 4 胜 2 负（66.7%）**，场均净 VP **−0.83**；<br>3. 归档 **29 条**双单位计划激活证据（81/84 激活顺序一致）及回放中文解说 | ✅ 通过 |
| **真实费用透明记账** | 拆分已确认峰/谷时费用与未确认保留额 | 全轮 709 次预留（566 次结算、143 次未确认保留）：确认峰时 **\$0.304451**（谷时 **\$0.152226**）、未确认保留 **\$1.541950**（主要来自旧 `tool-ai` 超时未结）。其中 **Brain L2 纯文本对 B2b 6 场五轮单局仅需 \$0.00763–\$0.01144（峰时，0 未确认）**，远低于 \$0.08/方目标 | ✅ 通过 |

---

## 3. 给 Phase B4 的核心架构洞察

1. **L2 经济性极佳，但纯文本短视需 L1 补全局 VP 节奏**：Brain L2（纯文本 Flash，每局 17–23 次调用）单局峰时仅约 **\$0.008–\$0.011**，对 B2b 胜率达 **4 胜 2 负（66.7%）**，但两场执红败局（`into_the_fire -32`、`avalanche_of_ash -35`）拉低了场均净 VP（−0.83），且多单位同回合集火尚未形成正增量——这正好验证了 **Phase B4 引入 L1 全局战略规划（五轮 VP 路径 + 优先权双回合 + Plan Monitor）** 的必要性。
2. **Thinking 模式输出上限与延迟校准**：实网证明 `deepseek-flash` 开启 `thinking` 后 2,048 `max_tokens` 在复杂阶段会被思考 token 耗尽（`finish_reason=length`），且中位延迟 12–22s；因此在 B4 应仅把 Thinking（`max_tokens >= 4096`）留给每轮仅触发 1 次的 **L1 战略规划与 `ChoosePriority`**，L2 默认保持快速纯文本 JSON（~2.4s/次）或极低频按需开启。
3. **旧 `tool-ai` 已知缺陷记账**：`arena/tool_agent.py:208` 的 `str(error).splitlines()[0]` 在 `TimeoutError()` 无文本消息时触发 `IndexError`。B3b 按红线未改动该文件；若后续正式联赛需拿 `tool-ai` 当稳定对照臂，应经用户授权单开一行容错修补。

---

## 4. Phase B3b 完成后 Codex 额度核查（触发停止红线）

- 实时读数（来自 `task-292` `quota_after`）：
  - **5 小时剩余额度：`4.0%`**（`<= 10.0%`，**已触发停止红线，严禁继续派发 Codex 开发或请求重置**）；
  - **周剩余额度：`64.0%`**（`>= 2.0%`）；
  - **5 小时窗口重置时间**：`primary_resets_at = 1796036901` → **2026-11-30 19:08:21 CST**（安全续跑时刻 `19:09:51 CST`）。
- **Phase B2（B2a + B2b）与 Phase B3（B3a + B3b）已全部验收结项**；后续若进入 **Phase B4**，须等待 19:09:51 CST 额度重置后开工。
