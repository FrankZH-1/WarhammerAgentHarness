# BrainAgent Phase B2b 独立验收结论

- **验收角色**：PM / Architect（独立审计与签字）
- **验收日期**：2026-11-30
- **被验交付**：Commit `5a23d56`（分叉执行线程 `01a22b2c-72b1-7ea3-88df-875af3cb0692` / Turn `01a22b43-203d-7382-b155-5079832101e5`）
- **对照契约**：[BrainAgent PRD v1.5 §7.3 B2b 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b2b-freeze-order) · [工程回执](../feedback/brain_b2b_feedback.md) · [全局路线图](../roadmap.md)
- **验收结论**：✅ **通过放行（0 返工）**

---

## 1. 变更边界与代码质量审计

经独立执行 `git show --stat 5a23d56`、`git diff` 与通读全部新增源码（[search.py](../../arena/brain/search.py) 554 行、[test_brain_b2b.py](../../tests/test_brain_b2b.py) 202 行）：

- **允许改动清单核对**：仅涉及 8 个授权文件——`arena/brain/{search,accept_b2b,candidates,evaluator,player}.py`、`tests/test_brain_b2b.py`、`docs/00-project-status.md`、`docs/feedback/brain_b2b_feedback.md`。
- **禁止改动红线核对**：
  - 核心引擎/模型/回放/CLI/旧 AI/残局库（`arena/phase4_puzzles.py`）与 PM 文档 **0 改动**；
  - `arena/tts/arena.lua`（`c4e6561ac4f52bd7...`）与 `arena/tts/hud.xml`（`e31107efab811503...`）**字节完全一致**；
  - **0 残局名称硬编码**：8 道 Phase 4 残局均由通用规则数学与几何评分自然解出；
  - **0 深拷贝**：单测拦截 `BattleState.model_copy` 确认全程 `deep=False`，且验证单一 `SearchBudget.deadline` 透传、主引擎状态/随机流/持久化回调零污染；
  - 外部联网与付费 DeepSeek API 调用为 **0**。

---

## 2. 独立复验命令与实测结果

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.accept_b2b \
  --root output/brain_b2b/independent --jobs 3
```

| 冻结门禁（DoD） | 阈值要求 | PM 独立复验结果 | 判定 |
| --- | --- | --- | --- |
| **全量自动化单测** | 既有 367 + 新增全绿 | **377/377 OK**（24.667s，含新增 10 项 B2b 单测） | ✅ 通过 |
| **48 份历史回放与 B1 探针** | 100% 不变且 `PASS` | **48/48 一致**，B1 探针 `PASS` | ✅ 通过 |
| **Phase 4 原版 8 道残局（v8，0 API）** | **≥ 7/8**，零硬编码 | **8/8 满分**（集结保 CP、氏族鼠守点、抬枪进遮蔽、骑士获护卫、全力进攻、全力防御、绕墙占点、红方先手全过） | ✅ 通过 |
| **B2b vs `script`（官方 v13 三图 6 局）** | 6/6 五轮无损复原、0 非法/崩溃/兜底/API | **6/6 打满复原**，0 非法 / 0 崩溃 / 0 兜底 / 0 API；独立复跑 **5 胜 1 负（83.3%），场均净胜 +20.50 VP**（代码端回执 4 胜 2 负 +15.83 VP，大幅优于 B2a 的 +5.33 VP）；搜索 P95 `350.15 ms` | ✅ 通过 |
| **B2b vs B2a（同种子消融 6 局）** | 6/6 五轮无损复原、诚实输出消融诊断 | **6/6 打满复原**，0 非法 / 0 崩溃 / 0 兜底 / 0 API；**2 胜 4 负，场均 −8.50 VP**（`into_the_fire` +7/-21，`bloodstained_coasts` -18/-28，`avalanche_of_ash` -26/+35）；搜索 P95 `350.24 ms` | ✅ 通过（含诊断） |

---

## 3. 消融诊断结论与 B3 架构启示

1. **移动窗 350 ms 截断热点**：独立复跑 12 局共 128 次预算截断，其中 **112 次（87.5%）发生在 `move` 窗**（`preview_timeout = 131`）。B2b 对 `script` 的场均净胜已从 B2a 的 `+5.33 VP` 跃升至 `+15.83 ~ +20.50 VP`，但在与 B2a 互搏时，盲目对全部单位展开移动预览极易触发 350 ms 墙钟截断，导致部分单位在时间用尽前未能评估高价值落点。
2. **B3 L2 作战参谋的直接价值切入点**：在 B3 引入 L2 `PhasePlan`（明确本阶段 `activation_order`、`unit_intents` 与 `focus_fire_order`）后，可大幅收窄 `move` 窗需要试探的单位与目标类型，把有限的 350 ms 算力集中在关键单位的精准落位与跨单位协同上。

- **Phase B2b 正式结项**（0 返工；Codex 5h 额度剩余 `33.0%`，周剩余 `68.0%`），立即进入 **Phase B3a（离线 L2 契约与最坏情况硬预算）**，并在 B3a 独立验收后按用户已授予的付费实测权限推进 **Phase B3b**。
