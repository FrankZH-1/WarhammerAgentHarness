"""Aqshy season rules and the v13 battlepack snapshot."""
from hashlib import sha256
from itertools import combinations
import json
from math import dist

from shapely.geometry import Point, Polygon, box

from . import advanced_v9, rules_v13, season_v10
from .geometry import EPSILON
from .model import (
    ActivatePlaceOfPower, AllocateTerrain, AqshyTurn, AttackAllocation, AttackDeclared, AttackPool,
    AttackResolved, BattlepackConfig, Battleplan, BattleState, Board, ChoosePlaceOfPower, Counters,
    EruptionOfFury, EruptionRolled, EruptionStarted, EruptionTicket, FightThroughPain, Objective, ObjectivesResolved,
    ObjectiveRemoved, PainResolved, PainWindowOpened, PassAqshyTurn, PlaceOfPower, PlaceOfPowerChosen,
    PlaceOfPowerRolled, AqshyTurnPassed, RageExpired, RaisingTheHeat, SeasonConfig, SimmeringRage,
    TerrainAssigned, TerrainAssignment, TerrainContest, TerrainControlResolved, TerrainRegion, TurnStarted,
)
from .squadplay import occupied_models

COMMANDS = (ActivatePlaceOfPower, AllocateTerrain, ChoosePlaceOfPower, EruptionOfFury, FightThroughPain, PassAqshyTurn)
EVENTS = (AqshyTurnPassed, EruptionRolled, EruptionStarted, ObjectiveRemoved, PainResolved, PainWindowOpened,
          PlaceOfPowerChosen, PlaceOfPowerRolled, RageExpired, RaisingTheHeat, SimmeringRage,
          TerrainAssigned, TerrainControlResolved)


def enabled(state):
    return isinstance(state, BattleState) and state.rules_revision == 13 and state.battleplan.battlepack is not None


def content_digest(pack):
    payload = pack.model_dump(mode="json", exclude={"content_sha256"})
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def compile_pack(spec, attacker, *, version=1):
    pack = BattlepackConfig(plan=spec, attacker=attacker, config_version=version, content_sha256="0" * 64)
    pack = pack.model_copy(update={"content_sha256": content_digest(pack)})
    validate_pack(pack)
    return pack


def board_for(spec):
    terrain = tuple(TerrainRegion(**row.model_dump(exclude={"size", "place_of_power"})) for row in spec.terrain)
    return Board(width=60., height=44., terrain=terrain, objectives=tuple(
        Objective(id=row.id, center=row.center, marker_diameter_mm=40., contest_range_inches=3.)
        for row in spec.objectives))


def validate_pack(pack):
    if pack.content_sha256 != content_digest(pack):
        raise ValueError("Aqshy battlepack content hash mismatch")
    spec = pack.plan
    if pack.config_version == 2:
        from .aqshy_registry import MAP_IDS
        if spec.id not in MAP_IDS:
            raise ValueError("unreviewed official Aqshy battleplan")
        if spec.id == "warped_ruins" and spec.max_nearest_terrain_inches != 12.:
            raise ValueError("Warped Ruins needs the 12-inch nearest terrain limit")
    board = board_for(spec)
    table = box(0, 0, 60, 44)
    if any(not table.covers(Point(obj.center)) for obj in spec.objectives):
        raise ValueError("Aqshian objective center is outside the table")
    if len(spec.terrain) != 8 or len({row.id for row in spec.terrain}) != 8:
        raise ValueError("Aqshy needs eight unique terrain features")
    shapes = [(row, Polygon(row.vertices)) for row in spec.terrain]
    for row, shape in shapes:
        if not shape.is_valid or shape.is_empty or shape.area <= EPSILON:
            raise ValueError(f"{row.id}: invalid terrain polygon")
        if not table.covers(shape) or shape.distance(table.boundary) <= 3 + EPSILON:
            raise ValueError(f"{row.id}: terrain must be more than 3 inches from the table edge")
        if any(shape.distance(Point(point.center)) <= 3 + 40 / 50.8 + EPSILON for point in spec.objectives):
            raise ValueError(f"{row.id}: terrain must be more than 3 inches from every objective marker")
        corners = tuple(shape.minimum_rotated_rectangle.exterior.coords)
        short, long = sorted((dist(corners[0], corners[1]), dist(corners[1], corners[2])))
        if short > 7 + EPSILON or long > (7 if row.size == "small" else 12) + EPSILON:
            raise ValueError(f"{row.id}: terrain exceeds its size category")
    for (left, a), (right, b) in combinations(shapes, 2):
        if a.distance(b) <= 6 + EPSILON:
            raise ValueError(f"{left.id}, {right.id}: terrain must be more than 6 inches apart")
    if spec.max_nearest_terrain_inches is not None:
        for row, shape in shapes:
            if min(shape.distance(other) for peer, other in shapes if peer.id != row.id) > spec.max_nearest_terrain_inches + EPSILON:
                raise ValueError(f"{row.id}: nearest other terrain is out of range")
    from .deployment_v13 import DeploymentLayout
    DeploymentLayout(territories=spec.territories, deployment_zones=spec.deployment_zones).areas(board)
    return board


def settings(pack):
    spec = pack.plan
    return Battleplan(id=spec.id, initial_tie_side=pack.attacker, battlepack=pack, cp_per_round=4,
                      season=SeasonConfig(source="aqshy", name=spec.id, territories=spec.territories,
                                          deployment_zones=spec.deployment_zones, primary=(), cards=()))


def validate_initial(state):
    expected = validate_pack(state.battleplan.battlepack)
    if state.board != expected or state.battleplan != settings(state.battleplan.battlepack):
        raise ValueError("Aqshy snapshot does not match the board and battleplan")
    if state.battleplan.battlepack.config_version == 2:
        from .aqshy_official import mark_requests
        from .aqshy_registry import CARD_IDS, ENEMY_DISTANCE, select_cards
        if any(row.completed or row.card_id not in CARD_IDS for row in state.tactics):
            raise ValueError("invalid starting Aqshy battle tactics")
        selections = tuple(tuple(row.card_id for row in state.tactics if row.side == side) for side in ("red", "blue"))
        select_cards(*selections)
        for side, kind, choices in mark_requests(state.model_copy(update={"initial_control_resolved": True})):
            if not choices:
                raise ValueError(f"{side}: the selected tactics require a legal {kind} at deployment")
        zones = season_v10.polygons(state.battleplan.season, state.board)
        for unit in state.units:
            if not unit.faction_terrain and any(
                    row[3].distance(zones[season_v10.other(unit.side)]) <= ENEMY_DISTANCE + EPSILON
                    for row in occupied_models(unit)):
                raise ValueError(f"{unit.id}: deployment requires more than 9 inches from enemy territory")
    elif state.tactics:
        raise ValueError("the core Aqshy snapshot does not include official cards")
    if any((state.battle_marks, state.emberstone, state.emberstone_cache_used, state.coveted_pair,
            state.flaming_terrain, state.twist_first, state.twist_resume, state.glorious_victory)):
        raise ValueError("Aqshy replay must start before battleplan abilities and marks")
    if state.phase != "priority" or state.turn or state.fury_level is not None or state.rage_dice is not None:
        raise ValueError("Aqshy replay must start before deployment resources are assigned")
    if any((state.removed_objective_ids, state.terrain_control, state.terrain_assignments,
            state.aqshy_turn, state.pain_window, state.eruption, state.channelled_heroes,
            state.dizzy_heroes, state.eruptions_used, state.initial_control_resolved)):
        raise ValueError("Aqshy replay must start with empty season windows and control")


def terrain_reach(state, unit):
    if not enabled(state) or not season_v10.eligible(unit) or rules_v13.is_manifestation(unit):
        return ()
    from .geometry import terrain_polygons
    rows = occupied_models(unit)
    return tuple(region.id for region, shape in terrain_polygons(state.board)
                 if any(base.distance(shape) <= 3 + EPSILON for _, _, _, base in rows))


def control_candidate(state, side):
    assigned = {item.unit_id for item in state.terrain_assignments}
    for unit in state.units:
        if unit.side == side and unit.id not in assigned and len(options := terrain_reach(state, unit)) > 1:
            return unit, options
    return None


def terrain_contests(state):
    from .geometry import terrain_polygons
    shapes = {row.id: shape for row, shape in terrain_polygons(state.board)}
    claims = dict.fromkeys(shapes, Counters())
    old = {row.terrain_id: row.owner for row in state.terrain_control}
    assigned = {row.unit_id: row.terrain_id for row in state.terrain_assignments}
    for unit in state.units:
        if not (reaches := terrain_reach(state, unit)):
            continue
        key = assigned.get(unit.id, reaches[0])
        count = sum(row[3].distance(shapes[key]) <= 3 + EPSILON for row in occupied_models(unit))
        banner = any("Standard Bearer" in model.roles for model in unit.living_models)
        from .aqshy_official import defenders_bonus
        claims[key] = claims[key].change(unit.side, max(1, count * unit.control + int(banner) + defenders_bonus(state, unit)))
    return tuple(TerrainContest(terrain_id=key, control=value, owner=(
        (old.get(key) if value.red else None) if value.red == value.blue else
        "red" if value.red > value.blue else "blue")) for key, value in claims.items())


def available_heroes(state, side):
    from .geometry import terrain_polygons
    ids = {row.id for row in state.battleplan.battlepack.plan.terrain if row.place_of_power}
    shapes = tuple((row.id, shape) for row, shape in terrain_polygons(state.board) if row.id in ids)
    for unit in state.units:
        if (unit.side != side or not unit.on_field or unit.faction_terrain or rules_v13.is_manifestation(unit)
                or "HERO" not in {rules_v13.keyword(tag) for tag in unit.keywords}):
            continue
        for key, shape in shapes:
            if any(row[3].distance(shape) <= 3 + EPSILON for row in occupied_models(unit)):
                yield PlaceOfPower(unit_id=unit.id, terrain_id=key)


def power_choices(unit):
    magical = bool({"WIZARD", "PRIEST"} & {rules_v13.keyword(tag) for tag in unit.keywords})
    return ("ignite_fury", "channel_wrath" if magical else "dizzying_rage")


def magic_bonus(state, caster):
    return int(enabled(state) and caster.id in state.channelled_heroes)


def dizzy(state, caster):
    return int(enabled(state) and caster.id in state.dizzy_heroes)


def tactics_allowed(state):
    return not (state.turn % 2 == 1 and state.priority_decision
                and state.priority_decision.reason == "voluntary_seize")


def eruption_enemies(state, unit):
    # Terrain and manifestations with no Move cannot be targeted by this ability.
    from .squadplay import engaged_units
    return tuple(enemy for enemy in engaged_units(state, unit, state.battleplan.combat_range)
                 if enemy.move > 0 or not (enemy.faction_terrain or rules_v13.is_manifestation(enemy)))


def eligible_eruption(state, side):
    return (enabled(state) and state.phase == "end_turn"
            and not any((state.pending, state.power_through, state.eruption, state.damage_plan,
                         state.aqshy_turn, state.magic, state.ruling, state.backlash, state.fight))
            and advanced_v9.window_side(state) == side
            and side not in state.eruptions_used and state.rage_dice.for_side(side) > 0)


def eruption_options(state, side):
    if not eligible_eruption(state, side):
        return
    for unit in state.units:
        if unit.side != side or not unit.on_field or unit.faction_terrain or rules_v13.is_manifestation(unit):
            continue
        enemies = eruption_enemies(state, unit)
        if not enemies:
            continue
        options = advanced_v9.attack_options(state, unit, attack_mode="melee", ability_source="eruption_of_fury")
        for enemy in enemies:
            for row in options.get(enemy.id, {}).values():
                yield unit, enemy, row


def reduce_pool(state, command):
    ticket = state.pain_window
    plan = state.damage_plan
    target = state.get_unit(ticket.damage.target_id)
    if command.side != target.side or command.spend > state.rage_dice.for_side(target.side):
        raise ValueError("Fight Through the Pain needs available Rage dice and the damage owner")
    row = next(row for row in plan.groups[0].pools if row.pool_id == plan.selected_pool_id)
    return target, row


def resolve(engine, state, command):
    from .damage_v12 import allocate
    from .magic import ability_damage
    from .model import AttackSlot

    if isinstance(command, FightThroughPain) and state.pain_window:
        target, row = reduce_pool(state, command)
        ticket = state.pain_window
        dice = engine.roll_d6(command.spend)
        damage = ticket.damage
        amount = min(target.health, max(0, ticket.remaining - sum(die >= 3 for die in dice)))
        damage = capped(damage, target, amount)
        return (PainResolved(side=command.side, pool_id=row.pool_id, rolls=dice),
                *allocate(state, row, target, amount, damage))
    if state.pain_window:
        raise ValueError("resolve Fight Through the Pain before continuing damage allocation")
    if state.aqshy_turn and state.aqshy_turn.remaining and not state.damage_plan:
        window = state.aqshy_turn
        if command.side != window.remaining[0]:
            raise ValueError("wrong side for start of turn")
        if window.choice_for:
            if not isinstance(command, ChoosePlaceOfPower) or command.choice not in power_choices(state.get_unit(window.choice_for.unit_id)):
                raise ValueError("choose one available Place of Power effect")
            return (PlaceOfPowerChosen(choice=command.choice),)
        if isinstance(command, PassAqshyTurn):
            return (AqshyTurnPassed(side=command.side),)
        if not isinstance(command, ActivatePlaceOfPower) or command.hero not in tuple(available_heroes(state, command.side)):
            raise ValueError("activate or pass Place of Power before the hero phase")
        die = engine.roll_die(6)
        rolled = PlaceOfPowerRolled(hero=command.hero, die=die)
        if die != 1:
            return (rolled,)
        damage = engine.roll_die(3)
        return (rolled, *ability_damage(engine, state.get_unit(command.hero.unit_id), damage, (damage,),
                                        ability_id="activate_place_of_power"))
    if isinstance(command, EruptionOfFury):
        for actor, target, row in eruption_options(state, command.side):
            if (row.model_id, row.slot_id, target.id) != (*command.weapon.key, command.target_id):
                continue
            if command.spend > state.rage_dice.for_side(command.side):
                raise ValueError("insufficient Rage dice")
            ticket = EruptionTicket(attacker_id=actor.id, enemy_ids=tuple(enemy.id for enemy in eruption_enemies(state, actor)),
                                    weapon=command.weapon, spent=command.spend)
            allocation = AttackAllocation(model_id=row.model_id, weapon_slot_id=row.slot_id,
                                          target_id=target.id, attack_count=command.spend)
            return (EruptionStarted(ticket=ticket), AttackDeclared(attacker_id=actor.id, target_id=target.id,
                    side=actor.side, first_reaction=actor.side, allocations=(allocation,),
                    profile_penalties=(row.terrain_penalty,), attack_mode="melee", ability_source="eruption_of_fury"))
        raise ValueError("Eruption of Fury requires an eligible unit, melee weapon and engaged target")
    if isinstance(command, COMMANDS) and not isinstance(command, AllocateTerrain):
        raise ValueError("Aqshy command is unavailable in this window")
    return None


def capped(damage, target, amount):
    if isinstance(damage, AttackResolved):
        return damage.model_copy(update={"damage_allocated": amount, "target_damage_taken": target.damage_taken + amount})
    return damage.model_copy(update={"amount": amount})


def eruption_damage(engine, state, pending):
    from .damage_v12 import PendingDamage
    main = advanced_v9.roll_pools(engine, state, pending)
    pool, = main.pools
    hit_rolls = tuple(hit for row in pool.weapon_rolls for hit in row.hits)
    actor = state.get_unit(pending.attacker_id)

    def mortal(target_id, dice):
        component, = rules_v13.mortal_components(state, actor, "eruption_of_fury", sum(dice))
        return AttackPool(target_id=target_id, amount=sum(dice), mortal_rolls=dice, components=(component,))

    enemies = tuple(mortal(key, tuple(engine.roll_die(3) for _ in range(hit_rolls.count(6))))
                    for key in state.eruption.enemy_ids) if 6 in hit_rolls else ()
    # Resolve all hostile pools before opening the self-allocation pool.
    self_damage = (AttackPool(target_id=actor.id, amount=0, direct_allocation=True,
                               direct_d3_count=hit_rolls.count(1)),) if 1 in hit_rolls else ()
    return (EruptionRolled(hits=hit_rolls), main,
            *(PendingDamage(group, "eruption_of_fury") for group in (enemies, self_damage) if group))


def options(state, side):
    if state.pain_window:
        yield "Skip Fight Through the Pain", FightThroughPain, {"spend": 0}
        for spend in range(1, state.rage_dice.for_side(side) + 1):
            yield f"Fight Through the Pain ({spend} Rage)", FightThroughPain, {"spend": spend}
        return
    if state.aqshy_turn and not state.damage_plan:
        if state.aqshy_turn.choice_for:
            for choice in power_choices(state.get_unit(state.aqshy_turn.choice_for.unit_id)):
                yield choice, ChoosePlaceOfPower, {"choice": choice}
        else:
            for hero in available_heroes(state, side):
                yield f"Activate {hero.terrain_id} with {hero.unit_id}", ActivatePlaceOfPower, {"hero": hero}
            yield "Pass Place of Power", PassAqshyTurn, {}
        return
    from .model import AttackSlot
    for unit, target, row in eruption_options(state, side):
        for spend in range(1, min(3, state.rage_dice.for_side(side)) + 1):
            yield (f"{unit.id} Eruption of Fury vs {target.id} ({spend} Rage)", EruptionOfFury,
                   {"weapon": AttackSlot(model_id=row.model_id, weapon_slot_id=row.slot_id),
                    "target_id": target.id, "spend": spend})


def changes(state, effect, update):
    """Fold season events using the same persisted windows as the command path."""
    from .model import DamagePoolClosed
    window = state.aqshy_turn

    def advance_turn_window(wait_for_damage=False):
        remaining = tuple(side for side in window.remaining[1:] if any(available_heroes(state, side)))
        if remaining or wait_for_damage:
            return {"aqshy_turn": AqshyTurn(remaining=remaining)}
        return {"aqshy_turn": None, "phase": "hero"}

    match effect:
        case RaisingTheHeat():
            if state.fury_level is not None or effect.attacker != state.battleplan.battlepack.attacker:
                raise ValueError("invalid Raising the Heat")
            return {"fury_level": Counters(red=1, blue=2) if effect.attacker == "red" else Counters(red=2, blue=1),
                    "rage_dice": Counters()}
        case SimmeringRage():
            if state.phase != "priority" or effect.dice != state.fury_level or state.rage_dice != Counters():
                raise ValueError("invalid Simmering Rage")
            return {"rage_dice": effect.dice}
        case RageExpired():
            return {"rage_dice": Counters()}
        case TurnStarted():
            order = (effect.side, season_v10.other(effect.side))
            remaining = tuple(side for side in order if any(available_heroes(state, side)))
            return {"aqshy_turn": AqshyTurn(remaining=remaining) if remaining else None,
                    "phase": "start_turn" if remaining else "hero", "channelled_heroes": (),
                    "dizzy_heroes": (), "eruptions_used": (), "terrain_assignments": ()}
        case AqshyTurnPassed():
            if not window or window.choice_for or window.remaining[0] != effect.side:
                raise ValueError("invalid Place of Power pass")
            return advance_turn_window()
        case PlaceOfPowerRolled():
            if not window or window.choice_for or effect.hero not in tuple(available_heroes(state, window.remaining[0])):
                raise ValueError("invalid Place of Power roll")
            return ({"aqshy_turn": window.model_copy(update={"choice_for": effect.hero})}
                    if effect.die > 1 else advance_turn_window(wait_for_damage=True))
        case PlaceOfPowerChosen():
            if not window or not window.choice_for:
                raise ValueError("missing Place of Power choice")
            unit = state.get_unit(window.choice_for.unit_id)
            if effect.choice not in power_choices(unit):
                raise ValueError("invalid Place of Power choice")
            result = advance_turn_window()
            if effect.choice == "ignite_fury":
                result.update(rage_dice=state.rage_dice.change(unit.side, 2),
                              fury_level=state.fury_level.change(unit.side, min(2, 7-state.fury_level.for_side(unit.side))))
            else:
                result["channelled_heroes" if effect.choice == "channel_wrath" else "dizzy_heroes"] = (
                    (*(state.channelled_heroes if effect.choice == "channel_wrath" else state.dizzy_heroes), unit.id))
            return result
        case PainWindowOpened():
            if state.pain_window or not state.damage_plan or effect.pool_id != state.damage_plan.selected_pool_id:
                raise ValueError("pain window must belong to the selected pool")
            row = next(row for row in state.damage_plan.groups[0].pools if row.pool_id == effect.pool_id)
            target = state.get_unit(row.pool.target_id)
            amount = effect.damage.damage_allocated if isinstance(effect.damage, AttackResolved) else effect.damage.amount
            if (row.pool.direct_allocation or target.faction_terrain or rules_v13.is_manifestation(target)
                    or not state.rage_dice.for_side(target.side) or effect.damage.target_id != target.id
                    or amount != effect.remaining):
                raise ValueError("invalid Fight Through the Pain target or damage")
            return {"pain_window": effect}
        case PainResolved():
            if (not state.pain_window or effect.pool_id != state.pain_window.pool_id
                    or state.get_unit(state.pain_window.damage.target_id).side != effect.side
                    or len(effect.rolls) > state.rage_dice.for_side(effect.side)):
                raise ValueError("invalid Fight Through the Pain resolution")
            return {"pain_window": None, "rage_dice": state.rage_dice.change(effect.side, -len(effect.rolls)),
                    "fury_level": state.fury_level.change(effect.side, -min(len(effect.rolls), state.fury_level.for_side(effect.side)))}
        case EruptionStarted():
            side = state.get_unit(effect.ticket.attacker_id).side
            if not eligible_eruption(state, side) or effect.ticket.spent > state.rage_dice.for_side(side):
                raise ValueError("invalid Eruption of Fury")
            return {"eruption": effect.ticket, "rage_dice": state.rage_dice.change(side, -effect.ticket.spent),
                    "eruptions_used": (*state.eruptions_used, side)}
        case EruptionRolled():
            if not state.eruption or not state.pending or len(effect.hits) != state.eruption.spent:
                raise ValueError("invalid Eruption hit roll")
            enemy = season_v10.other(state.get_unit(state.eruption.attacker_id).side)
            return {"fury_level": state.fury_level.change(enemy, min(effect.hits.count(6), 7-state.fury_level.for_side(enemy)))}
        case DamagePoolClosed() if state.eruption and state.damage_plan.continuation == "eruption" and update.get("damage_plan") is None:
            return {"eruption": None}
        case DamagePoolClosed() if window and not window.remaining and update.get("damage_plan") is None:
            return {"aqshy_turn": None, "phase": "hero"}
        case TerrainAssigned():
            unit = state.get_unit(effect.assignment.unit_id)
            if effect.assignment.terrain_id not in terrain_reach(state, unit) or any(
                    row.unit_id == unit.id for row in state.terrain_assignments):
                raise ValueError("invalid terrain assignment")
            return {"terrain_assignments": (*state.terrain_assignments, effect.assignment)}
        case TerrainControlResolved():
            if effect.terrain != terrain_contests(state):
                raise ValueError("terrain resolution does not match the current footprint control")
            return {"terrain_control": effect.terrain, "terrain_assignments": ()}
        case ObjectivesResolved():
            if effect.objectives != season_v10.contests(state):
                raise ValueError("objective control does not match the live objectives")
        case ObjectiveRemoved():
            key = effect.objective_id
            if key not in {obj.id for obj in season_v10.live_objectives(state)}:
                raise ValueError("invalid or already removed objective")
            return {"removed_objective_ids": (*state.removed_objective_ids, key),
                    "objectives": tuple(row for row in state.objectives if row.objective_id != key),
                    "assignments": tuple(row for row in state.assignments if row.objective_id != key)}

    if "units" in update and any(row.owner for row in state.terrain_control):
        claimants = set()
        after = state.model_copy(update={"units": update["units"]})
        for unit in after.units:
            for key in terrain_reach(after, unit):
                claimants.add((unit.side, key))
        return {"terrain_control": tuple(row if not row.owner or (row.owner, row.terrain_id) in claimants
                                         else row.model_copy(update={"owner": None}) for row in state.terrain_control)}
    return {}
