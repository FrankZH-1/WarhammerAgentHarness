from math import dist, hypot, isclose
from functools import lru_cache

from shapely import get_coordinates, union_all
from shapely.geometry import LineString, Point as GeoPoint, Polygon, box

from .model import BaseSize, BattleState, Board, Point, State, TerrainRegion, Unit

EPSILON = 1e-9


@lru_cache(maxsize=64)
def board_polygons(board: Board) -> tuple[Polygon, ...]:
    return tuple(Polygon(obstacle.vertices) for obstacle in board.obstacles)


def inside_board(board: Board, position: Point, radius: float) -> bool:
    x, y = position
    return radius <= x <= board.width - radius and radius <= y <= board.height - radius


@lru_cache(maxsize=64)
def terrain_polygons(board: Board) -> tuple[tuple[TerrainRegion, Polygon], ...]:
    return tuple((region, Polygon(region.vertices)) for region in board.terrain)


def landing_elevation(board: Board, destination: Point, radius: float) -> float:
    if not inside_board(board, destination, radius):
        raise ValueError("destination puts the base outside the board")
    center = GeoPoint(destination)
    platforms: dict[float, list[Polygon]] = {}
    for region, polygon in terrain_polygons(board):
        if region.blocks_landing and polygon.distance(center) < radius - EPSILON:
            raise ValueError(f"destination overlaps no_stop terrain {region.id!r}")
        if region.elevation:
            platforms.setdefault(region.elevation, []).append(polygon)
    for elevation, polygons in platforms.items():
        platform = union_all(polygons)
        if platform.distance(center) < radius - EPSILON:
            if platform.covers(center) and platform.boundary.distance(center) >= radius - EPSILON:
                return elevation
            raise ValueError("base must fit entirely on one flat level")
    return 0.0


def travel_distance(board: Board, start: Point, destination: Point, waypoints: tuple[Point, ...],
                    start_elevation: float, end_elevation: float) -> float:
    points = (start, *waypoints, destination)
    return sum(dist(a, b) for a, b in zip(points, points[1:])) + vertical_travel(
        board, points, start_elevation, end_elevation,
    )


def vertical_travel(board: Board, points: tuple[Point, ...], start_elevation: float, end_elevation: float) -> float:
    features = tuple((region.elevation or region.height, polygon)
                     for region, polygon in terrain_polygons(board)
                     if region.elevation or (region.blocks_landing and region.height))
    distance = 0.0
    elevation = start_elevation
    for a, b in zip(points, points[1:]):
        if a == b:
            continue
        segment = LineString((a, b))
        boundaries = {0.0, segment.length}
        for _, polygon in features:
            intersection = segment.intersection(polygon.boundary)
            boundaries.update(segment.project(GeoPoint(x, y)) for x, y in get_coordinates(intersection))
        crossings = sorted(boundaries)
        for left, right in zip(crossings, crossings[1:]):
            if right - left <= EPSILON:
                continue
            midpoint = segment.interpolate((left + right) / 2)
            level = max((height for height, polygon in features if polygon.contains(midpoint)), default=0.0)
            distance += abs(level - elevation)
            elevation = level
    return distance + abs(end_elevation - elevation)


def validate_board(board: Board) -> None:
    for polygon in board_polygons(board):
        if not polygon.is_valid or polygon.area == 0:
            raise ValueError("each obstacle must have a valid polygon footprint")
    regions = terrain_polygons(board)
    if len({region.id for region, _ in regions}) != len(regions):
        raise ValueError("terrain IDs must be unique")
    tabletop = box(0, 0, board.width, board.height)
    for index, (region, polygon) in enumerate(regions):
        if not polygon.is_valid or polygon.area == 0 or not tabletop.covers(polygon):
            raise ValueError(f"terrain {region.id!r} needs a valid footprint on the board")
        for other, footprint in regions[:index]:
            if region.elevation and other.elevation and region.elevation != other.elevation:
                if polygon.intersection(footprint).area > EPSILON:
                    raise ValueError("different elevated platforms cannot overlap")


def validate_setup(state: State) -> None:
    if len({unit.id for unit in state.units}) != len(state.units):
        raise ValueError("unit IDs must be unique")
    if {unit.side for unit in state.units} != {"red", "blue"}:
        raise ValueError("the scenario needs both sides")
    validate_board(state.board)
    model_ids = [model.model_id for unit in state.units for model in unit.models]
    if len(set(model_ids)) != len(model_ids):
        raise ValueError("model IDs must be unique across the table")
    for unit in state.units:
        if isinstance(state, BattleState) and state.rules_revision >= 9 and unit.health_characteristic is None:
            if len({model.max_health for model in unit.models}) > 1:
                raise ValueError(f"{unit.id}: mixed models require warscroll health_characteristic")
        if unit.location != "field":
            if unit.reserve_arrival is None:
                raise ValueError("reserve unit requires an arrival rule")
            continue
        if unit.terrain_profile:
            continue
        if unit.models:
            from .formation_solver import plan_formation

            positions = plan_formation(state, unit, unit.position, (), unit.move, 0, "keep").placements
            if any(not isclose(pose.elevation, model.elevation, abs_tol=EPSILON) for pose in positions
                   for model in unit.living_models if model.model_id == pose.model_id):
                raise ValueError(f"initial model height disagrees with terrain for {unit.id}")
            continue
        elevation = validate_path(state, unit, unit.position)
        if not isclose(unit.elevation, elevation, abs_tol=EPSILON):
            raise ValueError(f"initial elevation for {unit.id!r} must be {elevation:g}")
        if len({ability.id for ability in unit.abilities}) != len(unit.abilities):
            raise ValueError(f"ability IDs must be unique within {unit.id!r}")


def validate_path(state: State, unit: Unit, destination: Point, *, waypoints: tuple[Point, ...] = (),
                  allowance: float | None = None, enemy_clearance: float = 0, range_only: bool = False, ignore_engagement=()) -> float:
    if unit.models:
        from .formation_solver import plan_formation

        positions = plan_formation(state, unit, destination, waypoints, unit.move if allowance is None else allowance,
                                   enemy_clearance, "keep", range_only=range_only, ignore_engagement=ignore_engagement).placements
        return max((position.elevation for position in positions), default=unit.elevation)
    airborne = isinstance(state, BattleState) and unit.flies
    from .terrain_geometry import effective_board, shape
    board = effective_board(state)
    elevation = landing_elevation(board, destination, unit.radius)
    if any(not inside_board(state.board, point, unit.radius) for point in waypoints):
        raise ValueError("path waypoint puts the base outside the board")
    points = (unit.position, *waypoints, destination)
    distance = (sum(dist(a, b) for a, b in zip(points, points[1:])) if airborne else
                travel_distance(state.board, unit.position, destination, waypoints, unit.elevation, elevation))
    if distance > (unit.move if allowance is None else allowance) + EPSILON:
        raise ValueError("path exceeds the movement allowance")

    path = (GeoPoint(destination) if destination == unit.position and not waypoints
            else LineString([unit.position, *waypoints, destination]))
    physical_path = GeoPoint(destination) if airborne else path
    walls = board_polygons(state.board)
    for obstacle, polygon in zip(state.board.obstacles, walls):
        if physical_path.distance(polygon) < unit.radius - EPSILON:
            raise ValueError(f"path intersects obstacle {obstacle.name!r}")
    for other in state.units:
        if other.id == unit.id or not other.on_field:
            continue
        model_path = GeoPoint(destination) if other.summons else physical_path
        if other.terrain_profile:
            if not other.terrain_profile.impassable:
                continue  # landing is already checked by the projected board
            distance = model_path.distance(shape(other)) - unit.radius
        elif other.models:
            from .squadplay import occupied_models

            distance = min(model_path.distance(item[3]) for item in occupied_models(other)) - unit.radius
        else:
            distance = model_path.distance(GeoPoint(other.position)) - unit.radius - other.radius
        if distance < -EPSILON:
            raise ValueError(f"path intersects unit {other.id!r}")
    if enemy_clearance:
        from .formation import BasePose, enters_combat
        from .squadplay import combat_enemies, occupied_models

        enemies = tuple(record for enemy in combat_enemies(state, unit) if enemy.id not in ignore_engagement for record in occupied_models(enemy))
        base = BaseSize(length_mm=unit.radius * 50.8, width_mm=unit.radius * 50.8)
        legs = ((points[0], points[0]), (destination, destination)) if airborne and not range_only else zip(points, points[1:])
        if any(enters_combat(base, BasePose(position=a), BasePose(position=b), enemies, enemy_clearance, () if range_only else walls)
               for a, b in legs):
            raise ValueError("normal movement enters enemy combat range")
    if getattr(state, "rules_revision", 0) >= 13:
        from .formation import BasePose
        from .movement_v13 import movement_exclusions, validate_movement_path

        zones = movement_exclusions(state, unit)
        if zones:
            base = BaseSize(length_mm=unit.radius * 50.8, width_mm=unit.radius * 50.8)
            validate_movement_path(zones, base, tuple(BasePose(position=point) for point in points))
    return elevation


def edge_distance(a: Unit, b: Unit) -> float:
    if a.location != "field" or b.location != "field":
        return float("inf")
    if a.models or b.models or a.terrain_profile or b.terrain_profile:
        from .squadplay import occupied_models, separation

        return min((separation(left, right) for left in occupied_models(a) for right in occupied_models(b)),
                   default=float("inf"))
    ground_gap = max(0, dist(a.position, b.position) - a.radius - b.radius)
    return hypot(ground_gap, a.elevation - b.elevation)


def has_line_of_sight(board: Board, a: Unit, b: Unit) -> bool:
    return point_visible(a.position, b.position, board_polygons(board))


def point_visible(origin: Point, target: Point, walls: tuple[Polygon, ...]) -> bool:
    ray = LineString((origin, target))
    return all(not ray.intersects(wall) for wall in walls)


def visibility_intervals(start: Point, finish: Point, target: Point, walls: tuple[Polygon, ...]):
    def cross(a: Point, b: Point) -> float:
        return a[0] * b[1] - a[1] * b[0]

    velocity = (finish[0] - start[0], finish[1] - start[1])
    offset = (start[0] - target[0], start[1] - target[1])
    breaks = {0.0, 1.0}
    path = LineString((start, finish))
    for wall in walls:
        for x, y in wall.exterior.coords:
            ray = (x - target[0], y - target[1])
            denominator = cross(ray, velocity)
            if denominator:
                fraction = -cross(ray, offset) / denominator
                if 0 < fraction < 1:
                    breaks.add(fraction)
        for x, y in get_coordinates(path.intersection(wall.boundary)):
            breaks.add(path.project(GeoPoint(x, y), normalized=True))
    boundaries = sorted(breaks)
    for left, right in zip(boundaries, boundaries[1:]):
        middle = (left + right) / 2
        center = (start[0] + velocity[0] * middle, start[1] + velocity[1] * middle)
        if point_visible(center, target, walls):
            yield left, right
