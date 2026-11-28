# 战锤推演工程交接

本项目是本机 Warhammer AoS 4th 规则推演、选手决策、回放和 TTS 观战引擎。

## 新对话先读

1. [项目总索引](docs/INDEX.md)及[主线台账](docs/specs/engineering_playbook.md#main-ledger)，确认模块、依赖和用户授权。
2. [当前工程基线](docs/00-project-status.md)、[工程交接回执](docs/feedback/engineering_handover_2026-11-28.md)，再读索引指向的模块规格、最近评估和对应工程回执。
3. 按规格的「接手第一步」记录已定事项、由代码 Agent 核实的工程事实、需用户决定的问题。逐条注明出处。工程状态引用代码 Agent 回执，实时复验注明命令与结果。跨模块取舍回报项目总对话。

## 双 Agent 协作边界

- PM／Architect 维护 `docs/INDEX.md`、`docs/specs/` 的需求、冻结契约和跨线排期。
- Tech Lead／Builder 维护 `AGENTS.md`、`README.md`、`docs/00-project-status.md`、`docs/history/`、`docs/ops/`、`docs/handoffs/*-eval.md`，以及获准后的实现。对规格的建议写在 `docs/handoffs/`，由 PM 回填。原工程回执保留在 `docs/feedback/`。
- 评估、规格冻结、实现授权、代码回执和独立验收各自记录。未获用户明确开工指令时保持对应阶段的文档评审。当前 Phase 6A-1a、6A-1b 和 BrainAgent B1 均待授权。
- 作业前查看 `git status --short`。按授权切片暂存和提交自己的文件，保留另一位 Agent 的未提交工作。对照 [工作规则](docs/specs/engineering_playbook.md#working-rules)执行付费 DeepSeek 授权及 TTS 排期。

## 常用验证

均从仓库根目录运行。完整回放循环见[工程基线](docs/00-project-status.md#已复验)。

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
.venv/bin/python -m arena match --help
.venv/bin/python -m arena replay tests/fixtures/legacy-v7.jsonl
.venv/bin/python -m arena replay tests/fixtures/matchplay-v13-aqshy-official.jsonl
.venv/bin/python -m arena preflight --battlepack aqshy-2026-27 --battleplan-id into_the_fire \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json
```

## 工程红线

- 阶段改动须保住 v1–v13 回放原件、配置摘要和复原终局。新增字段须检查递归版本投影、读写校验、事件折叠与金样本。既有 `match` 默认规则 9、`abilities compile` 默认规则 10。
- 正式动作共用同一权威引擎。预览和选手搜索使用真实几何、规则档案及合法窗口，动态地形和几何缓存按实体实际快照隔离，禁止以 `state.version` 单独当键。
- 独立记录单测、回放复原、TTS TCP 环回、本机 TTS 实机、API 试验的结论及证据。保留历史产物与命令。项目的具体冻结契约见[工程手册](docs/specs/engineering_playbook.md)及各模块规格。
