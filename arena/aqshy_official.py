"""Commands, scoring and event folding for the five official Aqshy battleplans."""
from collections import Counter

from . import season_v10
from .aqshy_cards import bases, engagement, glorious_victory, hero, marked, real_unit, scored, wholly_outside
from .aqshy_registry import MAP_IDS
from .geometry import EPSILON, terrain_polygons
from .model import (
    AbilityDamage, AqshyTwistOpened, AqshyTwistResolved, AttackResolved, AttackRollDelta,
    AugmentEmberstone, BattleMark, BattleMarkChosen, BattleTacticCompleted, CacheEmberstone, ChooseBattleMark, CollapseRoll,
    DamageComponent, DamagePhase, DamageSource, Emberstone, EmberstoneAugmented, EmberstoneCached,
    Moved, ObjectiveRemoved, PhaseChanged, PrimaryScored, ResolveAqshyTwist,
    RoundAbilitiesChanged, RoundStarted, TurnDeath, TurnStarted, UnitDestroyed, UnitRelocated, WeaponFilter,
)

COMMANDS = (ChooseBattleMark, CacheEmberstone, AugmentEmberstone, ResolveAqshyTwist)
EVENTS = (BattleMarkChosen, EmberstoneCached, EmberstoneAugmented, AqshyTwistOpened, AqshyTwistResolved)
ROUND_TWISTS = {"avalanche_of_ash", "whats_yours_is_ours", "warped_ruins"}
PAIRS = ("golden_lions", "sun_seekers")


def enabled(state):
    pack = getattr(getattr(state, "battleplan", None), "battlepack", None)
    return getattr(state, "rules_revision", 0) == 13 and pack is not None and pack.config_version == 2


def colors(state):
    return state.battleplan.initial_tie_side, season_v10.other(state.battleplan.initial_tie_side)


def land(state, side):
    return season_v10.polygons(state.battleplan.season, state.board)[side]


def terrain_shapes(state):
    return {row.id: shape for row, shape in terrain_polygons(state.board)}


def mark_requests(state):
    if not enabled(state) or state.phase != "priority" or state.battle_round != 1 or not state.initial_control_resolved:
        return
    selected = {(row.side, row.card_id) for row in state.tactics}
    for side in colors(state):
        opponent = season_v10.other(side)
        if (opponent, "blazing_onslaught") in selected and not marked(state, side, "hideout"):
            zone = land(state, side)
            yield side, "hideout", tuple(key for key, shape in terrain_shapes(state).items() if shape.intersects(zone))
        if (side, "burning_for_vengeance") in selected and not marked(state, side, "fugitive"):
            yield side, "fugitive", tuple(unit.id for unit in state.units if unit.side == opponent and hero(unit)
                                            and real_unit(unit) and (unit.on_field or unit.location == "reserve"))


def mark_request(state):
    return next(mark_requests(state), None)


def coveted(state):
    return state.coveted_pair or ("golden_lions" if state.battle_round % 2 else "sun_seekers")


def twist_targets(state):
    match state.battleplan.id:
        case "avalanche_of_ash":
            return tuple(row.id for row in season_v10.live_objectives(state))
        case "whats_yours_is_ours":
            return PAIRS
        case "warped_ruins":
            shapes = terrain_shapes(state)
            return tuple(key for key, shape in shapes.items() if key not in state.flaming_terrain and (
                not state.flaming_terrain or any(shape.distance(shapes[other]) <= 12 + EPSILON for other in state.flaming_terrain)))
    return ()


def start_round(state, first, underdog):
    from .terrain_v12 import start_round as faction_terrain_start
    if (enabled(state) and underdog and state.battleplan.id in ROUND_TWISTS and twist_targets(state)):
        return (AqshyTwistOpened(first_side=first),)
    return faction_terrain_start(state, first)


def contesting_point(state, unit, point):
    from .squadplay import occupied_models
    return unit.on_field and real_unit(unit) and any(
        season_v10.contests_model(point, row) for row in occupied_models(unit))


def holds_contested(state, unit):
    owned = {row.objective_id for row in state.objectives if row.owner == unit.side}
    return any(point.id in owned and contesting_point(state, unit, point) for point in season_v10.live_objectives(state))


def gateway(state, unit, slot):
    if (not enabled(state) or state.battleplan.id != "into_the_fire" or state.phase != "combat"
            or slot.mode != "melee" or not holds_contested(state, unit)):
        return False
    home = land(state, unit.side)
    powers = {row.id for row in state.battleplan.battlepack.plan.terrain if row.place_of_power}
    shapes = terrain_shapes(state)
    return any(row.owner == unit.side and row.terrain_id in powers and home.covers(shapes[row.terrain_id])
               for row in state.terrain_control)


def defenders_bonus(state, unit):
    return (3 if enabled(state) and state.battleplan.id == "into_the_fire" and state.phase in {"score", "end_turn"}
            and unit.side == state.round_underdog and wholly_outside(unit, land(state, season_v10.other(unit.side))) else 0)


def sliver_targets(state, side, augment=False):
    if not enabled(state) or state.battleplan.id != "bloodstained_coasts" or state.battle_round < 2:
        return ()
    if augment:
        from .battle import decision_side
        if (state.phase != "combat" or state.pending or state.fight or state.damage_plan
                or side != decision_side(state)):
            return ()
        stocked = {row.unit_id for row in state.emberstone}
        return tuple(unit.id for unit in state.units if unit.side == side and unit.on_field and real_unit(unit)
                     and unit.id in stocked and unit.id in state.charged_units)
    if (state.phase != "hero" or state.active_side != side or state.opponent_window or state.emberstone_cache_used
            or state.magic or state.backlash or state.ruling or state.aqshy_turn):
        return ()
    return tuple(unit.id for unit in state.units if unit.side == side and holds_contested(state, unit))


def warpfire(engine, state, target):
    from .damage_v12 import PendingDamage
    from .model import AttackPool
    from .squadplay import occupied_models

    shapes = terrain_shapes(state)
    active = tuple(shapes[key] for key in (*state.flaming_terrain, target))
    pools = []
    for unit in state.units:
        if not unit.on_field or not any(row[3].distance(shape) <= 6 + EPSILON
                                       for row in occupied_models(unit) for shape in active):
            continue
        amount = engine.roll_die(3)
        component = DamageComponent(amount=amount, kind="mortal", source=DamageSource(ability_id="spreading_warpfire"))
        pools.append(AttackPool(target_id=unit.id, amount=amount, mortal_rolls=(amount,), components=(component,)))
    return (PendingDamage(tuple(pools), "spreading_warpfire"),) if pools else ()


def resolve(engine, state, command):
    mark = mark_request(state)
    if mark:
        side, kind, choices = mark
        if not isinstance(command, ChooseBattleMark) or command.side != side or command.target_id not in choices:
            raise ValueError(f"{side} must choose an eligible {kind} before priority")
        return (BattleMarkChosen(mark=BattleMark(side=side, kind=kind, target_id=command.target_id)),)
    if state.twist_first:
        if not isinstance(command, ResolveAqshyTwist) or command.side != state.round_underdog:
            raise ValueError("resolve the underdog battleplan ability before starting the turn")
        plan = state.battleplan.id
        if plan == "whats_yours_is_ours" and command.target_id is None and not command.focus_modifier:
            return (AqshyTwistResolved(),)
        if command.target_id not in twist_targets(state):
            raise ValueError("ineligible battleplan target")
        if plan == "avalanche_of_ash":
            if not command.focus_modifier:
                raise ValueError("Collapsing Pass focus needs +3 or -3")
            rolls = tuple(CollapseRoll(objective_id=row.id, die=engine.roll_die(6),
                                       contenders=sum(contesting_point(state, unit, row) for unit in state.units),
                                       modifier=command.focus_modifier if row.id == command.target_id else 0)
                          for row in season_v10.live_objectives(state))
            return (AqshyTwistResolved(target_id=command.target_id, collapse_rolls=rolls),
                    *(ObjectiveRemoved(objective_id=row.objective_id) for row in rolls
                      if row.die + row.contenders + row.modifier >= 8))
        if command.focus_modifier:
            raise ValueError("focus modifier is only available for Collapsing Pass")
        follow = warpfire(engine, state, command.target_id) if plan == "warped_ruins" else ()
        return (AqshyTwistResolved(target_id=command.target_id), *follow)
    if isinstance(command, (CacheEmberstone, AugmentEmberstone)):
        augmented = isinstance(command, AugmentEmberstone)
        if command.unit_id not in sliver_targets(state, command.side, augmented):
            raise ValueError("unit cannot use this Emberstone ability now")
        return (EmberstoneAugmented(unit_id=command.unit_id, stat=command.stat) if augmented else
                EmberstoneCached(unit_id=command.unit_id),)
    if isinstance(command, COMMANDS):
        raise ValueError("Aqshy battleplan command is unavailable in this window")
    return None


def menu(state, side):
    if mark := mark_request(state):
        for target in mark[2]:
            yield f"Choose {mark[1]}: {target}", ChooseBattleMark, {"target_id": target}
    elif state.twist_first:
        plan = state.battleplan.id
        for target in twist_targets(state):
            for delta in (3, -3) if plan == "avalanche_of_ash" else (0,):
                label = {"avalanche_of_ash": "Collapsing Pass", "warped_ruins": "Spreading Warpfire",
                         "whats_yours_is_ours": "All the Rage"}[plan]
                yield f"{label}: {target} ({delta:+d})", ResolveAqshyTwist, {"target_id": target, "focus_modifier": delta}
        if plan == "whats_yours_is_ours":
            yield "Keep the existing coveted pair", ResolveAqshyTwist, {}
    else:
        for target in sliver_targets(state, side):
            yield f"Emberstone Cache: {target}", CacheEmberstone, {"unit_id": target}
        for target in sliver_targets(state, side, True):
            for stat in ("hit", "wound"):
                yield f"Emberstone-Augmented Weapons: {target} +1 {stat}", AugmentEmberstone, {"unit_id": target, "stat": stat}


def primary(state, objectives, terrain):
    side, plan = state.active_side, state.battleplan.id
    opponent = season_v10.other(side)
    held = {row.objective_id for row in objectives if row.owner == side}
    enemies = {row.objective_id for row in objectives if row.owner == opponent}
    pair = Counter(row.objective_type for row in state.battleplan.battlepack.plan.objectives if row.id in held)
    total = 0
    conditions = []

    def award(condition, amount, label):
        nonlocal total
        if condition:
            total += amount
            conditions.append(label)

    award(bool(held), 3, "hold_one")
    if plan == "whats_yours_is_ours":
        award(pair[coveted(state)] == 2, 3, "hold_coveted_pair")
    elif plan == "warped_ruins":
        award(any(pair[key] == 2 for key in PAIRS), 3, "hold_a_pair")
    else:
        award(len(held) >= 2, 3, "hold_two")
    if plan == "bloodstained_coasts" and state.battle_round >= 2:
        award(any(row.owner == opponent and row.objective_id in held for row in state.turn_ledger.starting_objectives),
              4, "capture_enemy_objective")
    else:
        award(len(held) > len(enemies), 4, "hold_more")
    if plan == "avalanche_of_ash":
        remaining = len(season_v10.live_objectives(state))
        own_terrain = {row.terrain_id for row in terrain if row.owner == side}
        away = land(state, opponent)
        shapes = terrain_shapes(state)
        award(remaining <= 1 and any(shapes[key].intersects(away) for key in own_terrain), 3, "hold_enemy_terrain")
        award(remaining == 0 and len(own_terrain) > sum(row.owner == opponent for row in terrain), 7, "hold_more_terrain")
    return PrimaryScored(side=side, vp=total, conditions=tuple(conditions))


def scoring(state, objectives, terrain):
    return (primary(state, objectives, terrain), *scored(state, objectives, terrain))


def changes(state, effect, update):
    from .primitives_v12 import modifier

    match effect:
        case BattleMarkChosen():
            request = mark_request(state)
            mark = effect.mark
            if not request or (mark.side, mark.kind) != request[:2] or mark.target_id not in request[2]:
                raise ValueError("invalid Aqshy setup mark")
            return {"battle_marks": (*state.battle_marks, mark)}
        case AqshyTwistOpened():
            if not state.round_underdog or state.twist_first or state.battleplan.id not in ROUND_TWISTS:
                raise ValueError("invalid Aqshy battleplan start-of-round window")
            return {"twist_first": effect.first_side}
        case AqshyTwistResolved():
            if not state.twist_first or (effect.target_id not in twist_targets(state)
                    and not (effect.target_id is None and state.battleplan.id == "whats_yours_is_ours")):
                raise ValueError("invalid Aqshy battleplan target")
            result = {"twist_resume": state.twist_first, "twist_first": None}
            if state.battleplan.id == "warped_ruins":
                result["flaming_terrain"] = (*state.flaming_terrain, effect.target_id)
            elif state.battleplan.id == "whats_yours_is_ours" and effect.target_id is not None:
                result["coveted_pair"] = effect.target_id
            return result
        case RoundAbilitiesChanged():
            return {"twist_resume": None}
        case RoundStarted():
            return {"coveted_pair": None}
        case TurnStarted():
            ledger = update["turn_ledger"]
            engaged = tuple(unit.id for unit in state.units if unit.on_field and real_unit(unit) and engagement(state, unit))
            return {"emberstone_cache_used": False, "twist_resume": None,
                    "turn_ledger": ledger.model_copy(update={"starting_engaged": engaged})}
        case EmberstoneCached():
            unit = state.get_unit(effect.unit_id)
            if unit.id not in sliver_targets(state, unit.side):
                raise ValueError("invalid Emberstone Cache resolution")
            count = next((row.count for row in state.emberstone if row.unit_id == unit.id), 0)
            return {"emberstone_cache_used": True, "emberstone": (
                *(row for row in state.emberstone if row.unit_id != unit.id), Emberstone(unit_id=unit.id, count=count+1))}
        case EmberstoneAugmented():
            unit = state.get_unit(effect.unit_id)
            if unit.id not in sliver_targets(state, unit.side, True):
                raise ValueError("invalid Emberstone Augmented Weapons resolution")
            remaining = tuple(row for row in state.emberstone if row.unit_id != unit.id and
                              (unit.side == state.round_underdog or state.get_unit(row.unit_id).side != unit.side))
            buff = modifier(unit.id, effect.kind, unit.side, "turn", AttackRollDelta(
                direction="outgoing", stat=effect.stat, delta=1, weapons=WeaponFilter(mode="melee")))
            return {"emberstone": remaining, "rule_modifiers": (*state.rule_modifiers, buff)}
        case PhaseChanged(phase="complete"):
            return {"glorious_victory": glorious_victory(state)}
        case PrimaryScored():
            if state.phase != "score" or effect != primary(state, state.objectives, state.terrain_control):
                raise ValueError("primary score must match the current Aqshy battleplan")
        case BattleTacticCompleted():
            if state.phase != "score" or effect not in scored(state, state.objectives, state.terrain_control):
                raise ValueError("battle tactic does not satisfy its current Aqshy tier")

    ledger = update.get("turn_ledger", state.turn_ledger)
    if ledger is None:
        return {}
    if isinstance(effect, (AttackResolved, AbilityDamage)):
        target = state.get_unit(effect.target_id)
        amount = effect.damage_allocated if isinstance(effect, AttackResolved) else effect.amount
        row = DamagePhase(unit_id=target.id, phase=state.phase)
        if amount > 0 and real_unit(target) and row not in ledger.damage_phases:
            return {"turn_ledger": ledger.model_copy(update={"damage_phases": (*ledger.damage_phases, row)})}
    if isinstance(effect, UnitDestroyed):
        unit = state.get_unit(effect.unit_id)
        if real_unit(unit):
            charged_melee = effect.cause == "attack" and any(
                row.target_id == unit.id and row.attacker_id in ledger.charged_units for row in ledger.melee_kills)
            row = TurnDeath(unit_id=unit.id, side=unit.side, hero=hero(unit),
                            charged_melee=charged_melee, started_engaged=unit.id in ledger.starting_engaged)
            return {"turn_ledger": ledger.model_copy(update={"deaths": (*ledger.deaths, row)}),
                    "emberstone": tuple(item for item in state.emberstone if item.unit_id != unit.id)}
    if isinstance(effect, UnitRelocated):
        return {"turn_ledger": ledger.model_copy(update={"setup_units": tuple(dict.fromkeys((*ledger.setup_units, effect.unit_id)))})}
    if isinstance(effect, Moved) and effect.movement_kind in {"charge", "redeploy", "power_through", "run", "retreat", "normal"}:
        return {"turn_ledger": ledger.model_copy(update={"move_units": tuple(dict.fromkeys((*ledger.move_units, effect.unit_id)))})}
    return {}
