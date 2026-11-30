---
name: warhammer-commander
description: Run an existing local Warhammer AoS v13 Arena session. Use for scouting, charge and exposure estimates, screen or objective placement, CP decisions, and committing engine-verified actions through MCP or the Arena CLI.
---

# 战锤指挥官

使用用户指定的会话目录和席位。宿主负责创建会话。严禁读取会话目录中的 `.engine_*` 隐藏文件、私有骰流，或手动修改 `replay.jsonl`。遇到 `referee_required` 或 `recovery_required` 时停下并交给主人。

## 调用方式

优先使用 `warhammer-arena` MCP。用 `session_state` 读取窗口，六个战术工具做测算，`session_commit` 提交。每次传 `session_dir`，并解析文本内容中的 JSON。按 `isError`、`status` 和 `reason` 判断是否继续。

dsh 或 MCP 不可用时，从本 Skill 目录调用 `scripts/arena_cli.sh`。以下路径按调用位置替换。

```bash
scripts/arena_cli.sh session state "$SESSION_DIR"
scripts/arena_cli.sh session tool "$SESSION_DIR" intel_brief --args '{}'
scripts/arena_cli.sh session commit "$SESSION_DIR" --window-id "$WINDOW_ID" --proposal-id "$PROPOSAL_ID"
```

普通菜单动作可改用 `--option N`。仅使用最新窗口返回的选项或提案。工具可生成同窗多个备选，实际逐一提交。
CLI 的友军后方落位遇到序列化错误时，用目标点落位或屏护工具重新生成提案。

## 四步战术流程

1. **看分与风控**。回合开始读取 `session_state` 和 `intel_brief`，核对 VP、控点 OC、战术卡进度及 CP。假设下轮对手先动，识别是否构成双连动，列出对主力或关键控点的前两项威胁。
2. **算账与修正**。接战前用 `evaluate_strike` 核对见证成功率、净交换比和失败暴露。成功率低于 70%，或交换比亏损且暴露主力时，放弃原接战方案，改用 `design_screen` 或 `design_hold_or_stage`。参考 `evaluate_micro_and_cp` 决定近战顺序、命令、集结、撤退或分火。
3. **保留 CP**。默认留至少 1 CP 给对手回合防御或反制。计划反冲锋时留至少 2 CP。只有决定性击杀或关键保点才考虑花完。
4. **联合校验，逐一提交**。将同窗多单位普通移动草案（最多四个，每单位一个）交给 `simulate_double_turn_risk`。确认比较已完成、没有足迹冲突，且主力暴露可接受。提交第一步后，其余旧 `proposal_id` 随窗口推进立即作废。读取新 `session_state`，优先处理触发的反应、反制或伤害池窗口。用新快照重新测算并生成下一单位的合法提案，再带新 `window_id` 提交。
