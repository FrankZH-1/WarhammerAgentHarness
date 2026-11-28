# Batch 3 · Codex 评估反馈

- 来源文件：`b3_eval_reply.json`
- 模型：`gpt-6.2-sol` / `effort=high`

---

**建议 3C3 保持 v8 回放格式，单独升级 TTS 场景协议。** Python 继续负责规则和落盘，TTS 按已提交事件显示逐模状态。本轮只读检查了代码、历史指标和本机环境，并做了内存包体估算。未修改文件、调用 DeepSeek 或启动 TTS。

## 1. 模块设计与协议

| 模块 | 建议实现 |
|---|---|
| **Prompt 与指标** | 当前 `agent.py` 已按单位发送状态，尚未展开逐模坐标。问题在于动态字段前置，静态地图和军表也未组成共享前缀。建议由 `match_cli.py` 每局构建一次 `MatchPrompt`，红蓝共用同一份规范序列化的 `system` 消息，包含规则版本、输出格式、地图标签、军表卡和已审核能力。动态消息保留单位质心、存活数、HP、高度、状态、有限数量的关键距离及原编号 `legal_actions`。上一动作应取已提交事件。PNG 位置已经在 `user` 末尾，保持即可。距离按窗口相关单位计算，避免每次重算全场两两关系。DeepSeek 需要完整匹配已持久化的前缀，单靠字节一致无法保证每次命中。 [DeepSeek 缓存规则](https://api-docs.deepseek.com/guides/kv_cache/) |
| **2D 战术图** | `render.py` 保持 1024×768 和现有调用方式，增加可选 `focus_unit_id` 与动作提示。当前已有旋转椭圆和目标归属色，补齐上、右刻度，以及可叠加的 Cover、Obscuring、禁停和高台样式。120 模时默认每单位一个短标签，按确定性顺序避让，挤不开时放侧栏；只有焦点单位显示细粒度角色和范围。3″ 用焦点单位存活底盘的外扩合并轮廓，移动范围标为提示。箭头由前后状态及最近有视觉意义的事件生成，单个 `last_event` 不足以还原移动起点。 |
| **TTS 场景协议** | 新增 `arena/tts/scene.py`，统一生成实时和复盘的场景投影。`snapshot` 下发全量地图与棋子，`inspect` 和恢复时做全量校验。`advance` 的 `body` 包含 `scene_protocol`、`session`、`base_version`、`version`、`upserts`、`remove_keys`、`objective_changes`、`hud` 和可选 `animation`、`cue`。ACK 返回版本、变动键的实测坐标／朝向／锁定状态、已移除键及 `animation_fallback`。普通 ACK 按键读取对象，避免调用全量 `scan()`。同版本重发不重复动画，缺帧、校验失败或会话不符时用快照恢复。 |
| **逐模演出与墓地区** | 多模型投影为 `model/<model_id>`，旧式单模沿用 `unit/<id>`。显化按权威状态生成或移除。当前事件字段实际是 `Moved.model_paths`、`model_positions`、`movement_order`。有路线时按记录逐模依序或并行播放，旧记录缺路线时使用记录的终点。整体超时后锁定并强制对齐本批所有对象的位置、高度和朝向。墓地区建议分设在两条 60″ 长边外，按开局阵容分配固定槽位，槽距按最大底盘外径加间隙计算。回场沿用原模型键。动作线用独立对象图层，或与持久边框、地形和目标圈合并后统一提交。 [TTS 对象与 Vector Lines API](https://api.tabletopsimulator.com/object/) |

拟改动 `agent.py`、`match_cli.py`、`render.py`、`live.py`、`tts/scene.py`、`tts/playback.py`、`tts/transport.py`、`tts/arena.lua`、`tts/hud.xml`、`tts/table.py`。若本期开放大桌真人操作，还需改 `tts/player.py`。基准与测试样例放在独立的 3C3 测试入口。

## 2. 兼容与容量风险

- **回放与协议分别版本化。** v1–v8 继续按原事件读取，场景层接受 `unit/`、`model/` 混合对象。新版存档负责新协议，旧存档可保留单模播放路径。外层继续用扁平字段和 JSON 字符串 `body`，保持现有 TCP 39999 请求、39998 回调。旧航点没有逐段高度，动画可做视觉过渡，终点始终按日志对齐。实机需校验椭圆 0°／90° 映射、墓地区承托和超时后的旋转落位。 [TTS External Editor API](https://api.tabletopsimulator.com/externaleditorapi/)
- **建议 `MAX_CALLBACK` 首版设为 256 KiB。** 用实际测试地图、模型 ID 长度和模拟的逐模回包字段，按内外两层 JSON 在内存序列化。60／120 模普通回包约 **20／36 KiB**。120 模在长中文、引号和 ASCII 转义压力场景下约 **166 KiB**，超过现有 128 KiB 约 **38 KiB**，离建议上限约 **90 KiB**。这是包体估算，实机还需测 Lua 编码、发送和回调读取。验收计外层 UTF-8 字节数，并限制可变展示字段，超限时明确报错。
- **真人操作是单独的放行条件。** `TTSPlayer` 当前超过九个选项会报错，Lua 点选也只认 `unit/`。若本期开放大桌真人，需做分页并保留全局选项编号，把 `model/` 点选映射到所属单位，继续校验主机、会话、窗口和版本。直播观察端积压可从快照追上，真人窗口必须等桌面确认到对应版本再开放。

## 3. 60／120 模验收

- **本地对照** · 固定种子、军表、快照及事件序列，覆盖多模移动、拔模、回场、显化、动作线、重复包、缺帧、断线和动画超时。旧 Presenter 会拒绝多模型，因此性能基线应当用**同一批逐模数据走全量传输和全量回扫**，再与增量版比较。分别报告请求和回包字节数、环回 RTT P95、实机动画耗时及超时率。通过条件包括全量恢复与逻辑终局一致、普通增量只回传变动对象、超时继续播放，以及 33／60／120 模战术图无关键标签遮挡。
- **DeepSeek 对照** · 本机 Key 文件存在且权限为 `600`，本轮未验证认证或余额。历史 3B 缓存命中率为 **4.6%**，3C2 为 **7.1%**，两份旧日志可作参考。建议获批后用同模型、同快照做 **32 次文本请求**，两种规模 × 两种格式 ×（2 次预热＋6 次采样）。前后两臂使用相同合法选项，分别报告静态前缀比例、provider 命中／未命中 token、P95、动作提交通过率及估算费用。缺失指标保留未知并报覆盖率，P95 标明小样本。按每次 10,000 输入 token、200 输出 token、全部未命中估算，峰时约 **$0.104**，建议预算 **$0.15**。图像模式另测，避免混入口径。 [DeepSeek 定价](https://api-docs.deepseek.com/quick_start/pricing/) · [3B 历史指标](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/phase3b/deepseek-five-rounds/metrics.json) · [3C2 历史指标](/Users/zhaoyifei/Documents/ChatGPT/战锤/output/phase3c2/deepseek-reviewed/metrics.json)
- **TTS 实机边界** · 本机已安装 TTS，旧测试存档存在。检查时未发现本机 TTS 进程或 39998／39999 监听，**14.2.2 是历史验收版本，本轮未核实运行版本**。先用环回验证包体、版本和恢复，再出新版 `make-save` 存档。加载后用 `arena tts inspect` 和 `arena tts play <日志> --verify-reconnect` 验证 Lua 回调、动画、墓地区和 HUD。

## 4. 请拍板

1. **大桌真人是否纳入 3C3 放行。** 推荐先验收大桌直播观战和复盘，保留旧单模真人交互。若本期也要在 TTS 内操作大桌，将分页、逐模点选和过期窗口回归列为同级验收。
2. **是否授权 32 次付费 DeepSeek 文本对照。** 推荐按 **$0.15** 预算执行，图像组单独安排。
3. **实机是否为本期完成条件。** 推荐把环回与实机分别记录，借新版存档完成至少一次 **120 模**实机播放与断线恢复，再验收逐模 TTS 表现。
