# 桌面战局推演

本地 Warhammer Age of Sigmar 4th 推演引擎。支持脚本、真人和模型选手、2D 复盘及 Tabletop Simulator（TTS）观战。当前最高规则与回放版本为 v13，支持复原 v1–v13 的存量日志。

## 安装

需要 Python 3.12 或更新版本。在项目根目录运行以下命令。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m arena --help
```

下文的 `python` 指激活虚拟环境后的解释器，也可直接使用 `.venv/bin/python`。

## CLI 速查

### `match`

```bash
python -m arena match --help
python -m arena match --rules 13 --battlepack aqshy-2026-27 --battleplan-id into_the_fire \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json
```

| 参数 | 默认值与使用条件 |
| --- | --- |
| `--red`、`--blue` | 均为 `script`。可选 `script`、`terminal`、`tts`、`ai`、`tool-ai`。 |
| `--rules`、`--short`、`--seed` | 规则可选 8–13，默认 **9**。默认五轮。开启 `--short` 使用 v2 双回合，排除 `tool-ai` 和五轮专用配置。种子默认 12。 |
| `--tts`、`--pace` | 默认关闭观战，任一选手为 `tts` 时自动连接本机 TTS。事件最小间隔默认 0.25 秒。 |
| `--model`、`--vision`、`--timeout` | 客户端默认模型 ID 为 `deepseek-flash`。默认关闭视觉，`--vision` 只传给 `ai`。模型请求超时默认 35 秒。 |
| `--call-limit`、`--tool-rounds` | 未设置时，每方每局的请求上限为 `ai` 短局 24／五轮 90，`tool-ai` 五轮 240。每窗口工具轮次可选 1–4，默认 3。 |
| `--battleplan`、`--board` | 默认未指定。v8／v9 使用内置五轮设置和 `arena/fixtures/battle-table.json`，可用 JSON 覆盖。v10 起用 `--battleplan-id` 选图。 |
| `--battlepack`、`--attacker` | 默认未指定，仅 v13 可启用 Aqshy。内置包 `aqshy-2026-27` 的攻击方默认 `red`，可选 `blue`。离线快照 JSON 自带战局与攻击方。 |
| `--battleplan-id` | 原创赛季可选 `cross-valley`（默认）、`twin-bastions`、`diagonal-breakthrough`。内置 Aqshy 可选 `into_the_fire`（默认）、`bloodstained_coasts`、`avalanche_of_ash`、`whats_yours_is_ours`、`warped_ruins`。 |
| `--red-tactics`、`--blue-tactics` | 每方传两张。原创默认红方 `midline charge-and-claim`、蓝方 `wings defence`。官方 Aqshy 默认红方 `blazing_onslaught flanking_firestorm`、蓝方 `smokescreen siege_of_ashes`。同一方须选不同且属于该赛季的卡，完整 ID 见 `match --help`。 |
| `--seize-vp-threshold` | 原创赛季有效，默认 11 VP。Aqshy 使用自身优先权规则。 |
| `--red-roster`、`--blue-roster` | 缺省使用内置训练军表。可用原生或 New Recruit JSON。 |
| `--deployment`、`--reserves`、`--faction-terrain` | 默认未指定。分别读取导入军表的逐模摆位、逐单位预备队规则（v9 起）、派系地形及军队特性配置（v12 起）。缺省时由引擎安排导入军表的部署。 |
| `--ability-pack`、`--referee`、`--judge-model` | 默认未指定。可加载审核过的能力包。官方 Aqshy 使用双方 New Recruit 表且未指定包时，会本地编译。裁判可选 `terminal`。运行时 Judge 需要能力包，限 v8–v11。 |
| `--choose-casualties` | 默认关闭。任一方为 `terminal` 时自动开启。 |
| `--output` | 默认使用 `output/<阶段>/<时间戳>/`，v13 的阶段目录为 `phase5e`。输出 `replay.jsonl`、`metrics.json` 和 `final.png`。 |

`ai`、`tool-ai` 或指定 Judge 时读取 `DEEPSEEK_API_KEY` 或本机 `~/.config/tabletop-arena/deepseek.key`，会访问模型 API。

### `replay`、`tts`、`abilities`、`roster`

| 命令 | 参数与默认值 |
| --- | --- |
| `python -m arena replay JOURNAL [--image PATH]` | 必填 JSONL。默认打印复原终局，指定 `--image` 时另存图片。 |
| `python -m arena tts make-save PATH` | 必填新存档路径，生成独立测试存档。 |
| `python -m arena tts inspect` | 检查已加载 Arena 存档的本机 TTS 桌面。 |
| `python -m arena tts play JOURNAL [--pace SEC] [--paused] [--verify-reconnect]` | 必填 JSONL，间隔默认 0.45 秒。默认直接播放，不做重连复验。需要本机 TTS 桌面。 |
| `python -m arena abilities compile RED BLUE --version ID --output PATH [--rules N] [--judge-model ID]` | 两份 New Recruit JSON、包版本和新输出路径必填。规则可选 10–13，默认 **10**。默认本地编译，Judge 参数仅 v10／v11 可用。 |
| `python -m arena roster schema` | 将项目原生军表 JSON Schema 打印到标准输出。 |
| `python -m arena roster prepare MANIFEST [--side red\|blue] [--base-catalog PATH] [--board PATH --deployment PATH]` | 必填军表 JSON。导入 New Recruit 时须指定阵营。底盘表默认 `arena/fixtures/base_sizes.json`，地图与摆位路径须成对提供。 |

## 文档

<a id="v7--移动连贯性与冲锋"></a>

- [模块交接与项目总索引](docs/INDEX.md) · [当前工程基线与验证](docs/00-project-status.md) · [新对话启动地图](AGENTS.md)
- [工程手册与主线台账](docs/specs/engineering_playbook.md#main-ledger) · [Phase 6 规格](docs/specs/phase6_architecture.md) · [BrainAgent PRD](docs/specs/BrainAgent-PRD与架构设计.md) · [BrainAgent 技术评估](docs/handoffs/brain-agent-eval.md)
- [工程回执](docs/feedback/) · [Codex 对接说明](docs/ops/Codex-当前对话对接说明.md) · [阶段性开发指导](docs/history/阶段性开发指导.md) · [Phase 1–5C 历史验收与复现命令](docs/history/README-phases-archive.md)（[v7 移动规则历史](docs/history/README-phases-archive.md#v7--移动连贯性与冲锋)）
