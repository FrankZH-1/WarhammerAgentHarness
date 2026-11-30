# BrainAgent Phase H1 工程回执

冻结基线 `bdd74c6`。本片交付本地 v13 会话 CLI，使用官方桌面规则与现有玩家。真实外网及付费 DeepSeek 调用均为 0。完成后待 PM 独立审计。[H1 冻结规格](../specs/brain_harness_tool_first_spec.md)

## 实现范围

- `arena/brain/session.py` 提供 `start`、`state`、`tool`、`commit`。复用官图、军表导入、本地审核能力包和原生 v13 回放头。会话固定输入军表字节，显式能力包须匹配导入军表摘要。`session.json` 与 CLI 输出公开白名单字段。
- `.session.lock` 持久串行化。提交先写私有 WAL 再追加原生记录，并按顺序落盘 RNG 游标与幂等收据。完整尾部恢复后置游标及收据，严格匹配的部分尾部可回退到已验证偏移，日志前缀摘要不符或未知尾部会停在 `recovery_required`。私有 WAL、游标权限为 `0600`。同 UID 可直接访问本机私有文件，H1 的隔离验收范围是会话元数据及 CLI JSON。
- 仅按当前 `Decision.side` 自动推进。自动批次默认最多 48 步与 4 秒合作式截止，剩余预算传给菜单生成与 B2b 搜索。正在执行的权威提交和返回菜单序列化可超过推进期限。真人对手模式只推进真正的强制窗。反应、裁判与终局分别按冻结状态停靠。
- `--no-auto-advance` 的 `state` 保持只读，显式 `--render-png` 仅生成观察图。遇到未完成 WAL 时只读请求返回 `recovery_required`，后续 `commit` 或允许推进的 `state` 负责锁内恢复。相同 `request_id` 与请求摘要重发时返回当前窗口和 `request_replayed`，不会重复提交或自动走一步。
- `read_snapshot()` 返回没有权威骰流的快照，`trial_engine()` 构造独立试投引擎。 `save_proposals()` 权威试投后在锁内复核四元组并一次发布整个提案批次，`read_proposal()` 同样验证窗口作用域。H1 暴露 `window_info` 用于连通性验收，H2 六个工具可通过 `TOOLS` 与 `ToolResult` 注册。
- `arena/__main__.py` 新增 `session` 兄弟子命令。`arena/brain/probe.py` 针对有基线参数的运行只读取名单中的历史回放，发现模式排除 `output/sessions`。

## 实跑验证

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
```

- 五轮 CLI 逐进程验证使用 `into_the_fire`、双 380 表、种子 12、红方选择当前菜单首项、蓝方 `pure-search`，并启用 `--choose-casualties`。初始化后调用 CLI 76 次，完成五轮十个玩家回合，VP 6:50，终局事件序号 482。落盘 4 个 `allocate_damage` 提交。原生 `restore()` 与 CLI 终局一致。集成单测另比对完整权威终局对象。
- 含新会话回放的探针复跑将新回放与报告暂存在 `output/sessions`，使用 `--output` 指向临时报告，以保留已有探针产物。48 份历史回放的原件、配置摘要和终局哈希一致，新增会话不影响基线。验证后移除了临时会话目录。
- 定向覆盖锁内并发幂等、跨席位权限、过期待提交与提案回写竞争、真实掷骰时的完整及撕裂尾部 WAL、腐败前缀与不匹配尾部、连续引擎对比跨进程逐事件一致、人工拔模、反应与裁判停靠、只读观察及 JSON 零泄露。
- 用实际 CLI 或参数解析核实 `match` 默认 v9、双方 `script` 与 `pure-search`，`abilities compile` 默认 v10，官图 `preflight` 默认 v13。保护路径逐项通过 Git 比对。
- 全量单测 **415/415**，含 397 项既有测试及 18 项 H1 测试，耗时 119.846 秒。额外以 CLI 验证原创 v13 战局与显式提供审核能力包的官方 v13 开局。
