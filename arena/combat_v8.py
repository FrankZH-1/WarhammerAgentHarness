"""Decision windows and ledgers used by the official battle ruleset."""
from itertools import combinations
from math import atan2, cos, dist, sin
from typing import TYPE_CHECKING

from . import warscroll_v11
from .geometry import EPSILON
from .magic import ability_damage, return_slots
from .model import (
    BattleState, BeginFight, BeginManeuver, CommandSpent, DeclareAttack, EndPhase, FightFinished,
    FightPositioned, FightStarted, FightTierChanged, FinishFight, FinishManeuver, ManeuverFinished,
    ManeuverStarted, OpponentWindowOpened, PhaseChanged, PileIn, Rally, RallyRolled,
    RallySpent, SpendRally, StrikeApplied, ModelsReturned, Unit,
)
from .squadplay import combat_enemies, engaged_units, in_combat, occupied_models, separation, update_models

if TYPE_CHECKING:
    from .engine import Engine


def other(side):
    return "blue" if side == "red" else "red"


def command_available(state: BattleState, unit: Unit, order: str, cost: int = 1) -> bool:
    return bool(unit.on_field and (state.rules_revision < 9 or not (unit.summons or unit.faction_terrain)) and state.cp.for_side(unit.side) >= cost and not any(
        spent.unit_id == unit.id or (spent.side == unit.side and spent.order == order)
        for spent in state.phase_commands
    ))


def spend_command(state: BattleState, unit: Unit, order: str, cost: int = 1) -> CommandSpent:
    if not command_available(state, unit, order, cost):
        raise ValueError("command is unavailable: check CP and phase command limits")
    return CommandSpent(order=order, unit_id=unit.id, side=unit.side, cost=cost)


def order_of(state: BattleState, unit: Unit):
    tags = {word.casefold().replace(" ", "-") for word in unit.keywords}
    tags.update("strike-" + effect.order for effect in state.strike_effects if effect.unit_id == unit.id)
    from .primitives_v12 import strike_first
    first = "strike-first" in tags or (strike_first(state, unit) if state.rules_revision >= 12
                                      else unit.id in state.charged_units and warscroll_v11.vengeance(state, unit))
    last = "strike-last" in tags
    return "first" if first and not last else "last" if last and not first else "normal"


def fight_candidates(state: BattleState) -> tuple[Unit, ...]:
    from .primitives_v12 import may_attack
    eligible = tuple(unit for unit in state.units if unit.on_field and unit.id not in state.acted_units
                     and may_attack(state, unit, "melee") and (
        unit.id in state.charged_units or in_combat(state, unit, state.battleplan.combat_range)))
    if state.fight_tier == "first":
        return tuple(unit for unit in eligible if unit.id in state.first_units and order_of(state, unit) == "first")
    if any(order_of(state, unit) != "last" and in_combat(state, unit, state.battleplan.combat_range)
           for unit in eligible):
        return tuple(unit for unit in eligible if order_of(state, unit) != "last"
                     or not in_combat(state, unit, state.battleplan.combat_range))
    return eligible


def window_side(state: BattleState):
    if state.maneuver:
        return state.get_unit(state.maneuver.unit_id).side
    if state.rally:
        return state.get_unit(state.rally.unit_id).side
    if state.fight:
        return state.get_unit(state.fight.unit_id).side
    if state.opponent_window:
        return other(state.active_side)
    if state.phase == "combat" and state.fight_tier != "pre":
        side = state.combat_side or state.active_side
        return side if any(unit.side == side for unit in fight_candidates(state)) else other(side)
    return None


def engaged(state: BattleState, unit: Unit) -> tuple[Unit, ...]:
    return engaged_units(state, unit, state.battleplan.combat_range)


def advance_window(state: BattleState):
    if state.phase in {"hero", "move"}:
        if not state.opponent_window:
            return (OpponentWindowOpened(),)
        return (PhaseChanged(phase="move" if state.phase == "hero" else "shooting"),)
    if state.fight_tier == "pre":
        if not state.opponent_window:
            return (OpponentWindowOpened(),)
        from .primitives_v12 import may_attack
        first = tuple(unit.id for unit in state.units if unit.on_field and may_attack(state, unit, "melee")
                      and order_of(state, unit) == "first"
                      and (engaged(state, unit) or warscroll_v11.enabled(state) and unit.id in state.charged_units))
        return (FightTierChanged(tier="first" if first else "open", first_units=first),)
    if fight_candidates(state):
        raise ValueError("an eligible unit must Fight")
    return (FightTierChanged(tier="open"),) if state.fight_tier == "first" else (PhaseChanged(phase="end_turn" if state.rules_revision >= 9 else "score"),)


def maneuver_allowed(state: BattleState, unit: Unit, maneuver: str) -> bool:
    from .primitives_v12 import may_move
    if state.phase != "move" or not unit.on_field or not may_move(state, unit) or unit.static_manifestation or unit.id in state.set_up_this_turn:
        return False
    fighting = bool(engaged(state, unit))
    if maneuver == "redeploy":
        return state.opponent_window and unit.side != state.active_side and not fighting and command_available(state, unit, maneuver)
    return (not state.opponent_window and unit.side == state.active_side and unit.id not in state.acted_units
            and fighting == (maneuver == "retreat"))


def maneuver_event(state: BattleState, command: FinishManeuver):
    from .battle import movement

    pending = state.maneuver
    unit = state.get_unit(pending.unit_id)
    if command.destination is None:
        check_no_route(command)
        return None
    radius = state.battleplan.combat_range
    if pending.maneuver == "retreat":
        enemies = tuple(model for other in combat_enemies(state, unit) for model in occupied_models(other))

        def out_of_range(landed):
            return all(left[3].distance(right[3]) >= radius - EPSILON
                       for left in occupied_models(landed) for right in enemies)

        return placed_move(state, unit, command, unit.move, out_of_range, "retreat")
    if pending.maneuver == "run":
        return movement(state, unit, command.destination, command.waypoints, unit.move + pending.roll, radius,
                        formation=command.formation, model_paths=command.model_paths,
                        movement_kind="run")
    return movement(state, unit, command.destination, command.waypoints, pending.roll, radius,
                    formation=command.formation, model_paths=command.model_paths,
                    movement_kind="redeploy", range_only=True)


def check_no_route(command):
    if command.waypoints or command.model_paths or command.formation != "auto":
        raise ValueError("no movement cannot include a route")


def landed_unit(unit, placements, destination, elevation=0):
    if not unit.models:
        return unit.model_copy(update={"position": destination, "elevation": elevation})
    by_id = {pose.model_id: pose.model_dump() for pose in placements}
    return update_models(unit, tuple(model.model_copy(update=by_id[model.model_id])
                                     if model.model_id in by_id else model for model in unit.models))


def placed_move(state, unit, command, allowance, accept, movement_kind):
    from .battle import movement

    event = movement(state, unit, command.destination, command.waypoints, allowance,
                     formation=command.formation, model_paths=command.model_paths, movement_kind=movement_kind,
                     accept=(lambda plan: accept(landed_unit(unit, plan.placements, command.destination))) if unit.models else None)
    if not unit.models and not accept(landed_unit(unit, (), event.destination, event.elevation)):
        raise ValueError(f"invalid {movement_kind} landing")
    return event


def pile_in_event(state: BattleState, command: PileIn):
    unit = state.get_unit(state.fight.unit_id)
    if command.destination is None:
        check_no_route(command)
        if command.target_id is not None:
            raise ValueError("skipping the pile-in takes no target")
        return None
    from .primitives_v12 import may_move
    if not may_move(state, unit):
        raise ValueError("static faction terrain cannot pile in")
    engaged_before = engaged(state, unit)
    if not engaged_before:
        if command.target_id is not None:
            raise ValueError("an unengaged pile-in has no enemy target")
        return placed_move(state, unit, command, 3, lambda _: True, "pile_in")
    target = next((enemy for enemy in engaged_before if enemy.id == command.target_id), None)
    if target is None:
        raise ValueError("choose an enemy unit already in combat with this unit")
    enemy_models = occupied_models(target)
    old_distance = {model[0]: min(separation(model, enemy) for enemy in enemy_models)
                    for model in occupied_models(unit)}
    required = {enemy.id for enemy in engaged_before}

    def valid(landed):
        return required <= {enemy.id for enemy in engaged(state, landed)} and all(
            min(separation(model, enemy) for enemy in enemy_models) <= old_distance[model[0]] + EPSILON
            for model in occupied_models(landed)
        )

    return placed_move(state, unit, command, 3, valid, "pile_in")


def rally_points(roll: RallyRolled) -> int:
    return sum(die >= 4 for die in roll.rolls)


def has_musician(unit: Unit) -> bool:
    return any("Musician" in model.roles for model in unit.living_models)


def rally_eligible(state: BattleState, unit: Unit) -> bool:
    return (state.phase == "hero" and not unit.summons and not engaged(state, unit)
            and command_available(state, unit, "rally"))


def rally_allocations(state: BattleState):
    unit = state.get_unit(state.rally.unit_id)
    points = rally_points(state.rally)
    healable = sum(model.damage_taken for model in unit.living_models) if unit.models else unit.damage_taken
    dead = tuple(model for model in unit.models if not model.health and model.max_health <= points)
    # Present representative allocations. The terminal can name any slain models.
    for count in range(min(points, len(dead)), -1, -1):
        for group in combinations(dead[:8], count):
            budget = points - sum(model.max_health for model in group)
            if budget >= 0:
                ids = tuple(model.model_id for model in group)
                if not ids or len(return_slots(state, unit, count, ids)) == count:
                    yield min(healable, budget), ids
                    break


def suggest_routes(state, unit, allowance, maneuver, enemies=()):
    # Short menus for script and AI. The shared custom-move entry accepts arbitrary routes.
    x, y = unit.position
    if maneuver == "retreat":
        nearest = min(engaged(state, unit), key=lambda enemy: dist(unit.position, enemy.position))
        bearing = atan2(y - nearest.position[1], x - nearest.position[0])
        for offset in (0, .35, -.35, .7, -.7, 1.4, -1.4, 3.14):
            yield (x + allowance * cos(bearing + offset), y + allowance * sin(bearing + offset)), None
        return
    targets = tuple((enemy.position, enemy.id if enemy in engaged(state, unit) else None) for enemy in enemies)
    if not targets:
        from .season_v10 import live_objectives
        targets = tuple((point.center, None) for point in live_objectives(state))
    for (tx, ty), key in targets:
        distance = dist((x, y), (tx, ty))
        if distance > EPSILON:
            for fraction in (.85, .5, .25):
                step = min(allowance * fraction, distance) / distance
                yield (x + (tx - x) * step, y + (ty - y) * step), key


def resolve_window(engine: "Engine", state: BattleState, command):
    """Return a commit for v8-only windows, or defer to the ordinary phase."""
    if state.maneuver:
        if not isinstance(command, FinishManeuver):
            raise ValueError("finish the movement window first")
        move = maneuver_event(state, command)
        ticket = state.maneuver
        finished = ManeuverFinished(unit_id=ticket.unit_id, maneuver=ticket.maneuver)
        effects = (move, finished) if move else (finished,)
        if ticket.maneuver == "retreat":
            return (*effects, *ability_damage(engine, state.get_unit(ticket.unit_id), ticket.roll, (ticket.roll,), ability_id="retreat"))
        return effects
    if state.rally:
        if not isinstance(command, SpendRally):
            raise ValueError("allocate the rally points first")
        unit = state.get_unit(state.rally.unit_id)
        dead = {model.model_id: model for model in unit.models if not model.health}
        ids = command.model_ids
        if len(ids) != len(set(ids)) or not set(ids) <= dead.keys():
            raise ValueError("choose distinct slain models from the rallying unit")
        damage = sum(model.damage_taken for model in unit.living_models) if unit.models else unit.damage_taken
        if command.heal > damage or command.heal + sum(dead[key].max_health for key in ids) > rally_points(state.rally):
            raise ValueError("rally allocation exceeds injury or available points")
        poses = return_slots(state, unit, len(ids), ids)
        if len(poses) != len(ids):
            raise ValueError("rally models cannot return in coherency")
        spent = RallySpent(unit_id=unit.id, healed=command.heal, model_ids=ids)
        return (spent, ModelsReturned(unit_id=unit.id, models=poses)) if poses else (spent,)
    if state.fight:
        unit = state.get_unit(state.fight.unit_id)
        if not state.fight_positioned:
            if not isinstance(command, PileIn):
                raise ValueError("choose or skip the pile-in before selecting attacks")
            move = pile_in_event(state, command)
            positioned = FightPositioned(unit_id=unit.id, target_id=command.target_id)
            return (move, positioned) if move else (positioned,)
        if isinstance(command, DeclareAttack) and command.attacker_id == unit.id:
            return (engine.declare_attack(command),)
        if isinstance(command, FinishFight):
            if any(engine.target_available(unit, enemy) for enemy in state.units):
                raise ValueError("this unit must resolve its available combat attacks")
            return (FightFinished(unit_id=unit.id),)
        raise ValueError("select an attack target for the fighting unit")
    if isinstance(command, BeginManeuver):
        unit = state.get_unit(command.unit_id)
        if command.side != unit.side or not maneuver_allowed(state, unit, command.maneuver):
            raise ValueError("movement ability is unavailable")
        spent = (spend_command(state, unit, "redeploy"),) if command.maneuver == "redeploy" else ()
        # No supported reaction to Run is available in this ruleset.
        roll = engine.roll_die(3) if command.maneuver == "retreat" else engine.roll_d6(1)[0]
        return (*spent, ManeuverStarted(unit_id=unit.id, maneuver=command.maneuver, roll=roll))
    if isinstance(command, Rally):
        unit = state.get_unit(command.unit_id)
        if unit.side != command.side or not rally_eligible(state, unit):
            raise ValueError("rally is unavailable")
        spent = spend_command(state, unit, "rally")
        return spent, RallyRolled(unit_id=unit.id, rolls=engine.roll_d6(6 + int(command.musician and has_musician(unit))))
    if isinstance(command, BeginFight):
        if state.phase != "combat" or state.fight_tier == "pre" or not any(
            unit.id == command.unit_id and unit.side == command.side for unit in fight_candidates(state)
        ):
            raise ValueError("this unit cannot fight in the current priority window")
        return (FightStarted(unit_id=command.unit_id),)
    if isinstance(command, EndPhase) and state.phase in {"hero", "move", "combat"}:
        return advance_window(state)
    if state.charge and state.rules_revision >= 9:
        return None
    if state.opponent_window or state.phase == "combat":
        raise ValueError("command is unavailable in this phase window")
    return None


def heal_unit(unit: Unit, amount: int) -> Unit:
    if not unit.models:
        return unit.model_copy(update={"damage_taken": unit.damage_taken - amount})
    models = []
    for model in unit.models:
        healed = min(amount, model.damage_taken) if model.health else 0
        models.append(model.model_copy(update={"damage_taken": model.damage_taken - healed}) if healed else model)
        amount -= healed
    return update_models(unit, tuple(models))


def state_changes(state: BattleState, effect):
    match effect:
        case CommandSpent():
            return {"cp": state.cp.change(effect.side, -effect.cost),
                    "phase_commands": (*state.phase_commands, effect)}
        case OpponentWindowOpened():
            return {"opponent_window": True}
        case ManeuverStarted():
            used = (*state.acted_units, effect.unit_id) if effect.maneuver != "redeploy" else state.acted_units
            changes = {"maneuver": effect, "acted_units": used,
                       "ran_or_retreated": (*state.ran_or_retreated, effect.unit_id)}
            if state.rules_revision >= 9:
                key = "retreated_units" if effect.maneuver == "retreat" else "ran_units"
                changes[key] = (*getattr(state, key), effect.unit_id)
            return changes
        case ManeuverFinished():
            return {"maneuver": None}
        case RallyRolled():
            return {"rally": effect}
        case RallySpent():
            unit = heal_unit(state.get_unit(effect.unit_id), effect.healed)
            return {"rally": None, "units": tuple(unit if other.id == unit.id else other for other in state.units)}
        case FightTierChanged():
            return {"fight_tier": effect.tier, "first_units": effect.first_units,
                    "combat_side": state.active_side, "opponent_window": False}
        case FightStarted():
            return {"fight": effect, "fight_positioned": False, "acted_units": (*state.acted_units, effect.unit_id)}
        case FightPositioned():
            return {"fight_positioned": True}
        case FightFinished():
            return finished_fight(state)
        case StrikeApplied():
            return {"strike_effects": (*state.strike_effects, effect)}
        case _:
            return None


def finished_fight(state: BattleState):
    side = state.get_unit(state.fight.unit_id).side
    return {"fight": None, "fight_positioned": False, "combat_side": other(side)}
