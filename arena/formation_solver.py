from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from itertools import chain
from math import atan2, ceil, cos, degrees, dist, hypot, pi, radians, sin, sqrt

from shapely import dwithin
from shapely.geometry import LineString, Polygon

from .movement_v13 import movement_exclusions, validate_movement_end, validate_movement_path
from .formation import (
    BasePose, enters_combat, footprint, path_distance_floor, swept_footprint, terrain_elevation, turn_angle,
    validate_clearance, validate_coherency, validate_model_path, validate_occupancy,
)
from .geometry import EPSILON, board_polygons
from .model import BattleModel, FormationIntent, ModelMove, ModelPosition, Point, State, Unit
from .search_budget import check_budget, current_budget
from .squadplay import combat_enemies, occupied_models


@dataclass(frozen=True)
class FormationPlan:
    placements: tuple[ModelPosition, ...]
    routes: tuple[ModelMove, ...]
    sequential: bool = False


def center(positions: tuple[Point, ...]) -> Point:
    return (sum(point[0] for point in positions) / len(positions), sum(point[1] for point in positions) / len(positions))


class Planner:
    def __init__(self, state: State, unit: Unit, allowance: float, clearance: float, *, range_only: bool = False, ignore_engagement=()):
        check_budget()
        from .terrain_geometry import effective_board
        self.board = effective_board(state)
        self.models = {model.model_id: model for model in unit.living_models}
        self.unit = unit
        self.exclusions = movement_exclusions(state, unit)
        self.friendly = {record[0]: record[3] for record in occupied_models(unit)}
        # Passable objects remain obstacles at landing, including dynamic terrain.
        self.passable_no_stop = {record[0]: record[3] for other in state.units
                               if other.id != unit.id and (other.summons or other.terrain_profile and other.terrain_profile.pass_across)
                               for record in occupied_models(other)}
        self.occupied = {record[0]: record[3] for other in state.units if other.id != unit.id
                         for record in occupied_models(other) if not other.summons
                         and not (other.terrain_profile and other.terrain_profile.pass_across)}
        self.enemies = tuple(record for enemy in combat_enemies(state, unit) if enemy.id not in ignore_engagement for record in occupied_models(enemy))
        self.allowance = allowance
        self.clearance = clearance
        self.range_only = range_only

    def route_poses(self, model: BattleModel, move: ModelMove) -> tuple[BasePose, ...]:
        poses = [BasePose(position=model.position, angle_degrees=model.angle_degrees)]
        for point, angle in zip(move.waypoints, move.waypoint_angles or (None,) * len(move.waypoints)):
            poses.append(BasePose(position=point, angle_degrees=poses[-1].angle_degrees if angle is None else angle))
        angle = poses[-1].angle_degrees if move.angle_degrees is None else move.angle_degrees
        poses.append(BasePose(position=move.destination, angle_degrees=angle))
        return tuple(poses)

    def check_path(self, model: BattleModel, move: ModelMove, occupied: dict[str, Polygon],
                   poses: tuple[BasePose, ...] = ()) -> ModelPosition:
        check_budget()
        poses = poses or self.route_poses(model, move)
        validate_movement_path(self.exclusions, model.base, poses)
        elevation = validate_model_path(self.board, model.base, poses, self.allowance, occupied,
                                        airborne=self.unit.flies)
        if self.clearance:
            legs = ((poses[0], poses[0]), (poses[-1], poses[-1])) if self.unit.flies and not self.range_only else zip(poses, poses[1:])
            if any(enters_combat(model.base, left, right, self.enemies, self.clearance,
                                  () if self.range_only else board_polygons(self.board))
                   for left, right in legs):
                raise ValueError("normal movement enters enemy combat range")
        return ModelPosition(model_id=model.model_id, position=move.destination, elevation=elevation,
                             angle_degrees=poses[-1].angle_degrees)

    def apply_route(self, move: ModelMove, occupied: dict[str, Polygon]) -> ModelPosition:
        model = self.models[move.model_id]
        try:
            placed = self.check_path(model, move, {key: area for key, area in occupied.items() if key != move.model_id})
        except ValueError as exc:
            raise ValueError(f"{move.model_id}: {exc}") from exc
        occupied[move.model_id] = footprint(model.base, BasePose(position=placed.position, angle_degrees=placed.angle_degrees))
        return placed

    def check_landing(self, poses: dict[str, BasePose]) -> tuple[ModelPosition, ...]:
        final = {}
        placements = []
        for key, pose in poses.items():
            check_budget()
            shape = footprint(self.models[key].base, pose)
            validate_movement_end(self.exclusions, shape)
            validate_clearance(self.board, shape, {**self.occupied, **self.passable_no_stop, **final})
            final[key] = shape
            placements.append(ModelPosition(model_id=key, position=pose.position, angle_degrees=pose.angle_degrees,
                                            elevation=terrain_elevation(self.board, shape)))
        validate_coherency(final, self.unit.coherency_distance)
        return tuple(placements)

    def manual(self, moves: tuple[ModelMove, ...]) -> FormationPlan:
        ids = {move.model_id for move in moves}
        if ids != self.models.keys() or len(ids) != len(moves):
            raise ValueError("manual paths must include every living model exactly once")
        occupied = {**self.occupied, **self.friendly}
        placements = tuple(self.apply_route(move, occupied) for move in moves)
        self.check_landing({pose.model_id: BasePose(position=pose.position, angle_degrees=pose.angle_degrees)
                            for pose in placements})
        return FormationPlan(placements, moves, True)

    def detours(self, model: BattleModel, move: ModelMove, occupied: dict[str, Polygon]):
        start, finish = model.position, move.destination
        if move.waypoints or start == finish:
            return
        direct = LineString((start, finish))
        margin = model.base.semiaxes[0] + .05
        barriers = sorted((area for area in (*board_polygons(self.board), *occupied.values(), *(zone.area for zone in self.exclusions))
                           if dwithin(direct, area, margin)), key=direct.distance)
        corners = set()
        for barrier in barriers[:5]:
            left, bottom, right, top = barrier.bounds
            corners.update((x, y) for x in (left - margin, right + margin) for y in (bottom - margin, top + margin))
        options = sorted(corners, key=lambda point: (dist(start, point) + dist(point, finish), point))
        singles = [(point,) for point in options[:6]]
        pairs = sorted(((a, b) for a in options[:10] for b in options[:10] if a != b),
                       key=lambda pair: (dist(start, pair[0]) + dist(*pair) + dist(pair[1], finish), pair))
        aura_routes = []
        for zone in self.exclusions:
            if not dwithin(direct, zone.area, margin):
                continue
            left, bottom, right, top = zone.area.bounds
            edges = (((left - margin, bottom - margin), (right + margin, bottom - margin)),
                     ((left - margin, top + margin), (right + margin, top + margin)),
                     ((left - margin, bottom - margin), (left - margin, top + margin)),
                     ((right + margin, bottom - margin), (right + margin, top + margin)))
            aura_routes.extend(min((edge, edge[::-1]),
                key=lambda pair: dist(start, pair[0]) + dist(pair[1], finish)) for edge in edges)
        for route in dict.fromkeys((*singles, *aura_routes, *pairs[:6])):
            if sum(dist(a, b) for a, b in zip((start, *route), (*route, finish))) <= self.allowance + EPSILON:
                yield move.model_copy(update={"waypoints": route})

    def route_options(self, model: BattleModel, route: ModelMove, start: BasePose,
                      target: BasePose, blockers: dict[str, Polygon]):
        pivots = len(route.waypoints) < 8 and turn_angle(start, target)
        for candidate in chain((route,), self.detours(model, route, blockers)):
            yield candidate
            if pivots:
                yield candidate.model_copy(update={
                    "waypoints": (model.position, *candidate.waypoints),
                    "waypoint_angles": (target.angle_degrees, *((None,) * len(candidate.waypoints))),
                })

    def schedule(self, targets: dict[str, BasePose], waypoints: tuple[Point, ...], start: Point, *,
                 detours: bool = True) -> FormationPlan:
        pending = tuple(sorted(targets, key=lambda key: (dist(start, targets[key].position), key), reverse=True))
        visited = set()
        first_error = None
        routes = {}
        for key, target in targets.items():
            model = self.models[key]
            offset = (model.position[0] - start[0], model.position[1] - start[1])
            path = tuple((point[0] + offset[0], point[1] + offset[1]) for point in waypoints)
            routes[key] = ModelMove(model_id=key, destination=target.position, angle_degrees=target.angle_degrees,
                                    waypoints=path)

        @cache
        def trace(route: ModelMove):
            model = self.models[route.model_id]
            poses = self.route_poses(model, route)
            try:
                placement = self.check_path(model, route, self.occupied, poses)
            except ValueError as exc:
                return None, (), str(exc)
            sweeps = ((footprint(model.base, poses[-1]),) if self.unit.flies else
                      tuple(swept_footprint(model.base, a, b) for a, b in zip(poses, poses[1:])))
            return placement, sweeps, None

        if not detours:
            for route in routes.values():
                if (error := trace(route)[2]) is not None:
                    raise ValueError(error)

        def search(pending: tuple[str, ...], occupied: dict[str, Polygon]) -> FormationPlan | None:
            nonlocal first_error
            check_budget()
            if not pending:
                return FormationPlan((), (), True)
            if pending in visited or len(visited) >= 256:
                return None
            visited.add(pending)
            for key in pending:
                model = self.models[key]
                target = targets[key]
                route = routes[key]
                blockers = {item: area for item, area in occupied.items() if item != key}
                start_pose = BasePose(position=model.position, angle_degrees=model.angle_degrees)
                candidates = (self.route_options(model, route, start_pose, target, {**self.occupied, **blockers})
                              if detours else (route,))
                for candidate in candidates:
                    placement, sweeps, error = trace(candidate)
                    if error is not None:
                        first_error = first_error or error
                        continue
                    try:
                        for sweep in sweeps:
                            validate_occupancy(sweep, blockers)
                    except ValueError as exc:
                        if first_error is None:
                            first_error = str(exc)
                        continue
                    after = {**occupied, key: footprint(model.base, target)}
                    tail = search(tuple(item for item in pending if item != key), after)
                    if tail is not None:
                        return FormationPlan((placement, *tail.placements), (candidate, *tail.routes), True)
                    # Different paths to the same pose leave the same occupancies.
                    break
            return None

        if (plan := search(pending, self.friendly)) is not None:
            return plan
        raise ValueError(f"no collision-free movement order for these positions: {first_error}")

    def group_motion(self, destination: Point, waypoints: tuple[Point, ...], *, detours=False) -> FormationPlan:
        dx, dy = (end - begin for begin, end in zip(self.unit.position, destination))
        targets = {key: BasePose(position=(model.position[0] + dx, model.position[1] + dy),
                                 angle_degrees=model.angle_degrees) for key, model in self.models.items()}
        self.check_landing(targets)
        return self.schedule(targets, waypoints, self.unit.position, detours=detours)


def grid(models: tuple[BattleModel, ...], headings: tuple[float, ...], destination: Point, angle: float,
         width: int, gap: float) -> tuple[Point, ...]:
    axes = tuple((*model.base.semiaxes, angle - radians(heading)) for model, heading in zip(models, headings))
    forward = max(hypot(long * cos(delta), short * sin(delta)) for long, short, delta in axes) * 2 + gap
    cross = max(hypot(long * sin(delta), short * cos(delta)) for long, short, delta in axes) * 2 + gap
    count = len(models)
    offsets = tuple((float(i // width) * forward, (i % width - (min(width, count - i // width * width) - 1) / 2) * cross)
                    for i in range(count))
    origin = center(offsets)
    return tuple((destination[0] + (x - origin[0]) * cos(angle) - (y - origin[1]) * sin(angle),
                  destination[1] + (x - origin[0]) * sin(angle) + (y - origin[1]) * cos(angle)) for x, y in offsets)


def assign(models: tuple[BattleModel, ...], headings: tuple[float, ...], slots: tuple[Point, ...],
           allowance: float) -> dict[str, BasePose] | None:
    # Minimum-cost assignment keeps adjacent models together where possible and reduces crossed routes.
    size = len(models)
    infinity = float("inf")
    costs = []
    for model, heading in zip(models, headings):
        check_budget()
        start = BasePose(position=model.position, angle_degrees=model.angle_degrees)
        distances = [path_distance_floor(model.base, start, BasePose(position=slot, angle_degrees=heading))
                     for slot in slots]
        costs.append([distance ** 2 if distance <= allowance + EPSILON else infinity for distance in distances])
    row_prices = [0.0] * (size + 1)
    seat_prices = [0.0] * (size + 1)
    assigned = [0] * (size + 1)
    previous = [0] * (size + 1)
    for row in range(1, size + 1):
        assigned[0] = row
        seat = 0
        costs_to_seat = [infinity] * (size + 1)
        visited = [False] * (size + 1)
        while True:
            visited[seat] = True
            current = assigned[seat]
            minimum, next_seat = infinity, 0
            for candidate in range(1, size + 1):
                if visited[candidate]:
                    continue
                cost = costs[current - 1][candidate - 1] - row_prices[current] - seat_prices[candidate]
                if cost < costs_to_seat[candidate]:
                    costs_to_seat[candidate], previous[candidate] = cost, seat
                if costs_to_seat[candidate] < minimum:
                    minimum, next_seat = costs_to_seat[candidate], candidate
            if next_seat == 0:
                return None
            for candidate in range(size + 1):
                if visited[candidate]:
                    row_prices[assigned[candidate]] += minimum
                    seat_prices[candidate] -= minimum
                else:
                    costs_to_seat[candidate] -= minimum
            seat = next_seat
            if assigned[seat] == 0:
                break
        while seat:
            old_seat = previous[seat]
            assigned[seat] = assigned[old_seat]
            seat = old_seat

    return {models[row - 1].model_id: BasePose(position=slots[seat - 1], angle_degrees=headings[row - 1])
            for seat, row in enumerate(assigned[1:], start=1)}


def plan_formation(state: State, unit: Unit, destination: Point, waypoints: tuple[Point, ...], allowance: float,
                   clearance: float, intent: FormationIntent, model_paths: tuple[ModelMove, ...] = (),
                   accept: Callable[[FormationPlan], bool] | None = None, *, range_only: bool = False, ignore_engagement=()) -> FormationPlan:
    if (budget := current_budget.get()) is None:
        planner = Planner(state, unit, allowance, clearance, range_only=range_only, ignore_engagement=ignore_engagement)
    else:
        key = (id(state), unit.id, allowance, clearance, range_only, ignore_engagement)
        if key not in budget.planners:
            budget.planners[key] = Planner(state, unit, allowance, clearance, range_only=range_only, ignore_engagement=ignore_engagement)
        planner = budget.planners[key]
    if model_paths:
        if waypoints or intent != "auto":
            raise ValueError("manual model paths cannot be combined with automatic formation or group waypoints")
        actual = center(tuple(move.destination for move in model_paths))
        if dist(actual, destination) > EPSILON:
            raise ValueError("manual path destinations do not match the unit centre")
        plan = planner.manual(model_paths)
        if accept is not None and not accept(plan):
            raise ValueError("charge must finish within reach of a visible enemy model")
        return plan
    if intent in {"auto", "keep"}:
        try:
            plan = planner.group_motion(destination, waypoints, detours=bool(
                not waypoints and (planner.exclusions or (budget := current_budget.get()) is not None and budget.keep_detours)))
            if accept is None or accept(plan):
                return plan
        except ValueError:
            if intent == "keep":
                raise
        if intent == "keep":
            raise ValueError("charge must finish within reach of a visible enemy model")
    models = unit.living_models
    count = len(models)
    width = ceil(sqrt(count))
    angle = atan2(destination[1] - unit.position[1], destination[0] - unit.position[0])
    variants = {
        "auto": ((width, .13), (2, .13), (1, .13), (width + 1, .13)),
        "compact": ((width, .10), (2, .10), (width + 1, .10)),
        "spread": ((width, .42), (width + 1, .42), (2, .42), (width + 1, .27)),
        "column": ((1, .13), (2, .13)) if count >= 7 else ((1, .13),),
        "engage": ((min(count, width + 2), .13), (width, .13), (2, .13), (1, .13)),
    }.get(intent, ())
    original = tuple(model.angle_degrees for model in models)
    for bearing in dict.fromkeys((angle, angle + pi / 2, 0.0, pi / 2)):
        # Either end of the major axis can face forward. Choose the smaller pivot.
        aligned = tuple(heading + (degrees(bearing) - heading + 90) % 180 - 90
                        if model.base.length_mm != model.base.width_mm else heading
                        for model, heading in zip(models, original))
        for across, gap in dict.fromkeys((min(count, across), gap) for across, gap in variants):
            for headings in dict.fromkeys((original, aligned)):
                seats = grid(models, headings, destination, bearing, across, gap)
                targets = assign(models, headings, seats, allowance)
                if targets is None:
                    continue
                try:
                    placements = planner.check_landing(targets)
                    if accept is not None and not accept(FormationPlan(placements, ())):
                        continue
                    return planner.schedule(targets, waypoints, unit.position)
                except ValueError:
                    continue
    raise ValueError(f"no legal {intent} formation found for {unit.id} within the checked placements")
