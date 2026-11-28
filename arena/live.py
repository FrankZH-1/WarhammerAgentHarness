import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from functools import partial
from math import dist
from pathlib import Path
from random import Random
from time import monotonic
from typing import Protocol
from uuid import uuid4

from pydantic import TypeAdapter

from . import aqshy, aqshy_official, advanced_v9, combat_v8, season_v10, warscroll_v11
from .battle import charge_move, charge_options, control_picker, decision_side, movement, other_side, validate_charge
from .casualties import damage_events
from .demo import load_scenario
from .engine import Engine, apply_event
from .geometry import validate_path
from .formation_solver import center
from .magic import spec_for, ability_actions, end_window_side
from .model import (
    ActivateSnipers, InitializeObjectives, ActivateShards, DiscardCastDie, PlaceRelocated, ResolveBacklash, ResolveChant, ResolveChargeReroll,
    AllocateDamage, AllocateObjective, AttackResolved, BattleState, BeginCharge, ChoosePriority, CloseAbilityWindow, Command, Commit, DeclareAttack,
    BeginAttack, BeginFight, BeginManeuver, EndPhase, FinishCharge, FinishFight, FinishManeuver, FormationIntent, ModelMove,
    PileIn, Rally, SpendRally,
    LiveState, Move, ObjectiveAssignment, Point, React, RecordedEvent, ResolveMagicJudge, ResolveRuling, RollPriority, Side,
    UseAbility, AttackAllocation, ModelPosition, CoveringFire, CounterCharge, PowerThrough, FinishPowerThrough, SelectDamagePool, SetUpReserve,
)
from . import damage_v12, primitives_v12, terrain_v12
from .model import ActivateAbility, AllocateTerrain, PlaceFactionTerrain, TerrainAssignment, UseTunnels, UseVermintide
from .replay import MatchplayBattleHeader, PrimitivesBattleHeader, AdvancedBattleHeader, CoreBattleHeader, LiveHeader, SeasonBattleHeader, WarscrollBattleHeader, append_record, commit_commentary
from .visuals import ActionCue, action_cue

MODEL_PATHS = TypeAdapter(tuple[ModelMove, ...])
ATTACK_ALLOCATIONS = TypeAdapter(tuple[AttackAllocation, ...])
RESERVE_POSITIONS = TypeAdapter(tuple[ModelPosition, ...])


@dataclass(frozen=True)
class Action:
    label: str
    command: Command


@dataclass(frozen=True)
class Decision:
    state: LiveState
    side: Side
    actions: tuple[Action, ...]
    movable: tuple[str, ...] = ()
    action_cue: ActionCue | None = None
    committed_action: dict | None = None

    def select(self, option: int) -> Command:
        if not 1 <= option <= len(self.actions):
            raise ValueError(f"choose an action number between 1 and {len(self.actions)}")
        return self.actions[option - 1].command

    def move(self, unit_id: str, x: float, y: float, waypoints: tuple[Point, ...] = (), *,
             formation: FormationIntent = "auto", model_paths: tuple[ModelMove, ...] = (),
             pile_target: str | None = None) -> Move | FinishCharge | FinishManeuver | PileIn | FinishPowerThrough:
        unit_id = next((candidate for candidate in self.movable if candidate.casefold() == unit_id.casefold()), unit_id)
        if unit_id not in self.movable:
            raise ValueError("choose a friendly unit that has not moved")
        fields = {"id": uuid4().hex, "side": self.side, "window_id": self.state.window_id,
                  "state_version": self.state.version, "destination": (x, y), "waypoints": waypoints,
                  "formation": formation, "model_paths": model_paths}
        if isinstance(self.state, BattleState):
            if self.state.power_through:
                return FinishPowerThrough(**fields)
            if self.state.charge:
                return FinishCharge(**fields)
            if self.state.maneuver:
                return FinishManeuver(**fields)
            if self.state.fight:
                enemies = combat_v8.engaged(self.state, self.state.get_unit(unit_id))
                return PileIn(target_id=pile_target or (enemies[0].id if enemies else None), **fields)
        return Move(unit_id=unit_id, **fields)

    def casualties(self, model_ids: tuple[str, ...]) -> AllocateDamage:
        if not isinstance(self.state, BattleState) or self.state.damage_window is None:
            raise ValueError("there is no pending damage allocation")
        return AllocateDamage(id=uuid4().hex, side=self.side, window_id=self.state.window_id,
                              state_version=self.state.version, model_ids=model_ids)


@dataclass(frozen=True)
class Proposal:
    command: Command
    commentary: str = ""
    taunt: str = ""


class Player(Protocol):
    async def choose(self, decision: Decision, feedback: str) -> Proposal: ...


class Presenter(Protocol):
    async def start(self, state: LiveState): ...
    def submit(self, event: RecordedEvent, state: LiveState, narration: str) -> None: ...
    async def flush(self) -> None: ...
    async def notice(self, text: str) -> None: ...


def add_rally_actions(state, side, add):
    for unit in state.units:
        if unit.side == side and unit.damage_taken and combat_v8.rally_eligible(state, unit):
            add(f"{unit.id} Rally (1 CP)", Rally, unit_id=unit.id)
            if combat_v8.has_musician(unit):
                add(f"{unit.id} Rally without musician (1 CP)", Rally, unit_id=unit.id, musician=False)


def crit_label(choices):
    if choices is None:
        return ""
    return f" [{choices.default}]" if choices.default else " [per-slot critical choices]"


def choose_actions(engine: Engine) -> Decision:
    state = engine.state
    assert isinstance(state, LiveState)
    battle = isinstance(state, BattleState)
    official = battle and state.rules_revision >= 8
    side = decision_side(state) if battle else state.pending.next_side if state.pending else state.active_side
    actions = []

    def fields():
        return {"id": uuid4().hex, "window_id": state.window_id,
                "state_version": state.version, "side": side}

    def add(label, command_type, **parameters):
        actions.append(Action(label, command_type(**fields(), **parameters)))

    def offer_attacks(unit, verb):
        options = advanced_v9.attack_options(state, unit)
        loadouts = ((),) if state.attack_counts else advanced_v9.weapon_choice_options(options)
        for choices in loadouts:
            selection = ", ".join(f"{row.model_id}:{row.weapon_slot_id}" for row in choices)
            suffix = f" [{selection}]" if selection else ""
            if not state.attack_counts and any(isinstance(row.attacks, str)
                    for profiles in advanced_v9.select_weapons(options, choices).values() for row in profiles.values()):
                add(f"{unit.id} roll attack counts{suffix}", BeginAttack, attacker_id=unit.id, weapon_choices=choices)
                continue
            for key, allocations, crit in advanced_v9.attack_choices(state, unit, weapon_choices=choices, options=options):
                add(f"{unit.id} {verb} {key or 'multiple targets'}{crit_label(crit)}{suffix}", DeclareAttack,
                    attacker_id=unit.id, target_id=key, allocations=allocations, crit_choices=crit, weapon_choices=choices,
                    attack_id=state.attack_counts.attack_id if state.attack_counts else None)

    def offer_control(candidate):
        kind, unit, targets = candidate
        for target in targets:
            if kind == "objective":
                add(f"{unit.id} contests {target}", AllocateObjective,
                    assignment=ObjectiveAssignment(unit_id=unit.id, objective_id=target))
            else:
                add(f"{unit.id} contests terrain {target}", AllocateTerrain,
                    assignment=TerrainAssignment(unit_id=unit.id, terrain_id=target))

    if aqshy_official.enabled(state):
        request = aqshy_official.mark_request(state)
        for label, kind, parameters in aqshy_official.menu(state, side):
            add(label, kind, **parameters)
        if request or state.twist_first:
            return Decision(state, side, tuple(actions))

    if aqshy.enabled(state) and (state.pain_window or state.aqshy_turn and not state.damage_plan):
        for label, kind, parameters in aqshy.options(state, side):
            add(label, kind, **parameters)
        return Decision(state, side, tuple(actions))

    if battle and state.attack_counts:
        offer_attacks(state.get_unit(state.attack_counts.attacker_id), "allocates attacks against")
        return Decision(state, side, tuple(actions))

    if battle and state.round_abilities:
        for label, command_type, parameters in terrain_v12.options(state, side):
            add(label, command_type, **parameters)
        return Decision(state, side, tuple(actions))

    if battle and state.damage_window:
        outcome = state.damage_window.damage
        target = state.get_unit(outcome.target_id)
        for model in target.living_models:
            try:
                damage_events(target, outcome, (model.model_id,))
            except ValueError:
                continue
            loadout = ", ".join((*model.roles, *(slot.name for slot in model.weapons)))
            add(f"Allocate to {model.model_id} {loadout}", AllocateDamage, model_ids=(model.model_id,))
        add("Use default casualty order", AllocateDamage)
        return Decision(state, side, tuple(actions))

    if battle and state.damage_plan:
        for row in damage_v12.choices(state):
            add(f"Resolve damage pool {row.pool_id} ({row.pool.target_id}: {row.pool.amount})",
                SelectDamagePool, pool_id=row.pool_id)
        return Decision(state, side, tuple(actions))
    if battle and state.rules_revision >= 9 and state.pools:
        for pool in state.pools:
            if state.get_unit(pool.target_id).side == side:
                add(f"Resolve damage pool {pool.target_id} ({pool.amount})", SelectDamagePool, target_id=pool.target_id)
        return Decision(state, side, tuple(actions))
    if battle and state.power_through:
        unit = state.get_unit(state.power_through.unit_id)
        for point, _ in combat_v8.suggest_routes(state, unit, unit.move, "power_through"):
            try:
                advanced_v9.power_move(state, FinishPowerThrough(destination=point, **fields()))
            except ValueError:
                continue
            add(f"Power Through to ({point[0]:.2f}, {point[1]:.2f})", FinishPowerThrough, destination=point)
            break
        add("Finish Power Through without moving", FinishPowerThrough)
        return Decision(state, side, tuple(actions), (unit.id,))
    if state.pending:
        if battle and state.rules_revision >= 9:
            if engine.attack_order_available(side, "all_out_attack"):
                add("All-out Attack (1 CP)", React, choice="all_out_attack")
            for target_id in advanced_v9.targets(state.pending):
                if engine.attack_order_available(side, "all_out_defence", target_id):
                    add(f"All-out Defence: {target_id} (1 CP)", React, choice="all_out_defence", target_id=target_id)
        elif official:
            for order, label in (("all_out_attack", "All-out Attack"), ("all_out_defence", "All-out Defence")):
                if engine.attack_order_available(side, order):
                    add(label + " (1 CP)", React, choice=order)
        elif engine.can_guard(side):
            add("Guard (1 CP)", React, choice="guard")
        add("Pass reaction", React, choice="pass")
        return Decision(state, side, tuple(actions))

    if battle and warscroll_v11.enabled(state):
        if state.backlash and not state.magic:
            add("结算灰先知的次元石反噬", ResolveBacklash)
            return Decision(state, side, tuple(actions))
        if state.charge and state.charge.reroll_pending:
            add("重掷整组冲锋骰", ResolveChargeReroll, reroll=True)
            add("保留原冲锋骰", ResolveChargeReroll, reroll=False)
            return Decision(state, side, tuple(actions))
        if state.magic and state.magic.step in {"discard", "chant", "relocate"}:
            ticket = state.magic
            if ticket.step == "discard":
                for index, die in enumerate(ticket.dice):
                    add(f"弃掉第 {index + 1} 颗施法骰（{die}）", DiscardCastDie, index=index)
            elif ticket.step == "chant":
                spec = spec_for(state, state.get_unit(ticket.caster_id), ticket.ability_id)
                if ticket.total >= spec.threshold:
                    suffix = "（强化）" if spec.enhanced_at and ticket.total >= spec.enhanced_at else ""
                    add(f"以 {ticket.total} 点应验祈祷{suffix}", ResolveChant, spend=True)
                add(f"积存至 {ticket.total} 点仪式点", ResolveChant, spend=False)
            else:
                unit = state.get_unit(ticket.target_id)
                positions = warscroll_v11.suggested_landing(state, unit)
                if positions:
                    add(f"重设 {unit.name or unit.id} 至建议落位", PlaceRelocated, positions=positions)
                elif warscroll_v11.no_landing(state, unit):
                    add("无合法落位，结束重设", PlaceRelocated)
            return Decision(state, side, tuple(actions))

    if battle and state.magic:
        for label, command, parameters in ability_actions(state, side):
            add(label, command, **parameters)
        return Decision(state, side, tuple(actions))

    if battle and state.phase == "priority":
        season = season_v10.is_season(state)
        if season and not state.initial_control_resolved:
            if candidate := control_picker(state):
                offer_control(candidate)
            else:
                add("确定部署后的目标点归属", InitializeObjectives)
            return Decision(state, side, tuple(actions))
        if state.priority_winner or season and state.battle_round == 1:
            for first_side in (side, other_side(side)):
                add(f"{first_side.upper()} takes the first turn", ChoosePriority, first_side=first_side)
        else:
            add("Roll for round priority", RollPriority)
        return Decision(state, side, tuple(actions))

    if battle and state.charge:
        options = charge_options(state)
        for target in options:
            add(f"{state.charge.unit_id} charges to ({target[0]:.2f}, {target[1]:.2f})", FinishCharge,
                destination=target)
        if options and state.get_unit(state.charge.unit_id).models:
            try:
                charge_move(state, options[0], formation="engage")
            except ValueError:
                pass
            else:
                add("Re-form to engage at the first charge point", FinishCharge, destination=options[0], formation="engage")
        add("Forfeit charge", FinishCharge)
        return Decision(state, side, tuple(actions), (state.charge.unit_id,))

    if official and state.maneuver:
        ticket = state.maneuver
        unit = state.get_unit(ticket.unit_id)
        allowance = unit.move + ticket.roll if ticket.maneuver == "run" else unit.move if ticket.maneuver == "retreat" else ticket.roll
        for point, _ in combat_v8.suggest_routes(state, unit, allowance, ticket.maneuver):
            preview = FinishManeuver(destination=point, **fields())
            try:
                combat_v8.maneuver_event(state, preview)
            except ValueError:
                continue
            add(f"{ticket.maneuver.title()} to ({point[0]:.2f}, {point[1]:.2f})", FinishManeuver, destination=point)
            break
        add("Finish without moving", FinishManeuver)
        return Decision(state, side, tuple(actions), (unit.id,))

    if official and state.rally:
        for heal, ids in combat_v8.rally_allocations(state):
            if heal or ids:
                add(f"Heal {heal}, return {', '.join(ids) if ids else 'no models'}", SpendRally, heal=heal, model_ids=ids)
        add("Discard unused rally points", SpendRally)
        return Decision(state, side, tuple(actions))

    if official and state.fight:
        unit = state.get_unit(state.fight.unit_id)
        if state.fight_positioned:
            if state.rules_revision >= 9:
                offer_attacks(unit, "fights")
            else:
                for enemy in state.units:
                    if engine.target_available(unit, enemy):
                        add(f"{unit.id} fights {enemy.id}", DeclareAttack, attacker_id=unit.id, target_id=enemy.id)
            if not actions:
                add("Finish without an attack", FinishFight)
            return Decision(state, side, tuple(actions))
        if not primitives_v12.may_move(state, unit):
            add("Skip pile-in", PileIn)
            return Decision(state, side, tuple(actions))
        contacts = combat_v8.engaged(state, unit)
        enemies = contacts or tuple(enemy for enemy in state.units if enemy.side != unit.side and enemy.on_field)
        offered = set()
        for point, target_id in combat_v8.suggest_routes(state, unit, 3, "pile_in", enemies):
            if target_id in offered:
                continue
            preview = PileIn(destination=point, target_id=target_id, **fields())
            try:
                combat_v8.pile_in_event(state, preview)
            except ValueError:
                continue
            goal = f" toward {target_id}" if target_id else ""
            add(f"Pile in{goal} to ({point[0]:.2f}, {point[1]:.2f})", PileIn, destination=point, target_id=target_id)
            offered.add(target_id)
            if not contacts:
                break
        add("Skip pile-in", PileIn)
        return Decision(state, side, tuple(actions), (unit.id,))

    if official and state.phase == "combat":
        if state.fight_tier != "pre":
            for unit in combat_v8.fight_candidates(state):
                if unit.side == side:
                    add(f"{unit.id} activates Fight", BeginFight, unit_id=unit.id)
        if primitives_v12.enabled(state) and state.fight_tier == "pre":
            for label, parameters in primitives_v12.activation_options(state, side, 8):
                add(label, ActivateAbility, **parameters)
            add("Continue combat phase", EndPhase)
        elif not actions:
            add("Continue combat phase", EndPhase)
        return Decision(state, side, tuple(actions))

    if battle and state.rules_revision >= 9 and state.phase == "end_turn":
        for label, kind, parameters in aqshy.options(state, side):
            add(label, kind, **parameters)
        if primitives_v12.enabled(state):
            for label, command_type, parameters in terrain_v12.options(state, side):
                add(label, command_type, **parameters)
        for unit in state.units:
            if unit.side == side:
                for target in advanced_v9.power_targets(state, unit):
                    add(f"{unit.id} Power Through {target.id} (1 CP)", PowerThrough, unit_id=unit.id, target_id=target.id)
        for label, command, parameters in ability_actions(state, side):
            add(label, command, **parameters)
        add("Pass end-turn abilities", CloseAbilityWindow)
        return Decision(state, side, tuple(actions))
    if battle and state.rules_revision >= 9 and state.opponent_window and state.phase in {"shooting", "charge"}:
        for unit in state.units:
            if unit.side != side:
                continue
            if state.phase == "shooting":
                for target in advanced_v9.covering_targets(state, unit):
                    if state.rules_revision >= 13:
                        options = {target: advanced_v9.attack_options(state, unit, covering=True)[target]}
                        loadouts = advanced_v9.weapon_choice_options(options)
                    else:
                        loadouts = ((),)
                    for weapon_choices in loadouts:
                        crits = advanced_v9.crit_options(advanced_v9.select_weapons(options, weapon_choices)[target]) \
                            if state.rules_revision >= 13 else (None,)
                        for crit in crits:
                            add(f"{unit.id} Covering Fire at {target} (1 CP){crit_label(crit)}",
                                CoveringFire, unit_id=unit.id, target_id=target, crit_choices=crit,
                                weapon_choices=weapon_choices)
            elif advanced_v9.counter_eligible(state, unit):
                add(f"{unit.id} Counter-charge (2 CP)", CounterCharge, unit_id=unit.id)
        add("End phase", EndPhase)
        return Decision(state, side, tuple(actions))

    if official and state.phase in {"hero", "move"} and state.opponent_window:
        if state.phase == "move":
            for unit in state.units:
                if unit.side == side and combat_v8.maneuver_allowed(state, unit, "redeploy"):
                    add(f"{unit.id} Redeploy (1 CP)", BeginManeuver, unit_id=unit.id, maneuver="redeploy")
        else:
            add_rally_actions(state, side, add)
            if state.rules_revision >= 9:
                for label, command, parameters in ability_actions(state, side, intervention=True):
                    add(f"Magical Intervention (1 CP): {label}", command, **parameters)
        add("End phase", EndPhase)
        return Decision(state, side, tuple(actions))

    if battle and state.phase == "score" and (candidate := control_picker(state)):
        offer_control(candidate)
        return Decision(state, side, tuple(actions))

    if battle and end_window_side(state):
        for label, command, parameters in ability_actions(state, side):
            add(label, command, **parameters)
        add("Pass end-turn abilities", CloseAbilityWindow)
        return Decision(state, side, tuple(actions))

    available = tuple(
        unit for unit in state.units
        if unit.side == side and unit.on_field and unit.id not in state.acted_units
        and (not unit.static_manifestation or state.phase == "combat")
    )
    if state.phase == "move":
        if primitives_v12.enabled(state):
            for label, command_type, parameters in terrain_v12.options(state, side):
                add(label, command_type, **parameters)
        if battle and state.rules_revision >= 9:
            for unit in state.units:
                if advanced_v9.reserve_available(state, unit) and (poses := advanced_v9.suggest_reserve(state, unit)):
                    add(f"{unit.id} sets up from reserve", SetUpReserve, unit_id=unit.id, positions=poses)
        for unit in available:
            if not primitives_v12.may_move(state, unit) or warscroll_v11.normal_move_blocked(state, unit):
                continue
            if official and combat_v8.maneuver_allowed(state, unit, "retreat"):
                add(f"{unit.id} Retreat", BeginManeuver, unit_id=unit.id, maneuver="retreat")
                continue
            destinations = set()
            offered_spread = False
            for point in season_v10.live_objectives(state):
                length = dist(unit.position, point.center)
                if length == 0:
                    continue
                step = min(unit.move / length, 1.0)
                for fraction in ((1, .85, .7, .5) if battle else (1,)):
                    target = tuple(start + (end - start) * step * fraction
                                   for start, end in zip(unit.position, point.center))
                    if target in destinations:
                        break
                    try:
                        if battle and unit.models:
                            movement(state, unit, target, (), unit.move, state.battleplan.combat_range)
                        else:
                            validate_path(state, unit, target, enemy_clearance=state.battleplan.combat_range if battle else 0)
                    except ValueError:
                        continue
                    destinations.add(target)
                    add(f"{unit.id} toward {point.id} ({target[0]:.1f}, {target[1]:.1f})", Move,
                        unit_id=unit.id, destination=target)
                    if battle and len(unit.living_models) > 1 and not offered_spread:
                        offered_spread = True
                        try:
                            movement(state, unit, target, (), unit.move, state.battleplan.combat_range, formation="spread")
                        except ValueError:
                            pass
                        else:
                            add(f"{unit.id} spreads toward {point.id}", Move, unit_id=unit.id, destination=target, formation="spread")
                    break
        if official:
            for unit in available:
                if combat_v8.maneuver_allowed(state, unit, "run"):
                    add(f"{unit.id} Run", BeginManeuver, unit_id=unit.id, maneuver="run")
    elif state.phase in {"attack", "shooting", "combat"}:
        if primitives_v12.enabled(state) and state.phase == "shooting":
            for label, parameters in primitives_v12.activation_options(state, side, 8):
                add(label, ActivateAbility, **parameters)
        if season_v10.is_season(state) and not primitives_v12.enabled(state):
            for unit in state.units:
                if season_v10.snipers_available(state, unit):
                    add(f"{unit.id} 发动次元石狙击手", ActivateSnipers, unit_id=unit.id)
        for unit in available:
            if battle and state.rules_revision >= 9:
                offer_attacks(unit, "shoots")
                continue
            for target in state.units:
                try:
                    engine.validate_target(unit, target)
                except ValueError:
                    continue
                verb = {"shooting": "shoots", "combat": "fights"}.get(state.phase, "attacks")
                add(f"{unit.id} {verb} {target.id}", DeclareAttack, attacker_id=unit.id, target_id=target.id)
    elif battle and state.phase == "charge":
        for unit in available:
            try:
                validate_charge(state, unit)
            except ValueError:
                continue
            add(f"{unit.id} rolls to charge", BeginCharge, unit_id=unit.id)
    elif battle and state.phase == "hero":
        for unit in available:
            if warscroll_v11.shards_available(state, unit):
                add(f"{unit.name or unit.id} 发动次元石碎片", ActivateShards, unit_id=unit.id)
        if official:
            add_rally_actions(state, side, add)
        for label, command, parameters in ability_actions(state, side):
            add(label, command, **parameters)
        for unit in available:
            for ability in unit.abilities:
                if ability.cp_cost <= state.cp.for_side(side) and (
                    not official or not ability.cp_cost or combat_v8.command_available(state, unit, ability.id, ability.cp_cost)
                ):
                    add(f"{unit.id}: {ability.label} ({ability.cp_cost} CP)", UseAbility,
                        unit_id=unit.id, ability_id=ability.id)
    elif not battle or state.phase != "score":
        raise ValueError(f"no decision window in {state.phase}")
    add({"combat": "Pass combat activation", "score": "Score and end turn"}.get(state.phase, "End phase"), EndPhase)
    movable = tuple(unit.id for unit in available if primitives_v12.may_move(state, unit)
                    and not warscroll_v11.normal_move_blocked(state, unit)
                    and (not official or not combat_v8.engaged(state, unit))) if state.phase == "move" else ()
    return Decision(state, side, tuple(actions), movable)


class ScriptPlayer:
    async def choose(self, decision: Decision, feedback: str) -> Proposal:
        if not decision.actions:
            raise ValueError("没有找到可自动提交的落位，请用终端输入全部存活模型的位置")
        return Proposal(decision.actions[0].command)


class TerminalPlayer:
    def __init__(self, read: Callable[[str], str] = input):
        self.read = read

    async def choose(self, decision: Decision, feedback: str) -> Proposal:
        state = decision.state
        print(f"Round {state.battle_round} / turn {state.turn} | {decision.side.upper()} | {state.decision_kind}"
              f" | {state.vp.red}:{state.vp.blue} VP", flush=True)
        if isinstance(state, BattleState) and state.charge:
            print(f"Charge roll: {' + '.join(map(str, state.charge.rolls))}", flush=True)
        if isinstance(state, BattleState) and state.ability_pack and state.phase == "hero":
            rituals = [f"{unit.name or unit.id} {row.points}" for row in state.rituals
                       if (unit := state.get_unit(row.unit_id)).side == decision.side and row.points]
            if rituals:
                print("Ritual points: " + ", ".join(rituals), flush=True)
        if feedback:
            print(f"Rejected: {feedback}", flush=True)
        if isinstance(state, BattleState) and state.damage_window:
            damage = state.damage_window.damage
            amount = damage.damage_allocated if isinstance(damage, AttackResolved) else damage.amount
            print(f"Allocate {amount} damage to {damage.target_id}. Enter a number or casualties followed by model IDs.", flush=True)
        for number, action in enumerate(decision.actions, 1):
            print(f"  {number}. {action.label}", flush=True)
        if decision.movable:
            print(f"  Custom move: unit [waypoint x y ...] destination x y [formation] ({', '.join(decision.movable)})", flush=True)
            if any(state.get_unit(unit_id).models for unit_id in decision.movable):
                print("  Model-by-model: models unit_id [JSON routes in movement order]", flush=True)
        if isinstance(state, BattleState) and state.rules_revision >= 9:
            if state.phase in {"shooting", "combat"} and not state.pending and not state.pools and not state.damage_plan:
                print("  Split attacks: split attacker_id [JSON attack allocations]", flush=True)
            if state.rules_revision >= 13 and state.phase in {"shooting", "combat"}:
                print("  Attacks: begin-attack {JSON fields} / attack {JSON fields} / covering-fire {JSON fields}", flush=True)
            if state.phase == "move" and not state.opponent_window:
                print("  Reserve: reserve unit_id [JSON model positions]", flush=True)
            if (state.pools or state.damage_plan) and not state.damage_window:
                key = "pool_id" if state.damage_plan else "target_id"
                print(f"  Damage order: pool {key} (or numbered choice)", flush=True)
            if primitives_v12.enabled(state):
                print("  Ability: activate ability_id [unit IDs]", flush=True)
                if state.round_abilities:
                    print('  布洞：hole {"position":[x,y],"yaw":0}', flush=True)
                if state.phase in {"move", "end_turn"}:
                    print("  地形能力：tunnels / vermintide 后接 JSON（来源、单位、目标地形及位姿）", flush=True)
        if isinstance(state, BattleState) and state.magic and state.magic.step == "relocate":
            print("  重设命令 | relocate [JSON 逐模位姿]", flush=True)
        text = (await asyncio.to_thread(self.read, "Action> ")).strip()
        if isinstance(state, BattleState) and state.rules_revision >= 9:
            fields = {"id": uuid4().hex, "window_id": state.window_id,
                      "state_version": state.version, "side": decision.side}
            if primitives_v12.enabled(state):
                prefix, _, raw = text.partition(" ")
                command_type = {"tunnels": UseTunnels, "vermintide": UseVermintide, "hole": PlaceFactionTerrain}.get(prefix)
                if command_type:
                    values = json.loads(raw)
                    if not isinstance(values, dict):
                        raise ValueError("terrain command requires a JSON object")
                    defaults = {"rule_key": terrain_v12.SPLINTERS} if prefix == "hole" else {}
                    return Proposal(command_type.model_validate_json(json.dumps(defaults | values | fields)))
            if state.rules_revision >= 13:
                prefix, _, raw = text.partition(" ")
                command_type = {"attack": DeclareAttack, "covering-fire": CoveringFire, "begin-attack": BeginAttack}.get(prefix)
                if command_type:
                    values = json.loads(raw)
                    if not isinstance(values, dict):
                        raise ValueError("attack command requires a JSON object")
                    defaults = {"attack_id": state.attack_counts.attack_id} if command_type is DeclareAttack and state.attack_counts else {}
                    return Proposal(command_type.model_validate_json(json.dumps(defaults | values | fields)))
            if text.startswith("split "):
                _, unit, raw = text.split(maxsplit=2)
                return Proposal(DeclareAttack(attacker_id=unit, allocations=ATTACK_ALLOCATIONS.validate_json(raw),
                                             attack_id=state.attack_counts.attack_id if state.attack_counts else None, **fields))
            if text.startswith("relocate "):
                return Proposal(PlaceRelocated(positions=RESERVE_POSITIONS.validate_json(text.split(maxsplit=1)[1]), **fields))
            if text.startswith("reserve "):
                _, unit, raw = text.split(maxsplit=2)
                return Proposal(SetUpReserve(unit_id=unit, positions=RESERVE_POSITIONS.validate_json(raw), **fields))
            if text.startswith("pool "):
                key = "pool_id" if primitives_v12.enabled(state) else "target_id"
                return Proposal(SelectDamagePool(**{key: text.split(maxsplit=1)[1]}, **fields))
            if primitives_v12.enabled(state) and text.startswith("activate "):
                _, ability, *ids = text.split()
                if ability == primitives_v12.SNIPERS and len(ids) == 1:
                    return Proposal(ActivateAbility(ability_id=ability, source_id=ids[0], **fields))
                return Proposal(ActivateAbility(ability_id=ability, target_ids=tuple(ids), **fields))
        if isinstance(state, BattleState) and state.rally and text.startswith("rally "):
            _, heal, *ids = text.split()
            return Proposal(SpendRally(id=uuid4().hex, side=decision.side, window_id=state.window_id,
                                       state_version=state.version, heal=int(heal), model_ids=tuple(ids)))
        if text.startswith("pile "):
            _, target, x, y = text.split()
            if not isinstance(state, BattleState) or not state.fight:
                raise ValueError("there is no active pile-in window")
            return Proposal(decision.move(state.fight.unit_id, float(x), float(y), pile_target=target))
        if text.startswith("casualties "):
            return Proposal(decision.casualties(tuple(text.split()[1:])))
        if text.startswith("models "):
            _, unit_id, contents = text.split(maxsplit=2)
            paths = MODEL_PATHS.validate_json(contents)
            if not paths:
                raise ValueError("enter at least one model path")
            return Proposal(decision.move(unit_id, *center(tuple(path.destination for path in paths)), model_paths=paths))
        raw = text.split()
        if len(raw) == 1:
            return Proposal(decision.select(int(raw[0])))
        formation = raw.pop() if raw and raw[-1] in {"keep", "auto", "compact", "spread", "column", "engage"} else "auto"
        if len(raw) >= 3 and len(raw) % 2 == 1:
            points = tuple((float(raw[index]), float(raw[index + 1])) for index in range(1, len(raw), 2))
            return Proposal(decision.move(raw[0], *points[-1], points[:-1], formation=formation))
        raise ValueError("enter an action number or a unit and two coordinates")


async def run_match(
    path: Path, players: dict[Side, Player], seed: int,
    presenter: Presenter | None = None, *, initial: LiveState | None = None,
    referee: Callable[[BattleState], Awaitable[ResolveRuling]] | None = None,
    runtime_judge: Callable[[BattleState], Awaitable[ResolveMagicJudge | None]] | None = None,
    magic_referee: Callable[[BattleState], Awaitable[ResolveMagicJudge]] | None = None,
) -> tuple[LiveState, float]:
    start = monotonic()
    if initial is None:
        initial = LiveState.model_validate(load_scenario().model_dump())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        persist = partial(append_record, stream, revision=2)
        if isinstance(initial, BattleState):
            plan = initial.battleplan
            if "cp_per_round" not in plan.model_fields_set:
                plan = plan.model_copy(update={"cp_per_round": 4})
            revision = max(8, initial.rules_revision)
            persist = partial(append_record, stream, revision=revision)
            initial = initial.model_copy(update={"rules_revision": revision, "battleplan": plan})
            if revision >= 9:
                from .geometry import validate_setup
                validate_setup(initial)
            if revision >= 12:
                header_type = MatchplayBattleHeader if revision == 13 else PrimitivesBattleHeader
                persist(header_type(initial=initial, config_sha256=season_v10.config_digest(initial)))
            elif revision == 11:
                persist(WarscrollBattleHeader(initial=initial, config_sha256=season_v10.config_digest(initial)))
            elif revision == 10:
                persist(SeasonBattleHeader(initial=initial, config_sha256=season_v10.config_digest(initial)))
            else:
                persist((AdvancedBattleHeader if revision >= 9 else CoreBattleHeader)(initial=initial))
        else:
            persist(LiveHeader(initial=initial))
        engine = Engine(initial, Random(seed), persist)
        if presenter is not None:
            await presenter.start(initial)
        previous_action = None
        last_cue = None
        while engine.state.phase != "complete":
            state = engine.state
            if isinstance(state, BattleState) and state.magic and state.magic.step == "judge":
                resolution = await runtime_judge(state) if runtime_judge is not None else None
                if resolution is None and magic_referee is not None:
                    resolution = await magic_referee(state)
                if resolution is None:
                    raise ValueError(f"match stopped for a manual ability ruling; events are in {path}")
                commit = engine.submit(resolution, referee=True)
            elif isinstance(state, BattleState) and state.ruling:
                if referee is None:
                    if presenter is not None:
                        await presenter.flush()
                    raise ValueError(f"match stopped for manual ruling on {state.ruling.ability_id}; events are in {path}")
                commit = engine.submit(await referee(state), referee=True)
            else:
                decision = replace(choose_actions(engine), action_cue=last_cue, committed_action=previous_action)
                commit = await play_window(engine, decision, players[decision.side])
            committed = commit.command
            previous_action = {"kind": committed.kind, "side": committed.side,
                               "effects": [event.effect.kind for event in commit.events]}
            for key in ("unit_id", "attacker_id", "caster_id", "target_id", "choice", "maneuver", "ability_id", "destination"):
                if (value := getattr(committed, key, None)) is not None:
                    previous_action[key] = value
            for index, event in enumerate(commit.events):
                before = state
                state = apply_event(state, event)
                last_cue = action_cue(event.effect, before, state, last_cue) or last_cue
                if presenter is not None:
                    presenter.submit(event, state, commit_commentary(commit) if index == 0 else "")
        if presenter is not None:
            await presenter.flush()
        assert isinstance(engine.state, LiveState)
        return engine.state, monotonic() - start


async def play_window(engine: Engine, decision: Decision, player: Player) -> Commit:
    if not decision.actions and not isinstance(player, TerminalPlayer):
        raise ValueError("自动搜索未找到可提交的重设落位，请通过终端给出逐模位姿")
    feedback = ""
    max_attempts = getattr(player, "max_attempts", None)
    attempt = 0
    while True:
        attempt += 1
        if max_attempts is not None and attempt > max_attempts:
            player.record_fallback(decision, feedback)
            return engine.submit(decision.actions[-1].command)
        try:
            proposal = await player.choose(decision, feedback)
            commit = engine.submit(proposal.command, commentary=proposal.commentary, taunt=proposal.taunt)
        except ValueError as exc:
            feedback = str(exc)
            continue
        reporter = getattr(player, "record_accepted", None)
        if reporter is not None:
            reporter(decision)
        return commit
