# BrainAgent Phase H2 独立验收结论

- **验收角色**：PM / Architect
- **验收日期**：2026-11-30
- **交付提交**：`29136718`（基于冻结基线 `e0af7de`）
- **工程回执**：[brain_h2_feedback.md](../feedback/brain_h2_feedback.md)
- **验收结论**：**✅ 通过（0 返工），正式放行 Phase H3（极薄 stdlib MCP Server + 三端统一战术 Skill，0 付费 DeepSeek API）**

---

## 1. 改动边界与红线核查（PM 独立执行）

| 核查项 | 独立核验结果 | 结论 |
| --- | --- | --- |
| **改动文件清单**（`git show --stat 29136718`） | 仅 4 个文件：新增 `arena/brain/tools.py`（888 行）、`tests/test_brain_tools.py`（448 行）、`docs/feedback/brain_h2_feedback.md`；最小修改 `arena/brain/session.py`（+32/-5）；连 `candidates.py` 均未触碰。 | ✅ 严格命中允许边界 |
| **核心引擎与 TTS 保护** | `arena/{model,engine,battle,live,replay,season_v10,agent,tool_agent}.py` 零改动；`arena/tts/arena.lua` (`c4e6561a...`)、`arena/tts/hud.xml` (`e31107ef...`) SHA-256 与冻结基线完全一致。 | ✅ 通过 |
| **历史回放基线（48/48）** | 独立运行 `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe --replay-before output/brain_b1/replay-before.json --output /tmp/h2_probe_audit.json` 返回 **`PASS`**。 | ✅ 48/48 无损 |
| **全量离线单测** | 独立运行 `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests` 返回 **`Ran 431 tests in 124.828s — OK`**（415 原单测 + 16 项 H2 单测，0 失败、0 跳过、0 外网、0 付费 API）。 | ✅ 431/431 通过 |
| **独立 6 工具 CLI 冒烟与提案落子** | 独立在 `/tmp/h2_pm_smoke` 启动官方 `v13` `into_the_fire` 对局，推进至己方移动窗 `1:2:move:47`，依次通过独立 CLI 进程调用全部 6 个工具（`intel_brief`、`evaluate_strike`、`design_hold_or_stage`、`design_screen`、`simulate_double_turn_risk`、`evaluate_micro_and_cp`），确认全部返回 `status: ok`、0 `seed`/RNG/私有路径泄露、`design_screen` 命中 `feasible: true`、`simulate_double_turn_risk` 标注 `approximate: true`，并经 `arena session commit --proposal-id` 权威提交且原生 `arena.replay.restore()` 复原至 `version 48`。 | ✅ 通过 |

---

## 2. 定向冠军战术反证与计算耗时确认（引用 H2 工程回执 + 单测复验）

- **33 模计算 P95 全部达标（105 模诊断亦全量通过）**：
  - `intel_brief`: **7.73 ms**（≤ 50 ms）｜105 模 4.91 ms
  - `evaluate_strike`: **87.44 ms**（≤ 120 ms）｜105 模 90.06 ms
  - `design_screen`: **305.94 ms**（≤ 350 ms）｜105 模 298.32 ms
  - `design_hold_or_stage`: **275.19 ms**（≤ 350 ms）｜105 模 275.29 ms
  - `simulate_double_turn_risk`: **21.09 ms**（≤ 180 ms）｜105 模 74.38 ms
  - `evaluate_micro_and_cp`: **3.98 ms**（≤ 180 ms）｜105 模 3.82 ms
- **定向冠军战术反证全部命中**：
  - 7″ 冲锋成功率 **58.33%**（`21/36`）、重投 **82.64%**；折叠 `ChargeFinished(succeeded=True)` 激活冲锋词条后期望伤从 **2.315** 升至 **4.630**；失败留在开阔火线吃敌方下一射击期望伤 **5.787**；
  - `design_screen` 产出权威合法落位（前距 **3.025″**、后距 **4.975″**、`anti_pile_in_safe: true`）并经 CLI 提交与原生回放复原；拥挤走廊与注入超时返回明确 `reason` 及验证降级解；
  - `simulate_double_turn_risk` 准确拦截重叠草案（输出逐模 `conflicts` 不计无效分），并量化呈现屏护前后预计战损从 **8.198** 降至 **7.212**。
- **H3 接口就绪**：6 个工具均由强类型 Pydantic Schema（`IntelArgs` / `StrikeArgs` / `ScreenArgs` / `HoldArgs` / `DoubleArgs` / `MicroArgs`）校验，H3 MCP Server 可直接生成精确 JSON Schema 暴露给 Antigravity 与 Codex。
