"""Obscuring terrain in the official Aqshy battlepack."""
from functools import lru_cache

from .geometry import EPSILON, terrain_polygons
from .terrain_geometry import effective_board


@lru_cache(maxsize=512)
def _near_obscuring(board, unit):
    from .squadplay import occupied_models

    bases = tuple(row[3] for row in occupied_models(unit))
    return bool(bases) and any(
        region.obscuring and all(base.distance(area) <= 1.0 + EPSILON for base in bases)
        for region, area in terrain_polygons(board)
    )


def obscured(state, unit):
    from .aqshy_official import enabled
    from .rules_v13 import is_manifestation, keyword

    return (enabled(state) and unit.on_field and not unit.faction_terrain and not is_manifestation(unit)
            and not {"MONSTER", "WAR MACHINE", "FLY"}.intersection(map(keyword, unit.keywords))
            and _near_obscuring(effective_board(state), unit))


def blocks_visibility(state, observer, target, sources, targets):
    if observer.side == target.side or not obscured(state, target):
        return False
    # Use the same horizontal boundary as squadplay.engaged_units. Callers
    # still check actual line of sight and range for each model pair.
    limit = state.battleplan.combat_range - EPSILON
    return not any(source[3].distance(row[3]) <= limit for source in sources for row in targets)
