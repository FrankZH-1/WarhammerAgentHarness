from collections import deque
from collections.abc import Callable
from math import dist
from random import Random
from typing import TYPE_CHECKING

from . import aqshy, aqshy_official, advanced_v9, attack_math, attack_v8, combat_v8, damage_v12, dice, primitives_v12, rules_v13, season_v10, terrain_v12, warscroll_v11
from .battle import battle_changes, decision_side, other_side, resolve_battle
from .casualties import damage_events
from .geometry import EPSILON, edge_distance, has_line_of_sight, validate_path
from .model import (
    AbilityDamage, ActivateAbility, AllocateDamage, AttackCountsRolled, AttackDeclared, AttackResolved, BattleState, CoherencyLosses, Command, Commit, Contest, Counters, CpChanged,
    DamagePoolFinished, DamagePoolsReady, DamageWindowOpened,
    BeginAttack, DeclareAttack, EndPhase, LiveState, ManifestationRemoved, Modifier, ModifierApplied, Move, Moved, Payload, PendingAttack,
    PhaseChanged, React, ReactionChosen, RecordedEvent, ResolveMagicJudge, ResolveRuling, Score, Scored, Side, State,
    Stat, TurnStarted, Unit, Weapon, WeaponRolls,
)
from .squadplay import allocate_damage, in_combat, in_range_weapons, update_models


if TYPE_CHECKING:
    from .damage_v12 import PendingDamage


def update_unit(state: State, unit: Unit) -> tuple[Unit, ...]:
    return tuple(unit if current.id == unit.id else current for current in state.units)


def damaged_unit(unit: Unit, amount: int, records, removals: tuple[str, ...]) -> Unit:
    if amount > unit.health:
        raise ValueError("damage exceeds remaining unit health")
    if not unit.models:
        if records or removals:
            raise ValueError("damage references models on a legacy unit")
        return unit.model_copy(update={"damage_taken": unit.damage_taken + amount})
    damage = {row.model_id: row.damage_taken for row in records}
    living = {model.model_id: model for model in unit.living_models}
    if len(damage) != len(records) or not damage.keys() <= living.keys():
        raise ValueError("damage event references invalid models")
    if any(not living[key].damage_taken < value <= living[key].max_health for key, value in damage.items()):
        raise ValueError("invalid damage for a model")
    removed = {key for key, value in damage.items() if value == living[key].max_health}
    if removed != set(removals) or len(removed) != len(removals):
        raise ValueError("removed models disagree with the damage event")
    updated = update_models(unit, tuple(model.model_copy(update={"damage_taken": damage[model.model_id]})
                                       if model.model_id in damage else model for model in unit.models))
    if updated.damage_taken - unit.damage_taken != amount:
        raise ValueError("model damage does not match the unit damage total")
    return updated


def apply_event(state: State, event: RecordedEvent) -> State:
    """Apply an already committed event, without dice or tactical decisions."""
    if event.seq != state.version + 1:
        raise ValueError(f"expected event {state.version + 1}, got {event.seq}")

    effect = event.effect
    if getattr(state, "rules_revision", 0) < 13:
        rules_v13.check_legacy_payload(effect)
    if isinstance(effect, aqshy.EVENTS) and not aqshy.enabled(state):
        raise ValueError("event requires the Aqshy battlepack")
    if isinstance(effect, aqshy_official.EVENTS) and not aqshy_official.enabled(state):
        raise ValueError("event requires the official Aqshy battlepack")
    live = isinstance(state, LiveState)
    battle = isinstance(state, BattleState)
    official = battle and state.rules_revision >= 8
    advanced = battle and state.rules_revision >= 9
    season = season_v10.is_season(state)
    warscroll = warscroll_v11.enabled(state)
    primitives = primitives_v12.enabled(state)
    if isinstance(effect, (*primitives_v12.EVENTS, *damage_v12.EVENTS, *terrain_v12.EVENTS)) and not primitives:
        raise ValueError("event requires v12")
    if primitives and isinstance(effect, (*primitives_v12.REPLACED_EVENTS, DamagePoolsReady, DamagePoolFinished)):
        raise ValueError("legacy event is unavailable in v12")

    def advance(changes):
        if season:
            changes.update(season_v10.event_changes(state, effect, changes))
        if warscroll:
            changes.update(warscroll_v11.changes(state, effect))
        if primitives:
            changes.update(primitives_v12.changes(state, effect))
            changes.update(terrain_v12.changes(state, effect))
        if aqshy.enabled(state):
            changes.update(aqshy.changes(state, effect, changes))
        if aqshy_official.enabled(state):
            changes.update(aqshy_official.changes(state, effect, changes))
        return state.model_copy(update={**changes, "version": event.seq})

    if isinstance(effect, (*aqshy.EVENTS, *aqshy_official.EVENTS)):
        return advance({})
    if primitives and isinstance(effect, damage_v12.EVENTS):
        return advance(damage_v12.changes(state, effect))
    if primitives and isinstance(effect, (*primitives_v12.EVENTS, *terrain_v12.EVENTS)):
        return advance({})

    if advanced and (changes := advanced_v9.state_changes(state, effect)) is not None:
        return advance(changes)
    if season and isinstance(effect, season_v10.SEASON_EVENTS):
        return advance({})
    if warscroll and isinstance(effect, warscroll_v11.EVENTS):
        return advance({})
    match effect:
        case Moved():
            unit = state.get_unit(effect.unit_id)
            if unit.models:
                positions = {p.model_id: p for p in effect.model_positions}
                if len(positions) != len(effect.model_positions) or positions.keys() != {m.model_id for m in unit.living_models}:
                    raise ValueError("movement event does not locate every living model")
                if effect.model_paths and (len(effect.model_paths) != len(positions) or any(
                    route.model_id not in positions or route.destination != positions[route.model_id].position
                    for route in effect.model_paths
                ) or len({route.model_id for route in effect.model_paths}) != len(positions)):
                    raise ValueError("model paths disagree with the movement event")
                unit = update_models(unit, tuple(m.model_copy(update=positions[m.model_id].model_dump())
                                                if m.model_id in positions else m for m in unit.models))
            else:
                unit = unit.model_copy(update={"position": effect.destination, "elevation": effect.elevation})
            changes = {"units": update_unit(state, unit)}
            if live and (effect.movement_kind == "normal" if official else not battle or state.charge is None):
                changes["acted_units"] = (*state.acted_units, unit.id)
            if not live:
                changes["phase"] = "attack"
        case AttackCountsRolled() if battle:
            if state.attack_counts or state.pending:
                raise ValueError("an attack is already locked or declared")
            if effect.attack_id != f"attack:{state.version + 1}" or not state.get_unit(effect.attacker_id).on_field:
                raise ValueError("attack lock does not match the event sequence or an on-field attacker")
            keys = {row.key for row in effect.counts}
            if len(keys) != len(effect.counts) or not any(isinstance(row.expression, str) for row in effect.counts):
                raise ValueError("invalid locked attack slots")
            for row in effect.counts:
                formula = dice.parse(row.expression)
                if (len(row.rolls) != formula.count or any(die > formula.sides for die in row.rolls)
                        or row.attacks != max(1, formula.flat + sum(row.rolls) + row.modifier)
                        or not row.targets or len(row.targets) != len(set(row.targets))):
                    raise ValueError("invalid recorded attack count")
            changes = {"attack_counts": effect}
        case AttackDeclared():
            if battle and (state.attack_counts or effect.attack_id):
                lock = state.attack_counts
                if (not lock or effect.attack_id != lock.attack_id or effect.attacker_id != lock.attacker_id
                        or effect.attack_mode != lock.attack_mode or effect.ability_source != lock.ability_source
                        or effect.covering != lock.covering):
                    raise ValueError("declaration does not match the locked attack")
                expected = {row.key: row for row in lock.counts}
                allocated = {}
                pairs = set()
                for row in effect.allocations:
                    key = row.model_id, row.weapon_slot_id
                    pair = (*key, row.target_id)
                    if key not in expected or row.target_id not in expected[key].targets or pair in pairs:
                        raise ValueError("invalid locked attack allocation")
                    allocated[key] = allocated.get(key, 0) + row.attack_count
                    pairs.add(pair)
                if allocated != {key: row.attacks for key, row in expected.items()}:
                    raise ValueError("locked attack allocations must account for every attack")
            changes = {"phase": state.phase if live else "reaction", "pending": PendingAttack(
                attacker_id=effect.attacker_id, target_id=effect.target_id,
                attack_id=effect.attack_id, attack_mode=effect.attack_mode, ability_source=effect.ability_source,
                allocations=effect.allocations, crit_choices=effect.crit_choices, covering=effect.covering, profile_penalties=effect.profile_penalties,
                next_side=effect.first_reaction or (other_side(effect.side) if battle else effect.side),
            )}
            if battle and state.attack_counts:
                changes["attack_counts"] = None
            if live and not effect.covering and not (official and state.fight):
                changes["acted_units"] = (*state.acted_units, effect.attacker_id)
        case ReactionChosen():
            pending = state.pending
            if pending is None or effect.side != pending.next_side:
                raise ValueError("reaction has no matching decision window")
            guard = effect.choice == "guard"
            changes = {
                "pending": pending.model_copy(update={
                    "next_side": other_side(effect.side),
                    "consecutive_passes": pending.consecutive_passes + 1 if effect.choice == "pass" else 0,
                    "guarded": pending.guarded or (guard and not battle),
                }),
                "cp": state.cp.change(effect.side, -1) if guard and not battle else state.cp,
            }
        case AttackResolved():
            unit = state.get_unit(effect.target_id)
            unit = damaged_unit(unit, effect.damage_allocated, effect.model_damage, effect.removed_model_ids)
            if unit.damage_taken != effect.target_damage_taken:
                raise ValueError("damage does not match the unit damage total")
            changes = {
                "units": update_unit(state, unit),
                "phase": state.phase if live else "score", "pending": None,
            }
            if battle:
                changes["damage_window"] = None
                if advanced and (state.pools or primitives):
                    return advance(changes)
                changes["modifiers"] = tuple(m for m in state.modifiers if m.scope != "attack")
                if official and state.fight:
                    changes.update(combat_v8.finished_fight(state))
                elif state.phase == "combat" and state.pending is not None:
                    attacker = state.get_unit(state.pending.attacker_id)
                    changes.update(combat_side=other_side(attacker.side), combat_passes=0)
        case AbilityDamage() if battle:
            unit = damaged_unit(state.get_unit(effect.target_id), effect.amount, effect.model_damage, effect.removed_model_ids)
            changes = {"units": update_unit(state, unit), "damage_window": None}
        case DamageWindowOpened() if battle:
            if state.damage_window is not None:
                raise ValueError("a damage allocation is already pending")
            changes = {"damage_window": effect}
        case CoherencyLosses() if battle:
            unit = state.get_unit(effect.unit_id)
            removed = set(effect.model_ids)
            if len(removed) != len(effect.model_ids) or not removed <= {model.model_id for model in unit.living_models}:
                raise ValueError("coherency removals need distinct surviving models")
            unit = update_models(unit, tuple(model.model_copy(update={"damage_taken": model.max_health})
                                            if model.model_id in removed else model for model in unit.models))
            changes = {"units": update_unit(state, unit)}
        case Scored():
            changes = {
                "objectives": effect.objectives,
                "vp": Counters(red=state.vp.red + effect.awarded.red, blue=state.vp.blue + effect.awarded.blue),
                "phase": state.phase if live else "complete",
            }
            if official:
                changes.update(strike_effects=(), ran_or_retreated=(), charged_units=())
        case _ if battle:
            changes = battle_changes(state, effect)
        case PhaseChanged() if live and effect.phase in {"attack", "score", "complete"}:
            changes = {"phase": effect.phase, "acted_units": ()}
        case TurnStarted() if live:
            changes = {"turn": 2, "active_side": effect.side, "phase": "move", "acted_units": ()}
        case _:
            raise ValueError("event is unavailable for this rules version")
    return advance(changes)


class Engine:
    """Single writer for a test match. The caller supplies storage and randomness."""

    def __init__(self, state: State, rng: Random, persist: Callable[[Commit], None], *,
                 movement_damage: Callable[["Engine", BattleState, Moved], tuple["PendingDamage", ...]] | None = None):
        if getattr(state, "rules_revision", 0) < 13:
            rules_v13.check_legacy_payload(state)
        if primitives_v12.enabled(state):
            primitives_v12.validate_pack(state)
        self.state = state
        self._rng = rng
        self._persist = persist
        from .terrain_transit import movement_damage as terrain_damage
        self.movement_damage = movement_damage or terrain_damage
        self._commits: dict[str, Commit] = {}

    def submit(self, command: Command, *, commentary: str = "", taunt: str = "", referee: bool = False) -> Commit:
        if isinstance(command, (ResolveRuling, ResolveMagicJudge)) and not referee:
            raise ValueError("only the local referee can submit a manual ruling")
        previous = self._commits.get(command.id)
        if previous is not None:
            if command != previous.command:
                raise ValueError("command ID already used for a different request")
            return previous

        state = self.state
        primitives_v12.check_command_revision(state, command)
        if command.state_version != state.version or command.window_id != state.window_id:
            raise ValueError("decision window is stale")

        rng_state = self._rng.getstate()
        try:
            effects = self._resolve(command)
            if primitives_v12.enabled(state):
                effects = damage_v12.prepare(self, state, command, effects)
            elif isinstance(state, BattleState) and not isinstance(command, AllocateDamage) and isinstance(effects[-1], (AttackResolved, AbilityDamage)):
                damage = effects[-1]
                damaged_state = state
                if state.rules_revision >= 8:
                    for index, effect in enumerate(effects[:-1], start=1):
                        damaged_state = apply_event(damaged_state, RecordedEvent(seq=state.version + index, effect=effect))
                target = damaged_state.get_unit(damage.target_id)
                amount = damage.damage_allocated if isinstance(damage, AttackResolved) else damage.amount
                if target.models and amount and not target.summons:
                    allocation = (DamageWindowOpened(damage=damage),) if state.choose_casualties and len(target.living_models) > 1 else damage_events(target, damage)
                    effects = (*effects[:-1], *allocation)
            events = []
            next_state = state
            queue = deque(effects)
            while queue:
                effect = queue.popleft()
                event = RecordedEvent(seq=next_state.version + 1, effect=effect)
                after = apply_event(next_state, event)
                events.append(event)
                if warscroll_v11.enabled(state) and (destroyed := warscroll_v11.destruction(next_state, after, event)):
                    death = RecordedEvent(seq=after.version + 1, effect=destroyed)
                    events.append(death)
                    after = apply_event(after, death)
                next_state = after
                if not queue and primitives_v12.enabled(state) and next_state.damage_plan:
                    queue.extend(damage_v12.skip_dead(self, next_state))
                if not queue and aqshy_official.enabled(next_state) and next_state.twist_resume and not next_state.damage_plan:
                    queue.extend(terrain_v12.start_round(next_state, next_state.twist_resume))
            commit = Commit(command=command, events=tuple(events), commentary=commentary, taunt=taunt)
            self._persist(commit)
        except Exception:
            self._rng.setstate(rng_state)
            raise

        self.state = next_state
        self._commits[command.id] = commit
        return commit

    def _resolve(self, command: Command) -> tuple[Payload, ...]:
        state = self.state
        if isinstance(state, BattleState) and state.attack_counts:
            if not isinstance(command, DeclareAttack) or command.side != decision_side(state):
                raise ValueError("allocate the locked attack before taking another action")
            return (self.declare_attack(command),)
        if isinstance(command, BeginAttack):
            if (not isinstance(state, BattleState) or command.side != decision_side(state) or state.pending
                    or state.damage_plan or state.damage_window or state.round_abilities or state.magic or state.ruling
                    or state.backlash or state.power_through or state.charge or state.rally or state.maneuver or state.opponent_window):
                raise ValueError("cannot begin an attack in this window")
            if state.phase == "shooting":
                attacker = self.available_unit(command.attacker_id, command.side)
            elif state.phase == "combat" and state.fight and state.fight_positioned and state.fight.unit_id == command.attacker_id:
                attacker = state.get_unit(command.attacker_id)
            else:
                raise ValueError("an attack needs a shooting unit or a positioned Fight")
            options = advanced_v9.select_weapons(advanced_v9.attack_options(state, attacker), command.weapon_choices)
            return (advanced_v9.roll_counts(self, attacker, options),)
        if isinstance(command, aqshy_official.COMMANDS) and not aqshy_official.enabled(state):
            raise ValueError("command requires the official Aqshy battlepack")
        if aqshy_official.enabled(state) and not state.pain_window and not state.damage_plan:
            if (effects := aqshy_official.resolve(self, state, command)) is not None:
                return effects
        if isinstance(command, aqshy.COMMANDS) and not aqshy.enabled(state):
            raise ValueError("command requires the Aqshy battlepack")
        if aqshy.enabled(state) and (state.pain_window or not state.damage_plan):
            if (effects := aqshy.resolve(self, state, command)) is not None:
                return effects
        if primitives_v12.enabled(state) and state.damage_plan:
            return damage_v12.resolve(self, state, command)
        if primitives_v12.enabled(state) and (state.round_abilities or isinstance(command, terrain_v12.COMMANDS)):
            if state.pending or state.magic or state.fight or state.charge or state.damage_window or state.rally or state.maneuver or state.power_through:
                raise ValueError("finish the current ability before using faction terrain")
            return terrain_v12.resolve(state, command)
        if isinstance(command, ActivateAbility):
            if (command.side != decision_side(state) or state.pending or state.magic or state.fight
                    or state.charge or state.damage_window or state.rally or state.maneuver or state.power_through):
                raise ValueError("ability unavailable in this decision window")
            return primitives_v12.activate(state, command)
        if warscroll_v11.enabled(state):
            special_window = ((state.magic and state.magic.step in {"discard", "chant", "relocate"})
                              or state.charge and state.charge.reroll_pending or state.backlash and not state.magic)
            if (special_window or isinstance(command, warscroll_v11.COMMANDS)) and command.side != decision_side(state):
                raise ValueError("wrong side for this v11 window")
            if (special := warscroll_v11.resolve(self, state, command)) is not None:
                return special
        if isinstance(state, BattleState) and state.rules_revision >= 9:
            if (effects := advanced_v9.resolve(self, state, command)) is not None:
                return effects
        if isinstance(state, BattleState) and state.damage_window:
            target = state.get_unit(state.damage_window.damage.target_id)
            if not isinstance(command, AllocateDamage) or command.side != target.side:
                raise ValueError("waiting for the defender to allocate damage")
            return damage_events(target, state.damage_window.damage, command.model_ids)
        if isinstance(command, React):
            return self._react(command)
        if state.pending is not None:
            raise ValueError("resolve the reaction window first")
        side = decision_side(state) if isinstance(state, BattleState) else state.active_side
        if command.side != side:
            raise ValueError("wrong side for this window")
        if isinstance(state, BattleState):
            return resolve_battle(self, state, command)

        match command:
            case Move() if state.phase == "move":
                unit = self.available_unit(command.unit_id, command.side)
                if command.waypoints or command.model_paths or command.formation != "auto":
                    raise ValueError("waypoints and formation controls require the five-round ruleset")
                validate_path(state, unit, command.destination)
                return (Moved(unit_id=unit.id, destination=command.destination),)
            case DeclareAttack() if state.phase == "attack":
                return (self.declare_attack(command),)
            case EndPhase() if isinstance(state, LiveState) and state.phase == "move":
                return (PhaseChanged(phase="attack"),)
            case EndPhase() if isinstance(state, LiveState) and state.phase == "attack":
                last = TurnStarted(side="blue") if state.turn == 1 else PhaseChanged(phase="complete")
                return PhaseChanged(phase="score"), self._score(), last
            case Score() if state.phase == "score":
                return (self._score(),)
            case _:
                raise ValueError("command not available in this phase")

    def available_unit(self, unit_id: str, side: Side) -> Unit:
        unit = self.state.get_unit(unit_id)
        if unit.side != side or not unit.on_field:
            raise ValueError("command needs a living friendly unit")
        if isinstance(self.state, LiveState) and unit.id in self.state.acted_units:
            raise ValueError("unit already acted in this phase")
        return unit

    def declare_attack(self, command: DeclareAttack) -> AttackDeclared:
        official = isinstance(self.state, BattleState) and self.state.rules_revision >= 8
        attacker = (self.state.get_unit(command.attacker_id) if official and self.state.fight
                    and self.state.fight.unit_id == command.attacker_id else self.available_unit(command.attacker_id, command.side))
        if official and self.state.rules_revision >= 9:
            return advanced_v9.declare_attack(self.state, attacker, command.target_id, command.allocations,
                                             crit_choices=command.crit_choices, attack_id=command.attack_id,
                                              weapon_choices=command.weapon_choices)
        if command.target_id is None or command.allocations:
            raise ValueError("split attacks require v9")
        target = self.state.get_unit(command.target_id)
        self.validate_target(attacker, target)
        return AttackDeclared(attacker_id=attacker.id, target_id=target.id, side=command.side,
                              **({"first_reaction": command.side} if official else {}))

    def attack_weapon(self, attacker: Unit) -> Weapon:
        if self.state.phase == "combat":
            if attacker.melee is None:
                raise ValueError("unit has no melee weapon")
            return attacker.melee
        if attacker.weapon is None:
            raise ValueError("unit has no ranged weapon")
        return attacker.weapon

    def target_available(self, attacker: Unit, target: Unit) -> bool:
        try:
            self.validate_target(attacker, target)
        except ValueError:
            return False
        return True

    def validate_target(self, attacker: Unit, target: Unit) -> None:
        if target.side == attacker.side or not target.on_field:
            raise ValueError("attack needs a living enemy target")
        state = self.state
        if isinstance(state, BattleState):
            if state.rules_revision >= 8:
                if not attack_v8.attack_profiles(state, attacker, target):
                    raise ValueError("no model can attack that target: check range, visibility and attack restrictions")
                return
            if state.phase != "combat" and in_combat(state, attacker, state.battleplan.combat_range):
                raise ValueError("unit is in combat and cannot shoot")
            if attacker.models or target.models:
                if not in_range_weapons(state, attacker, target, state.battleplan.combat_range):
                    raise ValueError("no living model has a weapon in range with line of sight")
                return
        weapon = self.attack_weapon(attacker)
        distance = (max(0.0, dist(attacker.position, target.position) - attacker.radius - target.radius)
                    if isinstance(state, BattleState) and state.phase == "combat" else edge_distance(attacker, target))
        reach = min(weapon.range, state.battleplan.combat_range) if isinstance(state, BattleState) and state.phase == "combat" else weapon.range
        if distance > reach + EPSILON:
            raise ValueError(f"target is out of range: {distance:.2f} > {reach:g} inches")
        if not has_line_of_sight(self.state.board, attacker, target):
            raise ValueError("obstacle blocks line of sight")

    def can_guard(self, side: Side) -> bool:
        pending = self.state.pending
        guarded = pending.guarded if pending else False
        if isinstance(self.state, BattleState):
            guarded = any(m.source == "guard" and m.scope == "attack" for m in self.state.modifiers)
        return bool(
            pending and pending.next_side == side and not guarded
            and self.state.get_unit(pending.target_id).side == side and self.state.cp.for_side(side) >= 1
        )

    def attack_order_available(self, side: Side, order: str, target_id=None) -> bool:
        state = self.state
        if not isinstance(state, BattleState) or state.rules_revision < 8 or not state.pending or state.pending.next_side != side:
            return False
        key = state.pending.attacker_id if order == "all_out_attack" else target_id or state.pending.target_id
        if key is None:
            return False
        if order == "all_out_defence" and key not in advanced_v9.targets(state.pending):
            return False
        unit = state.get_unit(key)
        return side == unit.side and combat_v8.command_available(state, unit, order)

    def _react(self, command: React) -> tuple[Payload, ...]:
        pending = self.state.pending
        if pending is None or pending.next_side != command.side:
            raise ValueError("no reaction window for this side")
        if command.target_id is not None and (command.choice != "all_out_defence"
                or not isinstance(self.state, BattleState) or self.state.rules_revision < 9):
            raise ValueError("only v9 All-out Defence can select a reaction target")
        reaction = ReactionChosen(side=command.side, choice=command.choice)
        if command.choice in {"all_out_attack", "all_out_defence"}:
            if not self.attack_order_available(command.side, command.choice, command.target_id):
                raise ValueError("attack command is unavailable")
            attacking = command.choice == "all_out_attack"
            unit = self.state.get_unit(pending.attacker_id if attacking else command.target_id or pending.target_id)
            spent = combat_v8.spend_command(self.state, unit, command.choice)
            modifier = Modifier(target_id=unit.id, stat="hit" if attacking else "save", delta=1,
                                source=command.choice, expires_after_turn=max(1, self.state.turn),
                                scope="attack" if attacking else "phase")
            return reaction, spent, ModifierApplied(modifier=modifier)
        if command.choice == "guard":
            if isinstance(self.state, BattleState) and self.state.rules_revision >= 8:
                raise ValueError("use All-out Defence in this ruleset")
            if not self.can_guard(command.side):
                raise ValueError("guard is unavailable")
            if isinstance(self.state, BattleState):
                modifier = Modifier(target_id=pending.target_id, stat="save", delta=1, source="guard",
                                    expires_after_turn=self.state.turn, scope="attack")
                return reaction, CpChanged(side=command.side, delta=-1), ModifierApplied(modifier=modifier)
        if command.choice == "pass" and pending.consecutive_passes == 1:
            if isinstance(self.state, BattleState) and self.state.rules_revision >= 9:
                if pending.ability_source == "eruption_of_fury" and aqshy.enabled(self.state):
                    return (reaction, *aqshy.eruption_damage(self, self.state, pending))
                return reaction, advanced_v9.roll_pools(self, self.state, pending)
            attack = self._roll_attack(pending)
            target = self.state.get_unit(pending.target_id)
            if target.summons and attack.target_damage_taken == target.max_health:
                return reaction, attack, ManifestationRemoved(unit_id=target.id, reserve_id=target.summons, cause="destroyed")
            return reaction, attack
        return (reaction,)

    def roll_d6(self, count: int) -> tuple[int, ...]:
        return tuple(self._rng.randint(1, 6) for _ in range(count))

    def roll_die(self, sides: int) -> int:
        return self._rng.randint(1, sides)

    def stat_delta(self, unit_id: str, stat: Stat) -> int:
        if not isinstance(self.state, BattleState):
            return 0
        return sum(m.delta for m in self.state.modifiers if m.target_id == unit_id and m.stat == stat
                   and (m.scope == "next_turn" or m.expires_after_turn >= self.state.turn))

    def _roll_attack(self, pending: PendingAttack) -> AttackResolved:
        attacker = self.state.get_unit(pending.attacker_id)
        target = self.state.get_unit(pending.target_id)
        if isinstance(self.state, BattleState) and (self.state.rules_revision >= 8 or attacker.models or target.models):
            return self._roll_model_attack(self.state, attacker, target)
        weapon = self.attack_weapon(attacker)
        battle = isinstance(self.state, BattleState)
        hit_delta = max(-1, min(1, self.stat_delta(attacker.id, "hit")))
        wound_delta = max(-1, min(1, self.stat_delta(attacker.id, "wound")))
        save_delta = min(1, self.stat_delta(target.id, "save") - weapon.rend) if battle else int(pending.guarded)

        def succeeds(roll: int, threshold: int, delta: int) -> bool:
            return (not battle or roll != 1) and roll + delta >= threshold

        hits = self.roll_d6(weapon.attacks)
        wounds = self.roll_d6(sum(succeeds(roll, weapon.hit, hit_delta) for roll in hits))
        saves = self.roll_d6(sum(succeeds(roll, weapon.wound, wound_delta) for roll in wounds))
        if battle:
            failures = sum(not succeeds(roll, target.save, save_delta) for roll in saves)
        else:
            failures = sum(roll < max(2, target.save - save_delta) for roll in saves)
        pool, damage_rolls = self._roll_damage(weapon, failures)
        wards = self.roll_d6(pool) if target.ward is not None else ()
        blocked = sum(roll >= target.ward for roll in wards) if target.ward is not None else 0
        allocated = min(target.health, pool - blocked)
        return AttackResolved(
            target_id=target.id, hit_rolls=hits, wound_rolls=wounds, save_rolls=saves,
            ward_rolls=wards, damage_pool=pool, blocked_damage=blocked,
            damage_allocated=allocated, target_damage_taken=target.damage_taken + allocated,
            hit_modifier=hit_delta, wound_modifier=wound_delta, save_modifier=save_delta if battle else 0,
            damage_rolls=damage_rolls,
        )

    def _roll_damage(self, weapon: Weapon, count: int) -> tuple[int, tuple[int, ...]]:
        if isinstance(weapon.damage, int):
            return count * weapon.damage, ()
        formula = dice.parse(weapon.damage)
        results = tuple(formula.roll(self.roll_die) for _ in range(count))
        return sum(total for total, _ in results), tuple(die for _, rolls in results for die in rolls)

    def _roll_model_attack(self, state: BattleState, attacker: Unit, target: Unit) -> AttackResolved:
        hit_delta = max(-1, min(1, self.stat_delta(attacker.id, "hit")))
        wound_delta = max(-1, min(1, self.stat_delta(attacker.id, "wound")))
        pool, _, batches = self.roll_weapon_batches(target, attack_math.batches(state, attacker, target), state.rules_revision)
        wards = self.roll_d6(pool) if target.ward is not None else ()
        blocked = sum(roll >= target.ward for roll in wards) if target.ward is not None else 0
        allocated = min(target.health, pool - blocked)
        model_damage, removed = allocate_damage(target, allocated) if target.models else ((), ())
        return AttackResolved(target_id=target.id, hit_rolls=tuple(roll for group in batches for roll in group.hits),
                              wound_rolls=tuple(roll for group in batches for roll in group.wounds),
                              save_rolls=tuple(roll for group in batches for roll in group.saves), ward_rolls=wards,
                              damage_pool=pool, blocked_damage=blocked, damage_allocated=allocated,
                              target_damage_taken=target.damage_taken + allocated,
                              hit_modifier=batches[0].hit_modifier if state.rules_revision >= 8 and batches else hit_delta,
                              wound_modifier=batches[0].wound_modifier if state.rules_revision >= 8 and batches else wound_delta, model_damage=model_damage, removed_model_ids=removed,
                              weapon_rolls=tuple(batches))

    def roll_weapon_batches(self, target, profiles, revision):
        normal_pool = mortal_pool = 0
        batches = []
        for batch in profiles:
            model_id, slot = batch.model_id, batch.slot
            weapon = slot.weapon
            save_delta, model_hit, model_wound = batch.save, batch.hit, batch.wound
            hits = self.roll_d6(batch.attacks)
            kinds = [attack_math.hit_kind(roll, batch) for roll in hits]
            mortal = kinds.count("mortal")
            auto_wounds = kinds.count("auto_wound")
            wounds = self.roll_d6(kinds.count("hit") + 2 * kinds.count("two_hits"))
            saves = self.roll_d6(auto_wounds + sum(attack_math.succeeds(roll, weapon.wound, model_wound) for roll in wounds))
            failures = sum(not attack_math.succeeds(roll, target.save, save_delta) for roll in saves)
            mortal_rolls = ()
            if revision >= 13:
                damage, rolls = self._roll_damage(weapon, failures)
                mortal_damage, mortal_rolls = self._roll_damage(weapon, mortal)
                normal_pool += damage + failures * batch.damage_bonus
                mortal_pool += mortal_damage + mortal * batch.damage_bonus
            else:
                damage, rolls = self._roll_damage(weapon, failures + mortal)
                normal_pool += damage
            batches.append(WeaponRolls(model_id=model_id, weapon=slot.name,
                                       weapon_slot_id=batch.slot_id if revision >= 9 else None, hits=hits, wounds=wounds,
                                       saves=saves, damage_rolls=rolls, save_modifier=save_delta,
                                       selected_crit=batch.selected_crit, mortal_damage_rolls=mortal_rolls,
                                       **({"hit_modifier": model_hit, "wound_modifier": model_wound}
                                          if revision >= 8 else {})))
        return normal_pool, mortal_pool, tuple(batches)


    def _score(self) -> Scored:
        state = self.state
        totals = {point.id: Counters() for point in state.board.objectives}
        previous_owners = {point.objective_id: point.owner for point in state.objectives}
        for unit in state.units:
            if unit.health == 0:
                continue
            # The demo's fixed priority is nearest reachable objective, then ID.
            reachable = [
                point for point in state.board.objectives
                if dist(point.center, unit.position) <= point.radius + unit.radius + EPSILON
            ]
            if reachable:
                selected = min(reachable, key=lambda point: (dist(point.center, unit.position), point.id))
                totals[selected.id] = totals[selected.id].change(unit.side, unit.control)

        objectives = []
        awarded = Counters()
        for point in state.board.objectives:
            control = totals[point.id]
            owner = previous_owners.get(point.id)
            if control.red > control.blue:
                owner = "red"
            elif control.blue > control.red:
                owner = "blue"
            if owner is not None:
                awarded = awarded.change(owner, 1)
            objectives.append(Contest(objective_id=point.id, owner=owner, control=control))
        return Scored(objectives=tuple(objectives), awarded=awarded)
