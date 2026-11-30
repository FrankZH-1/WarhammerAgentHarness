# BrainAgent Phase H3 独立验收结论

- **验收角色**：PM / Architect
- **验收日期**：2026-11-30
- **交付提交**：`2b158a32`（基于冻结基线 `5cf16a1`）
- **工程回执**：[brain_h3_feedback.md](../feedback/brain_h3_feedback.md)
- **验收结论**：**✅ 通过（0 返工），Tool-First 第一阶段（H1–H3）全部验收结项，随时可挂载 Antigravity / Codex / dsh 上桌实打**

---

## 1. 改动边界与红线核查（PM 独立执行）

| 核查项 | 独立核验结果 | 结论 |
| --- | --- | --- |
| **改动文件清单**（`git show --stat 2b158a32`） | 仅 5 个新增文件：`arena/brain/mcp_server.py`（217 行）、`.agents/skills/warhammer-commander/SKILL.md`（30 行）、`.agents/skills/warhammer-commander/scripts/arena_cli.sh`（19 行）、`tests/test_brain_mcp.py`（366 行）、`docs/feedback/brain_h3_feedback.md`（92 行）。 | ✅ 严格命中允许边界 |
| **核心引擎与 TTS 保护** | `arena/{model,engine,battle,live,replay,season_v10,agent,tool_agent}.py` 零改动；`arena/tts/arena.lua` (`c4e6561a...`)、`arena/tts/hud.xml` (`e31107ef...`) SHA-256 与冻结基线完全一致。 | ✅ 通过 |
| **历史回放基线（48/48）** | 独立运行 `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe --replay-before output/brain_b1/replay-before.json --output /tmp/h3_probe_audit.json` 返回 **`PASS`**。 | ✅ 48/48 无损 |
| **全量离线单测** | 独立运行 `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests` 返回 **`Ran 440 tests in 205.921s — OK`**（431 原单测 + 9 项 H3 单测，0 失败、0 跳过、0 外网、0 付费 API）。 | ✅ 440/440 通过 |
| **独立 MCP 环回、软链接 CLI 与 Skill 发现** | 1. 独立从 `/tmp`（仓库外）启动 `.venv/bin/python -m arena.brain.mcp_server` 验证 `initialize`（`2025-03-26`）、`notifications/initialized`（静默无回包）、`ping` 与 `tools/list`（精准返回 8 个工具）；<br/>2. 独立建立 `/tmp/h3_symlink_audit/warhammer-commander` 软链接并从 `/tmp` 调用 `scripts/arena_cli.sh session --help` 通过；<br/>3. **Antigravity 已在本会话自动发现 `.agents/skills/warhammer-commander/SKILL.md`**。 | ✅ 通过 |

---

## 2. 端到端五轮验收与遗留微项说明

1. **端到端五轮 MCP 对局与刷新链路**：官方 `into_the_fire` 双 380 分表经 MCP 子进程对 `pure-search` 打满五轮至终局，验证联合校验 → 提交第 1 步 → 旧窗口（`stale_window`）与旧提案（`invalid_proposal`）均被确定性拒绝 → 新窗口重算并提交第 2 步，最终回放逐条复演与原生 `arena.replay.restore()` 一致。
2. **实盘发现的 1 处 CLI 微小缺陷（留待独立热修）**：代码端严守 H3 改动边界未越权改 `tools.py`，实测定位到 H2 `design_hold_or_stage(behind_ally_id=...)` 少数候选会返回 NumPy 布尔值；**H3 已在 `mcp_server.py` 严格 JSON 输出层完成标准布尔转换（Antigravity / Codex MCP 通道完全免疫）**，仅纯 CLI 通道（如 dsh 调用 `behind_ally_id` 分支）仍可能触发序列化错误，已在 `SKILL.md` 注明绕过方式；如需彻底消除，可随时下发 1 行 `bool(...)` 热修单修复 `arena/brain/tools.py`。
3. **三端实机签收边界**：本地子进程、外部目录启动、软链接脚本及 Antigravity Skill 自动发现已验证；Codex 与 dsh 实际宿主客户端的软链接加载与 MCP 握手留待用户执行下方三端一键挂载命令后实机签收。
