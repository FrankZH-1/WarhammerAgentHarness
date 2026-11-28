"""Official Aqshy battle tactics and end-of-battle evaluation."""
from functools import cached_property
from itertools import combinations, product

from shapely.geometry import Point, box

from . import season_v10
from .aqshy_registry import CARD_IDS
from .geometry import EPSILON, board_polygons, terrain_polygons
from .model import BattleTacticCompleted, GloriousVictory
from .obscuring import blocks_visibility
from .rules_v13 import is_manifestation, keyword
from .squadplay import engaged_units, occupied_models, separation, visible

TITLES = dict(zip(CARD_IDS, (
    ("Master of Arms", "Break Their Defences", "No Survivors"),
    ("Search Every Inch", "Quick Pursuit", "Bring Them In"),
    ("Ambuscade", "Surround the Enemy", "Claim What's Yours"),
    ("Daring Rescue", "Command From the Front", "Hero of Legend"),
    ("Form a Wall", "Outpost Resupply", "Repel the Attackers"),
    ("Keep the Enemy Close", "Feign Weakness", "Execute the Plan"),
), strict=True))


def real_unit(unit):
    return not (is_manifestation(unit) or unit.faction_terrain)


def hero(unit):
    return any(keyword(tag) == "HERO" for tag in unit.keywords)


def marked(state, side, kind):
    return next((row.target_id for row in state.battle_marks if row.side == side and row.kind == kind), None)


def engagement(state, unit):
    return engaged_units(state, unit, state.battleplan.combat_range)


def marker_shape(point):
    return Point(point.center).buffer(point.marker_diameter_mm / 50.8, quad_segs=64)


def bases(unit):
    return tuple(row[3] for row in occupied_models(unit))


def wholly_outside(unit, area):
    return all(not base.intersects(area) for base in bases(unit))


def unit_distance(left, right):
    return min((separation(a, b) for a, b in product(occupied_models(left), occupied_models(right))), default=float("inf"))


def within_visible(state, observer, target, distance):
    from .attack_v8 import targeting_rows
    sources, targets = targeting_rows(state, observer), targeting_rows(state, target)
    if blocks_visibility(state, observer, target, sources, targets):
        return False
    walls = board_polygons(state.board)
    return any(separation(a, b) <= distance + EPSILON and visible(a, b, walls)
               for a, b in product(sources, targets))


def separate_choices(groups, budget=None):
    """Find distinct claimants, optionally limiting the number drawn from recent setups."""
    if not groups:
        return True
    pool, *tail = sorted(groups, key=len)
    for unit in pool:
        cost = int(budget is not None and unit in budget[1])
        if budget is not None and cost > budget[0]:
            continue
        if separate_choices([row - {unit} for row in tail],
                            None if budget is None else (budget[0] - cost, budget[1])):
            return True
    return False


class Tactics:
    def __init__(self, state, side, objectives, terrain):
        self.state, self.side = state, side
        self.ledger = state.turn_ledger
        self.units = {u.id: u for u in state.units if u.on_field and real_unit(u)}
        self.friends = tuple(u for u in self.units.values() if u.side == side)
        self.enemies = tuple(u for u in self.units.values() if u.side != side)
        self.held = {row.objective_id for row in objectives if row.owner == side}
        self.terrain = {row.terrain_id for row in terrain if row.owner == side}
        self.points = {row.id: row for row in season_v10.live_objectives(state)}
        self.zones = season_v10.polygons(state.battleplan.season, state.board)
        self.home = self.zones[side]
        self.away = self.zones[season_v10.other(side)]
        self.center = Point(30, 22)
        self._engaged = {}

    def engaged(self, unit):
        if unit.id not in self._engaged:
            self._engaged[unit.id] = {enemy.id for enemy in engagement(self.state, unit)}
        return self._engaged[unit.id]

    def claim(self, point, units):
        return {unit.id for unit in units
                if any(season_v10.contests_model(self.points[point], row) for row in occupied_models(unit))}

    @cached_property
    def setup_units(self):
        return set(self.ledger.setup_units)

    @cached_property
    def away_points(self):
        return {key for key, point in self.points.items() if marker_shape(point).intersects(self.away)}

    def complete(self, card, tier):
        match card, tier:
            case "blazing_onslaught", 0:
                return any(sum(row.unit_id == unit.id for row in self.ledger.damage_phases) >= 3
                           for unit in self.state.units if unit.side != self.side and real_unit(unit))
            case "blazing_onslaught", (1 | 2):
                return (marked(self.state, season_v10.other(self.side), "hideout") in self.terrain
                        and (tier == 1 or sum(row.side != self.side for row in self.ledger.deaths) >= 2))
            case "burning_for_vengeance", 0:
                quarters = (box(x, y, x+30, y+22) for y in (0, 22) for x in (0, 30))
                candidates = [u for u in self.friends
                              if all(base.distance(self.center) > 9 + EPSILON for base in bases(u))]
                return separate_choices([{u.id for u in candidates if season_v10.unit_in(u, area, wholly=True)}
                                         for area in quarters], (1, self.setup_units))
            case "burning_for_vengeance", (1 | 2):
                fugitive = self.units.get(marked(self.state, self.side, "fugitive"))
                if fugitive is not None:
                    if tier == 1:
                        return sum(not self.engaged(u) and unit_distance(u, fugitive) <= 12 + EPSILON
                                   for u in self.friends) >= 3
                    return sum(fugitive.id in self.engaged(u) for u in self.friends) >= 3
                return tier == 1 or any(not marker_shape(point).intersects(self.home)
                                        and len(self.claim(key, self.friends)) >= 3 for key, point in self.points.items())
            case "flanking_firestorm", 0:
                from .aqshy import terrain_reach
                candidates = [u for u in self.friends if u.id not in self.setup_units
                              and all(base.distance(self.home) > 6 + EPSILON for base in bases(u))]
                claims = [self.claim(key, candidates) for key in self.held]
                claims.extend({u.id for u in candidates if key in terrain_reach(self.state, u)} for key in self.terrain)
                return any(separate_choices([a, b]) for a, b in combinations(claims, 2))
            case "flanking_firestorm", 1:
                candidates = [u for u in self.friends if u.id not in self.setup_units and wholly_outside(u, self.home)]
                claims = [{u.id for u in candidates if min(base.distance(Point(x, y)) for base in bases(u)) <= 9 + EPSILON}
                          for x, y in product((0, 60), (0, 44))]
                return any(separate_choices([a, b]) for a, b in combinations(claims, 2))
            case "flanking_firestorm", 2:
                return (sum(season_v10.unit_in(u, self.away) for u in self.friends)
                        > sum(season_v10.unit_in(u, self.away) for u in self.enemies)
                        and any(hero(u) and season_v10.unit_in(u, self.away, wholly=True) for u in self.friends))
            case "legend_of_the_parch", 0:
                return any(row.side != self.side and row.charged_melee and row.started_engaged for row in self.ledger.deaths)
            case "legend_of_the_parch", 1:
                heroes = [u for u in self.friends if hero(u)]
                targets = [u for u in self.state.units if u.on_field and u.side != self.side and not u.faction_terrain]
                return (len(heroes) >= 2
                        and not any(u.side == self.side and hero(u) and u.location == "reserve" for u in self.state.units)
                        and not any(row.side == self.side and row.hero for row in self.ledger.deaths)
                        and all(any(within_visible(self.state, u, enemy, 9) for enemy in targets) for u in heroes))
            case "legend_of_the_parch", 2:
                previous = {row.objective_id for row in self.ledger.starting_objectives if row.owner == self.side}
                return any(not marker_shape(self.points[key]).intersects(self.home)
                           and self.claim(key, (u for u in self.friends if hero(u))) for key in self.held - previous)
            case "siege_of_ashes", 0:
                candidates = [u for u in self.friends if wholly_outside(u, self.home)
                              and season_v10.unit_in(u, self.home.buffer(6, quad_segs=64), wholly=True)]
                return any(unit_distance(a, b) <= 3 + EPSILON for a, b in combinations(candidates, 2))
            case "siege_of_ashes", 1:
                static = [u for u in self.friends if u.id not in self.ledger.move_units]
                charged = [u for u in self.friends if u.id in self.ledger.charged_units]
                return any(separate_choices([self.claim(key, static), self.claim(key, charged)])
                           for key in self.away_points & self.held)
            case "siege_of_ashes", 2:
                return sum(not self.engaged(u) and min(base.distance(self.center) for base in bases(u)) <= 3 + EPSILON
                           for u in self.friends) >= 3
            case "smokescreen", 0:
                return any(self.claim(key, self.enemies) for key in self.held)
            case "smokescreen", 1:
                deaths = self.ledger.deaths
                return sum(row.side == self.side for row in deaths) > sum(row.side != self.side for row in deaths)
            case "smokescreen", 2:
                return bool(self.away_points) and self.away_points <= self.held
        raise ValueError("unknown Aqshy tactic")


def scored(state, objectives, terrain):
    from .aqshy import tactics_allowed
    if not state.turn_ledger or not tactics_allowed(state):
        return ()
    side = state.active_side
    evaluation = Tactics(state, side, objectives, terrain)
    return tuple(BattleTacticCompleted(side=side, card_id=row.card_id, stage=season_v10.STAGES[row.completed])
                 for row in state.turn_ledger.starting_cards if row.side == side and row.completed < 3
                 and evaluation.complete(row.card_id, row.completed))


def glorious_victory(state):
    gap = state.vp.red - state.vp.blue
    if gap:
        return GloriousVictory(result="major" if abs(gap) >= 5 else "minor", winner="red" if gap > 0 else "blue")
    difference = sum(row.completed * (1 if row.side == "red" else -1) for row in state.tactics)
    return (GloriousVictory(result="minor", winner="red" if difference > 0 else "blue")
            if difference else GloriousVictory(result="draw"))
