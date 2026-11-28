"""Offline registry for the verified GHB 2026–27 vector layouts."""
import json
from functools import lru_cache
from pathlib import Path
from typing import get_args

from shapely import union_all
from shapely.geometry import Polygon

from .model import (
    AqshianObjective, AqshianTerrain, AqshyCardId, AqshyPlanId, BattleplanSpec, CardProgress,
    DeploymentZone, Territory,
)
from .season_v10 import other, rectangle

PACK_ID = "aqshy-2026-27"
MAP_IDS = get_args(AqshyPlanId)
CARD_IDS = get_args(AqshyCardId)
DEFAULT_CARDS = (("blazing_onslaught", "flanking_firestorm"), ("smokescreen", "siege_of_ashes"))
ENEMY_DISTANCE = 9.
VECTORS = Path(__file__).with_name("fixtures") / "aqshy_battleplans_60x44.json"


@lru_cache(maxsize=10)
def load(plan_id, attacker):
    from .aqshy import compile_pack
    if plan_id not in MAP_IDS or attacker not in ("red", "blue"):
        raise ValueError("unknown Aqshy battleplan or attacker")
    raw = json.loads(VECTORS.read_text())[plan_id]
    sides = (attacker, other(attacker))
    territories = tuple(Territory(side=side, vertices=first, components=tuple(parts))
                        for side, key in zip(sides, ("attacker_territory", "defender_territory"), strict=True)
                        for first, *parts in (tuple(tuple(tuple(p) for p in zone) for zone in raw[key]),))
    lands = tuple(union_all([Polygon(zone.vertices), *(Polygon(part) for part in zone.components)])
                  for zone in territories)
    deployment = []
    for index, side in enumerate(sides):
        # GEOS approximates round buffer arcs with chords. The small outward
        # allowance keeps the candidate region conservative. Final checks use
        # exact footprint-to-territory distance on submitted positions.
        region = lands[index].difference(lands[1-index].buffer(9.001, quad_segs=64))
        parts = (region,) if region.geom_type == "Polygon" else region.geoms
        if any(part.interiors for part in parts):
            raise ValueError("unsupported hole in shipped deployment zone")
        first, *rest = sorted((tuple(part.exterior.coords)[:-1] for part in parts), key=lambda p: min(p))
        deployment.append(DeploymentZone(side=side, vertices=first, components=tuple(rest)))
    terrain = []
    for number, entry in enumerate(raw["terrain_markers"], 1):
        x, y = entry["center"]
        code = entry["code"]
        width = 4. if code in {"O", "N"} else 6.
        terrain.append(AqshianTerrain(id=f"T{number}", vertices=rectangle(x - width/2, y - 2, width, 4.),
                        size="small" if width == 4 else "medium", kind="unstable", height=1.5,
                        cover=True, obscuring=code == "W", place_of_power=code in {"P", "N"}))
    spec = BattleplanSpec(id=plan_id, territories=territories, deployment_zones=tuple(deployment),
                         terrain=tuple(terrain), max_nearest_terrain_inches=12. if plan_id == "warped_ruins" else None,
                         objectives=tuple(AqshianObjective(id=f"O{row['index']}", center=tuple(row["center"]),
                             objective_type=row["kind"].lower().replace(" ", "_")) for row in raw["objectives"]))
    return compile_pack(spec, attacker, version=2)


def select_cards(red, blue):
    picked = []
    for side, ids, defaults in zip(("red", "blue"), (red, blue), DEFAULT_CARDS, strict=True):
        ids = ids if ids is not None else defaults
        if len(ids) != 2 or len(set(ids)) != 2 or not set(ids) <= set(CARD_IDS):
            raise ValueError(f"{side} needs two distinct official Aqshy cards")
        picked.extend(CardProgress(side=side, card_id=key) for key in ids)
    return tuple(picked)
