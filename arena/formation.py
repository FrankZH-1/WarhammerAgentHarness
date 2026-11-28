from collections import defaultdict
from functools import lru_cache
from math import ceil, cos, dist, hypot, pi, radians, sin
from typing import Annotated

import numpy as np
from pydantic import Field
from shapely import dwithin, union_all
from shapely.affinity import rotate, scale, translate
from shapely.geometry import Point as GeoPoint, Polygon, box
from shapely.geometry.base import BaseGeometry

from .search_budget import check_budget
from .geometry import EPSILON, board_polygons, point_visible, terrain_polygons, validate_board, vertical_travel, visibility_intervals
from .model import Board, COHERENCY_DISTANCE, COHERENCY_DOUBLE_NEIGHBOURS, Data, Height, Point
from .roster import BaseSize, Label, PreparedRoster

UNIT_CIRCLE = GeoPoint(0, 0).buffer(1, quad_segs=64)
MOVEMENT_TOLERANCE = 0.00001


class BasePose(Data):
    position: Point
    angle_degrees: float = 0


class Placement(BasePose):
    model_id: Label


class Deployment(Data):
    placements: Annotated[tuple[Placement, ...], Field(min_length=1)]
    coherency_distance: Annotated[float, Field(gt=0)] = COHERENCY_DISTANCE
    increased_neighbour_threshold: Annotated[int, Field(ge=3)] = COHERENCY_DOUBLE_NEIGHBOURS


class LandedModel(Data):
    placement: Placement
    elevation: Height


@lru_cache(maxsize=8192)
def footprint(base: BaseSize, pose: BasePose) -> Polygon:
    length, width = base.semiaxes
    shape = scale(UNIT_CIRCLE, length, width, origin=(0, 0))
    if length != width:
        shape = rotate(shape, pose.angle_degrees % 180, origin=(0, 0))
    return translate(shape, *pose.position)


def terrain_elevation(board: Board, shape: BaseGeometry) -> float:
    if not box(0, 0, board.width, board.height).covers(shape):
        raise ValueError("base extends outside the board")
    platforms = defaultdict(list)
    for region, area in terrain_polygons(board):
        if region.blocks_landing and shape.intersection(area).area > EPSILON:
            raise ValueError(f"base overlaps no_stop terrain {region.id!r}")
        if region.elevation:
            platforms[region.elevation].append(area)
    for elevation, regions in platforms.items():
        platform = union_all(regions)
        if shape.intersection(platform).area > EPSILON:
            if platform.covers(shape):
                return elevation
            raise ValueError("base must fit entirely on one flat level")
    return 0.0


def validate_clearance(board: Board, shape: BaseGeometry, occupied: dict[str, Polygon], *, airborne: bool = False) -> None:
    if not box(0, 0, board.width, board.height).covers(shape):
        raise ValueError("base extends outside the board")
    if not airborne:
        for obstacle, area in zip(board.obstacles, board_polygons(board)):
            if shape.intersects(area) and shape.intersection(area).area > EPSILON:
                raise ValueError(f"base overlaps obstacle {obstacle.name!r}")
    validate_occupancy(shape, occupied)


def validate_occupancy(shape: BaseGeometry, occupied: dict[str, Polygon]) -> None:
    for index, (model_id, area) in enumerate(occupied.items()):
        if index % 16 == 0:
            check_budget()
        if shape.intersects(area) and shape.intersection(area).area > EPSILON:
            raise ValueError(f"base overlaps model {model_id!r}")


def turn_angle(start: BasePose, finish: BasePose) -> float:
    return (finish.angle_degrees - start.angle_degrees + 180) % 360 - 180


def interpolate_pose(start: BasePose, finish: BasePose, fraction: float) -> BasePose:
    return BasePose(
        position=tuple(a + (b - a) * fraction for a, b in zip(start.position, finish.position)),
        angle_degrees=start.angle_degrees + turn_angle(start, finish) * fraction,
    )


@lru_cache(maxsize=8192)
def swept_footprint(base: BaseSize, start: BasePose, finish: BasePose) -> BaseGeometry:
    """Cover a straight translation with the shortest rotation between poses."""
    if base.length_mm == base.width_mm:
        start, finish = BasePose(position=start.position), BasePose(position=finish.position)
    angle_change = turn_angle(start, finish)
    steps = max(1, ceil(abs(angle_change) / 5))
    previous = footprint(base, start)
    margin = base.semiaxes[0] * (1 - cos(radians(angle_change / steps) / 2))
    swept = []
    for index in range(1, steps + 1):
        pose = interpolate_pose(start, finish, index / steps)
        current = footprint(base, pose)
        section = previous.union(current).convex_hull
        swept.append(section.buffer(margin) if margin else section)
        previous = current
    return union_all(swept)


def path_distance_bounds(base: BaseSize, poses: tuple[BasePose, ...], samples: int = 32) -> tuple[float, float]:
    """Enclose the maximum distance travelled by a single material point of the base."""
    a, b = base.semiaxes
    segments = tuple((left, right, radians(turn_angle(left, right))) for left, right in zip(poses, poses[1:]))
    straight = sum((dist(left.position, right.position) for left, right, angle in segments if not angle), 0.0)
    curved = tuple((left, right, angle) for left, right, angle in segments if angle)
    if not curved or all(left.position == right.position for left, right, _ in curved):
        exact = straight + a * sum(abs(angle) for _, _, angle in curved)
        return exact, exact

    phi = (2 * pi / samples) * np.arange(samples)
    x = a * np.cos(phi)
    y = b * np.sin(phi)
    lower = np.full(samples, straight)
    upper = lower.copy()
    for left, right, angle in curved:
        dx, dy = (end - start for start, end in zip(left.position, right.position))
        if not (dx or dy):
            arc = abs(angle) * np.hypot(x, y)
            lower += arc
            upper += arc
            continue
        heading = radians(left.angle_degrees % 360) + angle * np.linspace(0, 1, samples + 1)
        cosine, sine = np.cos(heading), np.sin(heading)
        # Chords bound the arc from below. Integrating the linear interpolation of
        # endpoint velocities bounds it from above by convexity, plus interpolation error.
        for offset in range(0, samples, 64):
            rows = slice(offset, offset + 64)
            px = x[rows, None] * cosine - y[rows, None] * sine
            py = x[rows, None] * sine + y[rows, None] * cosine
            lower[rows] += np.hypot(dx / samples + np.diff(px), dy / samples + np.diff(py)).sum(axis=1)
            speeds = np.hypot(dx - angle * py, dy + angle * px)
            upper[rows] += ((speeds[:, 0] + speeds[:, -1]) / 2 + speeds[:, 1:-1].sum(axis=1)) / samples
        upper += a * abs(angle) ** 3 / (12 * samples ** 2)
    # Distance is convex in the local point. Interpolate between adjacent sample
    # points and bound the gap between that chord and the ellipse.
    perimeter_error = a * (2 * pi / samples) ** 2 / 8 * sum(abs(angle) for _, _, angle in curved)
    return float(lower.max()), float(upper.max()) + perimeter_error


def path_distance_floor(base: BaseSize, start: BasePose, finish: BasePose) -> float:
    """Lower bound for assignment before the intermediate route is known."""
    a, b = base.semiaxes
    angle = radians(turn_angle(start, finish))
    dx, dy = (end - begin for begin, end in zip(start.position, finish.position))
    if not angle:
        return hypot(dx, dy)
    # Opposite points cancel translation in the velocity integral. Endpoint
    # displacement also bounds any route joining the two poses.
    heading = radians(start.angle_degrees % 360)
    cosine = cos(heading + angle) - cos(heading)
    sine = sin(heading + angle) - sin(heading)
    extremes = ((a * cosine, a * sine), (-b * sine, b * cosine))
    return max(a * abs(angle), *(hypot(dx + sign * x, dy + sign * y)
                                for x, y in extremes for sign in (-1, 1)))


def enters_combat(base: BaseSize, start: BasePose, finish: BasePose, enemies: tuple,
                  clearance: float, walls: tuple[Polygon, ...]) -> bool:
    if not enemies:
        return False
    swept = swept_footprint(base, start, finish)
    for index, (_, target, _, target_base) in enumerate(enemies):
        if index % 8 == 0:
            check_budget()
        if not dwithin(swept, target_base, clearance + EPSILON):
            continue
        if not walls:
            return True
        if start.position == finish.position:
            if point_visible(start.position, target, walls):
                return True
            continue
        # A wall's shadow boundaries partition the route into intervals with
        # constant centre-to-centre visibility. Test range only in lit intervals.
        for left, right in visibility_intervals(start.position, finish.position, target, walls):
            a, b = interpolate_pose(start, finish, left), interpolate_pose(start, finish, right)
            if dwithin(swept_footprint(base, a, b), target_base, clearance + EPSILON):
                return True
    return False


def validate_model_path(board: Board, base: BaseSize, poses: tuple[BasePose, ...],
                        allowance: float, occupied: dict[str, Polygon], *, airborne: bool = False) -> float:
    if len(poses) < 2:
        raise ValueError("a model path needs start and finish poses")
    start = terrain_elevation(board, footprint(base, poses[0]))
    finish = terrain_elevation(board, footprint(base, poses[-1]))
    remaining = allowance if airborne else allowance - vertical_travel(board, tuple(pose.position for pose in poses), start, finish)
    samples = 16
    while True:
        check_budget()
        lower, upper = path_distance_bounds(base, poses, samples)
        if lower > remaining + EPSILON:
            raise ValueError("path exceeds the movement allowance")
        if upper <= remaining + EPSILON or upper - lower <= MOVEMENT_TOLERANCE:
            break
        samples *= 2
    if airborne:
        validate_clearance(board, footprint(base, poses[-1]), occupied)
    for left, right in zip(poses, poses[1:]):
        check_budget()
        validate_clearance(board, swept_footprint(base, left, right), {} if airborne else occupied, airborne=airborne)
    return finish


def coherency_graph(shapes: dict[str, Polygon], distance: float = COHERENCY_DISTANCE) -> dict[str, set[str]]:
    neighbours: dict[str, set[str]] = {model_id: set() for model_id in shapes}
    items = tuple(shapes.items())
    for index, (model_id, shape) in enumerate(items):
        for other_id, other in items[:index]:
            if shape.distance(other) <= distance + EPSILON:
                neighbours[model_id].add(other_id)
                neighbours[other_id].add(model_id)
    return neighbours


def validate_coherency(shapes: dict[str, Polygon], distance: float = COHERENCY_DISTANCE,
                       increased_threshold: int = COHERENCY_DOUBLE_NEIGHBOURS) -> None:
    if len(shapes) <= 1:
        return
    neighbours = coherency_graph(shapes, distance)
    required = 2 if len(shapes) >= increased_threshold else 1
    for model_id, adjacent in neighbours.items():
        if len(adjacent) < required:
            raise ValueError(f"{model_id}: needs {required} neighbours within {distance:g} inches")
    connected = set()
    visit = [next(iter(neighbours))]
    while visit:
        model_id = visit.pop()
        if model_id not in connected:
            connected.add(model_id)
            visit.extend(neighbours[model_id] - connected)
    if connected != neighbours.keys():
        raise ValueError("unit models must form one connected group")


def validate_deployment(board: Board, roster: PreparedRoster, deployment: Deployment) -> tuple[LandedModel, ...]:
    validate_board(board)
    placements = {item.model_id: item for item in deployment.placements}
    if len(placements) != len(deployment.placements):
        raise ValueError("duplicate placement for a model")
    expected = {model.model_id for model in roster.models}
    if expected != placements.keys():
        missing = ", ".join(sorted(expected - placements.keys())) or "none"
        unknown = ", ".join(sorted(placements.keys() - expected)) or "none"
        raise ValueError(f"deployment model IDs do not match roster; missing: {missing}; unknown: {unknown}")
    occupied: dict[str, Polygon] = {}
    units: dict[str, dict[str, Polygon]] = defaultdict(dict)
    landed = []
    for model in roster.models:
        pose = placements[model.model_id]
        shape = footprint(model.base, pose)
        try:
            elevation = terrain_elevation(board, shape)
            validate_clearance(board, shape, occupied)
        except ValueError as exc:
            raise ValueError(f"{model.model_id}: {exc}") from exc
        occupied[model.model_id] = units[model.unit_id][model.model_id] = shape
        landed.append(LandedModel(placement=pose, elevation=elevation))
    for unit_id, shapes in units.items():
        try:
            validate_coherency(shapes, deployment.coherency_distance, deployment.increased_neighbour_threshold)
        except ValueError as exc:
            raise ValueError(f"unit {unit_id}: {exc}") from exc
    return tuple(landed)
