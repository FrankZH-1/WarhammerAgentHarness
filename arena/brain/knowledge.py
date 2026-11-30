"""Match-local roster provenance and reusable static geometry and profiles."""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from math import cos, pi, sin
from types import MappingProxyType
from typing import Literal, Mapping

from shapely.geometry import Point as GeoPoint
from shapely.geometry.base import BaseGeometry

from .. import attack_math, dice, rules_v13
from ..geometry import board_polygons, terrain_polygons
from ..model import BattleState, ModelWeapon, Objective, Point, Side, Unit
from ..new_recruit import import_roster
from ..roster import base_catalog, match_name
from ..terrain_geometry import effective_board

PointProvenance = Literal["reviewed_base", "exported", "heuristic_fallback", "unknown"]
TacticalRole = Literal["HAMMER", "ANVIL", "SCREEN", "SNIPER", "CASTER_SUPPORT", "SCORER"]
ValuationKey = tuple[int, str | None, str]


@dataclass(frozen=True)
class PointValue:
    points: int | None
    provenance: PointProvenance
    catalogue_revisions: tuple[int, ...] = ()
    base_catalog: str | None = None
    estimate: float | None = None

    def ppd(self, damage: float) -> float | None:
        return 100 * damage / self.points if self.points else None


@dataclass(frozen=True)
class CostLine:
    side: Side
    category: Literal["enhancements", "faction_terrain", "auxiliaries"]
    node_id: str
    points: int
    source_digest: str


@dataclass(frozen=True)
class ForceValue:
    combat: float
    marginal: float
    origin: ValuationKey
    availability: str


def weapons(unit: Unit, *, living: bool) -> tuple[ModelWeapon, ...]:
    if unit.models:
        models = unit.living_models if living else unit.models
        return tuple(slot for model in models for slot in model.weapons)
    return tuple(ModelWeapon(name=mode, mode=mode, weapon=profile)
                 for mode, profile in (("ranged", unit.weapon), ("melee", unit.melee)) if profile)


@lru_cache(maxsize=1024)
def output_weight(slots: tuple[ModelWeapon, ...]) -> float:
    return sum(_mean(slot.weapon.attacks) * _mean(slot.weapon.damage)
               * (7 - slot.weapon.hit) * (7 - slot.weapon.wound) / 36 for slot in slots)


def _mean(amount):
    return sum(value * chance for value, chance in dice.parse(amount).pmf)


def _oc(unit: Unit, *, living: bool) -> int:
    models = unit.living_models if living else unit.models
    return unit.control * (len(models) if unit.models else 1) + int(
        any("Standard Bearer" in model.roles for model in models))


def _estimate(unit: Unit) -> float:
    slots = weapons(unit, living=False)
    output = max(output_weight(tuple(slot for slot in slots if slot.mode == mode)) for mode in ("ranged", "melee"))
    support = any(tag.upper() == "HERO" or tag.upper().startswith(("WIZARD", "PRIEST")) for tag in unit.keywords)
    ward_factor = 6 / max(1, unit.ward - 1) if unit.ward else 1
    return unit.max_health * (7 - unit.save) * ward_factor * 2.2 + output * 6.5 + _oc(unit, living=False) * 3 + 25 * support


@dataclass(frozen=True)
class ValuationTable:
    rules_revision: int
    sources: Mapping[Side, str]
    entries: Mapping[ValuationKey, PointValue]
    originals: Mapping[str, Unit]
    costs: tuple[CostLine, ...]

    @classmethod
    def build(cls, state: BattleState, roster_bytes: Mapping[Side, bytes] | None = None):
        sources = {source.side: source.source_sha256 for source in state.roster_sources}
        units = {unit.id: unit for unit in state.units}
        entries = {}
        costs = []
        catalogue = base_catalog(state.rules_revision) if roster_bytes else None
        for source in state.roster_sources:
            raw = (roster_bytes or {}).get(source.side)
            if raw is None or sha256(raw).hexdigest() != source.source_sha256 or catalogue.version != source.base_catalog:
                continue
            imported = import_roster(raw, source.side, catalogue=catalogue, include_faction_terrain=True,
                                     rules_revision=state.rules_revision)
            if imported.point_breakdown is None:
                continue
            profiles = {}
            for row in catalogue.profiles:
                if match_name(row.faction) == match_name(source.faction) and row.profile == "standard":
                    profiles.setdefault(match_name(row.unit), row)
            for row in imported.point_breakdown["units"]:
                profile = profiles.get(match_name(row["name"]))
                reviewed = profile is not None and profile.points is not None and profile.unit_size is not None
                key = state.rules_revision, source.source_sha256, f"{source.side}:{row['node_id']}"
                entries[key] = PointValue(row["points"], "reviewed_base" if reviewed else "exported",
                                          source.catalogue_revisions, source.base_catalog)
            for category in ("enhancements", "faction_terrain", "auxiliaries"):
                for row in imported.point_breakdown[category]:
                    costs.append(CostLine(source.side, category, row["node_id"], row["points"], source.source_sha256))
        for unit in state.units:
            if unit.replacement_of or rules_v13.is_manifestation(unit) or unit.faction_terrain:
                continue
            key = state.rules_revision, sources.get(unit.side), unit.id
            if key not in entries:
                entries[key] = PointValue(None, "heuristic_fallback", estimate=_estimate(unit))
        return cls(state.rules_revision, MappingProxyType(sources), MappingProxyType(entries),
                   MappingProxyType(units), tuple(costs))

    def key(self, unit: Unit):
        origin = unit
        seen = {unit.id}
        while origin.replacement_of and origin.replacement_of not in seen:
            original_id = origin.replacement_of
            if original_id not in self.originals:
                return self.rules_revision, self.sources.get(unit.side), original_id
            seen.add(original_id)
            origin = self.originals[original_id]
        return self.rules_revision, self.sources.get(unit.side), origin.id

    def points(self, unit):
        key = self.key(unit)
        if rules_v13.is_manifestation(unit):
            return PointValue(0, "unknown")
        if unit.faction_terrain:
            profile_id = unit.terrain_profile.id if unit.terrain_profile else unit.id
            line = next((row for row in self.costs if row.side == unit.side and row.category == "faction_terrain"
                         and f"{row.side}:{row.node_id}" == profile_id), None)
            if line is not None and unit.id == profile_id:
                return PointValue(line.points, "exported")
            # A runtime instance of a roster terrain profile incurs no new cost.
            if line is not None or (unit.terrain_profile and unit.terrain_profile.kind == "gnawhole"):
                return PointValue(0, "unknown")
            return PointValue(None, "unknown")
        return self.entries.get(key, PointValue(None, "unknown"))

    def value(self, unit: Unit, state: BattleState) -> ForceValue:
        key = self.key(unit)
        if not unit.health or unit.location == "lost_reserve" or unit.id in state.exhausted_reserves:
            return ForceValue(0., 0., key, "unavailable")
        reserve = unit.location == "reserve"
        if reserve:
            arrival = unit.reserve_arrival
            expiry = state.battleplan.reserve_expiry_round
            if (arrival is None or arrival.earliest_round > state.battleplan.rounds
                    or arrival.source == "deploy" and expiry is not None
                    and max(arrival.earliest_round, state.battle_round) >= expiry):
                return ForceValue(0., 0., key, "unavailable")
        base = self.originals.get(key[2], unit)
        point = self.points(unit)
        price = point.points if point.points is not None else point.estimate
        health = min(1., unit.health / base.max_health)
        original_output = output_weight(weapons(base, living=False))
        original_oc = _oc(base, living=False)
        # Square-root or casualty modelling belongs to the search layer. Keep the
        # material components linear against the original purchased formation.
        strength = (health + (min(1., output_weight(weapons(unit, living=True)) / original_output)
                              if original_output else health)
                    + (min(1., _oc(unit, living=True) / original_oc) if original_oc else health)) / 3
        if not unit.faction_terrain and not rules_v13.is_manifestation(unit):
            # Preserve a small presence premium for the final surviving model,
            # scaled to half formations instead of recreating a full purchase.
            presence = min(1., unit.max_health / base.max_health)
            strength = .9 * strength + .1 * presence
        if reserve:
            strength *= .65
        marginal = rules_v13.is_manifestation(unit) or price == 0 or (unit.faction_terrain and price is None)
        return ForceValue(0. if marginal else (price if price is not None else _estimate(base)) * strength,
                          .2 * _estimate(base) * strength if marginal else 0., key,
                          "reserve" if reserve else "field")


@dataclass(frozen=True)
class BoardTopology:
    objectives: tuple[tuple[Objective, BaseGeometry], ...]
    cover: tuple[tuple[str, str, BaseGeometry], ...]
    route_obstacles: tuple[BaseGeometry, ...]


@lru_cache(maxsize=24)
def _topology(board, rules_config, objective_set) -> BoardTopology:
    circles = tuple((obj, GeoPoint(obj.center).buffer(obj.display_radius)) for obj in objective_set)
    terrain = terrain_polygons(board)
    slots = tuple((obj.id, region.id, overlap) for obj, circle in circles for region, shape in terrain
                  if (region.cover or region.obscuring) and not (overlap := circle.intersection(shape)).is_empty)
    obstacles = (*board_polygons(board), *(shape for region, shape in terrain if region.blocks_landing))
    return BoardTopology(circles, slots, obstacles)


def board_topology(state: BattleState) -> BoardTopology:
    return _topology(state.board, (state.rules_revision, state.battleplan), state.board.objectives)


@dataclass(frozen=True)
class TopologyOverlay:
    removed_objective_ids: frozenset[str]
    added_terrain: tuple[tuple[str, BaseGeometry], ...]
    added_cover: tuple[tuple[str, str, BaseGeometry], ...]
    route_obstacles: tuple[BaseGeometry, ...]


def topology_overlay(state: BattleState, topology: BoardTopology) -> TopologyOverlay:
    static_ids = {row.id for row in state.board.terrain}
    dynamic = tuple((row, area) for row, area in terrain_polygons(effective_board(state)) if row.id not in static_ids)
    removed = frozenset(state.removed_objective_ids)
    cover = tuple((obj.id, row.id, overlap) for obj, circle in topology.objectives if obj.id not in removed
                  for row, area in dynamic if (row.cover or row.obscuring)
                  and not (overlap := circle.intersection(area)).is_empty)
    return TopologyOverlay(removed, tuple((row.id, area) for row, area in dynamic), cover,
                           tuple(area for row, area in dynamic if row.blocks_landing))


def objective_slots(objective: Objective, base_radius: float) -> tuple[Point, ...]:
    radius = max(0., objective.display_radius + base_radius - .2)
    x, y = objective.center
    return ((x, y), *((x + radius * cos(i * pi / 4), y + radius * sin(i * pi / 4)) for i in range(8)))


def roles(unit: Unit) -> tuple[TacticalRole, ...]:
    slots = weapons(unit, living=False)
    tags = {tag.upper() for tag in unit.keywords}
    picks = []
    if any(tag == "HERO" or tag.startswith(("WIZARD", "PRIEST")) for tag in tags):
        picks.append("CASTER_SUPPORT")
    if any(slot.mode == "ranged" and slot.weapon.range >= 12 for slot in slots):
        picks.append("SNIPER")
    if output_weight(tuple(slot for slot in slots if slot.mode == "melee")) >= 3:
        picks.append("HAMMER")
    if len(unit.models) >= 7:
        picks.append("SCREEN")
    if unit.save <= 4 or unit.max_health >= 12:
        picks.append("ANVIL")
    if not picks or unit.move >= 7 or _oc(unit, living=False) >= 4:
        picks.append("SCORER")
    return tuple(picks)


def _static_damage(attacker, target, mode, revision):
    if attacker.models:
        groups = (model.weapons for model in attacker.models)
    else:
        groups = (weapons(attacker, living=False),)
    total = 0.
    for slots in groups:
        exclusive = {}
        for slot in slots:
            if slot.mode != mode:
                continue
            weapon = slot.weapon
            crit = next((trait for trait in rules_v13.CRITS if trait in slot.traits), None)
            batch = attack_math.AttackBatch("", slot, weapon.attacks, 0, 0, -weapon.rend,
                                            revision=revision, selected_crit=crit)
            expectation = sum(i * p for i, p in enumerate(attack_math.attack_die(batch, target.save, target.ward, target.ward)))
            value = _mean(weapon.attacks) * expectation
            if slot.choice_group:
                exclusive[slot.choice_group] = max(value, exclusive.get(slot.choice_group, 0.))
            else:
                total += value
        total += sum(exclusive.values())
    return total


@dataclass(frozen=True)
class MatchupMatrix:
    profiles: Mapping[str, tuple[ModelWeapon, ...]]
    baseline_damage: Mapping[tuple[str, str, str], float]


@dataclass(frozen=True)
class MatchKnowledge:
    valuations: ValuationTable
    topology: BoardTopology
    matchups: MatchupMatrix
    roles: Mapping[str, tuple[TacticalRole, ...]]

    @classmethod
    def build(cls, state: BattleState, roster_bytes: Mapping[Side, bytes] | None = None):
        profiles = {unit.id: weapons(unit, living=False) for unit in state.units}
        matrix = {(attacker.id, target.id, mode): _static_damage(attacker, target, mode, state.rules_revision)
                  for attacker in state.units for target in state.units if attacker.side != target.side
                  for mode in ("ranged", "melee")}
        return cls(ValuationTable.build(state, roster_bytes), board_topology(state),
                   MatchupMatrix(MappingProxyType(profiles), MappingProxyType(matrix)),
                   MappingProxyType({unit.id: roles(unit) for unit in state.units}))
