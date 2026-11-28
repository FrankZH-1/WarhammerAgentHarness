"""Bounded deployment planning and shared validation in world coordinates."""

from collections import defaultdict
from dataclasses import dataclass
from math import ceil, floor, isfinite, sqrt
from time import monotonic
from typing import Literal

from shapely.affinity import translate
from shapely.geometry import MultiPolygon, Polygon, box

from .formation import BasePose, Deployment, Placement, footprint, terrain_elevation, validate_coherency, validate_clearance
from .geometry import EPSILON, board_polygons, terrain_polygons, validate_board
from .model import Data, DeploymentZone, TerrainSetup, Territory
from .season_v10 import polygon

GAP = .13


class DeploymentLayout(Data):
    territories: tuple[Territory, Territory]
    deployment_zones: tuple[DeploymentZone, DeploymentZone]
    terrain_setup: TerrainSetup = TerrainSetup()

    def areas(self, board):
        table = box(0, 0, board.width, board.height)
        land = {zone.side: polygon(zone) for zone in self.territories}
        zones = {zone.side: polygon(zone) for zone in self.deployment_zones}
        if any(areas.keys() != {"red", "blue"} for areas in (land, zones)):
            raise ValueError("territories and deployment zones need one entry for each side")
        for side in ("red", "blue"):
            for area in (land[side], zones[side]):
                if not area.is_valid or not area.area or not table.covers(area):
                    raise ValueError(f"{side}: invalid battlefield polygon")
            if not land[side].covers(zones[side]):
                raise ValueError(f"{side}: deployment zone extends outside its territory")
        if land["red"].intersection(land["blue"]).area > EPSILON:
            raise ValueError("opposing territories overlap")
        return land, zones


@dataclass(frozen=True)
class DeploymentResult:
    status: Literal["ok", "invalid", "timeout"]
    deployment: Deployment | None
    elapsed_ms: float
    attempts: int
    detail: str = ""


def validate_armies(board, armies, zones, deployment, fixed=None, *, enemy_territories=None):
    """Validate both automatic and manually supplied poses against the same rules."""
    validate_board(board)
    by_id = {pose.model_id: pose for pose in deployment.placements}
    expected = [model.model_id for army in armies for model in army.models]
    if len(by_id) != len(deployment.placements) or len(set(expected)) != len(expected):
        raise ValueError("duplicate deployment model ID")
    if set(expected) != by_id.keys():
        raise ValueError(f"deployment IDs differ, missing {sorted(set(expected) - by_id.keys())}, "
                         f"unknown {sorted(by_id.keys() - set(expected))}")
    defaults = Deployment(placements=(deployment.placements[0],))
    if (deployment.coherency_distance, deployment.increased_neighbour_threshold) != (
            defaults.coherency_distance, defaults.increased_neighbour_threshold):
        raise ValueError("v13 deployment must use core-rule coherency thresholds")
    occupied = dict(fixed or {})
    heights = {}
    models = {model.model_id: (army.side, model) for army in armies for model in army.models}
    units = defaultdict(dict)
    legal_areas = {side: area.buffer(EPSILON) for side, area in (enemy_territories or zones).items()}
    for pose in deployment.placements:
        side, model = models[pose.model_id]
        shape = footprint(model.base, pose)
        try:
            if enemy_territories is not None:
                opponent = "blue" if side == "red" else "red"
                if shape.distance(enemy_territories[opponent]) <= 9 + EPSILON:
                    raise ValueError("base must be more than 9 inches from enemy territory")
            if not legal_areas[side].covers(shape):
                raise ValueError("base leaves its deployment zone")
            validate_clearance(board, shape, occupied)
            heights[model.model_id] = terrain_elevation(board, shape)
        except ValueError as exc:
            raise ValueError(f"{model.model_id}: {exc}") from exc
        occupied[model.model_id] = units[side, model.unit_id][model.model_id] = shape
    for (side, unit_id), shapes in units.items():
        try:
            validate_coherency(shapes)
        except ValueError as exc:
            raise ValueError(f"{side}/{unit_id}: {exc}") from exc
    return heights


def deployment_order(groups, setup, first="red"):
    second = "blue" if first == "red" else "red"
    sides = (first, second)
    sequence = [{"side": side, "kind": "faction_terrain", "profile_id": placement.profile_id}
                for side in sides for placement in setup.placements if placement.profile_id.startswith(f"{side}:")]
    for index in range(max(map(len, groups.values()), default=0)):
        for side in sides:
            if index < len(groups.get(side, ())):
                sequence.append({"side": side, "kind": "deploy", **groups[side][index]})
    return sequence


def in_submission_order(deployment, armies, sequence):
    order = {(entry["side"], uid): index for index, entry in enumerate(sequence)
             for uid in entry.get("unit_ids", ())}
    units = {row.model_id: (army.side, row.unit_id) for army in armies for row in army.models}
    return deployment.model_copy(update={"placements": tuple(sorted(
        deployment.placements, key=lambda pose: order.get(units[pose.model_id], len(order))))})


def unit_templates(models):
    """Compact rows with each base's real dimensions and fixed relative coherency."""
    size = len(models)
    count = ceil(sqrt(size))
    columns = tuple(dict.fromkeys(min(size, max(1, n)) for n in
                                 (count, count + 1, count - 1, count + 2, 3, 2, size, 1)))
    angles = (0, 90) if any(m.base.length_mm != m.base.width_mm for m in models) else (0,)
    for width in columns:
        for angle in angles:
            base_shapes = [footprint(m.base, BasePose(position=(0., 0.), angle_degrees=angle)) for m in models]
            rows = []
            for index in range(0, size, width):
                rows.append(base_shapes[index:index + width])
            swapped = (False, True) if size > 1 and len(angles) == 1 else (False,)
            for swap in swapped:
                coordinates, shapes = [], {}
                y = 0.
                for row in rows:
                    row_height = max(shape.bounds[3] for shape in row)
                    x = 0.
                    for shape in row:
                        half_width = shape.bounds[2]
                        offset = (y + row_height, x + half_width) if swap else (x + half_width, y + row_height)
                        key = models[len(coordinates)].model_id
                        coordinates.append(offset)
                        shapes[key] = translate(shape, *offset)
                        x += 2 * half_width + GAP
                    y += 2 * row_height + GAP
                if len(shapes) != size:
                    continue
                try:
                    validate_coherency(shapes)
                except ValueError:
                    continue
                bounds = tuple(shape.bounds for shape in shapes.values())
                span = (max(b[2] for b in bounds), max(b[3] for b in bounds))
                yield angle, tuple(coordinates), tuple(shapes.values()), span


def origins(region, span, stride):
    min_x, min_y, max_x, max_y = region.bounds
    hi_x, hi_y = max_x - span[0], max_y - span[1]
    if min_x > hi_x or min_y > hi_y:
        return
    def axis(lo, hi):
        return (*[lo + step * stride for step in range(floor((hi - lo) / stride) + 1)], hi)
    for y in axis(min_y, hi_y):
        for x in axis(min_x, hi_x):
            yield x, y


class SearchLimit(Exception):
    pass


def terrain_reservations(state, profiles, setup, *, automatic=True, first="red"):
    """Place or reserve each initial terrain profile before combat models."""
    from .model import TerrainPlacement
    from .terrain_v12 import configure, construct, validate_feature
    from .terrain_geometry import live_terrain, shape

    sides = {profile.id: profile.side for profile in profiles}
    setup = setup.model_copy(update={"placements": tuple(sorted(
        setup.placements, key=lambda entry: sides.get(entry.profile_id) != first))})
    profiles = tuple(sorted(profiles, key=lambda profile: profile.side != first))
    placed = configure(state, profiles, setup)
    candidates = list(setup.placements)
    provided = {entry.profile_id for entry in candidates}
    for profile in placed.terrain_profiles if automatic else ():
        if profile.id in provided:
            continue
        land = polygon(next(zone for zone in state.battleplan.season.territories if zone.side == profile.side))
        lo_x, lo_y, hi_x, hi_y = land.bounds
        for x, y in origins(land, (0., 0.), 2.):
            if not (lo_x < x < hi_x and lo_y < y < hi_y):
                continue
            for yaw in (0., 90.):
                unit = construct(profile, (x, y), yaw, profile.id)
                if not land.covers(shape(unit)):
                    continue
                try:
                    validate_feature(placed, unit, initial=True)
                except ValueError:
                    continue
                candidates.append(TerrainPlacement(profile_id=profile.id, position=(x, y), yaw=yaw))
                placed = placed.model_copy(update={"units": (*placed.units, unit)})
                break
            else:
                continue
            break
        else:
            raise SearchLimit(f"no initial terrain site found for {profile.id}; supply an explicit pose")
    occupied = {unit.id: shape(unit) for unit in live_terrain(placed)}
    return setup.model_copy(update={"placements": tuple(candidates)}), occupied


def plan_armies(board, armies, zones, fixed=None, *, max_seconds=10., max_attempts=20000):
    start = monotonic()
    attempts = 0
    dead_end = ""
    def result(status, deployment=None, detail=""):
        return DeploymentResult(status, deployment, (monotonic() - start) * 1000, attempts, detail)
    if not isfinite(max_seconds) or max_seconds < 0 or max_attempts < 1:
        return result("invalid", detail="invalid planning budget")
    try:
        validate_board(board)
        table = box(0, 0, board.width, board.height)
        if any(not isinstance(area, (Polygon, MultiPolygon)) or not area.is_valid
               or not area.area or not table.covers(area) for area in zones.values()):
            raise ValueError("deployment requires valid polygons inside the board")
        units = {}
        for army in armies:
            by_unit = defaultdict(list)
            for record in army.models:
                by_unit[record.unit_id].append(record)
            units.update({(army.side, key): records for key, records in by_unit.items()})
        if not units or any(side not in zones for side, _ in units):
            raise ValueError("no roster models or missing deployment zone")
        for side in {side for side, _ in units}:
            if sum(footprint(m.base, BasePose(position=(0., 0.))).area
                   for (owner, _), models in units.items() if owner == side for m in models) > zones[side].area:
                raise ValueError(f"{side}: bases have greater total area than the deployment zone")
    except ValueError as exc:
        return result("invalid", detail=str(exc))

    if max_seconds == 0:
        return result("timeout", detail="deployment time budget exhausted")
    def difficulty(key):
        models = units[key]
        # Big base diameter and equivalent formation width both limit usable lanes.
        width = max(max(model.base.length_mm for model in models),
                    sqrt(sum(model.base.length_mm * model.base.width_mm for model in models)))
        return -width, -len(models), key
    order = sorted(units, key=difficulty)
    obstacles = (*board_polygons(board), *(shape for region, shape in terrain_polygons(board) if region.blocks_landing))
    occupied = dict(fixed or {})
    poses = {}

    def check_budget():
        if attempts >= max_attempts or monotonic() - start >= max_seconds:
            raise SearchLimit

    def candidates(key):
        nonlocal attempts
        area = zones[key[0]]
        regions = tuple(area.geoms) if isinstance(area, MultiPolygon) else (area,)
        models = units[key]
        for angle, offsets, shapes, span in unit_templates(models):
            check_budget()
            for region in sorted(regions, key=lambda part: (-part.area, part.bounds)):
                # Reject clear space with one test before translating detailed bases.
                for x, y in origins(region, span, .75):
                    check_budget()
                    attempts += 1
                    bounds = box(x, y, x + span[0], y + span[1])
                    if not region.intersects(bounds):
                        continue
                    nearby = tuple(block for block in (*obstacles, *occupied.values()) if bounds.intersects(block))
                    inside = region.covers(bounds)
                    placements = {}
                    for model, local, shape in zip(models, offsets, shapes, strict=True):
                        actual = translate(shape, x, y)
                        if (not inside and not region.covers(actual)) or any(
                            actual.intersects(block) and actual.intersection(block).area > EPSILON for block in nearby
                        ):
                            break
                        try:
                            terrain_elevation(board, actual)
                        except ValueError:
                            break
                        pose = Placement(model_id=model.model_id, position=(x + local[0], y + local[1]), angle_degrees=angle)
                        placements[model.model_id] = (pose, actual)
                    if len(placements) == len(models):
                        yield placements

    def search(index):
        nonlocal dead_end
        if index == len(order):
            return True
        key = order[index]
        for attempt, choices in enumerate(candidates(key)):
            if attempt == 8:
                break
            for model_id, (pose, shape) in choices.items():
                occupied[model_id], poses[model_id] = shape, pose
            if search(index + 1):
                return True
            for model_id in choices:
                del occupied[model_id]
                del poses[model_id]
        if not dead_end:
            dead_end = "/".join(key)
        return False

    try:
        if not search(0):
            return result("timeout", detail=f"bounded search exhausted at {dead_end}; use manual deployment")
    except SearchLimit:
        return result("timeout", detail=f"deployment search budget exhausted at {dead_end or 'current unit'}")
    deployment = Deployment(placements=tuple(poses[model.model_id] for army in armies for model in army.models))
    validate_armies(board, armies, zones, deployment, fixed)
    return result("ok", deployment)
