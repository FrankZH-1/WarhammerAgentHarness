"""Stable match instructions and bounded decision summaries."""
from dataclasses import dataclass
import json

from shapely.geometry import Point

from . import season_v10, warscroll_v11
from .combat_v8 import order_of
from .geometry import EPSILON
from .model import BattleState, State
from .squadplay import engaged_units, occupied_models, separation
from .visuals import focus_unit


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class MatchPrompt:
    system: str

    @classmethod
    def build(cls, state: State, output_schema: dict) -> "MatchPrompt":
        cards = []
        shared_loadouts: dict[str, int] = {}
        for unit in sorted(state.units, key=lambda item: item.id):
            groups: dict[str, int] = {}
            for model in unit.models:
                key = canonical({"base_mm": (model.base.length_mm, model.base.width_mm),
                                 "roles": sorted(model.roles), "hp": model.max_health,
                                 "weapons": [slot.model_dump(mode="json") for slot in model.weapons]})
                groups[key] = groups.get(key, 0) + 1
                if key not in shared_loadouts:
                    shared_loadouts[key] = len(shared_loadouts)
            cards.append({"id": unit.id, "name": unit.name, "side": unit.side, "move": unit.move,
                          "save": unit.save, "ward": unit.ward, "control": unit.control,
                          "keywords": sorted(unit.keywords), "radius": unit.radius if not unit.models else None,
                          "ranged": unit.weapon.model_dump(mode="json") if unit.weapon else None,
                          "melee": unit.melee.model_dump(mode="json") if unit.melee else None,
                          "groups": [{"count": groups[key], "loadout": shared_loadouts[key]} for key in sorted(groups)],
                          "abilities": [ability.model_dump(mode="json") for ability in unit.abilities]})
        pack = getattr(state, "ability_pack", None)
        static = {"rules": f"AoS4 with 2026-11 updates (v{max(8, state.rules_revision)})" if isinstance(state, BattleState) else "Arena short match",
                  "output_schema": output_schema, "board": state.board.model_dump(mode="json"),
                  "units": cards, "loadouts": [json.loads(key) for key in shared_loadouts], "ability_pack": None if pack is None else {
                      "version": pack.version, "entries": [spec.model_dump(mode="json") for spec in pack.entries],
                      "reserves": [spec.model_dump(mode="json") for spec in pack.reserves],
                  }}
        if isinstance(state, BattleState):
            if warscroll_v11.enabled(state) and pack is not None:
                static["ability_pack"]["warscrolls"] = [row.model_dump(mode="json") for row in warscroll_v11.approved(state)]
                static["ability_pack"]["entries"].extend(spec.model_dump(mode="json") for spec in warscroll_v11.magic_specs(state))
            if state.rules_revision >= 12 and state.ability_pack:
                static["reviewed_rules"] = [row.model_dump(mode="json") for row in state.ability_pack.reviewed_rules]
            static["battleplan"] = state.battleplan.model_dump(mode="json")
            if season_v10.is_season(state):
                static["selected_tactics"] = {side: [row.card_id for row in state.tactics if row.side == side]
                                              for side in ("red", "blue")}
            # Release v8 uses the official grant unless the file specified an override.
            if "cp_per_round" not in state.battleplan.model_fields_set:
                static["battleplan"]["cp_per_round"] = 4
            static["board"]["terrain"] = [
                {**row, "no_stop": region.blocks_landing}
                for row, region in zip(static["board"]["terrain"], state.board.terrain)
            ]
        return cls('You play the side named in the current decision. Return only JSON, for example '
                   '{"option":1,"commentary":"解放者向目标点推进。","taunt":""}. Choose one numbered legal_actions entry. '
                   "Write commentary and taunt in concise Simplified Chinese using official Warhammer Age of Sigmar Chinese terms "
                   "(e.g. 雷铸神兵, 奥法骑士, 解放者, 风暴圣骑, 斯卡文鼠人, 灰先知, 氏族鼠, 次元抬枪小组, 全力进攻, 全力防御, 集结, 重新部署). "
                   "Coordinates and base-edge distances use inches. "
                   "Distances and image overlays are tactical estimates; legal_actions are authoritative. "
                   "AOS: normal movement and charging use separate windows, terrain can affect attacks, "
                   "and objectives determine VP. Use the board and roster below.\n" + canonical(static))


def dynamic_context(decision, feedback: str = "") -> dict:
    state = decision.state
    battle = isinstance(state, BattleState)
    focus = focus_unit(state)
    summary = []
    roster = {unit.id: unit for unit in state.units}
    board_models = {unit.id: occupied_models(unit) for unit in state.units}
    related = [focus] if focus else list(dict.fromkeys(
        getattr(action.command, field, None)
        for action in decision.actions for field in ("unit_id", "attacker_id", "caster_id")
        if getattr(action.command, field, None) in roster
    ))
    related = [key for key in related if key and board_models.get(key)][:4]
    # Resolve each cross-side pair at most once, without an all-model distance matrix.
    near: dict[str, set[str]] = {key: set() for key in roster}
    walls = None
    combat_range = state.battleplan.combat_range if battle else 3.0
    if battle:
        from .geometry import board_polygons
        from .squadplay import visible
        walls = board_polygons(state.board)
        living = [unit for unit in state.units if board_models[unit.id]]
        boxes = {}
        for unit in living:
            bounds = [model[3].bounds for model in board_models[unit.id]]
            boxes[unit.id] = (min(row[0] for row in bounds), min(row[1] for row in bounds),
                              max(row[2] for row in bounds), max(row[3] for row in bounds))
        for index, unit in enumerate(living):
            if unit.static_manifestation and state.phase != "combat":
                continue
            for other in living[:index]:
                if unit.side == other.side or (other.static_manifestation and state.phase != "combat"):
                    continue
                a_box, b_box = boxes[unit.id], boxes[other.id]
                if (max(a_box[0] - b_box[2], b_box[0] - a_box[2], a_box[1] - b_box[3], b_box[1] - a_box[3])
                        >= combat_range):
                    continue
                if any(a[3].distance(b[3]) < combat_range - EPSILON and visible(a, b, walls)
                       for a in board_models[unit.id] for b in board_models[other.id]):
                    near[unit.id].add(other.id)
                    near[other.id].add(unit.id)
    for unit in state.units:
        if unit.location != "field":
            summary.append({"id": unit.id, "status": unit.location})
            continue
        row = {"id": unit.id, "xy": unit.position, "models": [len(unit.living_models), len(unit.models)]
               if unit.models else [int(bool(unit.health)), 1], "hp": [unit.health, unit.max_health], "z": unit.elevation}
        if battle:
            status = [order_of(state, unit), *(["engaged"] if near[unit.id] else ()),
                      *(["acted"] if unit.id in state.acted_units else ()),
                      *(["ran_or_retreated"] if unit.id in state.ran_or_retreated else ()),
                      *(["charged"] if unit.id in state.charged_units else ())]
            row["status"] = status
            row["mods"] = [[mod.stat, mod.delta, mod.scope] for mod in state.modifiers if mod.target_id == unit.id
                           and (mod.scope == "next_turn" or mod.expires_after_turn >= state.turn)]
            if unit.summons:
                row["manifestation"] = unit.summons
        summary.append(row)
    season = season_v10.is_season(state)
    distances = {}
    for key in related:
        poses = board_models[key]
        objectives = []
        for point in season_v10.live_objectives(state):
            edge = min(model[3].distance(Point(point.center)) for model in poses)
            objectives.append((max(0., edge - point.marker_diameter_mm / 50.8) if season else edge, point.id))
        objectives = sorted(objectives)[:4]
        targets = sorted((min(separation(a, b) for a in poses for b in board_models[other.id]), other.id)
                         for other in state.units if other.side != roster[key].side and board_models[other.id])[:3]
        distances[key] = {"objective_marker_edge_xy" if season else "objectives_xy": [[oid, round(gap, 2)] for gap, oid in objectives],
                          "enemies": [[oid, round(gap, 2)] for gap, oid in targets]}
    data = {"side": decision.side, "round": state.battle_round, "turn": state.turn, "phase": state.decision_kind,
            "turn_owner": state.active_side, "version": state.version, "window_id": state.window_id,
            "cp": state.cp.model_dump(), "vp": state.vp.model_dump(), "units": summary,
            "objectives": {point.objective_id: point.owner for point in state.objectives},
            "distances": distances, "legal_actions": {number: action.label for number, action in enumerate(decision.actions, 1)}}
    if season_v10.is_season(state):
        projected = season_v10.contests(state)
        data["season"] = {"underdog": state.round_underdog, "primary_vp": state.primary_vp.model_dump(),
                          "tactic_vp": state.tactic_vp.model_dump(),
                          "projected_objective_owners": {row.objective_id: row.owner for row in projected},
                          "tactics": {side: season_v10.card_status(state, side, resolved=projected) for side in ("red", "blue")}}
    from . import aqshy
    if aqshy.enabled(state):
        data["aqshy"] = {
            "fury": state.fury_level.model_dump() if state.fury_level else None,
            "rage_dice": state.rage_dice.model_dump() if state.rage_dice else None,
            "terrain_control": {row.terrain_id: row.owner for row in state.terrain_control},
            "removed_objectives": state.removed_objective_ids,
            "battle_tactics_allowed": aqshy.tactics_allowed(state),
            "post_ward_damage": state.pain_window.remaining if state.pain_window else None,
            "place_of_power": state.aqshy_turn.model_dump() if state.aqshy_turn else None,
        }
        from . import aqshy_official
        if aqshy_official.enabled(state):
            data["aqshy"].update(
                battle_marks=[mark.model_dump() for mark in state.battle_marks],
                emberstone={row.unit_id: row.count for row in state.emberstone},
                coveted_pair=(aqshy_official.coveted(state) if state.battleplan.id == "whats_yours_is_ours" else None),
                flaming_terrain=state.flaming_terrain,
            )
    for name in ("pending", "attack_counts", "charge", "maneuver", "rally", "fight", "magic", "power_through"):
        if (window := getattr(state, name, None)) is not None:
            data[name] = window.model_dump(mode="json")
    if getattr(state, "pools", ()):
        data["damage_pools"] = [{"target_id": pool.target_id, "amount": pool.amount} for pool in state.pools]
    if battle and state.rules_revision >= 12:
        from . import damage_v12
        from .model import ChargeDiceDelta
        data["rule_modifiers"] = [row.model_dump(mode="json") for row in state.rule_modifiers]
        data["rule_uses"] = state.rule_uses
        from .terrain_geometry import live_terrain, shape
        data["faction_terrain"] = [
            {"id": unit.id, "side": unit.side, "health": unit.health, "kind": unit.terrain_profile.kind,
             "vertices": tuple(shape(unit).exterior.coords)[:-1], "cover": unit.terrain_profile.cover,
             "impassable": unit.terrain_profile.impassable, "no_stop": unit.terrain_profile.no_stop,
             "transit_damage": unit.terrain_profile.transit_damage}
            for unit in live_terrain(state)]
        if state.round_abilities:
            data["start_of_round"] = state.round_abilities.model_dump(mode="json")
        if state.damage_plan:
            data["damage_pools"] = [{"pool_id": row.pool_id, "source": row.source,
                                      "target_id": row.pool.target_id, "amount": row.pool.amount}
                                     for row in damage_v12.choices(state)]
    if getattr(state, "damage_window", None):
        hit = state.damage_window.damage
        data["damage_to_allocate"] = {"target": hit.target_id, "amount": getattr(hit, "damage_allocated", None) or getattr(hit, "amount", 0)}
    if battle and state.rituals:
        data["rituals"] = [row.model_dump(mode="json") for row in state.rituals]
    if warscroll_v11.enabled(state):
        data["warscrolls"] = {"shards_armed": state.shards_armed, "delayed_backlash": state.backlash,
                              "set_up_this_turn": state.set_up_this_turn,
                              "reduced_charge_dice": ([row.unit_id for row in state.rule_modifiers if isinstance(row.effect, ChargeDiceDelta)]
                                                      if state.rules_revision >= 12 else
                                                      [row.unit_id for row in state.charge_dice_penalties])}
    if decision.committed_action:
        data["previous_action"] = decision.committed_action
    if feedback:
        data["previous_error"] = feedback
    return data
