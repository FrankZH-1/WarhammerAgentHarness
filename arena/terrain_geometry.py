"""State-derived terrain geometry. Cached keys describe the actual live geometry."""
from functools import lru_cache

from shapely.affinity import rotate, translate
from shapely.geometry import Polygon

from .model import TerrainRegion


@lru_cache(maxsize=256)
def footprint(profile, position, yaw):
    return translate(rotate(Polygon(profile.footprint), yaw, origin=(0, 0)), *position)


def shape(unit):
    return footprint(unit.terrain_profile, unit.position, unit.terrain_yaw)


def live_terrain(state):
    return tuple(unit for unit in state.units if unit.on_field and unit.terrain_profile is not None)


@lru_cache(maxsize=128)
def project_board(board, instances):
    terrain = []
    for unit_id, profile, position, yaw in instances:
        polygon = footprint(profile, position, yaw)
        terrain.append(TerrainRegion(id=unit_id, vertices=tuple(polygon.exterior.coords)[:-1], kind="area",
                                     height=profile.height, no_stop=profile.no_stop, cover=profile.cover,
                                     obscuring=profile.obscuring))
    return board.model_copy(update={"terrain": (*board.terrain, *terrain)}) if terrain else board


def effective_board(state):
    instances = tuple((unit.id, unit.terrain_profile, unit.position, unit.terrain_yaw)
                      for unit in live_terrain(state))
    return project_board(state.board, instances) if instances else state.board
