"""Deterministic one-window policy and authority checks for the offline player."""
from dataclasses import dataclass, field, replace
from math import ceil, dist, fsum
from random import Random
from time import perf_counter_ns
from typing import Literal

from .. import (
    advanced_v9, attack_math, damage_v12, move_preview, season_v10, tactics, terrain_transit, warscroll_v11,
)
from ..battle import charge_options, decision_side
from ..engine import Engine
from ..live import Decision
from ..magic import remaining_magic_uses, spec_for
from ..model import AttackDeclared, BattleState, Command, Moved, Side
from ..squadplay import occupied_models, separation
from .candidates import propose_attack_allocations, sample_moves
from .evaluator import Evaluator, expected_damage
from .knowledge import ValuationTable, output_weight, weapons

Policy = Literal["forced", "strategy", "conservative", "referee", "unsupported"]

# Window capabilities include both choices and the corresponding close/pass.
WINDOW_ACTIONS = {
    "priority": "initialize_objectives roll_priority choose_priority allocate_objective allocate_terrain",
    "start_of_round": "place_faction_terrain end_round_abilities",
    "start_of_turn": "activate_place_of_power pass_aqshy_turn",
    "place_of_power_choice": "choose_place_of_power",
    "aqshy_setup": "choose_battle_mark",
    "aqshy_twist": "resolve_aqshy_twist",
    "hero": "invoke_ability rally banish activate_shards cache_emberstone use_ability end_phase",
    "move": "move begin_maneuver set_up_reserve use_tunnels end_phase",
    "shooting": "begin_attack declare_attack activate_snipers activate_ability end_phase",
    "charge": "begin_charge end_phase",
    "combat": "begin_fight end_phase",
    "end_turn": "power_through use_vermintide eruption_of_fury invoke_ability close_ability_window end_phase",
    "allocate_attacks": "declare_attack",
    "hero_opponent": "rally invoke_ability end_phase",
    "move_opponent": "begin_maneuver end_phase",
    "shooting_opponent": "covering_fire end_phase",
    "charge_opponent": "counter_charge end_phase",
    "combat_opponent": "activate_ability augment_emberstone end_phase",
    "run_place": "finish_maneuver",
    "retreat_place": "finish_maneuver",
    "redeploy_place": "finish_maneuver",
    "charge_place": "finish_charge",
    "pile_in": "pile_in",
    "power_through_place": "finish_power_through",
    "magic_relocate": "place_relocated",
    "combat_abilities": "activate_ability augment_emberstone end_phase",
    "fight_target": "begin_attack declare_attack finish_fight",
    "reaction": "react end_phase",
    "fight_through_the_pain": "fight_through_the_pain",
    "allocate_damage": "allocate_damage",
    "select_damage_pool": "select_damage_pool",
    "charge_reroll": "resolve_charge_reroll",
    "rally_spend": "spend_rally cache_emberstone",
    "magic_counter": "unbind",
    "magic_discard": "discard_cast_die",
    "magic_chant": "resolve_chant",
    "magic_backlash": "resolve_backlash",
    "score": "allocate_objective allocate_terrain close_ability_window invoke_ability end_phase",
}
REFEREE_WINDOWS = frozenset(("magic_judge", "ruling"))
MIN_REVISION = dict.fromkeys(("start_of_turn", "place_of_power_choice", "aqshy_setup", "aqshy_twist",
                              "fight_through_the_pain", "allocate_attacks"), 13)
MIN_REVISION.update(dict.fromkeys(("magic_relocate", "magic_chant", "magic_backlash", "magic_discard", "charge_reroll"), 11))
MIN_REVISION["start_of_round"] = 12
MIN_REVISION.update(dict.fromkeys(("shooting_opponent", "charge_opponent", "end_turn",
                                  "power_through_place", "select_damage_pool"), 9))
WINDOW_ACTIONS = {window: frozenset(actions.split()) for window, actions in WINDOW_ACTIONS.items()}
POSITION_KINDS = frozenset(("move", "finish_maneuver", "finish_charge", "pile_in", "finish_power_through",
                            "set_up_reserve", "place_relocated", "use_tunnels", "place_faction_terrain", "use_vermintide"))
CONTROL_KINDS = frozenset(("allocate_objective", "allocate_terrain"))
ATTACK_KINDS = frozenset(("declare_attack", "covering_fire"))
FORCED_KINDS = frozenset(("initialize_objectives", "roll_priority", "resolve_backlash"))


@dataclass(frozen=True)
class RouteKey:
    rules_revision: int
    decision_kind: str
    available_action_types: frozenset[str]
    side: Side

    @classmethod
    def read(cls, decision):
        state = decision.state
        return cls(getattr(state, "rules_revision", 0), state.decision_kind,
                   frozenset(action.command.kind for action in decision.actions), decision.side)


@dataclass(frozen=True)
class Route:
    key: RouteKey
    policy: Policy
    commands: tuple[Command, ...]
    reason: str = ""


def is_pass(command):
    return (command.kind in {"end_phase", "close_ability_window", "end_round_abilities", "pass_aqshy_turn", "finish_fight"}
            or command.kind == "react" and command.choice == "pass"
            or command.kind == "unbind" and command.wizard_id is None)


def route_window(decision: Decision) -> Route:
    key = RouteKey.read(decision)
    state = decision.state
    if key.decision_kind in REFEREE_WINDOWS:
        return Route(key, "referee", (), f"{key.decision_kind} requires a referee")
    if (not isinstance(state, BattleState) or key.rules_revision < MIN_REVISION.get(key.decision_kind, 8)
            or key.side != decision_side(state)):
        return Route(key, "unsupported", (), f"incompatible rules or decision side for {key.decision_kind}")
    if not decision.actions:
        return Route(key, "unsupported", (), f"empty {key.decision_kind} menu")
    actions = tuple(action.command for action in decision.actions if (
        action.command.side == key.side and action.command.window_id == state.window_id
        and action.command.state_version == state.version))
    available = WINDOW_ACTIONS.get(key.decision_kind)
    if available is None:
        return Route(key, "unsupported", (), f"unsupported decision window {key.decision_kind}")
    valid = tuple(command for command in actions if command.kind in available)
    if key.decision_kind == "allocate_attacks":
        ticket = state.attack_counts
        valid = tuple(c for c in valid if ticket is not None and c.attack_id == ticket.attack_id
                      and c.attacker_id == ticket.attacker_id and not c.weapon_choices)
    if not valid:
        return Route(key, "unsupported", (), f"no authorized action for {key.decision_kind}")
    forced = tuple(command for command in valid if command.kind in FORCED_KINDS)
    if forced:
        return Route(key, "forced", forced)
    if key.available_action_types - available:
        return Route(key, "conservative", valid, "menu contains an unfamiliar action")
    if len(valid) == 1 and not decision.movable:
        return Route(key, "forced", valid)
    return Route(key, "strategy", valid)


def checked_trial(state, command):
    branch = Engine(state, Random(0), lambda _: None)
    commit = branch.submit(command)
    return tuple(event.effect for event in commit.events), branch.state


def signature(command):
    return command.model_dump_json(exclude={"id"})


@dataclass
class Work:
    candidate_ms: float = 0.
    evaluation_ms: float = 0.
    validation_ms: float = 0.
    trials: int = 0
    rejected_trials: int = 0
    reasons: list[str] = field(default_factory=list)

    def check(self, state, command):
        start = perf_counter_ns()
        self.trials += 1
        try:
            return checked_trial(state, command)
        except ValueError as exc:
            self.rejected_trials += 1
            self.reasons.append(str(exc))
            return None
        finally:
            self.validation_ms += (perf_counter_ns() - start) / 1e6


def _charge_probability(state, unit, *, reroll=False):
    allies = occupied_models(unit)
    opponents = (row for enemy in state.units if enemy.side != unit.side and enemy.on_field and not enemy.faction_terrain
                 for row in occupied_models(enemy))
    gap = min((separation(own, other) for other in opponents for own in allies), default=float("inf"))
    count = warscroll_v11.charge_dice(state, unit)
    if gap > count * 6 + state.battleplan.charge_finish_range:
        return 0.
    return tactics.charge_probability(max(count, ceil(gap - state.battleplan.charge_finish_range)), count, reroll)


def _declared_damage(state, pending, target_id=None):
    attacker = state.get_unit(pending.attacker_id)
    mode = pending.attack_mode or ("melee" if state.phase == "combat" else "ranged")
    source = pending.ability_source or ("fight" if mode == "melee" else "shoot")
    return fsum(expected_damage(attack_math.attack_distribution(state, attacker, state.get_unit(target), batches,
                                                                attack_mode=mode, ability_source=source))
                for target, batches in advanced_v9.allocated_batches(state, pending).items()
                if target_id is None or target == target_id)


def _covering_damage(state, command):
    attacker = state.get_unit(command.unit_id)
    target = state.get_unit(command.target_id)
    options = advanced_v9.attack_options(state, attacker, covering=True, attack_mode="ranged", ability_source="covering_fire")
    profiles = advanced_v9.select_weapons({target.id: options.get(target.id, {})}, command.weapon_choices).get(target.id, {})
    crits = {(row.model_id, row.weapon_slot_id): row.crit
             for row in advanced_v9.resolve_crit_choices(profiles, command.crit_choices)} if state.rules_revision >= 13 else {}
    batches = tuple(replace(row, selected_crit=crits.get(key, row.selected_crit)) for key, row in profiles.items())
    return expected_damage(attack_math.attack_distribution(state, attacker, target, batches,
                                                           attack_mode="ranged", ability_source="covering_fire"))


def _priority_value(state, command):
    first_side = command.first_side
    own = first_side == command.side
    initiative = .9 if own else 0.
    if state.turn and first_side != state.round_first:
        preview = season_v10.priority(state, command) if season_v10.is_season(state) else None
        if preview and any(getattr(event, "reason", None) == "voluntary_seize" for event in preview):
            initiative -= (1 if own else -1) * (.8 if any(c.side == first_side and c.completed < 3 for c in state.tactics) else .2)
        else:
            initiative += .35 if own else -.35
    return initiative


def _magic_value(state, command):
    if command.kind == "unbind":
        if command.wizard_id is None:
            return 0.
        wizard = state.get_unit(command.wizard_id)
        chance = sum(a+b > state.magic.total for a in range(1, 7) for b in range(1, 7)) / 36
        return 2 * chance - .08 * (remaining_magic_uses(state, wizard) == 1)
    if command.kind == "discard_cast_die":
        return -state.magic.dice[command.index]
    if command.kind == "resolve_chant":
        caster = state.get_unit(state.magic.caster_id)
        spec = spec_for(state, caster, state.magic.ability_id)
        return ((1.4 if spec.enhanced_at and state.magic.total >= spec.enhanced_at else .8) if command.spend else
                (.95 if spec.enhanced_at and state.magic.total >= spec.threshold and state.battle_round < state.battleplan.rounds else .2))
    if command.kind == "invoke_ability":
        spec = spec_for(state, state.get_unit(command.caster_id), command.ability_id)
        return 1.1 + .15 * command.spend - .3 * command.intervention - .03 * spec.threshold
    return 1.


def _heuristic(state, command, table: ValuationTable):
    kind = command.kind
    if is_pass(command):
        return 0.
    if kind == "choose_priority":
        return _priority_value(state, command)
    if kind in {"invoke_ability", "unbind", "resolve_chant", "discard_cast_die", "banish"}:
        return _magic_value(state, command)
    if kind in {"begin_charge", "counter_charge", "resolve_charge_reroll"}:
        unit = state.get_unit(state.charge.unit_id if kind == "resolve_charge_reroll" else command.unit_id)
        probability = _charge_probability(state, unit)
        if kind == "resolve_charge_reroll":
            return probability if command.reroll else float(bool(charge_options(
                state.model_copy(update={"charge": state.charge.model_copy(update={"reroll_pending": False})}))))
        return 2 * probability - (.6 if kind == "counter_charge" else .22)
    if kind == "fight_through_the_pain":
        ticket = state.pain_window
        target = state.get_unit(ticket.damage.target_id)
        expected_remaining = fsum(
            min(max(0, ticket.remaining - blocked), target.health) * weight
            for blocked, weight in enumerate(attack_math.binomial(command.spend, 2 / 3))
        )
        return min(ticket.remaining, target.health) - expected_remaining - .21 * command.spend
    if kind == "select_damage_pool":
        if state.damage_plan:
            row = next((row for row in damage_v12.choices(state) if row.pool_id == command.pool_id), None)
            if row is None:
                return -float("inf")
            # The pool engine retains its exact continuation and ownership.
            target = state.get_unit(row.pool.target_id)
            return min(target.health, row.pool.amount) / max(1, target.health) * (1 if target.side != command.side else -1)
        return -state.get_unit(command.target_id).health
    if kind == "react":
        if not state.pending.allocations:
            return .1 if command.choice == "all_out_defence" else -.1
        is_attack = command.choice == "all_out_attack"
        target = None if is_attack else command.target_id or state.pending.target_id
        unit = state.get_unit(state.pending.attacker_id if is_attack else target)
        changed = tactics.command_state(state, unit, command.choice)
        before = _declared_damage(state, state.pending, target)
        after = _declared_damage(changed, changed.pending, target)
        return (after - before if is_attack else before - after) - .15
    if kind in {"move", "finish_maneuver", "finish_charge", "pile_in", "finish_power_through"}:
        dest = command.destination
        if dest is None:
            return 0.
        return 2. + 1 / (1 + min((dist(dest, p.center) for p in season_v10.live_objectives(state)), default=10.))
    if kind == "begin_maneuver":
        return .65 if command.maneuver in {"retreat", "redeploy"} else .1
    if kind == "begin_fight":
        unit = state.get_unit(command.unit_id)
        return 1 + output_weight(tuple(slot for slot in weapons(unit, living=True) if slot.mode == "melee")) * .15
    if kind == "rally":
        unit = state.get_unit(command.unit_id)
        return .25 * unit.damage_taken + .08 * command.musician - .18
    if kind == "begin_attack":
        return 3.
    if kind == "activate_place_of_power":
        return 1 - 1 / state.get_unit(command.hero.unit_id).health
    if kind == "choose_place_of_power":
        return {"channel_wrath": 1.4, "ignite_fury": 1.2}.get(command.choice, 1.)
    if kind == "choose_battle_mark":
        unit = next((u for u in state.units if u.id == command.target_id), None)
        return -table.value(unit, state).combat if unit else 1.
    if kind == "resolve_aqshy_twist":
        holder = next((row.owner for row in (*state.objectives, *state.terrain_control)
                       if command.target_id in {getattr(row, "objective_id", None), getattr(row, "terrain_id", None)}), None)
        return (1 if holder and holder != command.side else -1 if holder else 0) * (command.focus_modifier or 1)
    if kind == "eruption_of_fury":
        return min(command.spend, state.get_unit(command.target_id).health) * .7 - .2 * command.spend
    if kind == "power_through":
        return 1. - .06 * state.get_unit(command.target_id).health
    return 1.


def _expanded(decision, route, work):
    state = decision.state
    start = perf_counter_ns()
    try:
        if route.key.decision_kind in {"move", "run_place", "retreat_place", "redeploy_place",
                                       "pile_in", "charge_place", "power_through_place"}:
            # Use a fixed number of B1 seeds. Each candidate is still submitted
            # through the corresponding authoritative command handler.
            for unit_id in decision.movable[:2]:
                for seed in sample_moves(decision, unit_id, limit=2):
                    yield decision.move(unit_id, *seed.anchor, seed.waypoints, formation=seed.formation,
                                        pile_target=seed.pile_target)
        if route.key.decision_kind == "allocate_attacks":
            proposals = propose_attack_allocations(state, state.attack_counts.attacker_id, limit=5)
            yield from (row.command for row in proposals.candidates)
    finally:
        work.candidate_ms += (perf_counter_ns() - start) / 1e6


def _score(state, command, trial, estimate, evaluator):
    effects, after = trial
    kind = command.kind
    if kind == "covering_fire":
        return _covering_damage(state, command) - .25
    if kind == "declare_attack":
        declaration = next((effect for effect in effects if isinstance(effect, AttackDeclared)), None)
        return .2 + _declared_damage(state, declaration) if declaration and declaration.allocations else 1.
    if kind in POSITION_KINDS | CONTROL_KINDS | {"allocate_damage", "spend_rally"}:
        principal = tuple(effect for effect in effects if isinstance(effect, Moved))
        projected = move_preview.project(state, principal) if principal else after
        base = evaluator.evaluate(state, command.side).value
        value = evaluator.evaluate(projected, command.side).value - base
        if state.rules_revision >= 12 and principal:
            value -= .12 * terrain_transit.forecast(state, principal[0])["expected_mortal_damage_after_ward"]
        if kind == "finish_charge" and principal:
            value += 1.
        if kind == "pile_in" and principal:
            value += .15
        if kind == "finish_maneuver" and state.maneuver.maneuver == "retreat" and principal:
            value += .2
        return value + (estimate * .05 if principal else 0.)
    return estimate


def compile_command(decision, route, evaluator: Evaluator, work: Work, excluded=frozenset()):
    state = decision.state
    if route.policy != "strategy" or excluded:
        commands = route.commands
        if route.policy == "conservative" or excluded:
            commands = tuple(sorted(commands, key=lambda command: not is_pass(command)))
        for command in commands:
            if signature(command) not in excluded and work.check(state, command) is not None:
                return command
        return None

    expansion = tuple(_expanded(decision, route, work))
    commands = (*route.commands, *expansion)
    unique = {signature(command): command for command in commands}.values()
    start = perf_counter_ns()
    estimates = [(command, _heuristic(state, command, evaluator.valuations)) for command in unique]
    work.evaluation_ms += (perf_counter_ns() - start) / 1e6
    if route.key.decision_kind == "move":
        positions = sorted(((command, value) for command, value in estimates if command.kind in POSITION_KINDS),
                           key=lambda row: -row[1])
        # Preserve a separate slot for generated routes, even when the engine
        # offers many nearly identical menu moves.
        picks = [*positions[:4], *((c, v) for c, v in estimates if c in expansion)][:8]
        estimates = [*((command, value) for command, value in estimates if command.kind not in POSITION_KINDS), *picks]
    ranked = []
    for command, estimate in estimates:
        trial = work.check(state, command)
        if trial is None:
            continue
        start = perf_counter_ns()
        value = _score(state, command, trial, estimate, evaluator)
        work.evaluation_ms += (perf_counter_ns() - start) / 1e6
        ranked.append((value, command))
    return max(ranked, key=lambda row: row[0], default=(0., None))[1]
