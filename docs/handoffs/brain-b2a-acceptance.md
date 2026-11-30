# BrainAgent Phase B2a 独立验收结论

- **验收角色**：PM / Architect（独立审计与签字）
- **验收日期**：2026-11-30
- **被验交付**：Commit `d24d5d5`（分叉执行线程 `01a22b2c-72b1-7ea3-88df-875af3cb0692` / Turn `01a22b2c-b6b2-73d1-927c-9474ab6c05f0`）
- **对照契约**：[BrainAgent PRD v1.4 §7.2 B2a 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b2a-freeze-order) · [工程回执](../feedback/brain_b2a_feedback.md) · [全局路线图](../roadmap.md)
- **验收结论**：✅ **通过放行（0 返工）**

---

## 1. 变更边界与工程红线审计

经独立执行 `git show --stat d24d5d5`、`git diff a9d8ff0..d24d5d5 -- arena/match_cli.py arena/brain/probe.py` 与 `shasum -a 256` 逐项核查：

- **允许改动清单核对**：仅涉及 8 个授权文件——`arena/brain/{compiler,player,accept_b2a,probe}.py`、`arena/match_cli.py`、`tests/test_brain_b2a.py`、`docs/00-project-status.md`、`docs/feedback/brain_b2a_feedback.md`。
- **禁止改动红线核对**：
  - `arena/model.py`、`arena/engine.py`、`arena/battle.py`、`arena/live.py`、`arena/replay.py`、`arena/season_v10.py`、`arena/agent.py`、`arena/tool_agent.py` **0 改动**；
  - `arena/tts/arena.lua`（`c4e6561ac4f52bd7...`）与 `arena/tts/hud.xml`（`e31107efab811503...`）**字节完全一致**；
  - `arena/match_cli.py` 仅做最小向后兼容接入：`--rules` 默认仍为 `9`，`--red/--blue` 默认仍为 `script`，`pure-search` 不触发 `read_api_key()`，非 Brain 局的 `metrics.json` 结构不变；
  - 外部联网与付费 DeepSeek API 调用为 **0**。

---

## 2. 独立复验命令与实测结果

在仓库根目录独立复跑全部验收项（六场配对局输出至独立目录 `output/brain_b2a/independent`）：

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.accept_b2a \
  --jobs 3 --root output/brain_b2a/independent
.venv/bin/python -m arena match --help
```

| 冻结门禁（DoD） | 阈值要求 | PM 独立复验结果 | 判定 |
| --- | --- | --- | --- |
| **全量自动化单测** | 既有 355 + 新增全绿 | **367/367 OK**（25.086s，含新增 12 项 B2a 单测） | ✅ 通过 |
| **48 份历史回放兼容** | v1–v13 原件/摘要/终局不变 | **48/48 一致**（B1 探针 `PASS`，`changed: []`） | ✅ 通过 |
| **38 选手窗 + 2 裁判窗** | 全量路由、拒代发、防死循环 | 38 选手窗逐一通过 `choose_actions → BrainPlayer → play_window → Engine.submit`；`ruling`/`magic_judge` 严禁代发且委托可追踪；空菜单与 2 次重试上限均锁死 | ✅ 通过 |
| **官方 v13 三图配对 6 局** | 5 轮打满、0 非法/崩溃/兜底/API、6 份无损复原 | **6/6 打满五轮并完全复原**；双侧非法提交 **0**、兜底 **0**、重试 **0**、保守降级 **0**、模型调用 **0**；固定种子 12 复现完全一致：**4 胜 2 负（66.7%），场均净胜 +5.33 VP**（Into the Fire 红 -3 / 蓝 +2；Bloodstained Coasts 红 +10 / 蓝 +22；Avalanche of Ash 红 -30 / 蓝 +31） | ✅ 通过 |
| **真实多模走位采样** | 5 模/3 椭圆/20 模合法率与真实质心偏移 | 输出合法 **10/10（100%）**；实际质心偏移均值/最大：Liberators 0.417″/0.750″（3/8），Palladors 0.250″/0.500″（3/8），Clanrats 0.000″/0.000″（4/8）；拥挤开局的 13 次超时与 1 次无解均完整留存分母 | ✅ 通过 |
| **CLI 向后兼容** | 默认 `--rules 9`、双方 `script` | `match --help` 与单测确认默认值、短局互斥与旧 AI 回归全部完好 | ✅ 通过 |

---

## 3. 给 Phase B2b 的前置输入

1. **实盘拥挤多模采样超时控制**：双 380 实盘快照的自由采样超时主要来自拥挤排阵搜索；B2b 的 `search.py` 必须严格先锁一个已验证合法根候选，再将单一绝对截止时间（默认 `350 ms`，不含完整菜单）透传给 `SearchBudget` 与 `move_preview.preview()`，确保超时只截断扩展而不触发非法或兜底。
2. **战术弱点定位（Avalanche of Ash 红方 -30 VP）**：B2a 仅为单窗局部启发式，无冲锋双分支、无近战交替激活 Minimax、也未在移动/反应/集结中做跨步推演；B2b 接入有界束搜索与 Phase 4 8 残局复验后，须与 B2a 做同种子消融对比以验证净收益。

- **Phase B2a 正式结项**（0 返工；Codex 5h 额度剩余 `51.0%`，周剩余 `71.0%`），立即进入 **Phase B2b 冻结与实施**。
