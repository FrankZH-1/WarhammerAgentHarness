"""Owner-specific horizontal exclusions for manifested units' movement."""
from dataclasses import dataclass

from shapely import union_all
from shapely.geometry.base import BaseGeometry

from .formation import footprint
from .geometry import EPSILON
from .primitives_v12 import unit_reviews
from .rules_v13 import is_manifestation
from .squadplay import occupied_models


@dataclass(frozen=True)
class ExclusionZone:
    owner_id: str
    bases: tuple[BaseGeometry, ...]
    reach: float
    area: BaseGeometry

    def contains_base(self, base):
        return any(base.distance(anchor) <= self.reach + EPSILON for anchor in self.bases)


def movement_exclusions(state, mover):
    if getattr(state, "rules_revision", 0) < 13 or not is_manifestation(mover):
        return ()
    moving_bases = tuple(row[3] for row in occupied_models(mover))
    reach = state.battleplan.combat_range
    zones = []
    for owner in state.units:
        if owner.side == mover.side or not any(review.movement_exclusion for review in unit_reviews(state, owner)):
            continue
        bases = tuple(row[3] for row in occupied_models(owner))
        # The original position grants permission for this owner only, for
        # the whole movement, regardless of movement order or its waypoints.
        if not bases or any(base.distance(anchor) <= reach + EPSILON for base in moving_bases for anchor in bases):
            continue
        area = union_all([anchor.buffer(reach, quad_segs=64) for anchor in bases])
        zones.append(ExclusionZone(owner.id, bases, reach, area))
    return tuple(zones)


def validate_movement_end(zones, shape):
    for zone in zones:
        if zone.contains_base(shape):
            raise ValueError(f"movement ends within {zone.owner_id}'s manifestation exclusion aura")


def validate_movement_path(zones, base, poses):
    if not zones:
        return
    from .terrain_transit import crosses
    validate_movement_end(zones, footprint(base, poses[-1]))
    for zone in zones:
        # crosses first rejects by a swept AABB and then verifies the
        # footprint, including a rotating base and an airborne route.
        if any(crosses(base, left, right, zone.area) for left, right in zip(poses, poses[1:])):
            raise ValueError(f"movement crosses {zone.owner_id}'s manifestation exclusion aura")
