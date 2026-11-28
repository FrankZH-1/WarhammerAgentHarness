"""Original season configuration and deterministic v10 adjudication."""
from functools import lru_cache
from hashlib import sha256
import json

from shapely.geometry import Point, Polygon, box

from .geometry import EPSILON
from .model import (
    AttackResolved, Battleplan, BattleState, BattleTacticCard, BattleTacticCompleted, Board,
    CardProgress, ChargeFinished, ChargeRolled, Contest, Counters, DeploymentZone, ManifestationPlaced,
    ManeuverStarted, MeleeKill, Moved, Objective, ObjectivesResolved, Obstacle, PowerThroughStarted,
    PrimaryRule, PrimaryScored, PriorityDecided, ReserveSetUp, RoundStarted, SeasonConfig, SnipersActivated,
    TacticTier, TerrainRegion, Territory, TurnLedger, TurnStarted, UnderdogDetermined,
)
from .squadplay import occupied_models

STALWART = "1cbc-55af-afbf-6165"
SNIPERS = "826-ccd8-49f5-d5e8"
STAGES = ("affray", "strike", "domination")
MAP_IDS = ("cross-valley", "twin-bastions", "diagonal-breakthrough")
CARD_IDS = ("midline", "wings", "charge-and-claim", "defence")
CARD_NAMES = dict(zip(CARD_IDS, ("中线推进", "两翼穿插", "接战夺地", "纵深防守"), strict=True))
INSTRUCTIONS = (
    ("实际争夺一个己方控制的中立点", "控制两个中立点并由不同友军分别争夺",
     "同时控制并实际争夺中立点及敌方领地点"),
    ("一支本回合未布置或重设的友军完整进入中立区", "两支符合前阶位置条件的友军完整位于不同象限",
     "两支本回合未布置或重设的友军完全离开己方领地且距不同桌角不超过9英寸，第三支友军争夺己方控制的中立点"),
    ("本回合成功冲锋的存活友军争夺目标点", "夺取敌方原控点并由本回合冲锋的友军争夺",
     "本回合成功冲锋的友军用近战攻击消灭敌军，且控点多于对方"),
    ("从回合开始保持己方领地点且有友军争夺", "从回合开始保持己方领地点及中立点，由不同友军争夺且两点无敌人争夺",
     "满足前阶条件并新夺取第三个目标点"),
)


def other(side):
    return "blue" if side == "red" else "red"


def is_season(state):
    return isinstance(state, BattleState) and state.rules_revision >= 10


def required_config(state):
    if state.battleplan.season is None:
        raise ValueError("v10 requires an original season configuration")
    return state.battleplan.season


def rectangle(x, y, width, height):
    return ((x, y), (x + width, y), (x + width, y + height), (x, y + height))


def rotate(vertices):
    return tuple((60. - x, 44. - y) for x, y in vertices)


def diagonal(limit):
    return ((0., 0.), (60. * limit, 0.), (0., 44. * limit))


def preset(key=MAP_IDS[0], *, threshold=11):
    if key == MAP_IDS[0]:
        name = "横谷争夺"
        land, deploy = rectangle(0., 0., 60., 16.), rectangle(0., 0., 60., 13.)
        centers = ((30., 10.), (30., 34.), (12., 22.), (30., 22.), (48., 22.))
        anchors = ((8., 18.), (20., 15.), (44., 17.), (24., 26.))
        points = (2, 2, 2)
        extra = ()
    elif key == MAP_IDS[1]:
        name = "双翼要塞"
        land, deploy = rectangle(0., 0., 23., 44.), rectangle(0., 0., 19., 44.)
        centers = ((12., 22.), (48., 22.), (30., 12.), (30., 32.))
        anchors = ((25., 7.), (22., 32.), (34., 22.), (14., 12.))
        points = (2, 1, 2)
        extra = (PrimaryRule(condition="hold_enemy", vp=1),)
    elif key == MAP_IDS[2]:
        name = "斜线突破"
        land, deploy = diagonal(.78), diagonal(.67)
        centers = ((17., 12.), (43., 32.), (18., 26.), (42., 18.), (30., 22.))
        anchors = ((12., 32.), (37., 12.), (20., 20.), (22., 8.))
        points = (2, 2, 1)
        extra = (PrimaryRule(condition="underdog_capture_neutral", vp=1),)
    else:
        raise ValueError(f"unknown season battleplan: {key}")
    terrain, walls = [], []
    features = (
        ("cover", "area", 4., 3., {"cover": True}),
        ("obscuring", "area", 6., 4., {"obscuring": True}),
        ("rough", "unstable", 4., 3., {"height": 1.5, "no_stop": True}),
        ("platform", "platform", 5., 4., {"height": 1.5, "elevation": 1.5}),
    )
    for (x, y), (label, kind, width, height, fields) in zip(anchors, features, strict=True):
        vertices = rectangle(x - width / 2, y - height / 2, width, height)
        for side, polygon in (("red", vertices), ("blue", rotate(vertices))):
            terrain.append(TerrainRegion(id=f"{label}-{side}", kind=kind, vertices=polygon, **fields))
    x, y = anchors[-1]
    wall = rectangle(x - 2.5, y - 2.6, 5., .6)
    walls.extend((Obstacle(name="plateau-wall-red", vertices=wall), Obstacle(name="plateau-wall-blue", vertices=rotate(wall))))
    board = Board(width=60., height=44., terrain=tuple(terrain), obstacles=tuple(walls), objectives=tuple(
        Objective(id=f"O{i}", center=center, marker_diameter_mm=40., contest_range_inches=3.)
        for i, center in enumerate(centers, 1)))
    cards = tuple(BattleTacticCard(id=card_id, name=CARD_NAMES[card_id], tiers=tuple(
        TacticTier(stage=stage, instruction=text) for stage, text in zip(STAGES, instructions, strict=True)))
        for card_id, instructions in zip(CARD_IDS, INSTRUCTIONS, strict=True))
    config = SeasonConfig(name=name, territories=(Territory(side="red", vertices=land), Territory(side="blue", vertices=rotate(land))),
                          deployment_zones=(DeploymentZone(side="red", vertices=deploy),
                                            DeploymentZone(side="blue", vertices=rotate(deploy))),
                          primary=tuple(PrimaryRule(condition=condition, vp=vp) for condition, vp in
                                        zip(("hold_one", "hold_two", "hold_more"), points, strict=True)) + extra,
                          cards=cards, seize_vp_threshold=threshold)
    return Battleplan(id=key, cp_per_round=4, season=config), board


def fields(names):
    return dict.fromkeys(names.split(), True)


ZONE = fields("side vertices")
BOARD = {**fields("width height"), "obstacles": {"__all__": fields("name vertices")},
         "terrain": {"__all__": fields("id vertices kind height elevation no_stop cover obscuring")},
         "objectives": {"__all__": fields("id center radius marker_diameter_mm contest_range_inches")}}
PLAN = {**fields("id rounds initial_tie_side cp_per_round vp_per_objective combat_range charge_finish_range reserve_expiry_round"),
        "season": {**fields("version source name primary_cap seize_vp_threshold"),
                   "territories": {"__all__": ZONE}, "deployment_zones": {"__all__": ZONE},
                   "primary": {"__all__": fields("condition vp")},
                   "cards": {"__all__": {**fields("id name"),
                                          "tiers": {"__all__": fields("stage instruction vp")}}}}}
CARD_PROGRESS = fields("side card_id completed")
INDEX = fields("id side owner_id source_hash")
EFFECT_FIELDS = {
    "damage": fields("kind amount"),
    "modifier": fields("kind stat delta"),
    "strike": fields("kind order"),
    "return_models": fields("kind amount"),
    "summon": fields("kind reserve_id"),
    "relocate": fields("kind protected"),
    "heal": fields("kind group"),
    "charge_dice": fields("kind"),
}
SPEC = fields("id name side kind source_hash threshold target range visible owner_id enhanced_at once_per_turn "
              "any_turn exclude_used_targets until_caster_next_turn caster_keyword")
RESERVE = {**fields("id side name max_health save min_enemy_gap placement_range banish_value"),
           "base": fields("length_mm width_mm"), "melee": fields("range attacks hit wound damage rend")}
V10_PACK = {**fields("version source source_hashes compiler unresolved native_rules"),
            "reserves": {"__all__": RESERVE},
            "season_abilities": {"__all__": INDEX}}
V11_PACK = {**V10_PACK, "warscroll_abilities": {"__all__": INDEX}}
V12_PACK = {**V11_PACK, "reviewed_rules": {"__all__": {**INDEX, "selection": True}}}


WEAPON_V12 = fields("range attacks hit wound damage rend")
BASE_V12 = fields("length_mm width_mm")
MODEL_V12 = {**fields("model_id position elevation angle_degrees max_health damage_taken roles"),
             "base": BASE_V12,
             "weapons": {"__all__": {**fields("name mode traits"), "weapon": WEAPON_V12}}}
TERRAIN_PROFILE_V12 = fields("id side name kind footprint footprint_source max_health save keywords height cover "
                             "obscuring pass_across no_stop impassable transit_damage")
UNIT_V12 = {
    **fields("id side position radius move max_health damage_taken control save ward elevation name keywords "
             "summons location health_characteristic faction_terrain terrain_yaw is_replacement replacement_of "
             "garrison_terrain_id coherency_distance"),
    "weapon": WEAPON_V12, "melee": WEAPON_V12,
    "abilities": {"__all__": fields("id label cp_cost stat delta")},
    "models": {"__all__": MODEL_V12},
    "terrain_profile": TERRAIN_PROFILE_V12,
    "reserve_arrival": fields("source min_enemy_gap earliest_round"),
}
ARMY_TRAIT_V12 = fields("side reviewed_rule_key source_revision")
ROSTER_SOURCE_V12 = fields("side name faction source_sha256 points game_system_revision catalogue_revisions "
                          "base_catalog selections deferred")


def project_spec(spec):
    def effect_fields(effect):
        if effect is None:
            return None
        if effect.kind not in EFFECT_FIELDS:
            raise ValueError("ability effect requires v13")
        return effect.model_dump(mode="json", include=EFFECT_FIELDS[effect.kind])

    return {**spec.model_dump(mode="json", include=SPEC),
            "effect": effect_fields(spec.effect), "enhanced_effect": effect_fields(spec.enhanced_effect),
            "judge_choices": [effect_fields(effect) for effect in spec.judge_choices]}


def config_projection(state):
    pack = state.ability_pack
    revision = state.rules_revision
    if revision == 13:
        from .rules_v13 import legacy_omissions
        projection = state.model_dump(mode="json", exclude=legacy_omissions(state, legacy=False), include=fields(
            "board battleplan tactics ability_pack terrain_profiles army_traits units roster_sources rules_revision choose_casualties rule_modifiers"))
        projection["plan"] = projection.pop("battleplan")
        return projection
    pack_fields = {10: V10_PACK, 11: V11_PACK, 12: V12_PACK}[revision]
    pack_payload = ({**pack.model_dump(mode="json", include=pack_fields),
                     "entries": [project_spec(spec) for spec in pack.entries]} if pack else None)
    result = {"board": state.board.model_dump(mode="json", include=BOARD),
              "plan": state.battleplan.model_dump(mode="json", include=PLAN),
              "tactics": [row.model_dump(mode="json", include=CARD_PROGRESS) for row in state.tactics],
              "ability_pack": pack_payload}
    if state.rules_revision == 12:
        result["terrain_profiles"] = [profile.model_dump(mode="json", include=TERRAIN_PROFILE_V12) for profile in state.terrain_profiles]
        result["army_traits"] = [grant.model_dump(mode="json", include=ARMY_TRAIT_V12) for grant in state.army_traits]
        result["rules_revision"] = state.rules_revision
        result["choose_casualties"] = state.choose_casualties
        result["units"] = [unit.model_dump(mode="json", include=UNIT_V12) for unit in state.units]
        result["roster_sources"] = [row.model_dump(mode="json", include=ROSTER_SOURCE_V12) for row in state.roster_sources]
    return result


def config_digest(state):
    return sha256(json.dumps(config_projection(state), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def select_cards(config, red, blue):
    result = []
    available = {card.id for card in config.cards}
    for side, cards in (("red", red), ("blue", blue)):
        if len(cards) != 2 or len(set(cards)) != 2 or not set(cards) <= available:
            raise ValueError(f"{side} needs two different cards from the season")
        result.extend(CardProgress(side=side, card_id=card) for card in cards)
    return tuple(result)


@lru_cache(maxsize=32)
def polygon(zone):
    from shapely.geometry import MultiPolygon
    first = Polygon(zone.vertices)
    if not zone.components:
        return first
    return MultiPolygon((first, *(Polygon(vertices) for vertices in zone.components)))


def polygons(config, board):
    land = {zone.side: polygon(zone) for zone in config.territories}
    if land.keys() != {"red", "blue"}:
        raise ValueError("season needs one territory per side")
    land["neutral"] = box(0, 0, board.width, board.height).difference(land["red"].union(land["blue"]))
    return land


def deployment_area(config, side):
    return polygon(next(zone for zone in config.deployment_zones if zone.side == side))


def validate_initial(state):
    config = required_config(state)
    table = box(0, 0, state.board.width, state.board.height)
    land = polygons(config, state.board)
    official = state.battleplan.battlepack and state.battleplan.battlepack.config_version == 2
    if {zone.side for zone in config.deployment_zones} != {"red", "blue"} or any(
        not area.is_valid or area.area <= EPSILON or not table.covers(area)
        for side, area in land.items() if not (official and side == "neutral" and area.is_empty)
    ) or land["red"].intersection(land["blue"]).area > EPSILON:
        raise ValueError("invalid season territories or deployment zones")
    for side in ("red", "blue"):
        deploy = deployment_area(config, side)
        if not deploy.is_valid or deploy.area <= EPSILON or not land[side].buffer(EPSILON).covers(deploy):
            raise ValueError("deployment zone must be inside its own territory")
        allowed = (land[side] if official else deploy).buffer(EPSILON)
        for unit in state.units:
            if (state.rules_revision < 12 or not unit.terrain_profile) and unit.side == side and any(not allowed.covers(row[3]) for row in occupied_models(unit)):
                raise ValueError(f"{unit.id}: entire base must be within its deployment zone")
    for point in state.board.objectives:
        if (point.marker_diameter_mm, point.contest_range_inches) != (40., 3.):
            raise ValueError("v10 objectives require 40 mm markers and a 3 inch contest range")
    from . import aqshy
    if aqshy.enabled(state):
        aqshy.validate_initial(state)
        return
    if config.source != "original" or state.battleplan.battlepack is not None:
        raise ValueError("Aqshy setup requires v13")
    if set(card.id for card in config.cards) != set(CARD_IDS) or len(config.cards) != len(CARD_IDS):
        raise ValueError("season requires the four original card definitions")
    if any(row.completed for row in state.tactics):
        raise ValueError("initial tactics must be unplayed")
    select_cards(config, *(tuple(row.card_id for row in state.tactics if row.side == side) for side in ("red", "blue")))


def unit_in(unit, region, *, wholly=False):
    shapes = [row[3] for row in occupied_models(unit)]
    return bool(shapes) and (all(region.buffer(EPSILON).covers(shape) for shape in shapes) if wholly
                             else any(region.intersects(shape) for shape in shapes))


def eligible(unit):
    return unit.on_field and not unit.summons and not unit.faction_terrain


def live_objectives(state):
    removed = getattr(state, "removed_objective_ids", ())
    return tuple(point for point in state.board.objectives if point.id not in removed)


def objective_reach(state, unit):
    if not eligible(unit):
        return ()
    if state.battleplan.battlepack is not None:
        from .rules_v13 import is_manifestation
        if is_manifestation(unit):
            return ()
    rows = occupied_models(unit)
    return tuple(point.id for point in live_objectives(state)
                 if any(contests_model(point, row) for row in rows))


def contests_model(objective, model_row):
    return model_row[3].distance(Point(objective.center)) <= objective.display_radius + EPSILON


def marker_zone(point, land):
    center = Point(point.center)
    radius = point.marker_diameter_mm / 50.8
    for name, area in land.items():
        if area.covers(center) and area.boundary.distance(center) + EPSILON >= radius:
            return name
    return None


def has_ability(state, unit, ability_id):
    return is_season(state) and state.ability_pack is not None and any(
        ability.id == ability_id and ability.owner_id == unit.id and ability.side == unit.side
        for ability in state.ability_pack.season_abilities)


def snipers_available(state, unit):
    ledger = state.turn_ledger
    return (state.phase == "shooting" and not state.opponent_window and not state.pending and not state.pools
            and state.active_side == unit.side and eligible(unit) and has_ability(state, unit, SNIPERS)
            and ledger is not None and unit.id not in ledger.move_units and unit.id not in ledger.setup_units
            and unit.id not in state.sniper_units)


def contests(state):
    land = polygons(required_config(state), state.board)
    old = {row.objective_id: row.owner for row in state.objectives}
    totals = {point.id: Counters() for point in live_objectives(state)}
    assignments = {row.unit_id: row.objective_id for row in state.assignments}
    points = {point.id: point for point in live_objectives(state)}
    for unit in state.units:
        if not eligible(unit):
            continue
        choices = objective_reach(state, unit)
        if not choices:
            continue
        key = assignments.get(unit.id)
        if key not in choices:
            key = choices[0]
        point = points[key]
        count = sum(contests_model(point, row) for row in occupied_models(unit))
        standard = any("Standard Bearer" in model.roles for model in unit.living_models)
        zone = marker_zone(point, land)
        if state.rules_revision >= 12:
            from .primitives_v12 import control_bonus
            bonus = control_bonus(state, unit, zone)
        else:
            bonus = 3 if zone == unit.side and has_ability(state, unit, STALWART) else 0
        from .aqshy_official import defenders_bonus
        totals[key] = totals[key].change(unit.side, max(1, unit.control * count + int(standard) + bonus + defenders_bonus(state, unit)))
    return tuple(Contest(objective_id=key, control=counts, owner=(
        old.get(key) if counts.red == counts.blue else "red" if counts.red > counts.blue else "blue"))
        for key, counts in totals.items())


def priority(state, command):
    first = command.first_side
    double = state.battle_round > 1 and first != state.round_first
    reason = "none"
    if double and command.side != first:
        reason = "forced"
    elif double and state.vp.for_side(other(first)) - state.vp.for_side(first) < (11 if state.battleplan.battlepack else required_config(state).seize_vp_threshold):
        reason = "voluntary_seize"
    seize = reason == "voluntary_seize"
    override = other(first) if seize else state.underdog_override
    natural = None if state.vp.red == state.vp.blue else "red" if state.vp.red < state.vp.blue else "blue"
    return (PriorityDecided(first_side=first, choosing_side=command.side, double_turn=double, reason=reason),
            UnderdogDetermined(opening_vp=state.vp, side=override or natural, override_side=override, override_triggered=seize))


class Evaluation:
    """Rules facts shared by scoring and read-only previews."""
    def __init__(self, state, side, resolved):
        self.state = state
        self.side = side
        self.ledger = state.turn_ledger or TurnLedger()
        self.land = polygons(required_config(state), state.board)
        self.friends = {unit.id: unit for unit in state.units if eligible(unit) and unit.side == side}
        self.reach = {unit.id: set(objective_reach(state, unit)) for unit in state.units if eligible(unit)}
        self.held = {row.objective_id for row in resolved if row.owner == side}
        self.opposed = {row.objective_id for row in resolved if row.owner == other(side)}
        self.before = {row.objective_id: row.owner for row in self.ledger.starting_objectives}
        self.neutral = {point.id for point in live_objectives(state) if marker_zone(point, self.land) == "neutral"}
        self.home = {point.id for point in live_objectives(state) if marker_zone(point, self.land) == side}
        self.away = {point.id for point in live_objectives(state) if marker_zone(point, self.land) == other(side)}

    def claiming(self, point):
        return {key for key in self.friends if point in self.reach[key]}

    def different_claimants(self, left, right):
        return left != right and any(a != b for a in self.claiming(left) for b in self.claiming(right))

    def primary(self):
        conditions = {
            "hold_one": bool(self.held),
            "hold_two": len(self.held) >= 2,
            "hold_more": len(self.held) > len(self.opposed),
            "hold_enemy": bool(self.held & self.away),
            "underdog_capture_neutral": self.state.round_underdog == self.side and any(
                self.before.get(key) == other(self.side) for key in self.held & self.neutral),
        }
        config = required_config(self.state)
        awarded = tuple(rule for rule in config.primary if conditions[rule.condition])
        return PrimaryScored(side=self.side, vp=min(config.primary_cap, sum(rule.vp for rule in awarded)),
                             conditions=tuple(rule.condition for rule in awarded))

    def complete(self, card, stage):
        if card == "midline":
            neutral = {key for key in self.held & self.neutral if self.claiming(key)}
            if stage == 0:
                return bool(neutral)
            if stage == 1:
                return any(self.different_claimants(a, b) for a in neutral for b in neutral)
            return bool(neutral and any(self.claiming(key) for key in self.held & self.away))
        if card == "wings":
            return self.wings(stage)
        if card == "charge-and-claim":
            charged = set(self.ledger.charged_units)
            if stage == 0:
                return any(self.reach[key] for key in charged & self.friends.keys())
            if stage == 1:
                return any(self.before.get(key) == other(self.side) and self.claiming(key) & charged for key in self.held)
            own_ids = {unit.id for unit in self.state.units if unit.side == self.side}
            return len(self.held) > len(self.opposed) and any(
                kill.attacker_id in charged & own_ids for kill in self.ledger.melee_kills)
        secured = {key for key in self.held if self.before.get(key) == self.side and self.claiming(key)}
        if stage == 0:
            return bool(secured & self.home)
        enemy_reach = set().union(*(reach for key, reach in self.reach.items() if key not in self.friends))
        secured -= enemy_reach
        defence = any(self.different_claimants(a, b) for a in secured & self.home for b in secured & self.neutral)
        return defence and (stage == 1 or any(self.before.get(key) != self.side for key in self.held))

    def wings(self, stage):
        ready = {key: unit for key, unit in self.friends.items() if key not in self.ledger.setup_units}
        if stage == 0:
            return any(unit_in(unit, self.land["neutral"], wholly=True) for unit in ready.values())
        width, height = self.state.board.width, self.state.board.height
        if stage == 1:
            neutral = [unit for unit in ready.values() if unit_in(unit, self.land["neutral"], wholly=True)]
            memberships = [(unit.id, index) for unit in neutral for index, (x, y) in enumerate(
                ((0, 0), (width / 2, 0), (0, height / 2), (width / 2, height / 2)))
                if unit_in(unit, box(x, y, x + width / 2, y + height / 2), wholly=True)]
            return any(a != b and c != d for a, c in memberships for b, d in memberships)
        corner_units = [(key, i) for key, unit in ready.items() if not unit_in(unit, self.land[self.side])
                        for i, corner in enumerate((Point(0, 0), Point(width, 0), Point(0, height), Point(width, height)))
                        if any(row[3].distance(corner) <= 9 + EPSILON for row in occupied_models(unit))]
        claimants = set().union(*(self.claiming(key) for key in self.held & self.neutral))
        return any(a != b and c != d and claimants - {a, b} for a, c in corner_units for b, d in corner_units)


def end_scoring(state):
    if state.battleplan.battlepack is not None:
        from .aqshy import TerrainControlResolved, terrain_contests
        from . import aqshy_official
        objectives, terrain = contests(state), terrain_contests(state)
        extra = aqshy_official.scoring(state, objectives, terrain) if aqshy_official.enabled(state) else ()
        return (ObjectivesResolved(objectives=objectives), TerrainControlResolved(terrain=terrain), *extra)
    resolved = contests(state)
    evaluation = Evaluation(state, state.active_side, resolved)
    lookup = {card.id: card for card in required_config(state).cards}
    completed = []
    if state.priority_decision is None or state.priority_decision.reason != "voluntary_seize" or state.turn % 2 == 0:
        for row in evaluation.ledger.starting_cards:
            if row.side == state.active_side and row.completed < 3 and evaluation.complete(row.card_id, row.completed):
                tier = lookup[row.card_id].tiers[row.completed]
                completed.append(BattleTacticCompleted(side=row.side, card_id=row.card_id, stage=tier.stage, vp=tier.vp))
    return (ObjectivesResolved(objectives=resolved), evaluation.primary(), *completed)


def card_status(state, side, *, resolved=None):
    from . import aqshy_official
    if aqshy_official.enabled(state):
        from .aqshy_cards import TITLES
        return tuple({"card": row.card_id, "completed": row.completed,
                      "next": TITLES[row.card_id][row.completed] if row.completed < 3 else None}
                     for row in state.tactics if row.side == side)
    evaluation = Evaluation(state, side, contests(state) if resolved is None else resolved)
    lookup = {card.id: card for card in required_config(state).cards}
    rows = []
    on_turn = state.turn > 0 and state.phase not in {"priority", "complete"} and side == state.active_side
    blocked = on_turn and state.turn % 2 == 1 and state.priority_decision is not None and (
        state.priority_decision.reason == "voluntary_seize")
    opening = {row.card_id: row.completed for row in evaluation.ledger.starting_cards if row.side == side}
    for row in state.tactics:
        if row.side != side:
            continue
        card = lookup[row.card_id]
        tier = card.tiers[row.completed] if row.completed < 3 else None
        just_advanced = on_turn and opening.get(row.card_id, row.completed) != row.completed
        satisfied = on_turn and not blocked and not just_advanced and tier is not None and evaluation.complete(row.card_id, row.completed)
        rows.append({"id": row.card_id, "name": card.name, "completed": row.completed,
                     "next": tier.stage if tier else None, "projected_met": bool(satisfied),
                     "missing": (["本回合主动抢先手，战术不计分"] if blocked and tier else
                                 ["本回合已完成一阶"] if just_advanced and tier else
                                 [tier.instruction] if tier and not satisfied else [])})
    return rows


def event_changes(state, effect, changes):
    ledger = state.turn_ledger
    match effect:
        case PriorityDecided():
            return {"priority_decision": effect}
        case UnderdogDetermined():
            return {"round_underdog": effect.side, "underdog_override": effect.override_side}
        case ObjectivesResolved():
            return {"objectives": effect.objectives, "assignments": (),
                    "initial_control_resolved": state.initial_control_resolved or effect.initial}
        case PrimaryScored():
            return {"vp": state.vp.change(effect.side, effect.vp), "primary_vp": state.primary_vp.change(effect.side, effect.vp)}
        case BattleTacticCompleted():
            row, = (row for row in state.tactics if row.side == effect.side and row.card_id == effect.card_id)
            if row.completed >= 3 or STAGES[row.completed] != effect.stage:
                raise ValueError("tactic event must match the next tier")
            progress = tuple(entry if entry != row else row.model_copy(update={"completed": row.completed + 1})
                             for entry in state.tactics)
            return {"tactics": progress, "vp": state.vp.change(effect.side, effect.vp),
                    "tactic_vp": state.tactic_vp.change(effect.side, effect.vp)}
        case SnipersActivated():
            return {"sniper_units": (*state.sniper_units, effect.unit_id)}
        case RoundStarted():
            return {"priority_decision": None, "round_underdog": None}
        case TurnStarted():
            return {"turn_ledger": TurnLedger(starting_objectives=state.objectives, starting_cards=state.tactics),
                    **({"sniper_units": ()} if state.rules_revision < 12 else {})}
    if ledger is None:
        return {}
    update = {}
    match effect:
        case Moved(movement_kind="normal") | ManeuverStarted() | PowerThroughStarted():
            if effect.unit_id not in ledger.move_units:
                update["move_units"] = (*ledger.move_units, effect.unit_id)
        case ChargeRolled():
            if effect.charge.unit_id not in ledger.move_units:
                update["move_units"] = (*ledger.move_units, effect.charge.unit_id)
        case ChargeFinished(succeeded=True):
            update["charged_units"] = tuple(dict.fromkeys((*ledger.charged_units, effect.unit_id)))
        case ReserveSetUp() | ManifestationPlaced():
            key = effect.unit.id if isinstance(effect, ManifestationPlaced) else effect.unit_id
            update["setup_units"] = tuple(dict.fromkeys((*ledger.setup_units, key)))
        case AttackResolved(melee_attacker_id=attacker) if attacker is not None:
            target = state.get_unit(effect.target_id)
            after = next(unit for unit in changes["units"] if unit.id == target.id)
            if eligible(target) and target.side != state.get_unit(attacker).side and not after.health:
                update["melee_kills"] = (*ledger.melee_kills, MeleeKill(attacker_id=attacker, target_id=target.id))
    return {"turn_ledger": ledger.model_copy(update=update)} if update else {}


SEASON_EVENTS = (PriorityDecided, UnderdogDetermined, ObjectivesResolved, PrimaryScored, BattleTacticCompleted, SnipersActivated)
