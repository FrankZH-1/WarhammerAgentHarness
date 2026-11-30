# BrainAgent Phase B1 独立验收结论

- **验收角色**：PM / Architect（独立审计与签字）
- **验收日期**：2026-11-30
- **被验交付**：Commit `e4802f9`（`code_phaseB` 线程 `01a2229c-79db-7362-b1e8-bcb8aaec54e6` / Turn `01a22a30-c4c6-78c1-bf3e-9514b3999e76`）
- **对照契约**：[BrainAgent PRD v1.2 §7.1 冻结开工单](../specs/BrainAgent-PRD与架构设计.md#b1-freeze-order) · [工程回执](../feedback/brain_b1_feedback.md) · [全局路线图](../roadmap.md)
- **验收结论**：✅ **通过放行（0 返工）**

---

## 1. 变更边界与工程红线审计

经独立执行 `git show --stat e4802f9`、`git status --short` 与 `shasum -a 256` 逐项核查：

- **允许改动清单核对**：仅涉及 8 个授权文件——`arena/brain/{__init__,knowledge,candidates,evaluator,probe}.py`、`tests/test_brain_b1.py`、`docs/00-project-status.md`、`docs/feedback/brain_b1_feedback.md`。
- **禁止改动红线核对**：
  - `arena/model.py`（未向 `Unit` 新增 `points` 字段，`test_brain_b1.py` 已断言锁定）、`arena/engine.py`、`arena/battle.py`、`arena/replay.py`、`arena/season_v10.py` **0 改动**；
  - `arena/__main__.py`、`arena/match_cli.py` **0 改动**（符合 D4=A）；
  - `arena/tts/arena.lua`（`c4e6561ac4f52bd7ca3d660848e1a6c6636a4d37375b9208f44a774ced43d1af`）与 `arena/tts/hud.xml`（`e31107efab811503ca5f6ea75c6ee6807546f27b237b6ab6ef05befb5515dd3a`）**字节完全一致**；
  - PM 维护文档 `docs/specs/*` 与 `docs/roadmap.md` **0 越权改动**；
  - 外部联网与付费 DeepSeek API 调用为 **0**。

---

## 2. 独立复验命令与实测结果

在仓库根目录独立执行以下两条命令复验：

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m arena.brain.probe \
  --replay-before output/brain_b1/replay-before.json
```

| 冻结门禁（DoD） | 阈值要求 | PM 独立复验结果 | 判定 |
| --- | --- | --- | --- |
| **全量自动化单测** | 既有 339 + B1 全绿 | **355/355 OK**（16.484s，含新增 16 项 B1 单测） | ✅ 通过 |
| **48 份历史回放兼容** | v1–v13 原件/摘要/终局 100% 不变 | **48/48 一致**（`changed: []`，逐份比对原件 SHA-256、`format_version`、`config_sha256`、序列化终局 SHA-256） | ✅ 通过 |
| **候选权威引擎校验** | 输出候选 100% 合法 | 移动 **23/23（100%）**、攻击 **7/7（100%）**（含 v9 分火 3、v13 随机开窗 1、v13 锁骰分配 3） | ✅ 通过 |
| **固定有解案例覆盖** | 100%（每例 ≥1 可提交解） | **7/7（100%）**（覆盖官方 380、原创 v13、普通/修复/绕障窄路/混合椭圆/20 模连贯） | ✅ 通过 |
| **全分母可审计偏移** | 均值 ≤ 0.5″，不得丢弃失败例 | 25 次采样含 `native_legal=22, repaired_legal=1, unsolved=1, timeout=1`；全分母均值 **0.014″**、最大 **0.15″**（已落位均值 0.0065″） | ✅ 通过 |
| **计分与伤害预测误差** | 对照黄金谓词与解析分布 | 官方 Aqshy (`3:5:score:360`) 与原创 v13 (`1:1:score:67`) 控点/主分/战术卡误差均为 **0**；常规及条件 mortal Ward 伤害期望与质量误差均为 **0.0** | ✅ 通过 |
| **冷/热缓存隔离负例** | 同 `state.version` 零串味 + 有界 LRU | **10/10 通过**（同版本位姿/朝向底盘高程/拔模/阶段/命中与射程修正/遮蔽/Twist 移除目标/动态地形销毁/显化移除）+ `maxsize=32` LRU 上限验证通过 | ✅ 通过 |
| **33 模热路径 `V(s)` 时延** | P95 < 3.0 ms（不含完整菜单） | 33 模冷评 6.830 ms、热路径 P50 0.210 ms / **P95 0.340 ms**（代码端回执为冷 4.225 ms / 热 P95 0.202 ms） | ✅ 通过 |
| **大桌性能诊断（非阻断）** | 单列观测读数 | 105 模：冷 9.136 ms / 热 P95 0.202 ms；153 模：冷 29.087 ms / 热 P95 0.923 ms | ℹ️ 已建档 |

---

## 3. 代码审查意见与 B2 交接事项（非 B1 阻断）

通读全部新增代码（[knowledge.py](../../arena/brain/knowledge.py)、[candidates.py](../../arena/brain/candidates.py)、[evaluator.py](../../arena/brain/evaluator.py)、[probe.py](../../arena/brain/probe.py) 与 [test_brain_b1.py](../../tests/test_brain_b1.py)），整体工程结构克制、隔离严谨、无越权副作用。以下两项架构观察记入 **Phase B2a/B2b 规格前置输入**：

1. **B2b 束搜索下的冷评估开销与子状态增量缓存**：
   - B1 的 `Evaluator._cached_snapshot` 以完整冻结 `BattleState` 为键（安全零串味，33 模热路径 0.20–0.34 ms），但 B2b 束搜索展开的每个新子节点都是不同 `BattleState`，全态缓存必然未命中而支付冷评成本（当前 33 模约 `4.2–6.8 ms`，105 模约 `9 ms`，153 模约 `28–29 ms`）。
   - 在 33 模小桌下，B2b 首版（深 1–2、束宽 2–4，约 10–30 次叶节点评估）即使走冷评也处于 `350 ms` 预算内；但在 105/153 模大桌下，B2b 需评估引入**按未变动单位复用的子状态增量几何/对位缓存**或分层粗筛。
2. **B2 真实多模实盘走位采样覆盖**：
   - B1 探针在 `official_380` 与 `original_v13` 两个真实快照中首个行动单位为单模 `Knight-Arcanum`，多模排阵则由 `mixed_oval`（2 模）与 `20_model_coherency`（20 模）微场景覆盖；同时 `candidates.py:265` 对 `native_legal` 直接记 `0.0"`（符合 B1 契约，且当前 22 个样本锚点与落点完全重合）。建议 B2 增补真实双 380 地图上的多模单位（如 5 模 Liberators、3 模椭圆 Palladors、20 模 Clanrats）走位偏移实测，并在 `native_legal` 时校验/记录实际质心差。

---

## 4. 放行与下一步建议

- **Phase B1 正式结项**（0 返工，Codex 5h 额度消耗 26%：88% → 62%，周剩余 79%）。
- **后续待用户决策**：是否接着进入 **Phase B2a（插件式 `pure-search` 选手 + 全 38 选手窗确定性基线与 2 裁判窗边界，0 付费 API）** 的规格细化与冻结，或先放行主线 A 的 **Phase 6A-1a**。
