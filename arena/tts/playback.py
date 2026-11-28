import asyncio
from math import dist, isclose, isfinite
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from shapely.geometry import Polygon, box

from ..battle import decision_side
from ..i18n import (
    zh_tactic, zh_tactic_stage, ability_label, unit_label, zh_maneuver, zh_order, zh_phase, zh_side, zh_stat, zh_strike, zh_terrain_name,
)
from ..model import (
    AbilityActivated, DamagePlanOpened, FactionTerrainDestroyed, FactionTerrainPlaced, ReplacementCreated,
    RoundAbilitiesChanged, TerrainAbilityUsed, TransitHazardRolled,
    PriorityDecided, UnderdogDetermined, ObjectivesResolved, PrimaryScored, BattleTacticCompleted, SnipersActivated,
    BacklashQueued, BacklashReleased, ChargeDiceReduced, ChargeRerollResolved, RelocationProtected, ShardsActivated,
    UnitDestroyed, UnitHealed, UnitRelocated,
    DamagePoolsReady, ReserveSetUp, ReserveDestroyed, PowerThroughStarted, PowerThroughFinished,
    AbilityDamage, AbilityResolved, AttackDeclared, AttackResolved, BattleState, Board, ChargeFinished, ChargeRolled,
    CoherencyLosses, CombatPassed, CommandSpent, CpChanged, FightFinished, FightPositioned, FightStarted,
    FightTierChanged, LiveState, MagicResolved, MagicRolled, ManeuverFinished, ManeuverStarted, ManifestationPlaced,
    ManifestationRemoved, ModelsReturned, ModifierApplied, ModifiersExpired, Moved, ObjectiveAssigned,
    OpponentWindowOpened, PhaseChanged, PriorityRolled, RallyRolled, RallySpent, ReactionChosen, RecordedEvent,
    RoundStarted, RulingRequested, Scored, State, StrikeApplied, TurnStarted,
)
from ..replay import presentation_timeline
from ..visuals import action_cue
from . import scene
from .transport import Bridge, BridgeError

WORLD_SCALE = 0.4
TABLE_SURFACE = 1.05
UNIT_OFFSET = 0.24
HUD_GLYPHS = str.maketrans({"—": "-", "–": "-", "⚔": " vs "})
PACE_STEPS = (0.0, 0.1, 0.25, 0.45, 0.8, 1.5, 2.5, 4.0)


def board_payload(board: Board) -> dict[str, Any]:
    terrain = []
    features = [(obstacle.name, obstacle.vertices, None, False) for obstacle in board.obstacles]
    features.extend((region.id, region.vertices, region.elevation or (region.height if region.blocks_landing else 0),
                     region.blocks_landing) for region in board.terrain)
    for name, vertices, height, no_stop in features:
        xs = sorted({x for x, _ in vertices})
        ys = sorted({y for _, y in vertices})
        polygon = Polygon(vertices)
        # Fill orthogonal test footprints with built-in blocks. The outline remains exact.
        blocks = [
            [x0, y0, x1, y1]
            for x0, x1 in zip(xs, xs[1:])
            for y0, y1 in zip(ys, ys[1:])
            if polygon.covers(box(x0, y0, x1, y1))
        ]
        terrain.append({"name": zh_terrain_name(name), "vertices": vertices, "blocks": blocks if height != 0 else [],
                        "height": height, "no_stop": no_stop})
    return {
        "width": board.width, "height": board.height, "terrain": terrain,
        "objectives": [{"id": point.id, "center": point.center, "radius": point.display_radius} for point in board.objectives],
    }


def state_payload(state: State) -> dict[str, Any]:
    payload = {
        "version": state.version,
        "vp": state.vp.model_dump(),
        "units": [
            {"id": unit.id, "side": unit.side, "position": unit.position, "radius": unit.radius,
             "health": unit.health, "max_health": unit.max_health, "elevation": unit.elevation}
            for unit in state.units
        ],
        "objectives": [
            {"id": point.objective_id, "owner": point.owner or "neutral"}
            for point in state.objectives
        ],
    }
    if isinstance(state, LiveState):
        payload["live"] = {
            "round": state.battle_round, "turn": state.turn,
            "side": decision_side(state) if isinstance(state, BattleState) else state.active_side,
            "phase": state.decision_kind, "cp": state.cp.model_dump(),
        }
    return payload


def cues(event: RecordedEvent | None, state: State) -> dict[str, Any]:
    name = lambda unit_id: unit_label(state, unit_id)
    spell = lambda ability_id: ability_label(state, ability_id)
    match event.effect if event is not None else None:
        case AbilityActivated(ability_id=ability, side=side, target_ids=targets):
            return {"caption": f"{zh_side(side)}发动{spell(ability)} · " + "、".join(map(name, targets))}
        case DamagePlanOpened(plan=plan):
            pools = [row for group in plan.groups for row in group.pools]
            return {"caption": "待结算伤害：" + "、".join(
                f"{name(row.pool.target_id)} {row.pool.amount}" if not row.transit_terrain_id
                else f"{name(row.pool.target_id)}穿越{name(row.transit_terrain_id)}" for row in pools)}
        case FactionTerrainPlaced(unit=unit):
            return {"caption": f"{zh_side(unit.side)}发动{spell('splinters_of_the_vermindoom')}，布设{name(unit.id)}",
                    "focus": unit.position}
        case FactionTerrainDestroyed(unit_id=unit):
            return {"caption": f"{name(unit)}被摧毁，移出战场"}
        case TerrainAbilityUsed(ability_id=ability, source_id=source, target_id=target):
            return {"caption": f"{name(source)}发动{spell(ability)} → {name(target)}"}
        case TransitHazardRolled(terrain_id=terrain, target_id=target, die=die):
            return {"caption": f"{name(terrain)}·{spell('6fab-6d2e-bb4f-7588')}：{name(target)}掷出 {die}"}
        case ReplacementCreated(unit=unit):
            return {"caption": f"{name(unit.id)}替换单位进场（{len(unit.models)} 枚模型）", "focus": unit.position}
        case RoundAbilitiesChanged(window=window):
            return {"caption": f"{zh_side(window.remaining[0])}处理轮初能力" if window else "轮初能力结算完成"}
        case Moved(unit_id=unit_id, destination=location, movement_kind=kind):
            return {"caption": f"{name(unit_id)} {zh_maneuver(kind)}", "move_id": unit_id, "focus": location}
        case CommandSpent(order=order, unit_id=unit, cost=cost):
            return {"caption": f"{name(unit)} 使用{zh_order(order)}（{cost} 指挥点）"}
        case ManeuverStarted(maneuver=kind, unit_id=unit, roll=roll):
            return {"caption": f"{name(unit)}：{zh_maneuver(kind)}掷骰 {roll}"}
        case ManeuverFinished(unit_id=unit, maneuver=kind):
            return {"caption": f"{name(unit)} 完成{zh_maneuver(kind)}"}
        case RallyRolled(unit_id=unit, rolls=rolls):
            points = sum(roll >= 4 for roll in rolls)
            return {"caption": f"{name(unit)} 集结掷骰：{', '.join(map(str, rolls))}（获得 {points} 点）"}
        case RallySpent(unit_id=unit, healed=healed, model_ids=ids):
            return {"caption": f"{name(unit)} 集结：治疗 {healed} 点，重返战场 {len(ids)} 枚模型"}
        case ModelsReturned(unit_id=unit, models=models):
            return {"caption": f"{name(unit)} 重返战场 {len(models)} 枚模型"}
        case CoherencyLosses(unit_id=unit, model_ids=ids):
            return {"caption": f"{name(unit)} 因连贯性额外移除 {len(ids)} 枚模型"}
        case UnitRelocated(unit_id=unit, positions=positions):
            return {"caption": f"{name(unit)} 重设落位 · {len(positions)} 枚模型"}
        case RelocationProtected(unit_id=unit):
            return {"caption": f"{name(unit)} 获神圣转移保护 · 受攻命中 -1 至本大轮结束"}
        case UnitHealed(unit_id=unit, die=die, amount=amount):
            return {"caption": f"{name(unit)} 治疗风暴掷出 {die}，恢复 {amount} 点血量"}
        case ShardsActivated(unit_id=unit):
            return {"caption": f"{name(unit)} 发动次元石碎片"}
        case BacklashQueued(unit_id=unit):
            return {"caption": f"{name(unit)} 的次元石反噬将在法术结算完毕后处理"}
        case BacklashReleased(unit_id=unit):
            return {"caption": f"{name(unit)} 结算次元石反噬"}
        case UnitDestroyed(unit_id=unit):
            return {"caption": f"{name(unit)} 全灭"}
        case ChargeDiceReduced(unit_id=unit):
            return {"caption": f"{name(unit)} 受群星坠落影响，冲锋少掷 1 骰"}
        case ChargeRerollResolved(unit_id=unit, original=old, final=dice, rerolled=again):
            previous, current = " + ".join(map(str, old)), " + ".join(map(str, dice))
            return {"caption": f"{name(unit)} 复仇冲锋重掷 {previous} → {current}" if again
                    else f"{name(unit)} 保留冲锋骰 {current}"}
        case MagicRolled(use=use, dice=dice, outcome=outcome, discard_index=index):
            dice_text = " + ".join(map(str, dice))
            caster = name(use.unit_id) if use else ""
            skill = spell(use.ability_id) if use and use.ability_id else "能力"
            if index is not None:
                verdict = "成功" if outcome == "cast_ready" else "失败"
                return {"caption": f"弃掉第 {index + 1} 颗施法骰，保留 {dice_text}，合计 {sum(dice)} · 施法{verdict}"}
            if outcome == "chant_rolled":
                return {"caption": f"{caster} 祈祷「{skill}」掷出 {dice_text}，合计 {event.effect.total} 点仪式点"}
            if outcome == "shards_rolled":
                return {"caption": f"{caster} 次元石施法骰 {dice_text} · 选择弃一骰"}
            if outcome == "shards_perfect":
                return {"caption": f"{caster} 次元石施法 {dice_text} 合计 13 · 无法反制"}
            if outcome == "relocation_ready":
                return {"caption": f"{name(state.magic.target_id)} 等待重设落位 · {spell(state.magic.ability_id)}"}
            if outcome == "activated":
                return {"caption": f"{caster} 发动「{skill}」"}
            if outcome == "counter_passed":
                return {"caption": "放弃反制法术"}
            if outcome == "miscast":
                return {"caption": f"{caster} 施放「{skill}」掷骰 {dice_text}（施法失控！）"}
            if outcome == "cast_failed":
                return {"caption": f"{caster} 施放「{skill}」掷骰 {dice_text}（施法失败）"}
            if outcome == "cast_ready":
                return {"caption": f"{caster} 施放「{skill}」掷骰 {dice_text}（成功）"}
            if outcome == "ritual_lost":
                return {"caption": f"{caster} 祈祷掷骰 {dice_text}（神恩反噬）"}
            if outcome == "prayer_ready" and not dice:
                return {"caption": f"以 {event.effect.total} 点仪式点应验祈祷"}
            if outcome == "prayer_ready":
                return {"caption": f"{caster} 祈祷「{skill}」掷骰 {dice_text}（祈祷成功）"}
            if outcome == "ritual_banked" and not dice:
                return {"caption": f"积存至 {event.effect.total} 点仪式点"}
            if outcome == "ritual_banked":
                return {"caption": f"{caster} 祈祷蓄能掷骰 {dice_text}"}
            if use and use.action == "counter":
                verdict = "反制成功" if outcome in {"unbound", "countered", "succeeded"} else "反制失败"
                return {"caption": f"{caster} 反制「{skill}」掷骰 {dice_text}（{verdict}）"}
            if use and use.action == "banish":
                verdict = "驱散成功" if outcome in {"banished", "succeeded"} else "驱散失败"
                return {"caption": f"{caster} 驱散显化掷骰 {dice_text}（{verdict}）"}
            return {"caption": f"{caster}「{skill}」掷骰 {dice_text}".strip()}
        case MagicResolved(ability_id=ability, caster_id=caster, target_id=target, applied=applied, reason=reason):
            status = "生效" if applied else f"未生效（{reason or '已反制'}）"
            target_text = f" → {name(target)}" if target and target != caster else ""
            return {"caption": f"{name(caster)}「{spell(ability)}」{target_text} {status}"}
        case ManifestationPlaced(unit=unit):
            return {"caption": f"显化召唤：{name(unit.id)} 进场", "focus": unit.position}
        case ManifestationRemoved(unit_id=unit, cause=cause):
            verb = "被驱散" if cause == "banished" else "离场"
            return {"caption": f"显化{verb}：{name(unit)}"}
        case AbilityDamage(target_id=unit, amount=amount):
            return {"caption": f"{name(unit)} 承受 {amount} 点技能伤害"}
        case FightStarted(unit_id=unit):
            return {"caption": f"{name(unit)} 激活近战"}
        case FightPositioned(unit_id=unit):
            return {"caption": f"{name(unit)} 选择近战攻击目标"}
        case FightFinished(unit_id=unit):
            return {"caption": f"{name(unit)} 完成近战激活"}
        case FightTierChanged(tier=tier):
            return {"caption": "先攻单位激活" if tier == "first" else "交替近战激活"}
        case StrikeApplied(unit_id=unit, order=order):
            return {"caption": f"{name(unit)} 获得{zh_strike(order)}状态"}
        case OpponentWindowOpened():
            return {"caption": "对手阶段能力窗口"}
        case ReserveSetUp(unit_id=unit, positions=positions):
            return {"caption": f"{name(unit)} 预备队空降（{len(positions)} 枚模型）", "focus": state.get_unit(unit).position}
        case ReserveDestroyed(unit_id=unit):
            return {"caption": f"第{state.battle_round}轮开始：预备队 {name(unit)} 未进场，视为阵亡"}
        case PowerThroughStarted(unit_id=unit, target_id=target, mortal=amount):
            return {"caption": f"{name(unit)} 强行突破 {name(target)}，形成 {amount} 点致命伤害池"}
        case PowerThroughFinished(unit_id=unit):
            return {"caption": f"{name(unit)} 完成强行突破，开始结算伤害"}
        case DamagePoolsReady(pools=pools):
            return {"caption": "伤害池：" + "、".join(f"{name(pool.target_id)} {pool.amount}" for pool in pools)}
        case AttackDeclared(attacker_id=attacker_id, target_id=target_id, allocations=allocations, covering=covering):
            targets = tuple(dict.fromkeys(row.target_id for row in allocations))
            if len(targets) > 1:
                caption = f"{name(attacker_id)} 分火 → " + "、".join(name(key) for key in targets)
            else:
                verb = "掩护射击" if covering else "攻击"
                caption = f"{name(attacker_id)} {verb} {name(target_id or targets[0])}"
            return {
                "caption": caption,
                "focus": state.get_unit(attacker_id).position,
            }
        case ReactionChosen(side=side, choice="guard"):
            return {"caption": f"{zh_side(side)} 消耗 1 指挥点使用警戒防御"}
        case ReactionChosen(side=side, choice=choice) if choice != "pass":
            return {"caption": f"{zh_side(side)} 反应使用{zh_order(choice)}"}
        case ReactionChosen(side=side):
            return {"caption": f"{zh_side(side)} 放弃反应"}
        case AttackResolved(target_id=target, damage_pool=pool, blocked_damage=blocked, damage_allocated=damage):
            return {
                "caption": f"{name(target)} 承受 {damage} 点伤害  |  伤害池 {pool}  |  特保抵挡 {blocked}",
                "focus": state.get_unit(target).position,
            }
        case PriorityDecided(first_side=side, double_turn=double, reason=reason):
            detail = {"none": "双回合" if double else "", "voluntary_seize": "主动抢先手，战术不计分",
                      "forced": "被迫双回合"}[reason]
            return {"caption": f"{zh_side(side)}先行动" + (f" · {detail}" if detail else "")}
        case UnderdogDetermined(side=side):
            return {"caption": f"本轮劣势方：{zh_side(side) if side else '无'}"}
        case ObjectivesResolved(initial=initial):
            return {"caption": "部署完成 · 确定初始目标点归属" if initial else "本回合目标点归属已结算"}
        case PrimaryScored(side=side, vp=vp):
            return {"caption": f"{zh_side(side)}主目标得分 +{vp} VP"}
        case BattleTacticCompleted(side=side, card_id=card, stage=stage, vp=vp):
            return {"caption": f"{zh_side(side)}完成{zh_tactic(card)} · {zh_tactic_stage(stage)} +{vp} VP"}
        case SnipersActivated(unit_id=unit):
            return {"caption": f"{name(unit)}使用次元石狙击手，抬枪射程 +6 英寸"}
        case Scored():
            return {"caption": "目标点计分结算"}
        case PhaseChanged(phase="complete"):
            return {"caption": "对局结束"}
        case PhaseChanged(phase=phase):
            return {"caption": f"进入{zh_phase(phase)}"}
        case TurnStarted(side=side):
            return {"caption": f"{zh_side(side)}回合开始"}
        case RoundStarted(number=number):
            return {"caption": f"第 {number} 轮开始"}
        case PriorityRolled(red=red, blue=blue, winner=winner):
            return {"caption": f"优先权掷骰：红方 {red}，蓝方 {blue}，由{zh_side(winner)}选择先后手"}
        case ChargeRolled(charge=charge):
            rolled = " + ".join(map(str, charge.rolls))
            target = f" → {name(charge.target_id)}" if charge.target_id is not None else ""
            return {"caption": f"{name(charge.unit_id)} 冲锋掷骰 {rolled}{target}"}
        case ChargeFinished(unit_id=unit, succeeded=True):
            return {"caption": f"{name(unit)} 冲锋成功"}
        case ChargeFinished(unit_id=unit, succeeded=False):
            return {"caption": f"{name(unit)} 放弃冲锋"}
        case ChargeFinished(unit_id=unit):
            return {"caption": f"{name(unit)} 结束冲锋尝试"}
        case CombatPassed(side=side):
            return {"caption": f"{zh_side(side)} 跳过近战激活"}
        case CpChanged(side=side, delta=delta):
            return {"caption": f"{zh_side(side)} {delta:+d} 指挥点"}
        case ObjectiveAssigned(assignment=item):
            return {"caption": f"{name(item.unit_id)} 争夺目标点 {item.objective_id}"}
        case AbilityResolved(unit_id=unit, ability_id=ability, approved=approved, reason=reason):
            verdict = "已生效" if approved else "已跳过"
            return {"caption": f"{name(unit)}：{spell(ability)} {verdict}" + (f"（{reason}）" if reason else "")}
        case RulingRequested(ruling=ruling):
            return {"caption": f"等待人工裁定：{name(ruling.unit_id)} · {spell(ruling.ability_id)}"}
        case ModifierApplied(modifier=modifier):
            return {"caption": f"{name(modifier.target_id)}：{zh_stat(modifier.stat)} {modifier.delta:+d}"}
        case ModifiersExpired():
            return {"caption": "回合末修正效果到期"}
        case _:
            return {"caption": "战局就绪"}


def verify_scan(scan: dict[str, Any], state: State, session: str) -> None:
    if scan.get("session") != session or scan.get("version") != state.version:
        raise BridgeError("TTS acknowledged a different session or revision")
    objects = scan.get("objects")
    if not isinstance(objects, dict):
        raise BridgeError("TTS did not return a scene inventory")

    def entry(key: str) -> dict[str, Any]:
        data = objects.get(key)
        if not isinstance(data, dict) or not data.get("locked") or not data.get("guid"):
            raise BridgeError(f"TTS did not report a locked {key}")
        return data

    def xz(data: dict[str, Any]) -> tuple[float, float]:
        try:
            return float(data["x"]), float(data["z"])
        except (KeyError, ValueError, TypeError) as exc:
            raise BridgeError("TTS returned an invalid object position") from exc

    origin = xz(entry("anchor/origin"))
    right = xz(entry("anchor/x"))
    top = xz(entry("anchor/y"))
    scale_x = (right[0] - origin[0]) / state.board.width
    scale_y = (top[1] - origin[1]) / state.board.height
    if (
        not isclose(scale_x, WORLD_SCALE, abs_tol=0.005)
        or not isclose(scale_y, WORLD_SCALE, abs_tol=0.005)
        or abs(right[1] - origin[1]) > 0.05
        or abs(top[0] - origin[0]) > 0.05
    ):
        raise BridgeError("TTS calibration anchors are inconsistent with the board")

    def verify_position(item: dict[str, Any], position: tuple[float, float]) -> None:
        expected = origin[0] + position[0] * scale_x, origin[1] + position[1] * scale_y
        if not dist(xz(item), expected) <= 0.06:
            raise BridgeError(f"TTS position differs for {item.get('name')}: {xz(item)} vs {expected}")

    for unit in state.units:
        item = entry(f"unit/{unit.id}")
        verify_position(item, unit.position)
        if isinstance(state, BattleState):
            y = item.get("y")
            expected_y = TABLE_SURFACE + UNIT_OFFSET + unit.elevation * WORLD_SCALE if unit.health else -3
            if not isinstance(y, (int, float)) or not isclose(y, expected_y, abs_tol=0.06):
                raise BridgeError(f"TTS elevation differs for {unit.id}: {y} vs {expected_y:.2f}")
        if item.get("description") != f"{unit.health}/{unit.max_health} HP":
            raise BridgeError(f"TTS health differs for {unit.id}")
        if f"{unit.id} {unit.health}/{unit.max_health}" not in scan.get("health", ""):
            raise BridgeError(f"TTS HUD health differs for {unit.id}")
    for point in state.board.objectives:
        verify_position(entry(f"objective/{point.id}"), point.center)
    for index, placement in enumerate(board_payload(state.board)["terrain"], start=1):
        for part, (x0, y0, x1, y1) in enumerate(placement["blocks"], start=1):
            verify_position(entry(f"terrain/{index}/{part}"), ((x0 + x1) / 2, (y0 + y1) / 2))
    if scan.get("score") != f"RED {state.vp.red} VP  |  BLUE {state.vp.blue} VP  |  Event {state.version}":
        raise BridgeError("TTS score HUD differs from the replay")


class PlaybackController:
    def __init__(self, presenter: "TTSPresenter", pace: float, *, paused: bool = False):
        self.presenter = presenter
        self.pace = pace
        self.paused = paused
        self._pending_steps = 0

    def _apply(self, control: dict[str, Any]) -> bool:
        if control.get("session") != self.presenter.session:
            return False
        action = control.get("action")
        if action == "toggle_pause":
            self.paused = not self.paused
            if not self.paused:
                self._pending_steps = 0
            return True
        if action == "step":
            self.paused = True
            self._pending_steps += 1
            return True
        if action == "faster":
            smaller = [step for step in PACE_STEPS if step < self.pace - 1e-9]
            self.pace = smaller[-1] if smaller else PACE_STEPS[0]
            self.presenter.pace = self.pace
            return True
        if action == "slower":
            larger = [step for step in PACE_STEPS if step > self.pace + 1e-9]
            self.pace = larger[0] if larger else PACE_STEPS[-1]
            self.presenter.pace = self.pace
            return True
        return False

    def _drain(self) -> bool:
        changed = False
        queue = self.presenter.bridge.playback_controls
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                return changed
            changed = self._apply(item) or changed

    async def sync(self) -> None:
        if self.presenter._protocol != scene.SCENE_PROTOCOL:
            return
        button = "继续" if self.paused else "暂停"
        label = f"{'暂停' if self.paused else '播放'} | {self.pace:g}秒"
        try:
            await self.presenter.bridge.request(
                "playback", session=self.presenter.session, button=button, label=label,
                paused=self.paused, pace=self.pace,
            )
        except (BridgeError, OSError):
            pass

    async def wait_next(self) -> None:
        queue = self.presenter.bridge.playback_controls
        if self._drain():
            await self.sync()
        while True:
            if self.paused:
                if self._pending_steps > 0:
                    self._pending_steps -= 1
                    return
                item = await queue.get()
                changed = self._apply(item)
                changed = self._drain() or changed
                if changed:
                    await self.sync()
                if not self.paused:
                    return
                continue
            if self.pace <= 0:
                return
            deadline = monotonic() + self.pace
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=remaining)
                except TimeoutError:
                    return
                old_pace = self.pace
                changed = self._apply(item)
                changed = self._drain() or changed
                if changed:
                    await self.sync()
                if self.paused:
                    break
                if self.pace != old_pace:
                    deadline = deadline - old_pace + self.pace


class TTSPresenter:
    def __init__(self, bridge: Bridge, pace: float = 0, *, full: bool = False):
        self.bridge = bridge
        self.pace = pace
        self.session = uuid4().hex
        self.full = full
        self._protocol = None
        self._layout = None
        self._state = None
        self._scene = None
        self._last_cue = None
        self._static: dict = {}
        self.controls = PlaybackController(self, pace)
        self._queue: asyncio.Queue[tuple[RecordedEvent, State, str]] = asyncio.Queue()
        self._worker: asyncio.Task | None = None

    async def start(self, state: State, caption: str = "战局就绪") -> dict:
        info = await self.bridge.request("inspect")
        self._protocol = info.get("scene_protocol", 1)
        board = board_payload(state.board)
        if self._protocol == scene.SCENE_PROTOCOL:
            if self._layout is None:
                self._layout = scene.SceneLayout.build(state)
            board["trays"] = self._layout.trays
            self._static = scene.static_positions(state, board, self._layout)
            projected = scene.project(state, self._layout)
            request = scene.delta(projected, projected, self.session, full=True)
            result = await self.bridge.request("snapshot", board=board, caption=caption, **request)
            scene.verify_ack(result, request, static=self._static)
            self._scene = projected
        else:
            if any(unit.models for unit in state.units) or getattr(state, "ability_pack", None):
                raise BridgeError("open the new Arena 3C3 save for per-model playback")
            result = await self.bridge.request("snapshot", session=self.session, board=board,
                                               state=state_payload(state), caption=caption)
            verify_scan(result, state, self.session)
        self._state = state
        self._last_cue = None
        return result

    async def duplicate(self) -> dict:
        if self._protocol == scene.SCENE_PROTOCOL:
            current = self._scene
            request = scene.delta(current, current, self.session)
            result = await self.bridge.request("advance", **request)
            scene.verify_ack(result, request)
            return result
        result = await self.bridge.request("advance", session=self.session, state=state_payload(self._state))
        verify_scan(result, self._state, self.session)
        return result

    async def advance(self, event: RecordedEvent, state: State, narration: str = "") -> dict:
        fields = cues(event, state)
        if narration:
            fields["caption"] += f"  |  {narration}"
        fields["caption"] = fields["caption"].translate(HUD_GLYPHS)
        try:
            if self._protocol == scene.SCENE_PROTOCOL:
                projected = scene.project(state, self._layout)
                previous = self._scene
                request = scene.delta(previous, projected, self.session, full=self.full)
                if isinstance(event.effect, Moved):
                    touched = [f"model/{path.model_id}" for path in event.effect.model_paths if path.waypoints]
                    if event.effect.waypoints and not state.get_unit(event.effect.unit_id).models:
                        touched.append(f"unit/{event.effect.unit_id}")
                    request["upserts"].update((key, projected.actors[key]) for key in touched if key in projected.actors)
                if animation := scene.motion(event.effect, self._state, state, request["upserts"]):
                    request["animation"] = animation
                cue = action_cue(event.effect, self._state, state, self._last_cue)
                if overlay := scene.cue_payload(state, cue):
                    request["cue"] = overlay
                self._last_cue = cue or self._last_cue
                scan = await self.bridge.request("advance", **request, **fields, full_scan=self.full)
                scene.verify_ack(scan, request, static=self._static if self.full else None)
                self._scene = projected
            else:
                scan = await self.bridge.request("advance", session=self.session, state=state_payload(state), **fields)
                verify_scan(scan, state, self.session)
            self._state = state
        except (BridgeError, OSError):
            scan = await self.recover(state, fields["caption"])
            scan["snapshot_recovery"] = True
            if isinstance(event.effect, Moved):
                scan["animation_fallback"] = True
        scan["caption_adjusted"] = scan.get("caption") != fields["caption"]
        return scan

    def submit(self, event: RecordedEvent, state: State, narration: str) -> None:
        self._queue.put_nowait((event, state, narration))
        if self._worker is None:
            self._worker = asyncio.create_task(self._present())

    async def _present(self) -> None:
        while not self._queue.empty():
            event, state, narration = self._queue.get_nowait()
            try:
                await self.advance(event, state, narration)
            except (OSError, BridgeError):
                while not self._queue.empty():
                    _, state, _ = self._queue.get_nowait()
                await self.recover(state)
            await self.controls.wait_next()

    async def recover(self, state: State, caption: str = "已同步至最新战局") -> dict:
        try:
            async with asyncio.timeout(25):
                while True:
                    try:
                        return await self.start(state, caption)
                    except (OSError, BridgeError):
                        await asyncio.sleep(1)
        except TimeoutError as exc:
            raise BridgeError("TTS remained offline for 25 seconds; committed events are in the replay.") from exc

    async def flush(self) -> None:
        while self._worker is not None:
            worker = self._worker
            await worker
            self._worker = None
            if not self._queue.empty():
                self._worker = asyncio.create_task(self._present())

    async def notice(self, text: str) -> None:
        await self.flush()
        await self.bridge.request("notice", session=self.session, text=text)

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None


async def play(journal: Path, pace: float, verify_reconnect: bool, *, paused: bool = False) -> State:
    if not isfinite(pace) or pace < 0:
        raise ValueError("pace must be finite and nonnegative")
    entries = tuple(presentation_timeline(journal))
    _, initial, _ = entries[0]
    last_event, final, _ = entries[-1]
    if verify_reconnect and not any(isinstance(event.effect, Moved) for event, _, _ in entries[1:]):
        raise ValueError("the reconnect demo needs a movement event")

    async with Bridge() as bridge:
        presenter = TTSPresenter(bridge, pace)
        controller = PlaybackController(presenter, pace, paused=paused)
        presenter.controls = controller
        scan = await presenter.start(initial)
        await controller.sync()
        print(f"TTS scene calibrated. {len(scan['objects'])} locked components.", flush=True)
        for event, state, narration in entries[1:]:
            await controller.wait_next()
            scan = await presenter.advance(event, state, narration)
            fallback = " | direct placement" if scan.get("animation_fallback") else ""
            glyphs = " | HUD text adjusted" if scan["caption_adjusted"] else ""
            print(f"Event {state.version} | {scan['caption']} | cameras {scan.get('camera_directed', 0)}{fallback}{glyphs}",
                  flush=True)
            if verify_reconnect and isinstance(event.effect, Moved):
                break

    if verify_reconnect:
        async with Bridge() as bridge:
            presenter.bridge = bridge
            gap = await bridge.request("inspect")
            if gap.get("version") != state.version:
                raise BridgeError("TTS changed while the bridge was offline")
            await presenter.start(final, "已重连并同步至终局状态")
            if last_event is not None:
                duplicate = await presenter.duplicate()
                if duplicate.get("duplicate") is not True:
                    raise BridgeError("TTS did not recognize the duplicate final event")
            print(f"Reconnected at event {final.version}; duplicate event ignored.", flush=True)
    return final
