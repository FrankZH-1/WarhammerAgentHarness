# BrainAgent Phase H1 独立验收结论

- **验收角色**：PM / Architect
- **验收日期**：2026-11-30
- **交付提交**：`89d38d0`（基于冻结基线 `bdd74c6`）
- **工程回执**：[brain_h1_feedback.md](../feedback/brain_h1_feedback.md)
- **验收结论**：**✅ 通过（0 返工），正式放行 Phase H2（6 类冠军级测算与落位工具，0 付费 DeepSeek API）**

---

## 1. 改动边界与红线核查（PM 独立执行）

| 核查项 | 独立核验结果 | 结论 |
| --- | --- | --- |
| **改动文件清单**（`git show --stat 89d38d0`） | 仅 5 个文件：新增 `arena/brain/session.py`、`tests/test_brain_session.py`、`docs/feedback/brain_h1_feedback.md`；最小修改 `arena/__main__.py`（+12/-2）、`arena/brain/probe.py`（+30/-7）。 | ✅ 严格命中允许边界 |
| **核心引擎与 TTS 保护** | `arena/{model,engine,battle,live,replay,season_v10,agent,tool_agent}.py` 零改动；`arena/tts/arena.lua` (`c4e6561a...`)、`arena/tts/hud.xml` (`e31107ef...`) SHA-256 与冻结基线完全一致。 | ✅ 通过 |
| **历史回放基线（48/48）** | 独立运行 `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe --replay-before output/brain_b1/replay-before.json --output /tmp/h1_probe_audit.json` 返回 **`PASS`**；`probe.py` 已按 `--replay-before` 48 路径作严格白名单校验且发现模式排除 `output/sessions`。 | ✅ 48/48 无损 |
| **全量离线单测** | 独立运行 `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests` 返回 **`Ran 415 tests in 133.291s — OK`**（397 原单测 + 18 项 H1 单测，0 失败、0 跳过、0 外网、0 付费 API）。 | ✅ 415/415 通过 |
| **独立 CLI 冒烟、零泄露与原生复原** | 独立在 `/tmp/h1_pm_smoke` 运行 `arena session start`（`into_the_fire`, `aqshy-2026-27`, `red` vs `pure-search`）、`state --no-auto-advance`、`tool window_info`、`commit --request-id pm-req-1` 及重复提交同一 `request_id`（返回 `request_replayed: true`）；核验 `session.json` 及全部 CLI JSON 输出 0 `seed`/`rng_state`/`.engine_rng`/`.engine_wal` 泄露；原生 `arena.replay.restore()` 复原至相同 `window_id`（`1:1:hero:12`）与 `version`（`12`）。 | ✅ 通过 |

---

## 2. 关键架构质量确认

1. **私有 PRNG 与两阶段 WAL 恢复**：`.session.lock` 持久锁 + `.engine_rng.json`（`0600`）+ `.engine_wal.json` 完整覆盖真实掷骰下的完整尾部补齐、撕裂尾部回退与损坏前缀 `recovery_required` 停靠；固定指令序列跨进程与连续运行逐事件一致。
2. **窗口所有者停靠与权限边界**：按 `Decision.side` 严格区分己方策略/反制窗、对手窗、真 `forced` 窗、`--auto-micro` 白名单（遇 `cache_emberstone` 立即停）、`--opponent manual` 双侧停靠与 `ruling`/`magic_judge` 裁判停靠。
3. **H2 扩展接口就绪**：`read_snapshot()`、`trial_engine()`、`save_proposals()`、`read_proposal()`、`TOOLS` 与 `ToolResult` 接口清晰解耦，H2 六个确定性测算与落位工具可直接复用。
