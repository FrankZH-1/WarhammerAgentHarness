"""Target eligibility and attack modifiers for the November 2026 rules."""
from functools import lru_cache

import numpy as np
from shapely import get_coordinates, get_parts
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points

from .geometry import EPSILON, board_polygons, terrain_polygons
from .model import ModelWeapon
from .obscuring import blocks_visibility
from .search_budget import check_budget
from .squadplay import effective_weapon_range, engaged_units, in_combat, in_range_weapons, occupied_models, separation


def bounds_gap(a, b):
    return max(0., a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3])


class AttackGeometry:
    """Shared broad phase and cached geometric facts for a speculative snapshot."""
    def __init__(self, state):
        from .aqshy_official import enabled
        from .terrain_geometry import effective_board

        self.state = state
        self.walls = board_polygons(state.board)
        official = enabled(state)
        self.terrain = tuple((region, area, area.bounds) for region, area in terrain_polygons(effective_board(state))
                             if region.cover or region.obscuring)
        living = [unit for unit in state.units if unit.on_field]
        self.rows = {unit.id: targeting_rows(state, unit) for unit in living}
        self.boxes = {}
        self.reach = {}
        for unit in living:
            boxes = [row[3].bounds for row in self.rows[unit.id]]
            self.boxes[unit.id] = (min(box[0] for box in boxes), min(box[1] for box in boxes),
                                   max(box[2] for box in boxes), max(box[3] for box in boxes))
            weapons = [slot for model in unit.living_models for slot in model.weapons]
            if official and not unit.models:
                weapons = [ModelWeapon(name="Weapon", mode=mode, weapon=legacy)
                           for mode, legacy in (("ranged", unit.weapon), ("melee", unit.melee)) if legacy]
            self.reach[unit.id] = {
                mode: (max((effective_weapon_range(state, unit, slot) for slot in weapons if slot.mode == mode), default=0.)
                       if unit.models or official else (legacy.range if legacy else 0.))
                for mode, legacy in (("ranged", unit.weapon), ("melee", unit.melee))}
        self.guards = {}
        self.engagement = {}
        self.protections = {}
        self.wholly = {}
        self.gaps = {}
        self.sights = {}

    def close(self, attacker, target, radius):
        return bounds_gap(self.boxes[attacker.id], self.boxes[target.id]) <= radius + EPSILON

    def can_reach(self, attacker, target, melee, combat_range):
        reach = self.reach[attacker.id]["melee" if melee else "ranged"]
        return bool(reach and self.close(attacker, target, combat_range if melee else reach))

    def fighting(self, state, attacker):
        if attacker.id not in self.engagement:
            nearby = tuple(unit for unit in state.units if unit.side != attacker.side and unit.on_field
                           and self.close(attacker, unit, state.battleplan.combat_range))
            self.engagement[attacker.id] = bool(nearby and engaged_units(
                state, attacker, state.battleplan.combat_range, nearby={unit.id for unit in nearby}))
        return self.engagement[attacker.id]

    def distance(self, attacker, target):
        key = tuple(sorted((attacker.id, target.id)))
        if key not in self.gaps:
            self.gaps[key] = min(separation(a, b) for a in self.rows[attacker.id] for b in self.rows[target.id])
        return self.gaps[key]

    def sees(self, attacker, target):
        from .squadplay import visible
        key = (attacker.id, target.id)
        if key not in self.sights:
            sources, targets = self.rows[attacker.id], self.rows[target.id]
            self.sights[key] = (not blocks_visibility(self.state, attacker, target, sources, targets)
                                and any(visible(a, b, self.walls) for a in sources for b in targets))
        return self.sights[key]



def guarded(state, target, geometry=None) -> bool:
    tags = {key.upper() for key in target.keywords}
    if "HERO" not in tags or {"MONSTER", "WAR MACHINE"} & tags:
        return False
    if geometry is not None and target.id in geometry.guards:
        return geometry.guards[target.id]
    models = occupied_models(target) if geometry is None else geometry.rows[target.id]
    result = any(left[3].distance(right[3]) < state.battleplan.combat_range - EPSILON
               for friend in state.units if friend.side == target.side and friend.id != target.id
               and friend.on_field and not friend.summons
               and (state.rules_revision < 12 or not friend.faction_terrain) and "HERO" not in {key.upper() for key in friend.keywords}
               and (geometry is None or geometry.close(target, friend, state.battleplan.combat_range))
               for right in (occupied_models(friend) if geometry is None else geometry.rows[friend.id]) for left in models)
    if geometry is not None:
        geometry.guards[target.id] = result
    return result


def wholly_on(targets, region, area) -> bool:
    return all(abs(model[2] - region.elevation) <= EPSILON and area.covers(model[3]) for model in targets)


def crosses(start, end, area) -> bool:
    ray = LineString((start, end))
    return ray.intersects(area) and ray.intersection(area).length > EPSILON


def clear_line_between(source, target, screen, *, hull=None, endpoints=None) -> bool:
    """Find an open line between two convex base polygons in the 2D projection."""
    start, end = endpoints if endpoints is not None else nearest_points(source, target)
    hull = hull if hull is not None else source.union(target).convex_hull
    blockers = screen.intersection(hull)
    if blockers.is_empty:
        return True
    # A section perpendicular to the shortest base-to-base axis separates
    # both bases. If the screen strictly contains that entire hull section,
    # every straight base-to-base line must pass through opaque interior.
    origin = np.array(start.coords[0])
    axis = np.array(end.coords[0]) - origin
    norm = np.linalg.norm(axis)
    if norm > EPSILON and blockers.intersection(target).area <= EPSILON:
        direction = axis / norm
        across = np.array((-direction[1], direction[0]))
        projected = (get_coordinates(blockers) - origin) @ direction
        low, high = max(0., projected.min()), min(norm, projected.max())
        if high > low:
            span = np.max(np.abs((get_coordinates(hull) - origin) @ across)) + 1.
            for fraction in (.5, .25, .75, .125, .875):
                middle = origin + (low + (high - low) * fraction) * direction
                section = hull.intersection(LineString((middle - span * across, middle + span * across)))
                if section.length > EPSILON and screen.contains_properly(section):
                    return False
    free = hull.difference(blockers)
    components = free.geoms if hasattr(free, "geoms") else (free,)
    if not any(part.intersection(source).area > EPSILON and part.intersection(target).area > EPSILON
               for part in components):
        return False

    # An explicit open segment between interior points proves visibility.
    # This finds narrow gaps early without approximating a blocked corridor.
    a = np.array(source.centroid.coords[0])
    b = np.array(target.centroid.coords[0])
    def samples(shape, centre):
        coordinates = get_coordinates(shape)
        extremes = [coordinates[np.argmax(coordinates @ direction)]
                    for direction in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1))]
        return (centre, *((centre + point * 9) / 10 for point in extremes))
    left_samples, right_samples = samples(source,a), samples(target,b)
    for first in left_samples:
        check_budget()
        if any(not crosses(first, last, blockers) for last in right_samples):
            return True

    # Resolve ambiguous corridors in line space. For a fixed slope, intersections
    # can only change as the intercept crosses a projected polygon vertex. The
    # order of those vertices changes when the slope joins a pair of vertices.
    if norm <= EPSILON:
        return True
    axis /= norm
    frame = np.array([axis, (-axis[1], axis[0])])
    left = (get_coordinates(source) - origin) @ frame.T
    right = (get_coordinates(target) - origin) @ frame.T
    contacts = get_coordinates(target.boundary.intersection(blockers.boundary))
    screen_corners = np.unique(np.vstack((get_coordinates(blockers), contacts)), axis=0)
    screen_corners = (screen_corners - origin) @ frame.T

    boundary_edges = []
    for part in get_parts(blockers):
        if part.geom_type != "Polygon":
            continue
        for ring in (part.exterior, *part.interiors):
            contour = (get_coordinates(ring) - origin) @ frame.T
            boundary_edges.append(np.stack((contour[:-1], contour[1:]), axis=1))
    if not boundary_edges:
        return True
    screen_edges = np.concatenate(boundary_edges)
    pair = right[:, None] - left[None, :]
    possible = pair[:, :, 1] / pair[:, :, 0]
    minimum, maximum = possible.min(), possible.max()
    hull_points = (get_coordinates(hull) - origin) @ frame.T
    # Only supporting base vertices can change an intercept bound. The
    # hull edges capture its support switches; interior base-vertex pairs
    # would generate directions without changing any feasible corridor.
    base_screen = screen_corners[:, None] - np.vstack((left, right))[None, :]
    i, j = np.triu_indices(len(screen_corners), 1)
    direction = np.vstack((base_screen.reshape(-1, 2), screen_corners[i] - screen_corners[j],
                           np.diff(left, axis=0), np.diff(right, axis=0), np.diff(hull_points, axis=0)))
    nonvertical = direction[np.abs(direction[:, 0]) > EPSILON]
    slopes = nonvertical[:, 1] / nonvertical[:, 0]
    limits = np.unique(np.r_[minimum, slopes[(slopes > minimum) & (slopes < maximum)], maximum])
    sample_slopes = (limits[:-1] + limits[1:]) / 2
    left_edges = np.stack((left[:-1], left[1:]), axis=1)
    right_edges = np.stack((right[:-1], right[1:]), axis=1)

    def intersections(edges, slopes, offsets):
        start, stop = edges[:, 0], edges[:, 1]
        b0 = start[:, 1] - slopes[:, None] * start[:, 0]
        b1 = stop[:, 1] - slopes[:, None] * stop[:, 0]
        intercepts = offsets[:, :, None]
        contains = ((intercepts > np.minimum(b0, b1)[:, None, :])
                    & (intercepts < np.maximum(b0, b1)[:, None, :]))
        rates = np.divide(stop[:, 0] - start[:, 0], b1 - b0, out=np.zeros_like(b0), where=(b1 != b0))
        return start[:, 0] + (intercepts - b0[:, None, :]) * rates[:, None, :], contains

    # The same critical slope/intercept cells can be evaluated in small
    # batches. Clipping outside intercepts to an endpoint only adds zero-width
    # cells, which are excluded before any segment can prove visibility.
    ordered = sample_slopes[np.argsort(np.abs(sample_slopes))]
    for index in range(0, len(ordered), 32):
        check_budget()
        slopes = ordered[index:index + 32]
        a = left[:, 1] - slopes[:, None] * left[:, 0]
        b = right[:, 1] - slopes[:, None] * right[:, 0]
        lo, hi = np.maximum(a.min(axis=1), b.min(axis=1)), np.minimum(a.max(axis=1), b.max(axis=1))
        if not np.any(hi > lo):
            continue
        corners = screen_corners[:, 1] - slopes[:, None] * screen_corners[:, 0]
        bounds = np.sort(np.column_stack((lo, np.clip(corners, lo[:, None], hi[:, None]), hi)), axis=1)
        offsets = (bounds[:, :-1] + bounds[:, 1:]) / 2
        active = (hi > lo)[:, None] & (bounds[:, 1:] > bounds[:, :-1])
        sx, sl = intersections(left_edges, slopes, offsets)
        tx, tl = intersections(right_edges, slopes, offsets)
        ox, ol = intersections(screen_edges, slopes, offsets)
        source_exit = np.max(np.where(sl, sx, -np.inf), axis=2)
        target_entry = np.min(np.where(tl, tx, np.inf), axis=2)
        blocked = ol & (ox > source_exit[:, :, None] + EPSILON) & (ox < target_entry[:, :, None] - EPSILON)
        valid = active & np.isfinite(source_exit) & np.isfinite(target_entry)
        if np.any(valid & ~blocked.any(axis=2)):
            return True
    return False

@lru_cache(maxsize=8192)
def behind(source, targets, area, combat_range) -> bool:
    # Only the portions outside the attacking model's combat range count.
    screen = area.difference(source[3].buffer(combat_range))
    if screen.is_empty:
        return False
    for target in targets:
        check_budget()
        if not crosses(source[1], target[1], screen):
            return False
        start, end = nearest_points(source[3], target[3])
        if not crosses(start.coords[0], end.coords[0], screen):
            return False
        # Check open lines from the 2D base outlines as well as the centre ray.
        # A wall that truly spans the corridor blocks these peripheral lines.
        hull = source[3].union(target[3]).convex_hull
        coords = list(hull.exterior.coords)
        if start.distance(end) > EPSILON:
            origins = set(source[3].exterior.coords)
            destinations = set(target[3].exterior.coords)
            joins = ((a, b) for a, b in zip(coords, coords[1:])
                     if (a in origins and b in destinations) or (b in origins and a in destinations))
        else:
            joins = ((a, b) for a, b in zip(coords, coords[1:])
                     if (source[3].distance(Point(a)) <= EPSILON and target[3].distance(Point(b)) <= EPSILON
                         or target[3].distance(Point(a)) <= EPSILON and source[3].distance(Point(b)) <= EPSILON))
        if any(not crosses(a, b, screen) for a, b in joins):
            return False
        if clear_line_between(source[3], target[3], screen, hull=hull, endpoints=(start, end)):
            return False
    return True


def targeting_rows(state, unit):
    """Use the garrison's terrain footprint for range and visibility."""
    if not unit.on_field:
        return ()
    if state.rules_revision >= 9 and unit.garrison_terrain_id:
        from .terrain_geometry import effective_board
        for region, polygon in terrain_polygons(effective_board(state)):
            if region.id == unit.garrison_terrain_id:
                return tuple((row[0], tuple(polygon.centroid.coords[0]), region.elevation, polygon)
                             for row in occupied_models(unit))
        raise ValueError("garrison refers to unknown faction terrain")
    return occupied_models(unit)


def protection(state, attacker, target, melee, sources=None, targets=None, model_ids=None, geometry=None):
    from .aqshy_official import enabled

    rows = geometry.rows if geometry is not None else {}
    targets = (rows[target.id] if geometry is not None else targeting_rows(state, target)) if targets is None else targets
    if sources is None:
        sources = {row[0]: row for row in (rows[attacker.id] if geometry is not None else targeting_rows(state, attacker))}
    pair = (attacker.id, target.id, melee)
    cached = geometry.protections.setdefault(pair, {}) if geometry is not None else {}
    selected = {key: source for key, source in sources.items() if model_ids is None or key in model_ids}
    if selected.keys() <= cached.keys():
        yield from ((key, cached[key]) for key in selected)
        return
    combat_range = state.battleplan.combat_range
    official = enabled(state)
    obscured_target = official and not melee and blocks_visibility(state, attacker, target, sources.values(), targets)
    ranged_guard = not melee and guarded(state, target, geometry)
    infantry_guard = ranged_guard and "INFANTRY" in {key.upper() for key in target.keywords}
    within = not official and not melee and (geometry is None or geometry.close(attacker, target, combat_range)) and any(
        left[3].distance(right[3]) < combat_range - EPSILON for left in sources.values() for right in targets)
    charged = target.id in state.charged_units
    from .terrain_geometry import effective_board
    terrain = geometry.terrain if geometry is not None else tuple(
        (region, area, area.bounds) for region, area in terrain_polygons(effective_board(state)) if region.cover or region.obscuring)
    if geometry is not None:
        a, b = geometry.boxes[attacker.id], geometry.boxes[target.id]
        corridor = (min(a[0],b[0]), min(a[1],b[1]), max(a[2],b[2]), max(a[3],b[3]))
        terrain = tuple(row for row in terrain if bounds_gap(corridor, row[2]) <= EPSILON)
    terrain = tuple((region, area) for region, area, _ in terrain
                    if region.id != target.id and not target.flies
                    and ((region.cover and not charged) or (not official and region.obscuring and not melee and not within)))
    wholly = {}
    for region, area in terrain:
        key = (target.id, region.id)
        if geometry is not None and key in geometry.wholly:
            wholly[region.id] = geometry.wholly[key]
        else:
            wholly[region.id] = wholly_on(targets, region, area)
            if geometry is not None:
                geometry.wholly[key] = wholly[region.id]
    for key, source in selected.items():
        check_budget()
        if key in cached:
            yield key, cached[key]
            continue
        relevant = tuple(region for region, area in terrain if wholly[region.id]
                         or (all(area.intersects(LineString((source[1], target[1]))) for target in targets)
                             and behind(source, targets, area, combat_range)))
        cached[key] = {
            "guarded_hero": ranged_guard,
            "guarded_range_block": infantry_guard and not any(separation(source, enemy) <= 12 + EPSILON for enemy in targets),
            "obscuring": obscured_target if official else not melee and not within and any(region.obscuring for region in relevant),
            "cover": not charged and any(region.cover for region in relevant),
        }
        yield key, cached[key]


def attack_profiles(state, attacker, target, geometry=None, *, covering=False, attack_mode=None):
    from .primitives_v12 import may_attack
    melee = attack_mode == "melee" if attack_mode is not None else state.phase == "combat"
    if not may_attack(state, attacker, "melee" if melee else "ranged"):
        return ()
    if not attacker.on_field or not target.on_field or attacker.side == target.side:
        return ()
    blocked = state.ran_units if covering and state.rules_revision >= 9 else state.ran_or_retreated
    if not melee and attacker.id in blocked:
        return ()
    combat_range = state.battleplan.combat_range
    if geometry is not None and not geometry.can_reach(attacker, target, melee, combat_range):
        return ()
    positions = ({"sources": targeting_rows(state, attacker), "enemies": targeting_rows(state, target)}
                 if geometry is None and state.rules_revision >= 9 else {}) if geometry is None else {"sources": geometry.rows[attacker.id],
                                              "enemies": geometry.rows[target.id], "obstacles": geometry.walls}
    in_range = in_range_weapons(state, attacker, target, combat_range, attack_mode=attack_mode, **positions)
    if not in_range:
        return ()
    shooting_in_combat = not melee and (in_combat(state, attacker, combat_range) if geometry is None
                                         else geometry.fighting(state, attacker))
    if state.rules_revision >= 9 and shooting_in_combat and target not in engaged_units(state, attacker, combat_range):
        return ()
    in_range = tuple((key, weapon) for key, weapon in in_range
                     if not shooting_in_combat or "Shoot in Combat" in weapon.traits)
    if not in_range:
        return ()
    # Protection checks proximity using the entire attacking unit.
    protections = dict(protection(state, attacker, target, melee, model_ids={key for key, _ in in_range}, geometry=geometry))
    return tuple((key, weapon, -int(protections[key]["cover"]) - int(protections[key]["guarded_hero"]))
                 for key, weapon in in_range
                 if not protections[key]["obscuring"] and not protections[key]["guarded_range_block"])
