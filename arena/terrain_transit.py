"""Overflight and physical crossings of live terrain on accepted move paths."""
from math import dist

from shapely.geometry import LineString

from .damage_v12 import PendingDamage
from .rules_v13 import effective_ward_threshold, mortal_components
from .formation import BasePose, footprint, interpolate_pose, swept_footprint, turn_angle
from .geometry import EPSILON
from .model import AttackPool, BaseSize
from .primitives_v12 import VOLATILE
from .terrain_geometry import live_terrain, shape
from .terrain_v12 import terrain_ability


def routes(unit, event):
    if not unit.models:
        yield (BaseSize(length_mm=unit.radius * 50.8, width_mm=unit.radius * 50.8),
               tuple(BasePose(position=point) for point in (unit.position, *event.waypoints, event.destination)))
        return
    paths = {row.model_id: row for row in event.model_paths}
    destinations = {row.model_id: row for row in event.model_positions}
    for model in unit.living_models:
        start = BasePose(position=model.position, angle_degrees=model.angle_degrees)
        if path := paths.get(model.model_id):
            poses = [start]
            for point, angle in zip(path.waypoints, path.waypoint_angles or (None,) * len(path.waypoints), strict=True):
                poses.append(BasePose(position=point, angle_degrees=poses[-1].angle_degrees if angle is None else angle))
            dest = destinations[model.model_id]
            yield model.base, (*poses, BasePose(position=dest.position, angle_degrees=dest.angle_degrees))
        elif (dest := destinations.get(model.model_id)) is not None:
            yield model.base, (start, BasePose(position=dest.position, angle_degrees=dest.angle_degrees))


def crosses(base, left, right, terrain):
    if left == right:
        return False
    bound = LineString((left.position, right.position)).envelope.buffer(base.semiaxes[0])
    if not bound.intersects(terrain) or swept_footprint(base, left, right).intersection(terrain).area <= EPSILON:
        return False
    angle = abs(turn_angle(left, right))
    if base.length_mm == base.width_mm or not angle:
        return True  # Straight extrusion of a convex base footprint.
    # Rotation uses an enclosing swept polygon for rejection and actual
    # poses to confirm contact, so convex-hull expansion cannot cause damage.
    stack = [(left, right, 0)]
    while stack:
        start, finish, depth = stack.pop()
        if swept_footprint(base, start, finish).intersection(terrain).area <= EPSILON:
            continue
        midpoint = interpolate_pose(start, finish, .5)
        if any(footprint(base, pose).intersection(terrain).area > EPSILON
               for pose in (start, midpoint, finish)):
            return True
        if depth < 20 and (abs(turn_angle(start, finish)) > 1e-6 or
                           dist(start.position, finish.position) > 1e-7):
            stack.extend(((start, midpoint, depth + 1), (midpoint, finish, depth + 1)))
    return False


def crossings(state, event):
    unit = state.get_unit(event.unit_id)
    candidates = tuple((feature, shape(feature)) for feature in live_terrain(state)
                       if feature.side != unit.side and feature.terrain_profile.transit_damage == "volatile_ground"
                       and terrain_ability(state, feature, VOLATILE))
    if not candidates:
        return ()
    paths = tuple(routes(unit, event))
    return tuple(feature for feature, polygon in candidates if any(
        crosses(base, left, right, polygon) for base, poses in paths for left, right in zip(poses, poses[1:])))


def movement_damage(engine, state, event):
    features = crossings(state, event)
    if not features:
        return ()
    # Project rulings: each crossed enemy hole gets its own D3; the moving
    # ability's own damage resolves before this group of delayed effects.
    return (PendingDamage(
        tuple(AttackPool(target_id=event.unit_id, amount=0, components=mortal_components(state, feature, VOLATILE, 0))
              for feature in features),
        VOLATILE, tuple(feature.id for feature in features), features[0].side,
    ),)


def forecast(state, event):
    unit = state.get_unit(event.unit_id)
    ward = effective_ward_threshold(state, unit, kind="mortal", source_is_manifestation=False)
    expected = 5/3 * ((ward - 1)/6 if ward is not None else 1)
    rows = [{"terrain_id": feature.id, "side": feature.side, "expected_mortal_damage_after_ward": expected}
            for feature in crossings(state, event)]
    return {"sources": rows, "expected_mortal_damage_after_ward": len(rows) * expected,
            "before_casualties": True, "analysis_complete": True}
