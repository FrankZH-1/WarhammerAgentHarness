# 桌面战局推演

新对话从[项目文档索引](../../docs/INDEX.md)进入，查看各工作线的有效规格和开工状态。本文以下保留各批次运行说明。

## 第一阶段 · 回归演示

在 60″ × 44″ 的自制测试桌上，红方脚本选手移动 R1，随后攻击 B1。蓝方消耗 1 CP 使用防御反应。引擎在反应窗口关闭后掷骰、分配伤害并结算三个目标点。模拟观战端在移动后断线，收到结算快照后恢复至终局。

## 运行

需要 Python 3.12 或更新版本。本机已用 `/opt/miniconda3/bin/python3.12` 创建 `.venv`，可直接运行最后一行。重新安装时，在本文件夹执行以下命令。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m arena demo
```

默认在 `output/phase1/` 生成开局和终局 PNG、`final.json` 及 `replay.jsonl`。默认骰种子为 12，蓝方 B1 最终剩余 4/5 血量，红蓝双方各得 1 VP。再次执行会更新同目录下这四个文件。用 `--output` 保留不同运行结果，用 `--seed` 改变骰序。

```sh
.venv/bin/python -m arena replay output/phase1/replay.jsonl --image output/phase1/replayed.png
.venv/bin/python -m unittest discover -s tests -v
```

## 数据与接口

- `arena/fixtures/` 包含桌面和两份原创测试阵容，逻辑单位是英寸。
- `arena/model.py` 定义 Pydantic 数据模型、带类型标签的命令和事件。命令携带唯一 ID、状态版本和决策窗口。使用同一 ID 重试原命令会返回原结算。
- `arena/geometry.py` 验证单枚圆底座的直线路径。判定考虑桌面边界、移动限额、地形轮廓和其他底座。射击采用底座边缘测距和简化的中心连线视线判定。
- `arena/engine.py` 处理一次移动、一次攻击、交替反应、按伤害点过滤特保和一次得分。目标点按自身配置的半径争夺，每单位自动选择可争夺的最近点。
- `arena/replay.py` 从初始快照和后续命令事件批次重建状态，直接使用记录下来的骰值与结算结果。事件序号连续递增。
- `arena/spectator.py` 提供进程内观战端。它拒绝重复事件，遇到序号缺口会停止消费，重新连接后从引擎提供的快照继续。

这段原始场景保留为 v1 回归样例。

## 第二阶段 · Tabletop Simulator

使用现有对局日志在 TTS 播放。测试桌由 TTS 内置的棋子、方块和目标标记组成。

1. 在 TTS 启动单人房间，打开 **Games → Save & Load → Arena Bridge Test**。本机已将测试存档放进 `~/Library/Tabletop Simulator/Saves/TS_Save_1500.json`。
2. 在项目目录运行下方命令。桌上会自动出现四枚单位棋子、三处目标点、两处地形及三个坐标锚点。HUD 显示比分、血量和逐事件字幕。队列按实际等候的移动和画面节奏推进。
3. 主机默认跟随导演镜头。**Follow director** 加入自动镜头，**Free camera** 恢复自由控制，**Overview** 切到全景并保持该模式。

```sh
.venv/bin/python -m arena tts play output/phase1/replay.jsonl
.venv/bin/python -m arena tts play output/phase1/replay.jsonl --verify-reconnect
.venv/bin/python -m arena tts inspect
```

`--pace 1` 将事件之间的等待调整为一秒。重连演示在 R1 移动后关闭 Python 回传监听，重新启动监听后下发终局快照，再重发最后一个计分事件验证去重。`inspect` 读取 TTS 实际物件清单及 HUD。当游戏正在播放时，等该命令退出后再执行另一条桥接命令。

如果需要在另一台 Mac 导入，把 `output/phase2/arena-test.json` 复制到 TTS 存档目录并命名为未占用的 `TS_Save_<编号>.json`。也可以用下方命令生成新存档，命令会检查目标文件是否已存在。TTS 的数据目录可在游戏设置中查看。

```sh
.venv/bin/python -m arena tts make-save output/phase2/arena-test-new.json
```

Python 和 TTS 房主在同一台电脑运行。桥接向本机 `39999` 发送请求，在本机 `39998` 接收确认。测试桌使用 0.4 TTS 世界单位对应 1 逻辑英寸。Python 根据三个实际锚点验证棋子与地形的位置。比赛状态与掷骰仍由 Python 的日志提供，TTS 展示绝对快照和按序的事件更新。

本机 TTS 14.2.2 已验证单人桌播放与重连。双客户端验收用同一测试存档，在私人房间中确认比分、血量和棋子同步，再分别选择 **Follow director** 与 **Free camera** 验证镜头独立性。

## 3A1 / 3A2 · 本机实时短局

短局使用原有原创 60″ × 44″ 场景，红蓝各一个回合。每方可让多个单位在同一阶段各行动一次，再主动结束该阶段。攻击开启交替反应，回合末确定占点并计分。新的对局写 v2 回放，旧 v1 日志可以继续播放。

### 启动对局

```sh
# 脚本对脚本
.venv/bin/python -m arena match --short --red script --blue script

# 终端真人对脚本
.venv/bin/python -m arena match --short --red terminal --blue script

# TTS 真人对 DeepSeek，附带实时战术图
.venv/bin/python -m arena match --short --red tts --blue ai --vision

# 两个 DeepSeek 选手，本机 TTS 观战
.venv/bin/python -m arena match --short --red ai --blue ai --tts
```

使用 TTS 时，在本机开单人桌并加载 **Games → Save & Load → Arena Live Test**。此存档已复制到本机的 `~/Library/Tabletop Simulator/Saves/TS_Save_1501.json`。执行对局命令后，轮到真人时，桌面底部会打开行动面板。

- 点面板上的行动按钮，可提交候选移动、攻击目标、防御反应、放弃反应或结束阶段。也可以用 TTS 的小键盘脚本键选择列表中的第 1–9 项。
- 要自定义移动，用 **Tab** 在己方未行动棋子上标记选择，再用 **Tab** 标记桌面落点，最后点 **Submit custom move**。引擎拒绝时会在操作区给出原因。
- 终端可输入选项编号，或输入类似 `R1 21 22` 的自定义移动。两种入口使用同一套校验。

### DeepSeek

模型默认使用官方 `deepseek-flash`。在终端设置 `DEEPSEEK_API_KEY`，或使用权限为 `600` 的本机文件 `~/.config/tabletop-arena/deepseek.key`。红、蓝分别维护自己的选手上下文。对局 JSON 与可选的战术图发往 DeepSeek，判定、掷骰、日志与 TTS 留在本机。每个决策窗口至多请求三次，每方每局至多调用 24 次。API 认证或额度错误会明确报告。 [DeepSeek API](https://api-docs.deepseek.com/) · [图像输入](https://api-docs.deepseek.com/guides/vision/)

每场输出一个新的 `output/phase3/` 子目录，其中有 `replay.jsonl`、`metrics.json` 和终局 PNG。日志记录已提交动作、公开解说和实际骰值，统计文件记录调用耗时、响应接受率、重试、兜底与 DeepSeek 返回的 token 数。已知模型的用量完整时，按 2026 年 11 月 27 日官方费率给出谷时至峰时的美元估算区间。用 `arena replay` 本机复盘，或用 `arena tts play` 在 TTS 中重播。 [DeepSeek 定价](https://api-docs.deepseek.com/quick_start/pricing/)

`--short` 保留红蓝各一个玩家回合的旧流程。五轮规则和后续兼容范围见[阶段性开发指导](阶段性开发指导.md)。

## 3B · 五轮对局与 TTS 复盘

`arena match` 默认运行五个大回合。每轮双方各行动一次，由优先权获胜方选先后手。内置原创测试阵容覆盖移动、射击、冲锋掷骰与落点、交替近战、反应、短时修正和目标点分配。未知能力可交给本机终端裁定，裁定理由与实际效果随对局记录保存。当前正式对局写 v8，支持读取 v1–v7 历史日志。

```sh
# TTS 可以关闭。用两个脚本选手跑五轮
.venv/bin/python -m arena match --red script --blue script --output output/phase3b/my-match

# 若要用 DeepSeek，把上面的两处 script 改为 ai
# 打完后打开 Arena 3B Test，再播放日志
.venv/bin/python -m arena tts play output/phase3b/my-match/replay.jsonl
```

本机已安装 **Games → Save & Load → Arena 3B Test**，对应 `~/Library/Tabletop Simulator/Saves/TS_Save_1502.json`。也可以用 `arena tts make-save PATH` 生成这份存档。五轮模式的模型请求上限默认每方 90 次，可用 `--call-limit` 调整。

`--battleplan` 读取 `Battleplan` JSON，可配置轮数、基础每轮 CP、目标点 VP 和交战距离。v8 正式对局默认每轮双方各得 4 CP，VP 严格落后的一方另得 1 CP，轮末清零。`--board` 可替换[测试地图](../../arena/fixtures/battle-table.json)，`--red-roster` 和 `--blue-roster` 可读取项目原生军表 JSON。能力条目缺少 `stat` 时由 `--referee terminal` 接手，裁判可以跳过或映射到当回合 +1 的命中、致伤或保护原语。终端移动也可提交 `R1 航点X 航点Y 目标X 目标Y`。

`height` 和 `elevation` 用英寸表示。`unstable` 高于 1″ 自动禁停，区域地形的陡坡和窄缘由地图标为 `no_stop`。低矮底板和树林底座按平地处理。抬高平台要求整个底盘落在同一平面。Python 校验整个路径和落位高度，TTS 按记录锁定并布置棋子，动画超时会直接对齐。低矮凹凸和模型部件轻微穿模属于视觉误差。

## 3C1 · 军表与部署预检

预检可读取本项目的标准化清单和已验证的 New Recruit AoS 4 JSON 导出。真实导出保留选项组身份、点数、来源版本和文件摘要。输出用 `方/单位 ID/组 ID/序号` 定位每枚模型。底盘尺寸采用毫米，待部署坐标采用英寸，椭圆 `angle_degrees` 从正 X 方向逆时针计算。

```sh
.venv/bin/python -m arena roster schema
.venv/bin/python -m arena roster prepare manifest.json
.venv/bin/python -m arena roster prepare manifest.json --board arena/fixtures/battle-table.json --deployment deployment.json
.venv/bin/python -m arena roster prepare arena/fixtures/new_recruit/stormcast-380.json --side red
```

部署文件的 `placements` 数组逐项提供 `model_id`、`position` 和可选的 `angle_degrees`。预检核对缺失与重复 ID、底盘冲突、禁停区、平台和小队连贯性。尺寸缺失时查[版本化底盘表](../../arena/fixtures/base_sizes.json)，冲突会定位到发生冲突的模型组。

```sh
.venv/bin/python -m arena match \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json \
  --output output/phase3c/my-match
.venv/bin/python -m arena replay output/phase3c/my-match/replay.jsonl --image output/phase3c/my-match/replayed.png
```

该入口使用项目的测试 Battleplan，把两份 380 分军表的 33 枚模型部署到测试桌。加 `--deployment deployment.json` 可使用两边合在一个文件里的手动摆位，跨阵营底盘也会检查重叠。

普通移动和冲锋都可自动排阵。终端坐标命令可以追加 `keep`、`compact`、`spread`、`column` 或 `engage`。默认 `auto` 先检查原队形能否逐模平移，失败时尝试重排与绕行，并尝试把椭圆底盘对齐阵型朝向。每条路线按当时的模型占位校验，队友腾出的旧位置可供后续模型经过。自动搜索范围有限，找不到方案时可换落点或手动提交。

终端输入 `models 单位ID JSON数组` 可按数组顺序移动模型。每枚存活模型提供 `model_id` 和 `destination`，可加 `waypoints`、终点朝向 `angle_degrees` 和长度与航点一致的 `waypoint_angles`。朝向以度为单位，航点的 `null` 表示沿用上一姿态。每段在平移的同时沿最短角度旋转，连续转向可用多个航点表达。加 `--choose-casualties` 会在掷骰后开放拔模窗口，终端玩家默认开启。可以选编号，或输入 `casualties 模型ID 模型ID…` 指定分配顺序。程序优先结算已受伤模型，拒绝会多拔棋子的选择，并把不可避免的连贯性移除单独记录。

攻击池按存活模型及其合格武器计算，占点按范围内的存活模型与旗手计算。逐模型航点、移动顺序和拔模结果随回放保存，支持 Python 恢复和 2D 战术图。

赛前报告的 `deferred` 列出暂未执行的能力、选项和派系地形，包括样本中的 Gnawhole。逐模型 TTS 表现留待 3C3。

### v7 · 移动、连贯性与冲锋

普通移动按地图墙体做逐模视线判定。可见敌军的交战范围从底盘边缘水平延伸 3″，高度不限。移动距离取底盘同一个点走过的最大平面路径，并加上 2.5D 地形的累计攀爬升降。圆盘和椭圆盘都计实际旋转。§15.5 为避让突出部件而做的原地姿态微调和 §15.2.1 独立跳下暂未提供命令。

连贯性按水平底盘间距计算，默认 ½″。7 模及以上每模须有两个邻居。回场按当阶段原有的存活模型计算邻居。冲锋先掷 2D6，检查实际落点时至少一枚己方模型须在同一个可见敌模的 ½″ 内。可提前给 `BeginCharge.target_id` 作为搜索提示。成功与放弃记入 `ChargeFinished.succeeded`。

批次 1 的 AoS 回放头记录 `format_version: 7` 和 `ruleset: aos4-2026-11-movement`。历史日志按已有事件回放。 [AoS 4 核心规则](https://assets.warhammer-community.com/eng_aos_core%26key_the-rules_apr25-t7q3fbv0zb-bit50crc5k.pdf) · [2026 年 11 月规则更新](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

### v8 · 核心战斗与通用指令

`arena match` 的五轮模式写入 `aos4-2026-11-combat`。移动阶段可选择奔跑或撤退。近战先选择单位，再决定是否涌入，最后选择攻击目标。近战按先攻、正常和后攻的资格推进。攻击声明者先反应，All-out Attack 对本次攻击生效，All-out Defence 持续到本阶段结束。Rally 在双方自己的英雄阶段操作窗口或对方窗口可用，Redeploy 在对方移动阶段结束前的窗口可用。

终端可用指令菜单，或在 Rally 花点时输入 `rally 治疗点数 [回场模型ID...]`。涌入时可用 `pile 已接战的敌方单位ID 目标X 目标Y` 指定移动目标。自定义移动仍可提交航点或逐模型路线。

地形区域可标 `cover` 和 `obscuring`。地形效果按 2.5D 底盘轮廓判定，墙体视线仍使用地图障碍。默认桌的高台提供 Cover，树林底座提供 Cover 与 Obscuring。攻击一次选择一个目标单位，并逐模型核对射程、视线、Guarded Hero 和地形效果。

新版样本能力包包含 Thundershock 和 Warpgale。前者在施法方下次回合开始失效，后者的 Strike-last 持续到当前回合结束。旧日志由已提交事件恢复，v8 回放也不需要重掷、重新排阵或调用模型。 [2026 年 11 月规则更新](https://assets.warhammer-community.com/eng_18-11_aos_core%26key_rules_updates-rpedzeoxhy-dfkljutao4.pdf)

## 3C2 · 能力包与判罚

用两份原始军表编译候选包，查看 `entries` 和 `unresolved` 后，在新局显式选择 `--ability-pack`。包绑定两份文件的 SHA-256，内容与版本随回放保存。省略编译命令中的 `--judge-model` 可使用本地编译器。使用 DeepSeek 时，编译结果通过本地独立校验，调用明细另写入 `-judge.json`。

```sh
.venv/bin/python -m arena abilities compile \
  arena/fixtures/new_recruit/stormcast-380.json arena/fixtures/new_recruit/skaven-380.json \
  --version practice-01 --judge-model deepseek-flash --output output/phase3c2/practice-01.json
.venv/bin/python -m arena match --red ai --blue ai \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json \
  --ability-pack output/phase3c2/practice-01.json --output output/phase3c2/my-match
```

`match --judge-model deepseek-flash` 启用独立的运行时判罚。只有能力包明确列出 `judge_choices` 的能力才会进入此窗口。Judge 可以选择一个已审核选项或交回人工，骰点、目标、伤害和场上状态由 Python 结算。启用 `--referee terminal` 可在模型无法裁定时继续用终端处理。v5 回放保留选项、公开理由、骰点、召唤和回场坐标，播放时无需模型。

两份样本军表现阶段已编译 Lightning Blast、Wither 和 Seething Swarm。其余能力仍在 `unresolved`。样本没有祈祷者，也未选显化，因此祈祷点累积、消耗、增强效果以及显化进出场使用独立测试用例验收。规则测试使用项目 Battleplan。

## 3C3 · 大桌性能与逐模型观战

五轮模式共用同一份固定 Prompt 前缀，每次决策附单位摘要和原编号合法选项。战术图保留 1024 × 768，显示四边英寸刻度、地形图例、焦点单位与最近动作。TTS 场景协议 2 使用逐模增量，开局、诊断及恢复验证全量场景。回放格式仍支持 v1–v8。旧式单模棋子沿用 `unit/<id>`，大桌棋子用 `model/<model_id>`。真人面板仍受九个选项的限制。

### 环回和 DeepSeek 验收

| 模型数 | 场景模式 | 每事件平均请求／回包（字节） | RTT P95（ms） |
| --- | --- | ---: | ---: |
| 60 | 全量 | 18,909／17,108 | 1.673 |
| 60 | 增量 | 941／740 | 0.756 |
| 120 | 全量 | 37,239／31,478 | 2.418 |
| 120 | 增量 | 949／748 | 0.779 |

每种模式各测 110 个事件。120 模全量快照回包 31,486 字节，距离 256 KiB 上限还剩 230,658 字节。测试通过重复包、缺帧、坏 ACK、断线快照恢复、批量动画超时强制落点，以及 33 模 v8 的 418 个事件完整播放。此处为 TCP 参考端环回实测。

DeepSeek 文本对照每组 6 个正式样本。60 模缓存命中率由 0.0% 升至 75.2%，未命中 token 由 8,000 降至 5,222。120 模由 17.2% 升至 73.1%，未命中 token 由 11,096 降至 8,286。24 个正式动作均被引擎接受。全轮 32 次请求含预热与一次保留的 HTTP 400，按峰时及失败保留额合计约 0.01868 美元。 [环回报告](../../output/phase3c3/transport.json) · [DeepSeek 报告](../../output/phase3c3/deepseek.json) · [离线 Prompt 基准](../../output/phase3c3/prompt-offline.json)

```sh
# 本地重跑，保留同目录已有的付费报告
.venv/bin/python -m arena.benchmark_3c3 --output output/phase3c3
# 另开结果目录重跑真实文本对照。此命令使用付费 API
.venv/bin/python -m arena.benchmark_3c3 --deepseek-only --output output/phase3c3/api-repeat
```

### 本机 TTS 实机验收与中文控件

本机已加载新版 [3C3 测试存档](../../output/phase3c3/TS_Save_3C3.json)（`Arena 3C3 Test`）完成以下实机验证：
- **33 模 v8 五轮 DeepSeek 实战回放**（[deepseek-v8-live/replay.jsonl](../../output/phase3c3/deepseek-v8-live/replay.jsonl)，112/112 合法、五轮缓存命中率 **82.19%**、成本约 \$0.017–\$0.033）：313 事件、48 个锁定组件全程零报错播通，20 模氏族鼠顺序动画超过 4 秒时触发超时强制落位并继续播放；
- **120 模大桌与断线重连**（[replay-120.jsonl](../../output/phase3c3/replay-120.jsonl)）：135 个锁定组件完整播通移动、伤亡进阵亡区、回场、显化召唤与驱散，并通过 `--verify-reconnect` 断线后终局快照恢复与重复帧去重；
- **中文界面与播放控制**：通过 [i18n.py](../../arena/i18n.py) 统一映射 GW 官方中文兵种、法术、指令与地形名称，TTS 顶栏新增 `暂停 / 继续`、`单步 +1`、`减速`、`加速` 实时控件，支持 `--paused` 开局单步播放。

```sh
.venv/bin/python -m arena tts make-save "$HOME/Library/Tabletop Simulator/Saves/TS_Save_1503.json"
.venv/bin/python -m arena tts inspect
.venv/bin/python -m arena tts play output/phase3c3/deepseek-v8-live/replay.jsonl
.venv/bin/python -m arena tts play output/phase3c3/replay-120.jsonl --verify-reconnect
```

## Phase 4 · ToolAgent

`tool-ai` 可以在移动、冲锋落位、机动与群殴移动窗口依据中文战术图提交任意目标坐标、最多八个航点和阵型。Python 用现有规则搜索合法落位。普通局部修复以 1.5″ 为半径，纯超程可沿原折线截断，再在截断点周围微调。模型确认提案后，规则引擎独立重验已生成的逐模路线。控点、攻击概率、威胁、集结和撤退分析只读，原有 `ai` 仍可上场对照。

```bash
.venv/bin/python -m arena match --red tool-ai --blue ai --vision \
  --board arena/fixtures/battle-table.json \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json \
  --ability-pack output/batch2-v8/ability-pack.json
.venv/bin/python -m arena.benchmark_phase4 latency
.venv/bin/python -m arena replay output/phase4/mirror-blue-tool/replay.jsonl
.venv/bin/python -m arena tts play output/phase4/mirror-blue-tool/replay.jsonl --paused
```

空间窗口把 PNG 放在首条动态消息末尾，后续轮次追加文本工具结果。非空间窗口只传文本。`--tool-rounds` 配置关键窗口上限，默认 3，范围 1–4。工具调用、修复、重试、缓存、成本覆盖率和各方作战备忘录写入 `metrics.json`。`replay.jsonl` 继续使用 v8，可离线回放。

独立审计返工增加了航点微调、移除违例航点后保持原阵型自动绕障、全／部分遮蔽标记，以及反应、集结和撤退前的量化提示。威胁分析共享模型底盘、视线和地形缓存，并先用武器射程与包围盒筛选攻击对子。复测见 [汇总报告](../../output/phase4/summary.json) 与 [时延明细](../../output/phase4/latency.json)。

八道 [残局](../../output/phase4/puzzles.json) 使用三轮工具预算，ToolAgent 得 8/8，保留的本轮基线得 7/8。残局组请求含前置诊断共 44/48 次，峰时折算约 $0.012。

镜像组两场均以两轮工具预算完成五轮，共 330/450 次请求，峰时折算约 $0.121。两个付费对局均跑在同一返工中间版。最终补丁完善 keep 阵型绕障并保留原有的部分遮蔽判定，对局窗口离线复算显示部分工具反馈发生变化。最终补丁上的双向付费镜像尚未验收，剩余 120 次不足以按同设置重跑两场。两份现有 v8 回放均通过 TTS TCP 环回。3C3 已验收的中文存档与播放控件继续适用。

## Phase 5A · v9 高阶战斗

新五轮 CLI 对局默认使用 v9，使用 `--rules 8` 可运行旧规则对局。v1–v8 日志继续离线恢复。v9 支持同一武器按攻击次数分火、自选受防护目标、逐目标特保和拔模，以及掩护射击、反冲锋、法术干预和强行突破。报告和骰面写入 v9 事件，复盘不重新掷骰。

终端支持以下命令，并保留编号选择。武器槽位按每个模型的武器列表从 0 开始计数。

```text
split attacker_id [{"model_id":"model-id","weapon_slot_id":0,"target_id":"enemy-id","attack_count":2}]
pool target_id
reserve unit_id [{"model_id":"model-id","position":[8.0,27.0],"angle_degrees":0}]
```

对局可传 `--reserves reserves.json`。配置按单位 ID 映射，例如 `{"red:unit-id":{"source":"deploy","min_enemy_gap":9.0,"earliest_round":1}}`。配置表也支持 New Recruit 导入后的单位 ID。预备队的模型 ID 不写进开局场上布阵文件。未进场的部署预备队默认在第 4 轮开始销毁，`Battleplan.reserve_expiry_round` 可覆盖或设为 `null`。

```bash
.venv/bin/python -m arena.phase5a --output output/phase5a/local-check
.venv/bin/python -m arena replay output/phase5a/acceptance/replay.jsonl
.venv/bin/python -m arena tts play output/phase5a/acceptance/replay.jsonl --paused
```

[五轮验收报告](../../output/phase5a/acceptance/report.json)包含分火、四项指令、预备队空降、阵亡和未入场销毁。TTS 使用现有场景协议 2 与中文存档。终端可完整编辑分火，TTS 真人面板保留快捷菜单。批次 5A 的 TTS 验证使用 TCP 环回。

## Phase 5B · v10 原创赛季战局

五轮对局默认仍用 v9。用 `--rules 10` 启用原创赛季包。地图默认横谷争夺，每方战前锁定两张不同的战术卡。可选战局为 `cross-valley`（横谷争夺）、`twin-bastions`（双翼要塞）和 `diagonal-breakthrough`（斜线突破）。卡 ID 为 `midline`（中线推进）、`wings`（两翼穿插）、`charge-and-claim`（接战夺地）和 `defence`（纵深防守）。

```bash
.venv/bin/python -m arena match --rules 10 --battleplan-id diagonal-breakthrough \
  --red-tactics midline charge-and-claim --blue-tactics wings defence \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json \
  --ability-pack output/phase5b/acceptance/ability-pack.json
```

v10 在部署完毕后先定目标点归属，回合末再分别结算主分和战术分。目标使用 40 mm 标记，从边缘水平量 3″，v1–v9 保留原有的 `radius` 测距。每张卡每回合最多完成一阶，每阶 5 VP。先决定行动顺序和劣势方，再发放 CP。主动抢先手使用原创包默认的 11 VP 门槛，可通过 `--seize-vp-threshold` 调整。地图、计分策略、选卡、能力包及配置哈希随 v10 回放保存。预设使用固定开局部署政策，支持 `--deployment` 导入逐模布阵。原创赛季包的地图、卡片和专属规则与官方 GHB 完整赛季包分别发布。

[离线验收报告](../../output/phase5b/acceptance/report.json)记录两份 380 分军表的三场 33 模五轮脚本局。红蓝比分依次为横谷争夺 **14:17**、双翼要塞 **23:9**、斜线突破 **30:22**，共 **1,071** 个事件通过 TTS 协议 2 TCP 环回，包含中文字幕、中途重连和重复帧去重。战术卡全部 12 阶由定向测试覆盖。能力包新增解放者领地控点加成和次元抬枪射程加成，勇士和旗手继续由引擎原生结算。五轮验收和回放使用零次 DeepSeek 调用。

```bash
.venv/bin/python -m arena.phase5b --output output/phase5b/local-check
.venv/bin/python -m arena replay output/phase5b/acceptance/diagonal-breakthrough/replay.jsonl
```

本批通过自动 TCP 环回。本机 TTS 实机待复核。加载 [现有中文存档](../../output/phase3c3/TS_Save_3C3.json)，在 TTS 中使用暂停、单步和调速控件，核对目标圈、控点颜色、分账字幕及战术进度。

```bash
.venv/bin/python -m arena tts play output/phase5b/acceptance/diagonal-breakthrough/replay.jsonl --paused --verify-reconnect
```

[历史回放复验清单](../../output/phase5b/acceptance/replay-regression.json)包含 31 份历史对局、额外一份 v7 测试夹具与三份 v10 对局。

## Phase 5C · v11 战卷能力

`--rules 11` 继承 v10 的原创赛季地图、部署和战术卡。五轮对局默认仍使用 v9。v11 能力包支持鼠跃术、神圣转移、治疗风暴、次元石碎片、复仇冲锋和群星坠落。编译器按 New Recruit 档案 ID 和文本哈希启用能力，文本变更会退回待支持清单。

```bash
.venv/bin/python -m arena abilities compile \
  arena/fixtures/new_recruit/stormcast-380.json \
  arena/fixtures/new_recruit/skaven-380.json \
  --rules 11 --version local-warscroll-v11 --output output/warscroll-v11.json
.venv/bin/python -m arena match --rules 11 --battleplan-id diagonal-breakthrough \
  --red-roster arena/fixtures/new_recruit/stormcast-380.json \
  --blue-roster arena/fixtures/new_recruit/skaven-380.json \
  --ability-pack output/warscroll-v11.json
```

祈祷先看骰，再选择积存仪式点或应验。传送通过可验证的逐模落位原子提交，终端支持 `relocate [JSON 逐模位姿]`。仅在引擎能证明无解时可用 `relocate []` 结束。自动找不到建议位置时，可在终端提交合法落位。次元石施法原骰合计 13 时，目标效果及拔模全部结算后，再单独处理自身反噬。

[61 模合成扩容验收局](../../output/phase5c/acceptance/report.json)在斜线突破以固定种子打满五轮，红蓝比分 **10:20**，DeepSeek 调用为零。日志记录逐模重设、治疗、预备队空降及全灭后冲锋重掷和先攻。协议 2 自动 TCP 环回播放 **352** 个事件。快照最大请求／ACK 为 **19,107／15,300 B**，增量最大请求／ACK 为 **2,333／1,797 B**。查看[回放](../../output/phase5c/acceptance/replay.jsonl)、[终局图](../../output/phase5c/acceptance/final.png)和[历史回放复验清单](../../output/phase5c/acceptance/replay-regression.json)。

```bash
.venv/bin/python -m arena.phase5c --output output/phase5c/local-check
.venv/bin/python -m arena replay output/phase5c/acceptance/replay.jsonl
```

本机 TTS 实机待复核。加载[现有中文存档](../../output/phase3c3/TS_Save_3C3.json)，检查重设落位、血量、中文解说与暂停／单步／调速。

```bash
.venv/bin/python -m arena tts play output/phase5c/acceptance/replay.jsonl --paused --verify-reconnect
```
