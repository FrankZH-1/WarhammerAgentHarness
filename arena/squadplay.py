from functools import lru_cache
from math import ceil, floor, hypot, sqrt

from shapely.geometry import Point as GeoPoint

from .formation import BasePose, Deployment, footprint, terrain_elevation, validate_clearance, validate_coherency, validate_deployment
from .geometry import EPSILON, board_polygons, point_visible
from .model import BattleModel, BattleState, Board, COHERENCY_DISTANCE, ModelDamage, ModelWeapon, State, Unit
from .new_recruit import ImportedRoster
from .obscuring import blocks_visibility, obscured
from .search_budget import check_budget


@lru_cache(maxsize=512)
def occupied_models(unit: Unit):
    if not unit.on_field:
        return ()
    if unit.terrain_profile:
        from .terrain_geometry import shape
        return ((unit.id, unit.position, unit.elevation, shape(unit)),)
    if unit.models:
        return tuple((m.model_id, m.position, m.elevation, footprint(m.base, BasePose(
            position=m.position, angle_degrees=m.angle_degrees))) for m in unit.living_models)
    return ((unit.id, unit.position, unit.elevation, GeoPoint(unit.position).buffer(unit.radius, quad_segs=64)),) if unit.health else ()


def separation(left, right) -> float:
    return hypot(left[3].distance(right[3]), left[2] - right[2])


def visible(left, right, obstacles) -> bool:
    return point_visible(left[1], right[1], obstacles)


def combat_enemies(state: State, unit: Unit) -> tuple[Unit, ...]:
    return tuple(other for other in state.units if other.side != unit.side and other.on_field
                 and (state.phase == "combat" or not other.static_manifestation)
                 and (not isinstance(state, BattleState) or state.rules_revision < 9 or state.phase == "combat"
                      or not other.faction_terrain or other.move > 0))


def engaged_units(state: State, unit: Unit, combat_range: float, *, nearby=None) -> tuple[Unit, ...]:
    if unit.static_manifestation and state.phase != "combat":
        return ()
    walls = board_polygons(state.board)
    def rows(current):
        if isinstance(state, BattleState) and state.rules_revision >= 12 and current.garrison_terrain_id:
            from .attack_v8 import targeting_rows
            return targeting_rows(state, current)
        return occupied_models(current)

    models = rows(unit)
    limit = combat_range - EPSILON if isinstance(state, BattleState) and state.rules_revision >= 8 else combat_range + EPSILON
    def near(enemy):
        for right in rows(enemy):
            check_budget()
            if any(left[3].distance(right[3]) <= limit and visible(left, right, walls) for left in models):
                return True
        return False

    return tuple(enemy for enemy in combat_enemies(state, unit) if (nearby is None or enemy.id in nearby) and near(enemy))


def in_combat(state: State, unit: Unit, combat_range: float) -> bool:
    return bool(engaged_units(state, unit, combat_range))


def effective_weapon_range(state: State, unit: Unit, slot: ModelWeapon) -> float:
    if isinstance(state, BattleState) and state.rules_revision >= 12:
        from .primitives_v12 import stat_delta
        base_range = slot.weapon.range
        if slot.mode == "ranged" and obscured(state, unit):
            base_range = floor(base_range / 2)
        return max(1., base_range + stat_delta(state, unit, slot, "range"))
    if (isinstance(state, BattleState) and state.rules_revision >= 10 and unit.id in state.sniper_units
            and slot.mode == "ranged" and slot.name.casefold() in {"warplock jezzail", "warplock jezzails"}):
        return slot.weapon.range + 6
    return slot.weapon.range


def in_range_weapons(state: State, attacker: Unit, target: Unit, combat_range: float, *,
                     sources=None, enemies=None, obstacles=None, attack_mode=None) -> tuple[tuple[str, ModelWeapon], ...]:
    enemies = occupied_models(target) if enemies is None else enemies
    obstacles = board_polygons(state.board) if obstacles is None else obstacles
    melee = attack_mode == "melee" if attack_mode is not None else state.phase == "combat"
    mode = "melee" if melee else "ranged"
    by_id = {record[0]: record for record in (occupied_models(attacker) if sources is None else sources)}
    if not melee and blocks_visibility(state, attacker, target, by_id.values(), enemies):
        return ()
    if attacker.models:
        loadouts = ((m.model_id, m.weapons) for m in attacker.living_models)
    else:
        legacy = attacker.melee if melee else attacker.weapon
        loadouts = ((attacker.id, (ModelWeapon(name="Weapon", mode=mode, weapon=legacy),)),) if legacy else ()
    weapons = []
    for model_id, slots in loadouts:
        check_budget()
        for slot in slots:
            if slot.mode != mode:
                continue
            reach = min(slot.weapon.range, combat_range) if melee else effective_weapon_range(state, attacker, slot)
            if melee and isinstance(state, BattleState) and state.rules_revision >= 8:
                reach = combat_range - 2 * EPSILON
            source = by_id[model_id]
            if any((source[3].distance(enemy[3]) if melee else separation(source, enemy)) <= reach + EPSILON
                   and visible(source, enemy, obstacles) for enemy in enemies):
                weapons.append((model_id, slot))
    return tuple(weapons)


def update_models(unit: Unit, models: tuple[BattleModel, ...]) -> Unit:
    living = tuple(model for model in models if model.health)
    center = tuple(sum(model.position[axis] for model in living) / len(living) for axis in (0, 1)) if living else unit.position
    return unit.model_copy(update={"models": models, "position": center, "elevation": max(
        (model.elevation for model in living), default=unit.elevation),
        "damage_taken": sum(model.damage_taken for model in models)})


def allocate_damage(unit: Unit, value: int) -> tuple[tuple[ModelDamage, ...], tuple[str, ...]]:
    shapes = {record[0]: record[3] for record in occupied_models(unit)}
    remaining = sorted(unit.living_models, key=lambda m: (not m.damage_taken, bool(m.roles), m.model_id))
    damaged, removed = [], []
    while value and remaining:
        model = remaining[0]
        if not model.damage_taken:
            for candidate in remaining:
                try:
                    validate_coherency({key: shape for key, shape in shapes.items() if key != candidate.model_id},
                                       unit.coherency_distance)
                except ValueError:
                    continue
                model = candidate
                break
        applied = min(model.health, value)
        value -= applied
        damaged.append(ModelDamage(model_id=model.model_id, damage_taken=model.damage_taken + applied))
        remaining.remove(model)
        if applied == model.health:
            removed.append(model.model_id)
            del shapes[model.model_id]
    return tuple(damaged), tuple(removed)


def deployment_grid(board: Board, records, side, occupied: dict, start_depth: float, zone=None):
    columns = ceil(sqrt(len(records)))
    dx = max(model.base.semiaxes[0] * 2 for model in records) + 0.18
    dy = max(model.base.semiaxes[1] * 2 for model in records) + 0.18
    if zone is None:
        anchors = ((column if side == "red" else board.width - column, row)
                   for row in range(3, int(board.height) - 1)
                   for column in range(3, int(min(start_depth, board.width / 3)) + 1))
    else:
        min_x, min_y, max_x, max_y = zone.bounds
        if side == "blue":
            min_x, min_y, max_x, max_y = board.width - max_x, board.height - max_y, board.width - min_x, board.height - min_y
        anchors = ((x, y) for y in range(ceil(min_y), int(max_y) + 1) for x in range(ceil(min_x), int(max_x) + 1))
    for x, y in anchors:
        coords = ((x + (index % columns) * dx, y + (index // columns) * dy) for index in range(len(records)))
        poses = tuple(BasePose(position=(board.width - a, board.height - b) if zone is not None and side == "blue"
                               else (a, b)) for a, b in coords)
        if zone is None and any((pose.position[0] > start_depth if side == "red" else pose.position[0] < board.width - start_depth)
                                for pose in poses):
            continue
        shapes = {record.model_id: footprint(record.base, pose) for record, pose in zip(records, poses)}
        try:
            for shape in shapes.values():
                if zone is not None and not zone.covers(shape):
                    raise ValueError("base leaves the deployment zone")
                validate_clearance(board, shape, occupied)
            heights = tuple(terrain_elevation(board, shape) for shape in shapes.values())
            validate_coherency(shapes)
        except ValueError:
            continue
        return poses, heights, shapes
    raise ValueError(f"cannot deploy {records[0].unit_name}; check board size and terrain")


def deploy_roster(board: Board, imported: ImportedRoster, occupied: dict, *, start_depth: float = 15,
                  deployment: Deployment | None = None, reserve_rules=None, zone=None) -> tuple[Unit, ...]:
    side = imported.prepared.side
    output = []
    reserve_rules = reserve_rules or {}
    field_roster = imported.prepared.model_copy(update={"models": tuple(
        row for row in imported.prepared.models if f"{side}:{row.unit_id}" not in reserve_rules)})
    manual = {item.placement.model_id: item for item in validate_deployment(board, field_roster, deployment)} if deployment else {}
    for source_id, profile in imported.profiles.items():
        records = [model for model in imported.prepared.models if model.unit_id == source_id]
        unit_key = f"{side}:{source_id}"
        reserve = reserve_rules.get(unit_key)
        if reserve is not None:
            candidates = tuple(BasePose(position=(0., 0.)) for _ in records)
            heights = (0.,) * len(records)
            shapes = {}
        elif manual:
            entries = tuple(manual[record.model_id] for record in records)
            candidates = tuple(entry.placement for entry in entries)
            heights = tuple(entry.elevation for entry in entries)
            shapes = {record.model_id: footprint(record.base, pose) for record, pose in zip(records, candidates)}
            for key, shape in shapes.items():
                try:
                    if zone is not None and not zone.covers(shape):
                        raise ValueError("base leaves the deployment zone")
                    validate_clearance(board, shape, occupied)
                except ValueError as exc:
                    raise ValueError(f"{key}: {exc}") from exc
        else:
            candidates, heights, shapes = deployment_grid(board, records, side, occupied, start_depth, zone)
        models = tuple(BattleModel(model_id=record.model_id, position=pose.position, elevation=height,
                                   angle_degrees=pose.angle_degrees,
                                   base=record.base, max_health=profile.health, roles=record.roles,
                                   weapons=profile.group_weapons[record.group_id])
                       for record, pose, height in zip(records, candidates, heights))
        unit = Unit(id=unit_key, name=records[0].unit_name, side=side, position=candidates[0].position,
                    radius=max(model.base.semiaxes[0] for model in models), move=profile.move,
                    max_health=profile.health * len(models), control=profile.control, save=profile.save,
                    weapon=None, models=models, keywords=profile.keywords, ward=profile.ward,
                    health_characteristic=profile.health if reserve is not None else None,
                    location="reserve" if reserve is not None else "field", reserve_arrival=reserve,
                    coherency_distance=deployment.coherency_distance if deployment else COHERENCY_DISTANCE)
        output.append(update_models(unit, models))
        occupied.update(shapes)
    return tuple(output)
