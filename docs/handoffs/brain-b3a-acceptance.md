# BrainAgent Phase B3a 独立验收结论

- **验收角色**：PM / Architect（独立审计与签字）
- **验收日期**：2026-11-30
- **被验交付**：Commit `fa4532a`（分叉执行线程 `01a22b2c-72b1-7ea3-88df-875af3cb0692` / Turn `01a22b5d-b237-7e00-931e-39b353eb1bbd`）
- **对照契约**：[BrainAgent PRD v1.6 §7.4 B3a 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b3a-freeze-order) · [工程回执](../feedback/brain_b3a_feedback.md) · [全局路线图](../roadmap.md)
- **验收结论**：✅ **通过放行（0 返工）**

---

## 1. 变更边界与代码质量审计

经独立执行 `git show --stat fa4532a`、`git diff 8a3ac6b..fa4532a -- arena/match_cli.py` 与通读全部新增源码（[intents.py](../../arena/brain/intents.py)、[llm.py](../../arena/brain/llm.py)、[operational.py](../../arena/brain/operational.py)、[test_brain_b3a.py](../../tests/test_brain_b3a.py)）：

- **允许改动清单核对**：仅涉及 9 个授权文件——`arena/brain/{intents,llm,operational,player,search}.py`、`arena/match_cli.py`、`tests/test_brain_b3a.py`、`docs/00-project-status.md`、`docs/feedback/brain_b3a_feedback.md`；保留了 PM 同期编辑的 `docs/roadmap.md` 与 PRD 未被越权修改或提交。
- **禁止改动红线核对**：
  - 核心引擎/模型/回放/旧 AI（`agent.py`/`tool_agent.py`）与 PM 文档 **0 改动**；
  - `arena/tts/arena.lua`（`c4e6561ac4f52bd7...`）与 `arena/tts/hud.xml`（`e31107efab811503...`）**字节完全一致**；
  - `llm.py` 采用 `Decimal` 精确峰时算费、`_NoRedirect` 防重定向泄露密钥、锁保护两级最坏情况预授权与超限熔断、`reasoning_tokens` 不重复计费、Pro 禁图双重校验（`build_request` + `phase_plan`）；
  - B3a 验收全程 **0 真实网络访问与 0 付费 API 调用**。

---

## 2. 独立复验命令与实测结果

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
.venv/bin/python -m arena match --help
```

| 冻结门禁（DoD） | 阈值要求 | PM 独立复验结果 | 判定 |
| --- | --- | --- | --- |
| **全量自动化单测** | 既有 377 + 新增全绿（含旧 AI 回归） | **390/390 OK**（69.727s，含新增 13 项 B3a 协议/并发硬预算/降级/五轮 Mock 对局测试） | ✅ 通过 |
| **48 份历史回放与 B1 探针** | 100% 不变且 `PASS` | **48/48 一致**，B1 探针 `PASS` | ✅ 通过 |
| **协议与硬预算边界** | 并发预留/结算、缺 usage 保留、Pro 禁图、思考省略参数、不重复计费、异常降级 | `tests/test_brain_b3a.py` 全量断言通过；`brain_trace.jsonl` 与 `replay.jsonl` 无损复原通过 | ✅ 通过 |
| **CLI 向后兼容** | 默认 `--rules 9`、双方 `script`、`--brain-profile pure-search` | `match --help` 与默认解析均一致，新增 `--thinking`、`--brain-vision`、`--brain-budget-usd` 清晰无冲突 | ✅ 通过 |

---

## 3. 跨切片 Codex 额度核查与 B3b 放行

- **B3a 完成后实时额度核查**（`codex_cmd.py status --thread 01a22b2c-72b1-7ea3-88df-875af3cb0692`）：
  - 5 小时剩余额度：**19.0%**（`> 10%` 红线，安全放行）；
  - 周剩余额度：**66.0%**（`>= 2%`）。
- 用户已明确授予 **Phase B3b 真实 DeepSeek 实测权限**，本机 `~/.config/tabletop-arena/deepseek.key`（权限 `600`）已就位。**Phase B3a 正式结项**，立即冻结并启动 **Phase B3b 真实 DeepSeek V4.1 Flash 阶梯联调与配对实测**。
