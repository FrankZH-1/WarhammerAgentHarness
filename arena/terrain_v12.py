"""Faction terrain placement, abilities and replacement units for revision 12."""
from math import ceil

from shapely.geometry import Point, box

from . import primitives_v12 as rules, season_v10, warscroll_v11
from .geometry import EPSILON, board_polygons, terrain_polygons
from .model import (
    CommandSpent, EndRoundAbilities, FactionTerrainDestroyed, FactionTerrainPlaced,
    ModelPosition, PhaseChanged, PlaceFactionTerrain, ReplacementCreated, RoundAbilitiesChanged,
    RoundAbilityWindow, TerrainAbilityUsed, TransitHazardRolled, TurnStarted, Unit, UnitRelocated,
    UseTunnels, UseVermintide,
)
from .squadplay import in_combat, occupied_models, update_models
from .terrain_geometry import live_terrain, shape

SPLINTERS = "splinters_of_the_vermindoom"
VERMINTIDE_ORDER = "endless_vermintide"
COMMANDS = (UseTunnels, UseVermintide, PlaceFactionTerrain, EndRoundAbilities)
EVENTS = (FactionTerrainPlaced, FactionTerrainDestroyed, RoundAbilitiesChanged, TerrainAbilityUsed,
          ReplacementCreated, TransitHazardRolled)
FROM_ANCHOR = rules.SpatialConstraint(mode="wholly_within", inches=6)
SKAVEN = rules.UnitPredicate(all_keywords=("SKAVEN",))
PORTAL = rules.UnitPredicate(all_keywords=("STORMCAST ETERNALS",), none_keywords=("MONSTER",))


def construct(profile, position, yaw, unit_id):
    return Unit(id=unit_id, side=profile.side, name=profile.name, position=position, radius=1., move=0,
                control=0, weapon=None, max_health=profile.max_health, save=profile.save, keywords=profile.keywords,
                faction_terrain=True, terrain_profile=profile, terrain_yaw=yaw)


def terrain_ability(state, feature, ability):
    profile = feature.terrain_profile
    return any(row.owner_id == profile.id for row in rules.approved(state, ability, feature.side))


def gnawhole(state, feature):
    return feature.on_field and feature.terrain_profile is not None and feature.terrain_profile.kind == "gnawhole"


def holes(state, side):
    return tuple(unit for unit in live_terrain(state) if unit.side == side and gnawhole(state, unit))


def polygons(state, exclude_id=None):
    return (*board_polygons(state.board), *(polygon for _, polygon in terrain_polygons(state.board)),
            *(shape(unit) for unit in live_terrain(state) if unit.id != exclude_id))


def validate_feature(state, candidate, *, initial):
    footprint = shape(candidate)
    if not box(0, 0, state.board.width, state.board.height).covers(footprint):
        raise ValueError("faction terrain must be wholly within the table")
    if initial and not season_v10.polygons(state.battleplan.season, state.board)[candidate.side].covers(footprint):
        raise ValueError("initial faction terrain must be wholly within its friendly territory")
    if any(footprint.distance(p) <= (3 if initial else 1) + EPSILON for p in polygons(state, candidate.id)):
        raise ValueError("faction terrain is too close to another terrain feature")
    if any(footprint.distance(Point(obj.center)) <= obj.marker_diameter_mm / 50.8 + 3 + EPSILON
           for obj in season_v10.live_objectives(state)):
        raise ValueError("faction terrain is too close to an objective marker")
    models = (row[3] for unit in state.units if not unit.terrain_profile for row in occupied_models(unit))
    if any(footprint.intersection(base).area > EPSILON for base in models):
        raise ValueError("faction terrain overlaps an existing model")
    if not initial and any(footprint.distance(base) <= 9 + EPSILON
                           for base in warscroll_v11.setup_enemies(state, candidate)):
        raise ValueError("Gnawhole must be more than 9 inches from enemy units")


def configure(state, profiles, setup):
    indexed = {profile.id: profile for profile in profiles}
    for key, vertices in setup.measured_footprints.items():
        if key not in indexed:
            raise ValueError(f"measured footprint refers to an unknown faction terrain profile: {key}")
        profile = indexed[key]
        indexed[key] = type(profile).model_validate(
            profile.model_dump() | {"footprint": vertices, "footprint_source": "measured"})
    state = state.model_copy(update={"terrain_profiles": tuple(indexed.values()), "army_traits": setup.army_traits})
    for placement in setup.placements:
        if placement.profile_id not in indexed:
            raise ValueError(f"unknown initial faction terrain profile: {placement.profile_id}")
        candidate = construct(indexed[placement.profile_id], placement.position, placement.yaw, placement.profile_id)
        if any(unit.id == candidate.id for unit in state.units):
            raise ValueError("faction terrain profile already deployed")
        validate_feature(state, candidate, initial=True)
        state = state.model_copy(update={"units": (*state.units, candidate)})
    return state


def validate_initial(state):
    ids = {profile.id: profile for profile in state.terrain_profiles}
    if len(ids) != len(state.terrain_profiles):
        raise ValueError("duplicate faction terrain profile")
    for side in ("red", "blue"):
        initial = tuple(unit for unit in live_terrain(state) if unit.side == side)
        if sum(gnawhole(state, unit) for unit in initial) > 1:
            raise ValueError("only one initial Gnawhole may be deployed per army")
        for unit in initial:
            if ids.get(unit.terrain_profile.id) != unit.terrain_profile or unit.side != unit.terrain_profile.side:
                raise ValueError("faction terrain instance does not match its profile")
            validate_feature(state, unit, initial=True)
    sides = {grant.side for grant in state.army_traits}
    if len(sides) != len(state.army_traits):
        raise ValueError("duplicate army trait grant")
    for side in sides:
        if not approved_trait_profile(state, side):
            raise ValueError("Splinters needs a Skaven army and its reviewed Gnawhole ability pack")


def approved_trait_profile(state, side):
    from .primitives_v12 import keyword
    profile = next((row for row in state.terrain_profiles if row.side == side and row.kind == "gnawhole"), None)
    roster = (unit for unit in state.units if unit.side == side and not unit.faction_terrain and not unit.summons)
    if profile is None or not any("SKAVEN" in {keyword(tag) for tag in unit.keywords} for unit in roster):
        return None
    abilities = {row.id for row in rules.approved(state, side=side) if row.owner_id == profile.id}
    return profile if {rules.VOLATILE, rules.TUNNELS, rules.VERMINTIDE} <= abilities else None


def phase_key(ability, feature):
    return f"{ability}:{feature.id}"


def source(state, side, key):
    unit = state.get_unit(key)
    if unit.side != side or not unit.on_field or unit.terrain_profile is None:
        raise ValueError("ability needs a living friendly faction terrain source")
    return unit


def tunnel_target(state, feature, target):
    predicate = SKAVEN if feature.terrain_profile.kind == "gnawhole" else PORTAL
    return (target.side == feature.side and predicate.matches(state, target)
            and not in_combat(state, target, state.battleplan.combat_range)
            and FROM_ANCHOR.matches(state, (feature,), target))


def landed(unit, positions):
    if not unit.models:
        return unit.model_copy(update={"position": positions[0].position, "elevation": positions[0].elevation})
    poses = {pose.model_id: pose.model_dump() for pose in positions}
    return update_models(unit, tuple(model.model_copy(update=poses[model.model_id])
                                     if model.health else model for model in unit.models))


def placement(state, unit, positions, gap, anchor):
    positions = warscroll_v11.setup_positions(state, unit, positions, gap=gap)
    if anchor and not FROM_ANCHOR.matches(state, (anchor,), landed(unit, positions)):
        raise ValueError("all models must be wholly within 6 inches of the destination terrain")
    return positions


def tunnels(state, command):
    feature = source(state, command.side, command.source_terrain_id)
    portal = feature.terrain_profile.kind == "synthetic_portal"
    target = state.get_unit(command.target_unit_id)
    if (state.phase != "move" or state.active_side != command.side or state.opponent_window
            or phase_key(rules.TUNNELS, feature) in state.terrain_phase_uses
            or not (portal or terrain_ability(state, feature, rules.TUNNELS)) or not tunnel_target(state, feature, target)):
        raise ValueError("Tunnels needs an eligible unit wholly within 6 inches of an unused source")
    destination = source(state, command.side, command.dest_terrain_id) if command.dest_terrain_id else None
    if (portal and destination is not None or not portal and (
            destination is None or destination.id == feature.id or not gnawhole(state, destination))):
        raise ValueError("Tunnels requires a different friendly Gnawhole")
    poses = placement(state, target, command.positions, 9., destination)
    return (TerrainAbilityUsed(ability_id=rules.TUNNELS, source_id=feature.id, target_id=target.id),
            UnitRelocated(unit_id=target.id, positions=poses))


def replaceable(unit):
    return (not unit.faction_terrain and not unit.summons and not unit.is_replacement
            and bool(unit.models) and {"SKAVEN", "INFANTRY"} <= set(unit.keywords) and "HERO" not in unit.keywords)


def replacement_id(original_id):
    return f"{original_id}:replacement"


def replacement_model_id(original_id, index):
    return f"{replacement_id(original_id)}/{index}"


def selected_models(original, ids):
    models = {model.model_id: model for model in original.models}
    if len(ids) != ceil(len(models)/2) or len(set(ids)) != len(ids) or not set(ids) <= models.keys():
        raise ValueError("select exactly half the original model roster, rounded up")
    return tuple(model for model in original.models if model.model_id in ids)


def replacement(original, models):
    fresh = tuple(model.model_copy(update={"model_id": replacement_model_id(original.id, index), "damage_taken": 0})
                  for index, model in enumerate(models, 1))
    return update_models(original.model_copy(update={
        "id": replacement_id(original.id), "max_health": sum(m.max_health for m in fresh), "location": "field",
        "reserve_arrival": None, "garrison_terrain_id": None, "is_replacement": True, "replacement_of": original.id,
    }), fresh)


def vermintide_available(state, feature):
    return (state.phase == "end_turn" and state.active_side == feature.side and gnawhole(state, feature)
            and feature.side not in state.closed_ability_windows and terrain_ability(state, feature, rules.VERMINTIDE)
            and state.cp.for_side(feature.side) >= 1 and (feature.side, rules.VERMINTIDE, None) not in state.rule_uses
            and not any(spent.unit_id == feature.id or spent.side == feature.side and spent.order == VERMINTIDE_ORDER
                        for spent in state.phase_commands))


def destroyed_original(state, unit, side):
    return (unit.side == side and not unit.health and replaceable(unit) and unit.id not in state.replaced_units
            and any(entry.unit_id == unit.id for entry in state.destruction_history))


def vermintide(state, command):
    feature = source(state, command.side, command.source_terrain_id)
    dest = source(state, command.side, command.dest_terrain_id)
    original = state.get_unit(command.target_unit_id)
    if not vermintide_available(state, feature) or not gnawhole(state, dest) or not destroyed_original(state, original, command.side):
        raise ValueError("Vermintide needs an available command and an unreplaced destroyed unit")
    models = selected_models(original, command.selected_model_ids)
    unit = replacement(original, models)
    keys = {old.model_id: new.model_id for old, new in zip(models, unit.models, strict=True)}
    if {pose.model_id for pose in command.positions} != keys.keys() or len(command.positions) != len(keys):
        raise ValueError("placements must name every selected original model exactly once")
    poses = tuple(pose.model_copy(update={"model_id": keys[pose.model_id]}) for pose in command.positions)
    unit = landed(unit, placement(state, unit, poses, 3., dest))
    if unit.id in {row.id for row in state.units}:
        raise ValueError("replacement unit ID is already present")
    return (CommandSpent(order=VERMINTIDE_ORDER, unit_id=feature.id, side=feature.side, cost=1),
            TerrainAbilityUsed(ability_id=rules.VERMINTIDE, source_id=feature.id, target_id=original.id),
            ReplacementCreated(unit=unit, original_id=original.id, selected_model_ids=tuple(keys)))


def can_place(state, side):
    return (len(holes(state, side)) < 3 and any(grant.side == side for grant in state.army_traits)
            and approved_trait_profile(state, side) is not None)


def start_round(state, first_side):
    order = tuple(side for side in (first_side, season_v10.other(first_side)) if can_place(state, side))
    return (RoundAbilitiesChanged(window=RoundAbilityWindow(first_side=first_side, remaining=order)),) if order else (
        TurnStarted(side=first_side),)


def advance_round(state, after=None):
    window = state.round_abilities
    next_state = after or state
    remaining = tuple(side for side in window.remaining[1:] if can_place(next_state, side))
    if remaining:
        return (RoundAbilitiesChanged(window=window.model_copy(update={"remaining": remaining})),)
    return (RoundAbilitiesChanged(window=None), TurnStarted(side=window.first_side))


def new_hole(state, side, position, yaw):
    if not can_place(state, side):
        raise ValueError("this army cannot set up a Gnawhole this round")
    profile = approved_trait_profile(state, side)
    unit_id = f"{profile.id}:round-{state.battle_round}"
    if any(row.id == unit_id for row in state.units):
        raise ValueError("this army already used Splinters this round")
    unit = construct(profile, position, yaw, unit_id)
    validate_feature(state, unit, initial=False)
    return unit


def resolve(state, command):
    if state.round_abilities:
        if command.side != state.round_abilities.remaining[0]:
            raise ValueError("wrong side for the start of round window")
        if isinstance(command, PlaceFactionTerrain):
            unit = new_hole(state, command.side, command.position, command.yaw)
            return (FactionTerrainPlaced(unit=unit), *advance_round(state))
        if isinstance(command, EndRoundAbilities):
            return advance_round(state)
        raise ValueError("finish start of round abilities first")
    if isinstance(command, UseTunnels):
        return tunnels(state, command)
    if isinstance(command, UseVermintide):
        return vermintide(state, command)
    raise ValueError("this terrain command is outside its window")


def changes(state, effect):
    if isinstance(effect, RoundAbilitiesChanged):
        return {"round_abilities": effect.window}
    if isinstance(effect, FactionTerrainPlaced):
        unit = effect.unit
        if (not unit.terrain_profile or unit.terrain_profile not in state.terrain_profiles
                or unit.id in {row.id for row in state.units}):
            raise ValueError("terrain placement event needs a unique instance of an existing profile")
        return {"units": (*state.units, unit)}
    if isinstance(effect, FactionTerrainDestroyed):
        feature = state.get_unit(effect.unit_id)
        if not feature.faction_terrain or feature.health or effect.source_seq != state.version:
            raise ValueError("terrain destruction must follow damage to its last health point")
        return {}
    if isinstance(effect, TerrainAbilityUsed):
        if effect.ability_id == rules.VERMINTIDE:
            return {"rule_uses": (*state.rule_uses, (state.get_unit(effect.source_id).side, rules.VERMINTIDE, None))}
        return {"terrain_phase_uses": (*state.terrain_phase_uses, phase_key(effect.ability_id, state.get_unit(effect.source_id)))}
    if isinstance(effect, ReplacementCreated):
        unit = effect.unit
        if (unit.replacement_of != effect.original_id or not unit.is_replacement
                or effect.original_id in state.replaced_units or unit.id in {row.id for row in state.units}):
            raise ValueError("replacement event has an invalid lineage or duplicate identity")
        ledger = state.turn_ledger
        return {"units": (*state.units, effect.unit), "replaced_units": (*state.replaced_units, effect.original_id),
                "set_up_this_turn": (*state.set_up_this_turn, effect.unit.id),
                **({"turn_ledger": ledger.model_copy(update={"setup_units": (*ledger.setup_units, effect.unit.id)})} if ledger else {})}
    if isinstance(effect, (TurnStarted, PhaseChanged)):
        return {"terrain_phase_uses": ()}
    return {}


def translated(unit, center):
    models = unit.living_models
    if not models:
        return (ModelPosition(model_id=unit.id, position=center),)
    return tuple(ModelPosition(model_id=row.model_id, angle_degrees=row.angle_degrees,
                position=tuple(center[i] + row.position[i] - unit.position[i] for i in (0, 1))) for row in models)


def placement_centers(state, anchor):
    if anchor:
        for dx, dy in ((4,0), (-4,0), (0,4), (0,-4), (5,3), (-5,-3), (6,0), (-6,0),
                       (0,6), (0,-6), (-5,3), (5,-3), (4,3), (-4,-3)):
            yield anchor.position[0]+dx, anchor.position[1]+dy
    else:
        yield from ((float(x), float(y)) for y in range(4, int(state.board.height)-2, 4)
                    for x in range(4, int(state.board.width)-2, 4))


def options(state, side, *, budget=3):
    """Small witnessed menu. The terminal may submit arbitrary legal positions."""
    if state.round_abilities:
        for x, y in placement_centers(state, None):
            try:
                new_hole(state, side, (x, y), 0.)
            except ValueError:
                continue
            yield "布设啮洞", PlaceFactionTerrain, {"position": (x, y), "rule_key": SPLINTERS}
            budget -= 1
            if not budget:
                break
        yield "结束轮初能力", EndRoundAbilities, {}
        return
    if state.active_side != side or state.phase not in {"move", "end_turn"} or state.opponent_window:
        return
    for feature in live_terrain(state):
        if feature.side != side:
            continue
        if state.phase == "move":
            portal = feature.terrain_profile.kind == "synthetic_portal"
            if phase_key(rules.TUNNELS, feature) in state.terrain_phase_uses or not (
                portal or gnawhole(state, feature) and terrain_ability(state, feature, rules.TUNNELS)
            ):
                continue
            anchors = (None,) if portal else tuple(row for row in holes(state, side) if row.id != feature.id)
            for unit in state.units:
                if not tunnel_target(state, feature, unit):
                    continue
                for anchor in anchors:
                    for point in placement_centers(state, anchor):
                        positions = translated(unit, point)
                        try:
                            placement(state, unit, positions, 9., anchor)
                        except ValueError:
                            continue
                        yield f"穿越现实的地道：{unit.id}", UseTunnels, {
                            "source_terrain_id": feature.id, "target_unit_id": unit.id,
                            "dest_terrain_id": anchor.id if anchor else None, "positions": positions}
                        budget -= 1
                        if not budget:
                            return
                        break
        elif vermintide_available(state, feature):
            for original in state.units:
                if not destroyed_original(state, original, side):
                    continue
                models = preferred_models(original)
                fresh = replacement(original, models)
                keys = {new.model_id: old.model_id for old, new in zip(models, fresh.models, strict=True)}
                for anchor in holes(state, side):
                    for point in placement_centers(state, anchor):
                        positions = translated(fresh, point)
                        try:
                            placement(state, fresh, positions, 3., anchor)
                        except ValueError:
                            continue
                        yield f"无尽鼠潮：{original.id}", UseVermintide, {
                            "source_terrain_id": feature.id, "target_unit_id": original.id,
                            "dest_terrain_id": anchor.id, "selected_model_ids": tuple(keys.values()),
                            "positions": tuple(pose.model_copy(update={"model_id": keys[pose.model_id]}) for pose in positions)}
                        budget -= 1
                        if not budget:
                            return
                        break


def preferred_models(original):
    selected = sorted(original.models, key=lambda model: (
        "Champion" not in model.roles, "Standard Bearer" not in model.roles, "Musician" not in model.roles,
        model.model_id))[:ceil(len(original.models)/2)]
    return selected_models(original, tuple(model.model_id for model in selected))
