"""Versioned projection of an Arena replay onto TTS objects."""
from dataclasses import dataclass
from math import ceil, isclose
from typing import Any

from .. import season_v10
from ..battle import decision_side
from ..i18n import zh_phase, zh_roles, zh_side, zh_tactic, zh_unit_name
from ..model import BattleState, LiveState, Moved, State
from ..visuals import ActionCue
from .transport import BridgeError

SCENE_PROTOCOL = 2
WORLD_SCALE = 0.4
TABLE_SURFACE = 1.05
UNIT_OFFSET = 0.24
TOLERANCE = .06


def yaw(angle: float) -> float:
    # Logical positive Y maps to Unity positive Z. Positive Unity yaw turns +X toward -Z.
    return (-angle) % 360


def world(board, xy, elevation: float = 0):
    x, y = xy
    return [(x - board.width / 2) * WORLD_SCALE, TABLE_SURFACE + UNIT_OFFSET + elevation * WORLD_SCALE,
            (y - board.height / 2) * WORLD_SCALE]


def compact(value: str, length: int) -> str:
    return " ".join(value.replace("<", "‹").replace(">", "›").split())[:length]


@dataclass(frozen=True)
class SceneLayout:
    slots: dict[str, tuple[float, float]]
    trays: dict[str, dict]

    @classmethod
    def build(cls, state: State) -> "SceneLayout":
        from ..terrain_v12 import replaceable, replacement_model_id

        diameters = [max(model.base.length_mm, model.base.width_mm) / 25.4
                     for unit in state.units if not unit.terrain_profile for model in unit.models]
        diameters.extend(2 * unit.radius for unit in state.units if not unit.models and not unit.terrain_profile)
        pitch = max(diameters, default=1) + .45
        cols = max(1, int(state.board.width // pitch))
        keys: dict[str, list[str]] = {"red": [], "blue": []}
        for unit in state.units:
            if not unit.summons and not unit.terrain_profile:
                keys[unit.side].extend([f"model/{model.model_id}" for model in unit.models] or [f"unit/{unit.id}"])
            if getattr(state, "rules_revision", 0) >= 12 and replaceable(unit):
                keys[unit.side].extend(f"model/{replacement_model_id(unit.id, index)}"
                                       for index in range(1, ceil(len(unit.models) / 2) + 1))
        slots: dict[str, tuple[float, float]] = {}
        trays = {}
        for side, roster in keys.items():
            if not roster:
                continue
            rows = ceil(len(roster) / cols)
            direction = -1 if side == "red" else 1
            edge = 0 if side == "red" else state.board.height
            trays[side] = {"center": [state.board.width / 2, edge + direction * (1 + rows * pitch / 2)],
                           "width": max(state.board.width, pitch), "depth": rows * pitch}
            for index, key in enumerate(sorted(roster)):
                slots[key] = (state.board.width / 2 + ((index % cols) - (cols - 1) / 2) * pitch,
                              edge + direction * (1 + (index // cols + .5) * pitch))
        return cls(slots, trays)


@dataclass(frozen=True)
class Scene:
    version: int
    actors: dict[str, dict]
    objectives: dict[str, str]
    hud: dict[str, str]


def project(state: State, layout: SceneLayout) -> Scene:
    actors = {}
    for unit in state.units:
        if unit.location != "field" or (unit.summons or unit.terrain_profile) and not unit.health:
            continue
        name = compact(zh_unit_name(unit.name or unit.id), 58)
        rows = [
            (f"model/{model.model_id}", model.position, model.elevation, model.angle_degrees,
             (model.base.length_mm / 25.4, model.base.width_mm / 25.4), model.health, model.max_health, model.roles)
            for model in unit.models
        ] or [(f"unit/{unit.id}", unit.position, unit.elevation, 0, (unit.radius * 2, unit.radius * 2),
               unit.health, unit.max_health, ())]
        if profile := unit.terrain_profile:
            from shapely.geometry import Polygon
            x0, y0, x1, y1 = Polygon(profile.footprint).bounds
            rows = [(f"unit/{unit.id}", unit.position, 0., unit.terrain_yaw, (x1-x0, y1-y0),
                     unit.health, unit.max_health, ())]
        for key, xy, elevation, angle, diameters, health, maximum, roles in rows:
            zone = "field"
            if not health:
                if key not in layout.slots:
                    raise BridgeError(f"no graveyard slot for {key}")
                xy, elevation, zone = layout.slots[key], 0, "grave"
            detail = f"{health}/{maximum} 血量"
            if roles:
                detail += " · " + compact(zh_roles(roles), 44)
            actors[key] = {"unit": unit.id, "side": unit.side, "position": world(state.board, xy, elevation),
                           "yaw": yaw(angle), "scale": [diameters[0] * WORLD_SCALE, .95, diameters[1] * WORLD_SCALE],
                           "name": name, "description": detail, "locked": True, "zone": zone}
    score = f"红方 {state.vp.red} VP  |  蓝方 {state.vp.blue} VP  |  事件 {state.version}"
    if season_v10.is_season(state):
        score = (f"红 {state.vp.red}（主 {state.primary_vp.red} 战 {state.tactic_vp.red}） | "
                 f"蓝 {state.vp.blue}（主 {state.primary_vp.blue} 战 {state.tactic_vp.blue}）")
    field_units = tuple(unit for unit in state.units if unit.location == "field")
    if len(field_units) <= 4 and all(not unit.models for unit in field_units):
        health = "     ".join(f"{zh_unit_name(unit.name or unit.id)} {unit.health}/{unit.max_health}" for unit in field_units)
    else:
        parts = []
        for side in ("red", "blue"):
            units = [unit for unit in field_units if unit.side == side]
            parts.append(f"{zh_side(side)} {sum(bool(unit.health) for unit in units)}/{len(units)} 单位"
                         f" · {sum(unit.health for unit in units)}/{sum(unit.max_health for unit in units)} 血量")
        health = "   |   ".join(parts)
    status = ""
    if isinstance(state, LiveState):
        side = decision_side(state) if isinstance(state, BattleState) else state.active_side
        status = f"第{state.battle_round}轮/第{state.turn}回合 {zh_side(side)} {zh_phase(state.decision_kind)}   |   指挥点 {state.cp.red}:{state.cp.blue}"
    if season_v10.is_season(state):
        status += f"  |  {state.battleplan.season.name}"
        status += "  |  " + " · ".join(f"{zh_tactic(row.card_id)} {row.completed}/3" for row in state.tactics)
    return Scene(state.version, actors, {point.objective_id: point.owner or "neutral" for point in state.objectives},
                 {"score": score, "health": health, "status": status})


def motion(event, before: State, after: State, upserts: dict) -> dict | None:
    # Relocations update actor poses immediately. Only traversed routes animate.
    if not isinstance(event, Moved):
        return None
    actor = before.get_unit(event.unit_id)
    paths = {path.model_id: path for path in event.model_paths}
    starts = {model.model_id: model for model in actor.living_models}
    order = list(paths) or [model.model_id for model in actor.living_models] or [None]
    routes = []
    for model_id in order:
        key = f"model/{model_id}" if model_id is not None else f"unit/{actor.id}"
        if key not in upserts:
            continue
        start = starts.get(model_id, actor)
        path = paths.get(model_id)
        points = path.waypoints if path else event.waypoints if model_id is None else ()
        angles = path.waypoint_angles if path and path.waypoint_angles else (None,) * len(points)
        heading = getattr(start, "angle_degrees", 0)
        legs = []
        for point, angle in zip(points, angles):
            if angle is not None:
                heading = angle
            legs.append({"position": world(after.board, point, start.elevation), "yaw": yaw(heading)})
        legs.append({"position": upserts[key]["position"], "yaw": upserts[key]["yaw"]})
        routes.append({"key": key, "legs": legs})
    return {"order": event.movement_order, "routes": routes} if routes else None


def cue_payload(state: State, cue: ActionCue | None) -> dict | None:
    if cue is None or cue.source == cue.target or cue.kind not in {"shoot", "fight", "charge", "spell", "summon"}:
        return None
    return {"kind": cue.kind, "source": world(state.board, cue.source, cue.source_elevation + .3),
            "target": world(state.board, cue.target, cue.target_elevation + .3)}


def delta(before: Scene, after: Scene, session: str, *, full: bool = False) -> dict[str, Any]:
    return {"scene_protocol": SCENE_PROTOCOL, "session": session, "base_version": before.version, "version": after.version,
            "upserts": {key: row for key, row in after.actors.items() if full or before.actors.get(key) != row},
            "remove_keys": sorted(before.actors.keys() - after.actors.keys()),
            "objective_changes": {key: owner for key, owner in after.objectives.items()
                                  if full or before.objectives.get(key) != owner},
            "hud": after.hud}


def static_positions(state: State, board_payload: dict, layout: SceneLayout) -> dict:
    board = state.board
    expected = {f"anchor/{key}": world(board, xy) for key, xy in
                (("origin", (0, 0)), ("x", (board.width, 0)), ("y", (0, board.height)))}
    expected.update({f"objective/{point.id}": world(board, point.center) for point in board.objectives})
    for i, terrain in enumerate(board_payload["terrain"], 1):
        for j, (x0, y0, x1, y1) in enumerate(terrain["blocks"], 1):
            expected[f"terrain/{i}/{j}"] = world(board, ((x0+x1)/2, (y0+y1)/2))
    expected.update({f"grave/{side}": world(board, row["center"]) for side, row in layout.trays.items()})
    return expected


def verify_ack(result: dict, request: dict, *, static: dict | None = None) -> None:
    if (result.get("scene_protocol"), result.get("session"), result.get("version")) != (
        SCENE_PROTOCOL, request["session"], request["version"]
    ):
        raise BridgeError("TTS acknowledged a different scene protocol, session or revision")
    actors = request.get("upserts", {})
    objects = result.get("objects")
    if objects == []:
        objects = {}
    extras = static or {}
    if not isinstance(objects, dict) or objects.keys() != actors.keys() | extras.keys():
        raise BridgeError("TTS scene acknowledgement has different object keys")
    if sorted(result.get("removed_keys") or []) != sorted(request.get("remove_keys", [])):
        raise BridgeError("TTS removal acknowledgement differs")
    if (result.get("objective_changes") or {}) != request["objective_changes"]:
        raise BridgeError("TTS objective acknowledgement differs")
    if any(result.get(key) != value for key, value in request["hud"].items()):
        raise BridgeError("TTS HUD differs from the committed scene")
    for key, info in objects.items():
        if not isinstance(info, dict) or not info.get("guid") or info.get("locked") is not True:
            raise BridgeError(f"TTS did not report a locked object {key}")
        expected = actors[key]["position"] if key in actors else extras[key]
        axes = ((0, "x"), (1, "y"), (2, "z")) if key in actors else ((0, "x"), (2, "z"))
        if any(not isinstance(info.get(axis), (float, int)) or not isclose(info[axis], expected[i], abs_tol=TOLERANCE)
               for i, axis in axes):
            raise BridgeError(f"TTS position differs for {key}")
        if key in actors:
            row = actors[key]
            angle = info.get("yaw")
            if not isinstance(angle, (int, float)) or abs((angle - row["yaw"] + 180) % 360 - 180) > 1:
                raise BridgeError(f"TTS rotation differs for {key}")
            if info.get("description") != row["description"]:
                raise BridgeError(f"TTS health or role differs for {key}")
            if any(not isinstance(info.get(axis), (int, float)) or not isclose(info[axis], row["scale"][i], abs_tol=.015)
                   for i, axis in ((0, "sx"), (2, "sz"))):
                raise BridgeError(f"TTS scale differs for {key}")
