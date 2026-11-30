# Phase H3 工程回执

以 `5cf16a1` 为基线完成 H3。开工依据为 Tool-First v1.3 §3.3、§4、§6 及 PM 的 H2 独立验收。待 PM 独立验收 H3。

## 交付

- [MCP 服务](../../arena/brain/mcp_server.py) 使用 Python 标准库实现 stdio 和 JSON-RPC，调用仓库现有会话入口与 H2 参数模型。协商版本为 `2024-11-05`、`2025-03-26`、`2025-06-18`，未知版本回落至最新支持版。协议错误使用 JSON-RPC 错误对象，工具业务错误使用 `isError: true` 和白名单 JSON。创建会话由宿主 CLI 负责。
- [共享 Skill](../../.agents/skills/warhammer-commander/SKILL.md) 提供双通道与四步战术流程。 [CLI 启动脚本](../../.agents/skills/warhammer-commander/scripts/arena_cli.sh) 支持技能目录及脚本文件软链接，保留调用者当前目录和原始参数。
- [验收测试](../../tests/test_brain_mcp.py) 覆盖真实 stdio 子进程、八工具、五轮官方对局、软链接及旧提案失效后重算。H1 允许公开已提交事件摘要中的骰子，H3 工具输出校验禁止私有路径、种子、内部 PRNG 状态和试投骰流。

## 三端挂载和复验

以下命令中的 `repo_root` 为仓库绝对路径。从仓库根目录运行 `repo_root=$(pwd -P)`。使用绝对会话目录传 `session_dir`。显式传 `PYTHONPATH` 和 `PYTHONSAFEPATH`，使客户端从工作区外启动时也加载当前仓库。
软链接位置已有条目时先用 `readlink` 核对，复用指向本仓库的链接。

### Antigravity

打开仓库工作区，检查 `.agents/skills/warhammer-commander/SKILL.md` 被发现。将以下条目合并至 `~/.gemini/config/mcp_config.json` 的 `mcpServers`，并替换两处 `<repo>`。

```json
{
  "mcpServers": {
    "warhammer-arena": {
      "command": "<repo>/.venv/bin/python",
      "args": ["-m", "arena.brain.mcp_server"],
      "env": {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONSAFEPATH": "1",
        "PYTHONPATH": "<repo>"
      }
    }
  }
}
```

### Codex

```bash
mkdir -p "$HOME/.codex/skills"
ln -s "$repo_root/.agents/skills/warhammer-commander" "$HOME/.codex/skills/warhammer-commander"
codex mcp add warhammer-arena \
  --env PYTHONDONTWRITEBYTECODE=1 \
  --env PYTHONSAFEPATH=1 \
  --env "PYTHONPATH=$repo_root" \
  -- "$repo_root/.venv/bin/python" -m arena.brain.mcp_server
```

### dsh

启用现有 `skill-filesystem`、`tool-skill` 和 `tool-bash`。将 Skill 挂入 dsh 后，通过脚本读取一次当前窗口。

```bash
mkdir -p "$HOME/.dsh/skills"
ln -s "$repo_root/.agents/skills/warhammer-commander" "$HOME/.dsh/skills/warhammer-commander"
"$HOME/.dsh/skills/warhammer-commander/scripts/arena_cli.sh" session state "$session_dir" --no-auto-advance
```

### 签收步骤

从仓库根目录创建一次性测试会话。

```bash
session_dir=$(mktemp -d -t arena-h3-review)
"$repo_root/.agents/skills/warhammer-commander/scripts/arena_cli.sh" session start \
  --dir "$session_dir" --battlepack aqshy-2026-27 --battleplan-id into_the_fire \
  --seat red --opponent pure-search \
  --red-roster "$repo_root/arena/fixtures/new_recruit/stormcast-380.json" \
  --blue-roster "$repo_root/arena/fixtures/new_recruit/skaven-380.json"
```

1. 在独立的 v13 测试会话中确认各端发现同一份 Skill。Antigravity 与 Codex 确认 MCP 握手成功、目录列出八工具，再执行一次 `session_state`。dsh 用链接脚本跑 `session --help` 和 `session state`。
2. 用一次性会话验证同窗两个单位的联合校验、第一次提交、旧提案拒绝、最新窗口重算及第二次提交。
3. 本次验证覆盖本地协议子进程、临时软链接及启动命令。三端实际客户端的技能发现与握手按冻结规格留待各端实机签收。

## 本地复验

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests

h3_probe_dir=$(mktemp -d -t arena-h3-probe)
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json --output "$h3_probe_dir/report.json"

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests .venv/bin/python -m unittest test_brain_mcp -v
```

- 双 380 分表在官方 `into_the_fire` 由红方经 MCP 对 `pure-search` 打满五轮。开局通过宿主 CLI 创建。两张落位草案通过联合校验，第一步提交后，旧窗口与旧提案分别收到 `stale_window` 和 `invalid_proposal`。第二步基于最新窗口重新生成并提交。终局回放逐笔按固定测试种子复演，全部提交记录与引擎事件一致，完整引擎状态与原生 `restore()` 一致。
- 三个支持版本与未知版本回退均通过。八个工具通过真实 stdio 调用，错误用例和通知静默通过。从仓库外以挂载配置启动，收到握手和八工具目录。Skill frontmatter 通过 YAML 解析，启动脚本从仓库外直接调用、经 Codex/dsh 模拟目录软链接调用、经脚本相对软链接调用均通过 `session --help` 和 `session state`。
- B1 探针 `PASS`。48/48 份历史回放原件摘要、配置摘要和复原终局一致。
- 首次全量回归中，一条长局提交超过测试的 20 秒等待期限。五轮用例的单请求等待提高至 60 秒，协议冒烟仍为 20 秒。该调整只作用于测试客户端。复跑全量 **440/440** 通过，耗时 221.252 秒，含 H3 新增 9 项。
- 实盘复验发现，既有 H2 `design_hold_or_stage` 的 `behind_ally_id` 路径可能产生 NumPy 布尔值。H3 在 MCP 的严格 JSON 输出处将其转为标准布尔值。原 CLI 的该分支仍可能报序列化错误，Skill 给出了改走目标点落位或屏护的路径，修复旧 CLI 需另行纳入范围。
- 外网请求及付费 DeepSeek 调用均为 0。Git 核验授权范围外差异为 0。
