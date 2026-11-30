"""Inspectable v13 evaluation using the current engine's scoring and damage queries."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, fsum
from typing import Literal

from shapely.geometry import LineString

from .. import advanced_v9, aqshy, aqshy_official, attack_math, attack_v8, combat_v8, season_v10, tactics, warscroll_v11
from ..battle import score
from ..model import BattleState, BattleTacticCompleted, ObjectivesResolved, PrimaryScored, Side, TerrainControlResolved
from ..obscuring import obscured
from .knowledge import ValuationTable

AttackMode = Literal["ranged", "melee"]


@dataclass(frozen=True)
class ScoreProjection:
    objectives: tuple
    terrain: tuple
    primary: tuple[int, int]
    tactics: tuple[int, int]
    ended: bool


@dataclass(frozen=True)
class ScoreBreakdown:
    value: float
    actual_vp: float
    projected_primary: float
    tactic_progress: float
    material: float
    marginal_entities: float
    position: float
    exposure: float
    cp_value: float
    projection: ScoreProjection


def projected_control(state: BattleState) -> ScoreProjection:
    ended = state.phase == "complete" or state.glorious_victory is not None
    if ended:
        return ScoreProjection(state.objectives, state.terrain_control, (0, 0), (0, 0), True)
    if not season_v10.is_season(state):
        result = score(state)
        return ScoreProjection(result.objectives, (), (result.awarded.red, result.awarded.blue), (0, 0), False)
    if state.turn_ledger is None:
        terrain = aqshy.terrain_contests(state) if aqshy.enabled(state) else ()
        return ScoreProjection(season_v10.contests(state), terrain, (0, 0), (0, 0), False)
    events = season_v10.end_scoring(state)
    objectives = next(event.objectives for event in events if isinstance(event, ObjectivesResolved))
    terrain = next((event.terrain for event in events if isinstance(event, TerrainControlResolved)), ())
    primary = tuple(sum(event.vp for event in events if isinstance(event, PrimaryScored) and event.side == side)
                    for side in ("red", "blue"))
    cards = tuple(sum(event.vp for event in events if isinstance(event, BattleTacticCompleted) and event.side == side)
                  for side in ("red", "blue"))
    return ScoreProjection(objectives, terrain, primary, cards, False)


def damage_forecast(state, attacker_id, target_id, *, attack_mode: AttackMode, ability_source: str,
                    geometry=None):
    if geometry is not None and geometry.state != state:
        raise ValueError("geometry belongs to a different battle snapshot")
    attacker, target = state.get_unit(attacker_id), state.get_unit(target_id)
    if not attacker.on_field or not target.on_field or attacker.side == target.side:
        return (1.,)
    lock = state.attack_counts
    pending = state.pending
    if pending and pending.attacker_id == attacker_id and pending.allocations:
        profiles = advanced_v9.allocated_batches(state, pending).get(target_id, ())
    elif lock and lock.attacker_id == attacker_id:
        options = advanced_v9.attack_options(state, attacker, covering=lock.covering,
                                             attack_mode=lock.attack_mode, ability_source=lock.ability_source)
        profiles = tuple(advanced_v9.lock_options(options, lock).get(target_id, {}).values())
    else:
        geometry = geometry if geometry is not None else attack_v8.AttackGeometry(state)
        covering = ability_source == "covering_fire"
        slots = attack_v8.attack_profiles(state, attacker, target, geometry, covering=covering, attack_mode=attack_mode)
        # Identify the actual slots, including visually identical profiles.
        profiles = tuple(attack_math.batches(state, attacker, target, profiles=slots, covering=covering,
                                              attack_mode=attack_mode, ability_source=ability_source))
        options = {target_id: {(row.model_id, row.slot_id): row for row in profiles}}
        profiles = tuple(advanced_v9.select_weapons(options, advanced_v9.default_weapon_choices(options))
                         .get(target_id, {}).values())
    return attack_math.attack_distribution(state, attacker, target, profiles,
                                            attack_mode=attack_mode, ability_source=ability_source)


def expected_damage(distribution):
    return fsum(index * probability for index, probability in enumerate(distribution))


@dataclass(frozen=True)
class _Snapshot:
    projection: ScoreProjection
    position: tuple[float, float]
    attacks: tuple[float, float]
    charge_pressure: tuple[float, float]
    defence_eligible: tuple[bool, bool]


def _position_features(state, unit, field, geometry, objectives):
    position = int(obscured(state, unit)) + int(attack_v8.guarded(state, unit, geometry))
    if not season_v10.eligible(unit):
        return float(position)
    if objectives:
        distance = min(max(0., tactics.objective_distance(state, point, unit) -
                           (point.contest_range_inches or point.display_radius)) for point in objectives)
        position += .5 / (1. + distance / max(1., unit.move))
    if "HERO" in {tag.upper() for tag in unit.keywords}:
        enemies = [enemy for enemy in field if enemy.side != unit.side and geometry.reach[enemy.id]["melee"]
                   and geometry.close(enemy, unit, enemy.move + 12.)]
        if enemies:
            enemy = min(enemies, key=lambda other: geometry.distance(unit, other))
            approach = LineString((unit.position, enemy.position))
            # A real friendly footprint blocks this direct lane. Alternate
            # approaches are still possible and belong to candidate search.
            position += .5 * any(base.intersects(approach)
                                 for ally in field if ally.side == unit.side and ally.id != unit.id
                                 and season_v10.eligible(ally) and geometry.distance(unit, ally) >= 3.2
                                 for _, _, _, base in geometry.rows[ally.id])
    return position


def _snapshot(state: BattleState) -> _Snapshot:
    projection = projected_control(state)
    if projection.ended:
        return _Snapshot(projection, (0., 0.), (0., 0.), (0., 0.), (False, False))
    geometry = attack_v8.AttackGeometry(state)
    field = tuple(unit for unit in state.units if unit.on_field)
    sides = ("red", "blue")
    objectives = season_v10.live_objectives(state)
    position = tuple(sum(_position_features(state, unit, field, geometry, objectives)
                         for unit in field if unit.side == side) for side in sides)
    defence = tuple(any(combat_v8.command_available(state, unit, "all_out_defence")
                        for unit in field if unit.side == side) for side in sides)
    potential = dict.fromkeys(("red", "blue"), 0.)
    charge = dict.fromkeys(("red", "blue"), 0.)
    for unit in field:
        best = charge_chance = 0.
        for enemy in field:
            if enemy.side == unit.side:
                continue
            if geometry.reach[unit.id]["melee"] and not unit.faction_terrain and geometry.close(unit, enemy, 18.):
                charge_chance = max(charge_chance, assess_charge_exposure(state, unit, enemy, geometry))
            for mode, source in (("ranged", "shoot"), ("melee", "fight")):
                if geometry.can_reach(unit, enemy, mode == "melee", state.battleplan.combat_range):
                    predicted = damage_forecast(state, unit.id, enemy.id, attack_mode=mode,
                                                ability_source=source, geometry=geometry)
                    best = max(best, expected_damage(predicted))
        potential[unit.side] += best
        charge[unit.side] += charge_chance
    return _Snapshot(projection, position, (potential["red"], potential["blue"]),
                     (charge["red"], charge["blue"]), defence)


class Evaluator:
    def __init__(self, valuations: ValuationTable):
        self.valuations = valuations
        # BattleState is frozen and hashable. Its full value includes every
        # figure pose, terrain instance, rule modifier and window dependency.
        self._cached_snapshot = lru_cache(maxsize=32)(_snapshot)

    def cache_info(self):
        return self._cached_snapshot.cache_info()

    def evaluate(self, state: BattleState, side: Side) -> ScoreBreakdown:
        if state.rules_revision != self.valuations.rules_revision:
            raise ValueError("valuations belong to a different rules revision")
        if {source.side: source.source_sha256 for source in state.roster_sources} != self.valuations.sources:
            raise ValueError("valuations belong to different roster sources")
        facts = self._cached_snapshot(state)
        projection = facts.projection
        opponent = season_v10.other(side)
        own = 0 if side == "red" else 1
        enemy = 1 - own
        actual = state.vp.for_side(side) - state.vp.for_side(opponent)
        primary = projection.primary[own] - projection.primary[enemy]
        progress = sum(row.completed * (1 if row.side == side else -1) for row in state.tactics)
        cards = projection.tactics[own] - projection.tactics[enemy] + .25 * progress
        material = marginal = 0.
        for unit in state.units:
            value = self.valuations.value(unit, state)
            direction = 1 if unit.side == side else -1
            material += direction * value.combat
            marginal += direction * value.marginal
        control = sum(int(row.owner == side) - int(row.owner == opponent)
                      for row in (*projection.objectives, *projection.terrain))
        position = control + .25 * (facts.position[own] - facts.position[enemy])
        exposure = (facts.attacks[enemy] - facts.attacks[own]
                    + .5 * (facts.charge_pressure[enemy] - facts.charge_pressure[own]))
        # CP held before the other side can act is most valuable when it has
        # a legal attack. On the last scoring window round-end expiry is near.
        tempo = .25 if state.phase in {"end_turn", "score"} and state.turn % 2 == 0 else 1.
        cp = tempo * (state.cp.for_side(side) * (1 + facts.defence_eligible[own] * min(1., facts.attacks[enemy] / 6))
                      - state.cp.for_side(opponent) * (1 + facts.defence_eligible[enemy] * min(1., facts.attacks[own] / 6)))
        total = actual if projection.ended else (
            actual + .7 * primary + .6 * cards + .025 * (material + marginal)
            + .25 * position - .3 * exposure + .4 * cp)
        return ScoreBreakdown(total, actual, primary, cards, material, marginal, position, exposure, cp, projection)

    def tactical_cover(self, state, unit):
        """Value protection under the active rules, including legacy obscuring."""
        guards = .8 * attack_v8.guarded(state, unit)
        if aqshy_official.enabled(state):
            return guards + 1.4 * obscured(state, unit)
        if not any(region.obscuring for region in state.board.terrain):
            return guards
        geometry = attack_v8.AttackGeometry(state)
        enemies = (enemy for enemy in state.units if enemy.side != unit.side and enemy.on_field)
        woodland = max((sum(row["obscuring"] for _, row in protection) / len(protection)
                        for enemy in enemies
                        if (protection := tuple(attack_v8.protection(state, enemy, unit, False, geometry=geometry)))),
                       default=0.)
        return guards + 1.4 * woodland

    def cp_shadow(self, state, side):
        available = state.cp.for_side(side)
        return .45 if available <= 1 else .3


def assess_charge_exposure(state, attacker, target, geometry):
    """Optimistic charge chance from the current positions, before any move."""
    count = warscroll_v11.charge_dice(state, attacker)
    needed = max(count, ceil(geometry.distance(attacker, target) - state.battleplan.charge_finish_range))
    return tactics.charge_probability(needed, count, warscroll_v11.charge_reroll_available(state, attacker))
