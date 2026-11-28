from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .dice import DiceValue

Side = Literal["red", "blue"]
Phase = Literal["priority", "start_turn", "hero", "move", "attack", "shooting", "charge", "combat", "reaction", "end_turn", "score", "complete"]
Point = tuple[float, float]
FormationIntent = Literal["auto", "keep", "compact", "spread", "column", "engage"]
NonNegative = Annotated[int, Field(ge=0)]
Positive = Annotated[int, Field(gt=0)]
Die = Annotated[int, Field(ge=1, le=6)]
Height = Annotated[float, Field(ge=0)]
Stat = Literal["hit", "wound", "save"]
Maneuver = Literal["run", "retreat", "redeploy"]
FightTier = Literal["pre", "first", "open"]
COHERENCY_DISTANCE = 0.5
COHERENCY_DOUBLE_NEIGHBOURS = 7


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class BaseSize(Data):
    length_mm: Annotated[float, Field(gt=0)]
    width_mm: Annotated[float, Field(gt=0)]

    @model_validator(mode="after")
    def validate_axes(self) -> Self:
        if self.length_mm < self.width_mm:
            raise ValueError("base length must be at least its width")
        return self

    @property
    def semiaxes(self) -> tuple[float, float]:
        return self.length_mm / 50.8, self.width_mm / 50.8


class Obstacle(Data):
    name: str
    vertices: Annotated[tuple[Point, ...], Field(min_length=3)]


class TerrainRegion(Data):
    id: str
    vertices: Annotated[tuple[Point, ...], Field(min_length=3)]
    kind: Literal["area", "unstable", "platform"]
    height: Height = 0
    elevation: Height = 0
    no_stop: bool = False
    cover: bool = False
    obscuring: bool = False

    @property
    def blocks_landing(self) -> bool:
        return self.no_stop or (self.kind == "unstable" and self.height > 1)

    @model_validator(mode="after")
    def validate_platform(self) -> Self:
        if self.elevation and (self.blocks_landing or self.kind != "platform"):
            raise ValueError("only a flat landing platform may have a positive elevation")
        return self


class Objective(Data):
    id: str
    center: Point
    radius: Annotated[float, Field(gt=0)] | None = None
    marker_diameter_mm: Annotated[float, Field(gt=0)] | None = None
    contest_range_inches: Annotated[float, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def validate_measurement(self) -> Self:
        if self.radius is None:
            if self.marker_diameter_mm is None or self.contest_range_inches is None:
                raise ValueError("objective needs marker diameter and contest range")
        elif self.marker_diameter_mm is not None or self.contest_range_inches is not None:
            raise ValueError("legacy radius and physical marker geometry are mutually exclusive")
        return self

    @property
    def display_radius(self) -> float:
        if self.radius is not None:
            return self.radius
        return self.contest_range_inches + self.marker_diameter_mm / 50.8


class Board(Data):
    width: Annotated[float, Field(gt=0)]
    height: Annotated[float, Field(gt=0)]
    obstacles: tuple[Obstacle, ...] = ()
    terrain: tuple[TerrainRegion, ...] = ()
    objectives: Annotated[tuple[Objective, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_objectives(self) -> Self:
        if len({point.id for point in self.objectives}) != len(self.objectives):
            raise ValueError("objective IDs must be unique")
        for point in self.objectives:
            x, y = point.center
            if not (0 <= x <= self.width and 0 <= y <= self.height):
                raise ValueError(f"objective {point.id} is outside the board")
        return self


class Weapon(Data):
    range: Annotated[float, Field(gt=0)]
    attacks: DiceValue
    hit: Die
    wound: Die
    damage: DiceValue
    rend: NonNegative = 0


class ModelWeapon(Data):
    choice_group: str | None = None
    name: str
    mode: Literal["melee", "ranged"]
    weapon: Weapon
    traits: tuple[str, ...] = ()


class ModelPosition(Data):
    model_id: str
    position: Point
    elevation: Height = 0
    angle_degrees: float = 0


class ModelMove(Data):
    model_id: str
    destination: Point
    angle_degrees: float | None = None
    waypoints: Annotated[tuple[Point, ...], Field(max_length=8)] = ()
    waypoint_angles: tuple[float | None, ...] = ()

    @model_validator(mode="after")
    def validate_waypoint_angles(self) -> Self:
        if self.waypoint_angles and len(self.waypoint_angles) != len(self.waypoints):
            raise ValueError("waypoint angles must match waypoint positions")
        return self


class BattleModel(ModelPosition):
    base: BaseSize
    max_health: Positive
    damage_taken: NonNegative = 0
    roles: tuple[str, ...] = ()
    weapons: tuple[ModelWeapon, ...]

    @property
    def health(self) -> int:
        return self.max_health - self.damage_taken

    @model_validator(mode="after")
    def validate_damage(self) -> Self:
        if self.damage_taken > self.max_health:
            raise ValueError("model damage exceeds max_health")
        return self


class Ability(Data):
    id: str
    label: str
    cp_cost: NonNegative = 0
    stat: Stat | None = None
    delta: Annotated[int, Field(ge=-3, le=3)] = 0


class Modifier(Data):
    target_id: str
    stat: Stat
    delta: Annotated[int, Field(ge=-3, le=3)]
    source: str
    expires_after_turn: Positive
    scope: Literal["turn", "attack", "phase", "next_turn"] = "turn"
    expires_on_side: Side | None = None


class ReserveArrival(Data):
    source: Literal["deploy", "ability"] = "deploy"
    min_enemy_gap: Annotated[float, Field(ge=0)] = 9.
    earliest_round: Annotated[int, Field(ge=1, le=5)] = 1


class FactionTerrainProfile(Data):
    id: str
    side: Side
    name: str
    kind: Literal["gnawhole", "synthetic_portal", "stormreach_portal"]
    footprint: Annotated[tuple[Point, ...], Field(min_length=3, max_length=64)]
    footprint_source: Literal["approximate", "measured", "synthetic"]
    max_health: Positive
    save: Die
    keywords: tuple[str, ...]
    height: Height = 0
    cover: bool = True
    obscuring: bool = False
    pass_across: bool = False
    no_stop: bool = True
    impassable: bool = False
    transit_damage: Literal["volatile_ground"] | None = None

    @model_validator(mode="after")
    def validate_traits(self):
        from shapely.geometry import Point, Polygon
        shape = Polygon(self.footprint)
        if not shape.is_valid or not shape.area or not shape.covers(Point(0, 0)):
            raise ValueError("faction terrain footprint must be a valid polygon around its local origin")
        if self.pass_across == self.impassable or not self.no_stop:
            raise ValueError("faction terrain needs one path policy and must forbid landing")
        return self


class TerrainPlacement(Data):
    profile_id: str
    position: Point
    yaw: Annotated[float, Field(allow_inf_nan=False)] = 0.


class ArmyTraitGrant(Data):
    side: Side
    reviewed_rule_key: Literal["splinters_of_the_vermindoom"]
    source_revision: Literal["gw-skaven-2026-11-p67"] = "gw-skaven-2026-11-p67"


class TerrainSetup(Data):
    placements: tuple[TerrainPlacement, ...] = ()
    measured_footprints: dict[str, tuple[Point, ...]] = Field(default_factory=dict)
    army_traits: tuple[ArmyTraitGrant, ...] = ()


class RoundAbilityWindow(Data):
    first_side: Side
    remaining: Annotated[tuple[Side, ...], Field(min_length=1, max_length=2)]


class Unit(Data):
    id: str
    side: Side
    position: Point
    radius: Annotated[float, Field(gt=0)]
    move: Annotated[float, Field(ge=0)]
    max_health: Positive
    damage_taken: NonNegative = 0
    control: NonNegative
    save: Die
    ward: Die | None = None
    weapon: Weapon | None
    melee: Weapon | None = None
    elevation: Height = 0
    abilities: tuple[Ability, ...] = ()
    name: str = ""
    keywords: tuple[str, ...] = ()
    models: tuple[BattleModel, ...] = ()
    summons: str | None = None
    reserve_arrival: ReserveArrival | None = None
    location: Literal["field", "reserve", "lost_reserve"] = "field"
    health_characteristic: Positive | None = None
    faction_terrain: bool = False
    terrain_profile: FactionTerrainProfile | None = None
    terrain_yaw: Annotated[float, Field(allow_inf_nan=False)] = 0.
    is_replacement: bool = False
    replacement_of: str | None = None
    garrison_terrain_id: str | None = None
    coherency_distance: Annotated[float, Field(gt=0)] = COHERENCY_DISTANCE

    @property
    def on_field(self) -> bool:
        return self.location == "field" and self.health > 0

    @property
    def static_manifestation(self) -> bool:
        return self.summons is not None and self.move == 0

    @property
    def flies(self) -> bool:
        return any(keyword.casefold() == "fly" for keyword in self.keywords)

    @property
    def living_models(self) -> tuple[BattleModel, ...]:
        return tuple(model for model in self.models if model.health)

    @property
    def health(self) -> int:
        return self.max_health - self.damage_taken

    @model_validator(mode="after")
    def validate_damage(self) -> Self:
        if self.damage_taken > self.max_health:
            raise ValueError("damage_taken exceeds max_health")
        if self.models:
            if len({model.model_id for model in self.models}) != len(self.models):
                raise ValueError("model IDs within a unit must be unique")
            if sum(model.max_health for model in self.models) != self.max_health or sum(
                model.damage_taken for model in self.models
            ) != self.damage_taken:
                raise ValueError("unit health must match the sum of its models")
        return self


class Counters(Data):
    red: NonNegative = 0
    blue: NonNegative = 0

    def for_side(self, side: Side) -> int:
        return self.red if side == "red" else self.blue

    def change(self, side: Side, delta: int) -> Self:
        return type(self).model_validate({
            **self.model_dump(), side: self.for_side(side) + delta,
        })


class Contest(Data):
    objective_id: str
    control: Counters
    owner: Side | None


class AttackAllocation(Data):
    model_id: str
    weapon_slot_id: NonNegative
    target_id: str
    attack_count: Positive


CritAbility = Literal["Crit (Auto-wound)", "Crit (Mortal)", "Crit (2 Hits)"]


class CritSlotChoice(Data):
    model_id: str
    weapon_slot_id: NonNegative
    crit: CritAbility


class CritChoices(Data):
    default: CritAbility | None = None
    overrides: tuple[CritSlotChoice, ...] = ()


class DamageSource(Data):
    unit_id: str | None = None
    is_manifestation: bool = False
    is_faction_terrain: bool = False
    ability_id: str = ""


class DamageComponent(Data):
    amount: NonNegative
    kind: Literal["normal", "mortal"]
    source: DamageSource
    ward_allowed: bool = True


class WardResolution(Data):
    kind: Literal["normal", "mortal"]
    source: DamageSource
    amount: NonNegative
    ward_allowed: bool = True
    ward_threshold: Die | None = None
    ward_rolls: tuple[Die, ...] = ()
    blocked: NonNegative = 0

    @model_validator(mode="after")
    def check_rolls(self) -> Self:
        count = self.amount if self.ward_threshold is not None else 0
        if not self.ward_allowed and self.ward_threshold is not None:
            raise ValueError("a prohibited ward cannot have a threshold")
        blocked = sum(die >= self.ward_threshold for die in self.ward_rolls) if self.ward_threshold is not None else 0
        if len(self.ward_rolls) != count or self.blocked != blocked:
            raise ValueError("ward rolls and blocked damage disagree with the component")
        return self

class AttackPool(Data):
    direct_allocation: bool = False
    direct_d3_count: Annotated[int, Field(ge=0, le=3)] = 0
    components: tuple[DamageComponent, ...] = ()
    target_id: str
    melee_attacker_id: str | None = None
    amount: NonNegative
    weapon_rolls: tuple["WeaponRolls", ...] = ()
    mortal_rolls: tuple[Die, ...] = ()


AttackMode = Literal["melee", "ranged"]


class AttackSlot(Data):
    model_id: str
    weapon_slot_id: NonNegative

    @property
    def key(self):
        return self.model_id, self.weapon_slot_id


class LockedAttackCount(AttackSlot):
    expression: DiceValue
    rolls: tuple[Die, ...]
    modifier: int
    attacks: Positive
    targets: tuple[str, ...]


class AttackCountsRolled(Data):
    kind: Literal["attack_counts_rolled"] = "attack_counts_rolled"
    attack_id: str
    attacker_id: str
    attack_mode: AttackMode
    ability_source: str
    covering: bool = False
    counts: Annotated[tuple[LockedAttackCount, ...], Field(min_length=1)]


class PendingAttack(Data):
    attack_id: str | None = None
    attack_mode: AttackMode | None = None
    ability_source: str | None = None
    crit_choices: tuple[CritSlotChoice, ...] = ()
    attacker_id: str
    target_id: str | None = None
    allocations: tuple[AttackAllocation, ...] = ()
    profile_penalties: tuple[int, ...] = ()
    covering: bool = False
    next_side: Side
    consecutive_passes: Annotated[int, Field(ge=0, le=2)] = 0
    guarded: bool = False


class State(Data):
    board: Board
    units: tuple[Unit, ...]
    active_side: Side = "red"
    version: NonNegative = 0
    phase: Phase = "move"
    cp: Counters = Counters(red=1, blue=1)
    vp: Counters = Counters()
    objectives: tuple[Contest, ...] = ()
    pending: PendingAttack | None = None

    @property
    def window_id(self) -> str:
        return f"{self.phase}:{self.version}"

    def get_unit(self, unit_id: str) -> Unit:
        for unit in self.units:
            if unit.id == unit_id:
                return unit
        raise ValueError(f"unknown unit {unit_id!r}")


class LiveState(State):
    """The two-turn test scenario introduced in replay v2."""

    battle_round: Literal[1] = 1
    turn: Literal[1, 2] = 1
    acted_units: tuple[str, ...] = ()

    @property
    def window_id(self) -> str:
        return f"{self.turn}:{self.decision_kind}:{self.version}"

    @property
    def decision_kind(self) -> str:
        return "reaction" if self.pending else self.phase


AqshyCardId = Literal["blazing_onslaught", "burning_for_vengeance", "flanking_firestorm",
                      "legend_of_the_parch", "siege_of_ashes", "smokescreen"]
CardId = Literal["midline", "wings", "charge-and-claim", "defence"] | AqshyCardId
AqshyPlanId = Literal["into_the_fire", "bloodstained_coasts", "avalanche_of_ash",
                      "whats_yours_is_ours", "warped_ruins"]
CovetedPair = Literal["golden_lions", "sun_seekers"]
TacticStage = Literal["affray", "strike", "domination"]


class BattlefieldZone(Data):
    side: Side
    vertices: Annotated[tuple[Point, ...], Field(min_length=3)]
    components: tuple[Annotated[tuple[Point, ...], Field(min_length=3)], ...] = ()


class Territory(BattlefieldZone):
    pass


class DeploymentZone(BattlefieldZone):
    pass


class PrimaryRule(Data):
    condition: Literal["hold_one", "hold_two", "hold_more", "hold_enemy", "underdog_capture_neutral"]
    vp: Positive


class TacticTier(Data):
    stage: TacticStage
    instruction: str
    vp: Literal[5] = 5


class BattleTacticCard(Data):
    id: CardId
    name: str
    tiers: tuple[TacticTier, TacticTier, TacticTier]

    @model_validator(mode="after")
    def tier_order(self) -> Self:
        if tuple(tier.stage for tier in self.tiers) != ("affray", "strike", "domination"):
            raise ValueError("battle tactic tiers must follow Affray, Strike, Domination")
        return self


class SeasonConfig(Data):
    version: Literal[1] = 1
    source: Literal["original", "aqshy"] = "original"
    name: str
    territories: tuple[Territory, Territory]
    deployment_zones: tuple[DeploymentZone, DeploymentZone]
    primary: tuple[PrimaryRule, ...]
    primary_cap: Positive = 6
    seize_vp_threshold: NonNegative = 11
    cards: tuple[BattleTacticCard, ...]


class CardProgress(Data):
    side: Side
    card_id: CardId
    completed: Annotated[int, Field(ge=0, le=3)] = 0


class MeleeKill(Data):
    attacker_id: str
    target_id: str


class DamagePhase(Data):
    unit_id: str
    phase: Phase


class TurnDeath(Data):
    unit_id: str
    side: Side
    hero: bool
    charged_melee: bool
    started_engaged: bool


class TurnLedger(Data):
    damage_phases: tuple[DamagePhase, ...] = ()
    deaths: tuple[TurnDeath, ...] = ()
    starting_engaged: tuple[str, ...] = ()
    starting_objectives: tuple[Contest, ...] = ()
    starting_cards: tuple[CardProgress, ...] = ()
    move_units: tuple[str, ...] = ()
    setup_units: tuple[str, ...] = ()
    charged_units: tuple[str, ...] = ()
    melee_kills: tuple[MeleeKill, ...] = ()


AqshianType = Literal["sun_seekers", "golden_lions", "heldenhain", "scions_of_the_comet"]


class AqshianObjective(Data):
    id: str
    center: Point
    objective_type: AqshianType


class AqshianTerrain(TerrainRegion):
    size: Literal["small", "medium"]
    place_of_power: bool = False


class BattleplanSpec(Data):
    id: str
    territories: tuple[Territory, Territory]
    deployment_zones: tuple[DeploymentZone, DeploymentZone]
    objectives: Annotated[tuple[AqshianObjective, ...], Field(min_length=1)]
    terrain: Annotated[tuple[AqshianTerrain, ...], Field(min_length=8, max_length=8)]
    max_nearest_terrain_inches: Annotated[float, Field(gt=0)] | None = None


class BattlepackConfig(Data):
    battlepack_id: Literal["aqshy-2026-27"] = "aqshy-2026-27"
    config_version: Literal[1, 2] = 1
    rules_source_version: Literal["ghb-2026-27-november-2026"] = "ghb-2026-27-november-2026"
    content_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    attacker: Side
    plan: BattleplanSpec


class PlaceOfPower(Data):
    unit_id: str
    terrain_id: str


PowerChoice = Literal["ignite_fury", "channel_wrath", "dizzying_rage"]


class TerrainContest(Data):
    terrain_id: str
    control: Counters
    owner: Side | None = None


class TerrainAssignment(Data):
    unit_id: str
    terrain_id: str


class AqshyTurn(Data):
    remaining: tuple[Side, ...]
    choice_for: PlaceOfPower | None = None


class EruptionTicket(Data):
    attacker_id: str
    enemy_ids: Annotated[tuple[str, ...], Field(min_length=1)]
    weapon: AttackSlot
    spent: Annotated[int, Field(ge=1, le=3)]


class Battleplan(Data):
    battlepack: BattlepackConfig | None = None
    id: str = "arena-objectives"
    rounds: Annotated[int, Field(ge=1, le=5)] = 5
    initial_tie_side: Side = "red"
    cp_per_round: NonNegative = 1
    vp_per_objective: Positive = 1
    combat_range: Annotated[float, Field(gt=0)] = 3
    charge_finish_range: Annotated[float, Field(gt=0)] = 0.5
    reserve_expiry_round: Annotated[int, Field(ge=2, le=5)] | None = 4
    season: SeasonConfig | None = None


class PendingCharge(Data):
    unit_id: str
    target_id: str | None = None
    rolls: Annotated[tuple[Die, ...], Field(min_length=1, max_length=2)]
    reroll_pending: bool = False
    rerolled: bool = False


class ObjectiveAssignment(Data):
    unit_id: str
    objective_id: str


class PendingRuling(Data):
    unit_id: str
    ability_id: str


class RosterSource(Data):
    side: Side
    name: str
    faction: str
    source_sha256: str
    points: NonNegative
    game_system_revision: NonNegative
    catalogue_revisions: tuple[int, ...]
    base_catalog: str
    selections: tuple[str, ...] = ()
    deferred: tuple[str, ...] = ()


DiceAmount = Annotated[int, Field(ge=1, le=6)] | Literal["D3", "D6"]


class DamageEffect(Data):
    kind: Literal["damage"] = "damage"
    amount: DiceAmount


class StatEffect(Data):
    kind: Literal["modifier"] = "modifier"
    stat: Stat
    delta: Annotated[int, Field(ge=-1, le=1)]


class StrikeEffect(Data):
    kind: Literal["strike"] = "strike"
    order: Literal["first", "last"]


class ReturnEffect(Data):
    kind: Literal["return_models"] = "return_models"
    amount: DiceAmount


class SummonEffect(Data):
    kind: Literal["summon"] = "summon"
    reserve_id: str


class RelocateEffect(Data):
    kind: Literal["relocate"] = "relocate"
    protected: bool = False


class HealEffect(Data):
    kind: Literal["heal"] = "heal"
    group: bool = False


class ChargeDiceEffect(Data):
    kind: Literal["charge_dice"] = "charge_dice"


class WeaponFilter(Data):
    mode: Literal["melee", "ranged"] | None = None
    names: tuple[str, ...] = ()
    companion: Literal["default", "include", "exclude"] = "default"


class AttackRollDelta(Data):
    kind: Literal["attack_roll"] = "attack_roll"
    direction: Literal["outgoing", "incoming"]
    stat: Literal["hit", "wound", "save"]
    delta: Annotated[int, Field(ge=-3, le=3)]
    weapons: WeaponFilter = WeaponFilter()

    @model_validator(mode="after")
    def check_save_direction(self) -> Self:
        if self.stat == "save" and self.direction != "incoming":
            raise ValueError("save modifiers apply to the defending unit")
        return self

class WeaponDelta(Data):
    kind: Literal["weapon"] = "weapon"
    stat: Literal["rend", "attacks", "range"]
    delta: Annotated[int, Field(ge=-24, le=24)]
    weapons: WeaponFilter


class ChargeDiceDelta(Data):
    kind: Literal["charge_dice"] = "charge_dice"
    delta: Annotated[int, Field(ge=-2, le=2)]


class WeaponTraitGrant(Data):
    kind: Literal["weapon_trait"] = "weapon_trait"
    trait: CritAbility
    weapons: WeaponFilter


class ConditionalWardRule(Data):
    kind: Literal["conditional_ward"] = "conditional_ward"
    ward: Die
    damage_kind: Literal["normal", "mortal"] | None = None
    source_is_manifestation: bool | None = None


PrayerModifier = Annotated[AttackRollDelta | WeaponDelta | WeaponTraitGrant, Field(discriminator="kind")]


class PrayerModifiersEffect(Data):
    kind: Literal["prayer_modifiers"] = "prayer_modifiers"
    modifiers: Annotated[tuple[PrayerModifier, ...], Field(min_length=1)]
    group: bool = False


class ModelDiceDamageEffect(Data):
    kind: Literal["model_dice_damage"] = "model_dice_damage"
    success: Die


Primitive = Annotated[
    DamageEffect | StatEffect | StrikeEffect | ReturnEffect | SummonEffect | RelocateEffect | HealEffect | ChargeDiceEffect
    | PrayerModifiersEffect | ModelDiceDamageEffect,
    Field(discriminator="kind"),
]


class AbilitySpec(Data):
    id: str
    name: str
    side: Side
    kind: Literal["spell", "prayer", "end_turn"]
    source_hash: str
    threshold: Annotated[int, Field(ge=0, le=12)] = 0
    target: Literal["self", "friendly", "enemy", "nearest_enemy"] = "self"
    range: Annotated[float, Field(ge=0, le=120)] = 0
    visible: bool = False
    owner_id: str | None = None
    effect: Primitive
    enhanced_at: Annotated[int, Field(ge=2, le=24)] | None = None
    enhanced_effect: Primitive | None = None
    judge_choices: Annotated[tuple[Primitive, ...], Field(max_length=4)] = ()
    once_per_turn: bool = True
    any_turn: bool = False
    exclude_used_targets: bool = False
    until_caster_next_turn: bool = False
    caster_keyword: str | None = None

    @model_validator(mode="after")
    def validate_effects(self) -> Self:
        if (self.kind == "end_turn") != (self.threshold == 0):
            raise ValueError("spell and prayer require a threshold; end-turn abilities do not")
        if self.kind == "end_turn" and not self.owner_id:
            raise ValueError("end-turn ability needs an owner unit")
        if self.kind == "end_turn" and not self.once_per_turn:
            raise ValueError("end-turn abilities need a per-turn limit")
        if self.any_turn and self.kind != "end_turn":
            raise ValueError("any_turn is only supported for end-turn abilities")
        if (self.enhanced_at is None) != (self.enhanced_effect is None) or self.enhanced_at is not None and (
            self.kind != "prayer" or self.enhanced_at <= self.threshold
        ):
            raise ValueError("a prayer enhancement needs a higher threshold and an effect")
        if self.enhanced_effect and (isinstance(self.effect, SummonEffect) or isinstance(self.enhanced_effect, SummonEffect)):
            raise ValueError("enhanced placement needs a dedicated decision window")
        if any(type(effect) is not type(self.effect) for effect in self.judge_choices):
            raise ValueError("Judge choices must share the reviewed effect type")
        if self.judge_choices and (isinstance(self.effect, SummonEffect) or self.enhanced_effect):
            raise ValueError("summon placement and enhanced prayers are decided by local rules")
        return self


class ReserveSpec(Data):
    id: str
    side: Side
    name: str
    base: BaseSize
    max_health: Positive
    save: Die
    min_enemy_gap: Annotated[float, Field(ge=0, le=12)] = 3
    placement_range: Annotated[float, Field(gt=0, le=30)] = 12
    banish_value: Annotated[int, Field(ge=2, le=12)] = 7
    melee: Weapon | None = None

    move: NonNegative = 0
    keywords: tuple[str, ...] = ()

class SeasonAbility(Data):
    id: Literal["1cbc-55af-afbf-6165", "826-ccd8-49f5-d5e8"]
    owner_id: str
    side: Side
    source_hash: str


class WarscrollAbility(Data):
    id: str
    side: Side
    owner_id: str | None = None
    source_hash: str


class ReviewedRule(Data):
    id: str
    source_hash: str
    side: Side
    owner_id: str | None = None
    selection: str | None = None


class RuleModifier(Data):
    unit_id: str
    source: str
    source_side: Side
    expires: Literal["turn", "round", "next_turn"]
    effect: Annotated[AttackRollDelta | WeaponDelta | ChargeDiceDelta | WeaponTraitGrant | ConditionalWardRule, Field(discriminator="kind")]


class DamagePoolV12(Data):
    pool_id: str
    owner: Side
    source: str
    pool: AttackPool
    transit_terrain_id: str | None = None


class DamageGroup(Data):
    """Pools inflicted by one ability, before the next ability resolves."""
    pools: Annotated[tuple[DamagePoolV12, ...], Field(min_length=1)]
    effect_owner: Side | None = None


class DamagePlan(Data):
    groups: Annotated[tuple[DamageGroup, ...], Field(min_length=1)]
    continuation: Literal["resume", "attack", "pile_in", "charge", "power_through", "eruption"]
    unit_id: str | None = None
    selected_pool_id: str | None = None

    @model_validator(mode="after")
    def check_plan(self):
        ids = [row.pool_id for group in self.groups for row in group.pools]
        if len(set(ids)) != len(ids) or (self.continuation != "resume") != bool(self.unit_id):
            raise ValueError("invalid damage plan identity or continuation")
        return self


class AbilityPack(Data):
    version: Annotated[str, Field(min_length=1)]
    source: str
    source_hashes: tuple[str, ...] = ()
    compiler: str = "local"
    entries: tuple[AbilitySpec, ...]
    reserves: tuple[ReserveSpec, ...] = ()
    unresolved: tuple[str, ...] = ()
    season_abilities: tuple[SeasonAbility, ...] = ()
    native_rules: tuple[str, ...] = ()
    warscroll_abilities: tuple[WarscrollAbility, ...] = ()
    reviewed_rules: tuple[ReviewedRule, ...] = ()

    @model_validator(mode="after")
    def validate_ids(self) -> Self:
        keys = {(spec.side, spec.id, spec.owner_id if self.reviewed_rules else None) for spec in self.entries}
        if len(self.entries) != len(keys):
            raise ValueError("duplicate ability ID for a side")
        if len(self.warscroll_abilities) != len({(row.side, row.owner_id, row.id) for row in self.warscroll_abilities}):
            raise ValueError("duplicate v11 ability for the same owner")
        if len(self.reserves) != len({reserve.id for reserve in self.reserves}):
            raise ValueError("duplicate reserve ID")
        for spec in self.entries:
            effects = (spec.effect, *spec.judge_choices, spec.enhanced_effect)
            for effect in effects:
                if isinstance(effect, SummonEffect) and (spec.target != "self" or not any(
                    r.id == effect.reserve_id and r.side == spec.side for r in self.reserves
                )):
                    raise ValueError("summon needs an own reserve and a self-targeted ability")
        return self


class PendingMagic(Data):
    caster_id: str
    ability_id: str
    target_id: str
    total: NonNegative
    destination: Point | None = None
    step: Literal["counter", "judge", "discard", "chant", "relocate"]
    dice: tuple[Die, ...] = ()
    intervention: bool = False
    protected: bool = False


class MagicUse(Data):
    unit_id: str
    action: Literal["cast", "chant", "counter", "banish", "end_turn"]
    ability_id: str = ""
    target_id: str = ""


class JudgeCall(Data):
    stage: Literal["compile", "runtime"]
    model: str
    ability_id: str
    status: Literal["accepted", "deferred", "rejected"]
    latency_ms: NonNegative
    prompt_tokens: NonNegative | None = None
    cached_tokens: NonNegative | None = None
    completion_tokens: NonNegative | None = None


class Ritual(Data):
    unit_id: str
    points: NonNegative


class CommandSpent(Data):
    kind: Literal["command_spent"] = "command_spent"
    order: str
    unit_id: str
    side: Side
    cost: Positive = 1


class ManeuverStarted(Data):
    kind: Literal["maneuver_started"] = "maneuver_started"
    maneuver: Maneuver
    unit_id: str
    roll: Die


class RallyRolled(Data):
    kind: Literal["rally_rolled"] = "rally_rolled"
    unit_id: str
    rolls: tuple[Die, ...]


class FightStarted(Data):
    kind: Literal["fight_started"] = "fight_started"
    unit_id: str


class FightPositioned(Data):
    kind: Literal["fight_positioned"] = "fight_positioned"
    unit_id: str
    target_id: str | None = None


class FightTierChanged(Data):
    kind: Literal["fight_tier_changed"] = "fight_tier_changed"
    tier: FightTier
    first_units: tuple[str, ...] = ()


class StrikeApplied(Data):
    kind: Literal["strike_applied"] = "strike_applied"
    unit_id: str
    order: Literal["first", "last"]
    source: str


class PowerThroughStarted(Data):
    kind: Literal["power_through_started"] = "power_through_started"
    unit_id: str
    target_id: str
    mortal: Annotated[int, Field(ge=1, le=3)]
    engaged_ids: tuple[str, ...]


class BattleMark(Data):
    side: Side
    kind: Literal["hideout", "fugitive"]
    target_id: str


class Emberstone(Data):
    unit_id: str
    count: Positive


class GloriousVictory(Data):
    result: Literal["major", "minor", "draw"]
    winner: Side | None = None


class BattleState(LiveState):
    battle_marks: tuple[BattleMark, ...] = ()
    emberstone: tuple[Emberstone, ...] = ()
    emberstone_cache_used: bool = False
    coveted_pair: CovetedPair | None = None
    flaming_terrain: tuple[str, ...] = ()
    twist_first: Side | None = None
    twist_resume: Side | None = None
    glorious_victory: GloriousVictory | None = None
    fury_level: Counters | None = None
    rage_dice: Counters | None = None
    aqshy_turn: AqshyTurn | None = None
    channelled_heroes: tuple[str, ...] = ()
    dizzy_heroes: tuple[str, ...] = ()
    eruptions_used: tuple[Side, ...] = ()
    eruption: EruptionTicket | None = None
    pain_window: "PainWindowOpened | None" = None
    terrain_control: tuple[TerrainContest, ...] = ()
    terrain_assignments: tuple[TerrainAssignment, ...] = ()
    removed_objective_ids: tuple[str, ...] = ()
    attack_counts: AttackCountsRolled | None = None
    """Battle state shared by the five-round engine and its replay formats."""

    battleplan: Battleplan = Battleplan()
    battle_round: Annotated[int, Field(ge=1, le=5)] = 1
    turn: Annotated[int, Field(ge=0, le=10)] = 0
    phase: Phase = "priority"
    round_first: Side = "red"
    priority_winner: Side | None = None
    combat_side: Side | None = None
    combat_passes: Annotated[int, Field(ge=0, le=2)] = 0
    charge: PendingCharge | None = None
    modifiers: tuple[Modifier, ...] = ()
    assignments: tuple[ObjectiveAssignment, ...] = ()
    ruling: PendingRuling | None = None
    roster_sources: tuple[RosterSource, ...] = ()
    ability_pack: AbilityPack | None = None
    magic: PendingMagic | None = None
    magic_uses: tuple[MagicUse, ...] = ()
    rituals: tuple[Ritual, ...] = ()
    miscast_units: tuple[str, ...] = ()
    exhausted_reserves: tuple[str, ...] = ()
    closed_ability_windows: tuple[Side, ...] = ()
    choose_casualties: bool = False
    damage_window: "DamageWindowOpened | None" = None
    returned_this_phase: tuple[str, ...] = ()
    rules_revision: Literal[7, 8, 9, 10, 11, 12, 13] = 7
    shards_used: tuple[str, ...] = ()
    shards_armed: tuple[str, ...] = ()
    backlash: str | None = None
    destruction_history: tuple["UnitDestroyed", ...] = ()
    incoming_hit_penalties: tuple["RelocationProtected", ...] = ()
    charge_dice_penalties: tuple["ChargeDiceReduced", ...] = ()
    initial_control_resolved: bool = False
    priority_decision: "PriorityDecided | None" = None
    round_underdog: Side | None = None
    underdog_override: Side | None = None
    turn_ledger: TurnLedger | None = None
    tactics: tuple[CardProgress, ...] = ()
    primary_vp: Counters = Counters()
    tactic_vp: Counters = Counters()
    sniper_units: tuple[str, ...] = ()
    ran_units: tuple[str, ...] = ()
    retreated_units: tuple[str, ...] = ()
    set_up_this_turn: tuple[str, ...] = ()
    pools: tuple[AttackPool, ...] = ()
    damage_plan: DamagePlan | None = None
    rule_modifiers: tuple[RuleModifier, ...] = ()
    rule_uses: tuple[tuple[Side, str, str | None], ...] = ()
    terrain_profiles: tuple[FactionTerrainProfile, ...] = ()
    army_traits: tuple[ArmyTraitGrant, ...] = ()
    round_abilities: RoundAbilityWindow | None = None
    terrain_phase_uses: tuple[str, ...] = ()
    replaced_units: tuple[str, ...] = ()
    power_through: PowerThroughStarted | None = None
    opponent_window: bool = False
    phase_commands: tuple[CommandSpent, ...] = ()
    ran_or_retreated: tuple[str, ...] = ()
    charged_units: tuple[str, ...] = ()
    maneuver: ManeuverStarted | None = None
    rally: RallyRolled | None = None
    fight: FightStarted | None = None
    fight_positioned: bool = False
    fight_tier: FightTier = "pre"
    first_units: tuple[str, ...] = ()
    strike_effects: tuple[StrikeApplied, ...] = ()

    @property
    def window_id(self) -> str:
        return f"{self.battle_round}:{self.turn}:{self.decision_kind}:{self.version}"

    @property
    def decision_kind(self) -> str:
        if self.attack_counts:
            return "allocate_attacks"
        if self.round_abilities:
            return "start_of_round"
        if self.twist_first:
            return "aqshy_twist"
        if (self.phase == "priority" and self.initial_control_resolved and self.battle_round == 1
                and self.battleplan.battlepack and self.battleplan.battlepack.config_version == 2):
            from .aqshy_official import mark_request
            if mark_request(self):
                return "aqshy_setup"
        if self.pain_window:
            return "fight_through_the_pain"
        if self.aqshy_turn and not self.damage_plan:
            return "place_of_power_choice" if self.aqshy_turn.choice_for else "start_of_turn"
        if self.damage_window:
            return "allocate_damage"
        if self.rules_revision >= 9 and self.pending:
            return "reaction"
        if self.pools or self.damage_plan:
            return "select_damage_pool"
        if self.power_through:
            return "power_through_place"
        if self.magic:
            return "magic_" + self.magic.step
        if self.backlash and not self.magic:
            return "magic_backlash"
        if self.charge:
            return "charge_reroll" if self.charge.reroll_pending else "charge_place"
        if self.ruling:
            return "ruling"
        if self.maneuver:
            return self.maneuver.maneuver + "_place"
        if self.rally:
            return "rally_spend"
        if self.fight:
            return "fight_target" if self.fight_positioned else "pile_in"
        if self.opponent_window:
            return self.phase + "_opponent"
        if self.rules_revision >= 8 and self.phase == "combat" and self.fight_tier == "pre":
            return "combat_abilities"
        return super().decision_kind


class CommandBase(Data):
    id: Annotated[str, Field(min_length=1)]
    state_version: NonNegative
    window_id: str
    side: Side


class Move(CommandBase):
    kind: Literal["move"] = "move"
    unit_id: str
    destination: Point
    waypoints: tuple[Point, ...] = ()
    formation: FormationIntent = "auto"
    model_paths: tuple[ModelMove, ...] = ()


class BeginAttack(CommandBase):
    kind: Literal["begin_attack"] = "begin_attack"
    attacker_id: str
    weapon_choices: tuple[AttackSlot, ...] = ()


class DeclareAttack(CommandBase):
    attack_id: str | None = None
    weapon_choices: tuple[AttackSlot, ...] = ()
    crit_choices: CritChoices | None = None
    kind: Literal["declare_attack"] = "declare_attack"
    attacker_id: str
    target_id: str | None = None
    allocations: tuple[AttackAllocation, ...] = ()

    @model_validator(mode="after")
    def exclusive_targets(self) -> Self:
        if (self.target_id is not None) == bool(self.allocations):
            raise ValueError("choose a target or explicit attack allocations")
        return self


class React(CommandBase):
    kind: Literal["react"] = "react"
    choice: Literal["guard", "pass", "all_out_attack", "all_out_defence"]
    target_id: str | None = None


class Score(CommandBase):
    kind: Literal["score"] = "score"


class EndPhase(CommandBase):
    kind: Literal["end_phase"] = "end_phase"


class RollPriority(CommandBase):
    kind: Literal["roll_priority"] = "roll_priority"


class ChoosePriority(CommandBase):
    kind: Literal["choose_priority"] = "choose_priority"
    first_side: Side


class InitializeObjectives(CommandBase):
    kind: Literal["initialize_objectives"] = "initialize_objectives"


class ActivateSnipers(CommandBase):
    kind: Literal["activate_snipers"] = "activate_snipers"
    unit_id: str


class BeginCharge(CommandBase):
    kind: Literal["begin_charge"] = "begin_charge"
    unit_id: str
    target_id: str | None = None


class PlacementCommand(CommandBase):
    destination: Point | None = None
    waypoints: tuple[Point, ...] = ()
    formation: FormationIntent = "auto"
    model_paths: tuple[ModelMove, ...] = ()


class FinishCharge(PlacementCommand):
    kind: Literal["finish_charge"] = "finish_charge"


class AllocateObjective(CommandBase):
    kind: Literal["allocate_objective"] = "allocate_objective"
    assignment: ObjectiveAssignment


class UseAbility(CommandBase):
    kind: Literal["use_ability"] = "use_ability"
    unit_id: str
    ability_id: str


class ResolveRuling(CommandBase):
    kind: Literal["resolve_ruling"] = "resolve_ruling"
    stat: Stat | None = None
    reason: Annotated[str, Field(min_length=1, max_length=240)]


class InvokeAbility(CommandBase):
    kind: Literal["invoke_ability"] = "invoke_ability"
    caster_id: str
    ability_id: str
    target_id: str
    destination: Point | None = None
    spend: bool = True
    intervention: bool = False


class Unbind(CommandBase):
    kind: Literal["unbind"] = "unbind"
    wizard_id: str | None = None


class Banish(CommandBase):
    kind: Literal["banish"] = "banish"
    caster_id: str
    target_id: str


class ResolveMagicJudge(CommandBase):
    kind: Literal["magic_judge"] = "magic_judge"
    option: Annotated[int, Field(ge=0, le=4)]
    reason: Annotated[str, Field(min_length=1, max_length=240)]
    judge_model: str | None = None


class CloseAbilityWindow(CommandBase):
    kind: Literal["close_ability_window"] = "close_ability_window"


class AllocateDamage(CommandBase):
    kind: Literal["allocate_damage"] = "allocate_damage"
    model_ids: tuple[str, ...] = ()


class BeginManeuver(CommandBase):
    kind: Literal["begin_maneuver"] = "begin_maneuver"
    unit_id: str
    maneuver: Maneuver


class FinishManeuver(PlacementCommand):
    kind: Literal["finish_maneuver"] = "finish_maneuver"


class BeginFight(CommandBase):
    kind: Literal["begin_fight"] = "begin_fight"
    unit_id: str


class PileIn(PlacementCommand):
    kind: Literal["pile_in"] = "pile_in"
    target_id: str | None = None


class FinishFight(CommandBase):
    kind: Literal["finish_fight"] = "finish_fight"


class Rally(CommandBase):
    kind: Literal["rally"] = "rally"
    unit_id: str
    musician: bool = True


class SpendRally(CommandBase):
    kind: Literal["spend_rally"] = "spend_rally"
    heal: NonNegative = 0
    model_ids: tuple[str, ...] = ()


class CoveringFire(CommandBase):
    weapon_choices: tuple[AttackSlot, ...] = ()
    crit_choices: CritChoices | None = None
    kind: Literal["covering_fire"] = "covering_fire"
    unit_id: str
    target_id: str


class CounterCharge(CommandBase):
    kind: Literal["counter_charge"] = "counter_charge"
    unit_id: str


class PowerThrough(CommandBase):
    kind: Literal["power_through"] = "power_through"
    unit_id: str
    target_id: str


class FinishPowerThrough(PlacementCommand):
    kind: Literal["finish_power_through"] = "finish_power_through"


class SelectDamagePool(CommandBase):
    kind: Literal["select_damage_pool"] = "select_damage_pool"
    target_id: str | None = None
    pool_id: str | None = None

    @model_validator(mode="after")
    def check_key(self):
        if bool(self.target_id) == bool(self.pool_id):
            raise ValueError("select exactly one damage pool key")
        return self


class ActivateAbility(CommandBase):
    kind: Literal["activate_ability"] = "activate_ability"
    ability_id: str
    source_id: str | None = None
    target_ids: Annotated[tuple[str, ...], Field(max_length=3)] = ()


class SetUpReserve(CommandBase):
    kind: Literal["set_up_reserve"] = "set_up_reserve"
    unit_id: str
    positions: Annotated[tuple[ModelPosition, ...], Field(min_length=1)]



class PlaceRelocated(CommandBase):
    kind: Literal["place_relocated"] = "place_relocated"
    positions: tuple[ModelPosition, ...] = ()


class ResolveChant(CommandBase):
    kind: Literal["resolve_chant"] = "resolve_chant"
    spend: bool


class ActivateShards(CommandBase):
    kind: Literal["activate_shards"] = "activate_shards"
    unit_id: str


class DiscardCastDie(CommandBase):
    kind: Literal["discard_cast_die"] = "discard_cast_die"
    index: Annotated[int, Field(ge=0, le=2)]


class ResolveBacklash(CommandBase):
    kind: Literal["resolve_backlash"] = "resolve_backlash"


class ResolveChargeReroll(CommandBase):
    kind: Literal["resolve_charge_reroll"] = "resolve_charge_reroll"
    reroll: bool


class UseTunnels(CommandBase):
    kind: Literal["use_tunnels"] = "use_tunnels"
    source_terrain_id: str
    target_unit_id: str
    dest_terrain_id: str | None = None
    positions: Annotated[tuple[ModelPosition, ...], Field(min_length=1)]


class UseVermintide(CommandBase):
    kind: Literal["use_vermintide"] = "use_vermintide"
    source_terrain_id: str
    target_unit_id: str
    dest_terrain_id: str
    selected_model_ids: Annotated[tuple[str, ...], Field(min_length=1)]
    positions: Annotated[tuple[ModelPosition, ...], Field(min_length=1)]


class PlaceFactionTerrain(CommandBase):
    kind: Literal["place_faction_terrain"] = "place_faction_terrain"
    rule_key: Literal["splinters_of_the_vermindoom"]
    position: Point
    yaw: Annotated[float, Field(allow_inf_nan=False)] = 0.


class EndRoundAbilities(CommandBase):
    kind: Literal["end_round_abilities"] = "end_round_abilities"

class ActivatePlaceOfPower(CommandBase):
    kind: Literal["activate_place_of_power"] = "activate_place_of_power"
    hero: PlaceOfPower


class ChoosePlaceOfPower(CommandBase):
    kind: Literal["choose_place_of_power"] = "choose_place_of_power"
    choice: PowerChoice


class PassAqshyTurn(CommandBase):
    kind: Literal["pass_aqshy_turn"] = "pass_aqshy_turn"


class FightThroughPain(CommandBase):
    kind: Literal["fight_through_the_pain"] = "fight_through_the_pain"
    spend: NonNegative


class EruptionOfFury(CommandBase):
    kind: Literal["eruption_of_fury"] = "eruption_of_fury"
    weapon: AttackSlot
    target_id: str
    spend: Annotated[int, Field(ge=1, le=3)]


class AllocateTerrain(CommandBase):
    kind: Literal["allocate_terrain"] = "allocate_terrain"
    assignment: TerrainAssignment


class ChooseBattleMark(CommandBase):
    kind: Literal["choose_battle_mark"] = "choose_battle_mark"
    target_id: str


class CacheEmberstone(CommandBase):
    kind: Literal["cache_emberstone"] = "cache_emberstone"
    unit_id: str


class AugmentEmberstone(CommandBase):
    kind: Literal["augment_emberstone"] = "augment_emberstone"
    unit_id: str
    stat: Literal["hit", "wound"]


class ResolveAqshyTwist(CommandBase):
    kind: Literal["resolve_aqshy_twist"] = "resolve_aqshy_twist"
    target_id: str | None = None
    focus_modifier: Literal[-3, 0, 3] = 0


Command = Annotated[
    Move | BeginAttack | DeclareAttack | React | Score | EndPhase | RollPriority | ChoosePriority | BeginCharge | FinishCharge
    | AllocateObjective | UseAbility | ResolveRuling | InvokeAbility | Unbind | Banish | ResolveMagicJudge | CloseAbilityWindow
    | AllocateDamage | BeginManeuver | FinishManeuver | BeginFight | PileIn | FinishFight | Rally | SpendRally
    | CoveringFire | CounterCharge | PowerThrough | FinishPowerThrough | SelectDamagePool | SetUpReserve
    | InitializeObjectives | ActivateSnipers | PlaceRelocated | ResolveChant | ActivateShards | DiscardCastDie
    | ResolveBacklash | ResolveChargeReroll | ActivateAbility
    | UseTunnels | UseVermintide | PlaceFactionTerrain | EndRoundAbilities
    | ActivatePlaceOfPower | ChoosePlaceOfPower | PassAqshyTurn | FightThroughPain | EruptionOfFury | AllocateTerrain
    | ChooseBattleMark | CacheEmberstone | AugmentEmberstone | ResolveAqshyTwist,
    Field(discriminator="kind"),
]


class Moved(Data):
    kind: Literal["moved"] = "moved"
    unit_id: str
    destination: Point
    elevation: Height = 0
    waypoints: tuple[Point, ...] = ()
    model_positions: tuple[ModelPosition, ...] = ()
    model_paths: tuple[ModelMove, ...] = ()
    movement_order: Literal["parallel", "sequential"] = "parallel"
    movement_kind: Literal["normal", "charge", "run", "retreat", "redeploy", "pile_in", "power_through"] = "normal"


class AttackDeclared(Data):
    attack_id: str | None = None
    attack_mode: AttackMode | None = None
    ability_source: str | None = None
    crit_choices: tuple[CritSlotChoice, ...] = ()
    kind: Literal["attack_declared"] = "attack_declared"
    attacker_id: str
    target_id: str | None = None
    allocations: tuple[AttackAllocation, ...] = ()
    profile_penalties: tuple[int, ...] = ()
    covering: bool = False
    side: Side
    first_reaction: Side | None = None


class ReactionChosen(Data):
    kind: Literal["reaction_chosen"] = "reaction_chosen"
    side: Side
    choice: Literal["guard", "pass", "all_out_attack", "all_out_defence"]


class ModelDamage(Data):
    model_id: str
    damage_taken: NonNegative


class WeaponRolls(Data):
    selected_crit: CritAbility | None = None
    mortal_damage_rolls: tuple[Die, ...] = ()
    model_id: str
    weapon: str
    weapon_slot_id: NonNegative | None = None
    hits: tuple[Die, ...]
    wounds: tuple[Die, ...]
    saves: tuple[Die, ...]
    damage_rolls: tuple[Die, ...] = ()
    save_modifier: int = 0
    hit_modifier: int = 0
    wound_modifier: int = 0


class AttackResolved(Data):
    ward_resolutions: tuple[WardResolution, ...] = ()
    kind: Literal["attack_resolved"] = "attack_resolved"
    target_id: str
    melee_attacker_id: str | None = None
    hit_rolls: tuple[Die, ...]
    wound_rolls: tuple[Die, ...]
    save_rolls: tuple[Die, ...]
    ward_rolls: tuple[Die, ...]
    damage_pool: NonNegative
    blocked_damage: NonNegative
    damage_allocated: NonNegative
    target_damage_taken: NonNegative
    hit_modifier: int = 0
    wound_modifier: int = 0
    save_modifier: int = 0
    damage_rolls: tuple[Die, ...] = ()
    model_damage: tuple[ModelDamage, ...] = ()
    removed_model_ids: tuple[str, ...] = ()
    weapon_rolls: tuple[WeaponRolls, ...] = ()


class Scored(Data):
    kind: Literal["scored"] = "scored"
    objectives: tuple[Contest, ...]
    awarded: Counters


class PhaseChanged(Data):
    kind: Literal["phase_changed"] = "phase_changed"
    phase: Phase


class TurnStarted(Data):
    kind: Literal["turn_started"] = "turn_started"
    side: Side


class RoundStarted(Data):
    kind: Literal["round_started"] = "round_started"
    number: Annotated[int, Field(ge=2, le=5)]


class PriorityRolled(Data):
    kind: Literal["priority_rolled"] = "priority_rolled"
    red: Die
    blue: Die
    winner: Side


class PriorityDecided(Data):
    kind: Literal["priority_decided"] = "priority_decided"
    first_side: Side
    choosing_side: Side
    double_turn: bool
    reason: Literal["none", "voluntary_seize", "forced"]


class UnderdogDetermined(Data):
    kind: Literal["underdog_determined"] = "underdog_determined"
    opening_vp: Counters
    side: Side | None
    override_side: Side | None
    override_triggered: bool


class ObjectivesResolved(Data):
    kind: Literal["objectives_resolved"] = "objectives_resolved"
    objectives: tuple[Contest, ...]
    initial: bool = False


class PrimaryScored(Data):
    kind: Literal["primary_scored"] = "primary_scored"
    side: Side
    vp: NonNegative
    conditions: tuple[str, ...]


class BattleTacticCompleted(Data):
    kind: Literal["battle_tactic_completed"] = "battle_tactic_completed"
    side: Side
    card_id: CardId
    stage: TacticStage
    vp: Literal[5] = 5


class SnipersActivated(Data):
    kind: Literal["snipers_activated"] = "snipers_activated"
    unit_id: str


class CombatPassed(Data):
    kind: Literal["combat_passed"] = "combat_passed"
    side: Side


class ChargeRolled(Data):
    kind: Literal["charge_rolled"] = "charge_rolled"
    charge: PendingCharge


class ChargeFinished(Data):
    kind: Literal["charge_finished"] = "charge_finished"
    unit_id: str
    succeeded: bool | None = None


class ObjectiveAssigned(Data):
    kind: Literal["objective_assigned"] = "objective_assigned"
    assignment: ObjectiveAssignment


class CpChanged(Data):
    kind: Literal["cp_changed"] = "cp_changed"
    side: Side
    delta: int


class ModifierApplied(Data):
    kind: Literal["modifier_applied"] = "modifier_applied"
    modifier: Modifier


class ModifiersExpired(Data):
    kind: Literal["modifiers_expired"] = "modifiers_expired"
    turn: Positive


class AbilityResolved(Data):
    kind: Literal["ability_resolved"] = "ability_resolved"
    unit_id: str
    ability_id: str
    approved: bool = True
    reason: str = ""


class RulingRequested(Data):
    kind: Literal["ruling_requested"] = "ruling_requested"
    ruling: PendingRuling


class MagicRolled(Data):
    kind: Literal["magic_rolled"] = "magic_rolled"
    use: MagicUse | None = None
    dice: tuple[Die, ...] = ()
    total: NonNegative = 0
    outcome: str
    pending: PendingMagic | None = None
    ritual: Ritual | None = None
    miscast_unit: str | None = None
    shards_consumed: str | None = None
    discard_index: Annotated[int, Field(ge=0, le=2)] | None = None


class MagicResolved(Data):
    kind: Literal["magic_resolved"] = "magic_resolved"
    ability_id: str
    caster_id: str
    target_id: str
    applied: bool
    option: NonNegative = 0
    reason: str = ""
    judge_model: str | None = None


class AbilityDamage(Data):
    ward_resolutions: tuple[WardResolution, ...] = ()
    kind: Literal["ability_damage"] = "ability_damage"
    target_id: str
    amount: NonNegative
    rolls: tuple[Die, ...] = ()
    ward_rolls: tuple[Die, ...] = ()
    model_damage: tuple[ModelDamage, ...] = ()
    removed_model_ids: tuple[str, ...] = ()


class ModelsReturned(Data):
    kind: Literal["models_returned"] = "models_returned"
    unit_id: str
    models: tuple[ModelPosition, ...]
    rolls: tuple[Die, ...] = ()


class ManifestationPlaced(Data):
    kind: Literal["manifestation_placed"] = "manifestation_placed"
    unit: Unit


class ManifestationRemoved(Data):
    kind: Literal["manifestation_removed"] = "manifestation_removed"
    unit_id: str
    reserve_id: str
    cause: Literal["banished", "destroyed"]


class AbilityWindowClosed(Data):
    kind: Literal["ability_window_closed"] = "ability_window_closed"
    side: Side


class DamageWindowOpened(Data):
    kind: Literal["damage_window_opened"] = "damage_window_opened"
    damage: Annotated[AttackResolved | AbilityDamage, Field(discriminator="kind")]


class CoherencyLosses(Data):
    kind: Literal["coherency_losses"] = "coherency_losses"
    unit_id: str
    model_ids: tuple[str, ...]


class OpponentWindowOpened(Data):
    kind: Literal["opponent_window_opened"] = "opponent_window_opened"


class ManeuverFinished(Data):
    kind: Literal["maneuver_finished"] = "maneuver_finished"
    unit_id: str
    maneuver: Maneuver


class FightFinished(Data):
    kind: Literal["fight_finished"] = "fight_finished"
    unit_id: str


class RallySpent(Data):
    kind: Literal["rally_spent"] = "rally_spent"
    unit_id: str
    healed: NonNegative
    model_ids: tuple[str, ...] = ()


class DamagePoolsReady(Data):
    kind: Literal["damage_pools_ready"] = "damage_pools_ready"
    pools: tuple[AttackPool, ...]


class DamagePoolFinished(Data):
    kind: Literal["damage_pool_finished"] = "damage_pool_finished"
    target_id: str


class PowerThroughFinished(Data):
    kind: Literal["power_through_finished"] = "power_through_finished"
    unit_id: str


class ReserveSetUp(Data):
    kind: Literal["reserve_set_up"] = "reserve_set_up"
    unit_id: str
    positions: tuple[ModelPosition, ...]


class ReserveDestroyed(Data):
    kind: Literal["reserve_destroyed"] = "reserve_destroyed"
    unit_id: str



class UnitRelocated(Data):
    kind: Literal["unit_relocated"] = "unit_relocated"
    unit_id: str
    positions: tuple[ModelPosition, ...]


class RelocationProtected(Data):
    kind: Literal["relocation_protected"] = "relocation_protected"
    unit_id: str
    battle_round: Positive


class UnitHealed(Data):
    kind: Literal["unit_healed"] = "unit_healed"
    unit_id: str
    die: Annotated[int, Field(ge=1, le=3)]
    amount: NonNegative


class ShardsActivated(Data):
    kind: Literal["shards_activated"] = "shards_activated"
    unit_id: str


class BacklashQueued(Data):
    kind: Literal["backlash_queued"] = "backlash_queued"
    unit_id: str


class BacklashReleased(Data):
    kind: Literal["backlash_released"] = "backlash_released"
    unit_id: str


class UnitDestroyed(Data):
    kind: Literal["unit_destroyed"] = "unit_destroyed"
    unit_id: str
    side: Side
    keywords: tuple[str, ...]
    cause: Literal["attack", "ability", "coherency", "reserve_expired"]
    source_seq: Positive


class ChargeDiceReduced(Data):
    kind: Literal["charge_dice_reduced"] = "charge_dice_reduced"
    unit_id: str
    expires_on_side: Side


class ChargeRerollResolved(Data):
    kind: Literal["charge_reroll_resolved"] = "charge_reroll_resolved"
    unit_id: str
    original: Annotated[tuple[Die, ...], Field(min_length=1, max_length=2)]
    final: Annotated[tuple[Die, ...], Field(min_length=1, max_length=2)]
    rerolled: bool


class RuleModifiersApplied(Data):
    kind: Literal["rule_modifiers_applied"] = "rule_modifiers_applied"
    modifiers: tuple[RuleModifier, ...]


class AbilityActivated(Data):
    kind: Literal["ability_activated"] = "ability_activated"
    ability_id: str
    side: Side
    source_id: str | None = None
    target_ids: tuple[str, ...]


class DamagePlanOpened(Data):
    kind: Literal["damage_plan_opened"] = "damage_plan_opened"
    plan: DamagePlan


class DamagePoolSelected(Data):
    kind: Literal["damage_pool_selected"] = "damage_pool_selected"
    pool_id: str


class DamagePoolClosed(Data):
    kind: Literal["damage_pool_closed"] = "damage_pool_closed"
    pool_id: str
    skipped: bool = False


class FactionTerrainPlaced(Data):
    kind: Literal["faction_terrain_placed"] = "faction_terrain_placed"
    unit: Unit


class FactionTerrainDestroyed(Data):
    kind: Literal["faction_terrain_destroyed"] = "faction_terrain_destroyed"
    unit_id: str
    source_seq: Positive


class RoundAbilitiesChanged(Data):
    kind: Literal["round_abilities_changed"] = "round_abilities_changed"
    window: RoundAbilityWindow | None


class TerrainAbilityUsed(Data):
    kind: Literal["terrain_ability_used"] = "terrain_ability_used"
    ability_id: str
    source_id: str
    target_id: str


class ReplacementCreated(Data):
    kind: Literal["replacement_created"] = "replacement_created"
    unit: Unit
    original_id: str
    selected_model_ids: tuple[str, ...]


class TransitHazardRolled(Data):
    kind: Literal["transit_hazard_rolled"] = "transit_hazard_rolled"
    terrain_id: str
    target_id: str
    pool_id: str
    die: Annotated[int, Field(ge=1, le=3)]

class RaisingTheHeat(Data):
    kind: Literal["raising_the_heat"] = "raising_the_heat"
    attacker: Side


class SimmeringRage(Data):
    kind: Literal["simmering_rage"] = "simmering_rage"
    dice: Counters


class RageExpired(Data):
    kind: Literal["rage_expired"] = "rage_expired"


class PlaceOfPowerRolled(Data):
    kind: Literal["place_of_power_rolled"] = "place_of_power_rolled"
    hero: PlaceOfPower
    die: Die


class PlaceOfPowerChosen(Data):
    kind: Literal["place_of_power_chosen"] = "place_of_power_chosen"
    choice: PowerChoice


class AqshyTurnPassed(Data):
    kind: Literal["aqshy_turn_passed"] = "aqshy_turn_passed"
    side: Side


class PainWindowOpened(Data):
    kind: Literal["pain_window_opened"] = "pain_window_opened"
    pool_id: str
    remaining: Positive
    damage: AttackResolved | AbilityDamage


class PainResolved(Data):
    kind: Literal["pain_resolved"] = "pain_resolved"
    side: Side
    pool_id: str
    rolls: tuple[Die, ...]


class EruptionStarted(Data):
    kind: Literal["eruption_started"] = "eruption_started"
    ticket: EruptionTicket


class EruptionRolled(Data):
    kind: Literal["eruption_rolled"] = "eruption_rolled"
    hits: Annotated[tuple[Die, ...], Field(min_length=1, max_length=3)]


class TerrainAssigned(Data):
    kind: Literal["terrain_assigned"] = "terrain_assigned"
    assignment: TerrainAssignment


class TerrainControlResolved(Data):
    kind: Literal["terrain_control_resolved"] = "terrain_control_resolved"
    terrain: tuple[TerrainContest, ...]


class ObjectiveRemoved(Data):
    kind: Literal["objective_removed"] = "objective_removed"
    objective_id: str


class BattleMarkChosen(Data):
    kind: Literal["battle_mark_chosen"] = "battle_mark_chosen"
    mark: BattleMark


class EmberstoneCached(Data):
    kind: Literal["emberstone_cached"] = "emberstone_cached"
    unit_id: str


class EmberstoneAugmented(Data):
    kind: Literal["emberstone_augmented"] = "emberstone_augmented"
    unit_id: str
    stat: Literal["hit", "wound"]


class AqshyTwistOpened(Data):
    kind: Literal["aqshy_twist_opened"] = "aqshy_twist_opened"
    first_side: Side


class CollapseRoll(Data):
    objective_id: str
    die: Die
    contenders: NonNegative
    modifier: Literal[-3, 0, 3] = 0


class AqshyTwistResolved(Data):
    kind: Literal["aqshy_twist_resolved"] = "aqshy_twist_resolved"
    target_id: str | None = None
    collapse_rolls: tuple[CollapseRoll, ...] = ()


Payload = Annotated[
    Moved | AttackCountsRolled | AttackDeclared | ReactionChosen | AttackResolved | Scored | PhaseChanged | TurnStarted
    | RoundStarted | PriorityRolled | CombatPassed | ChargeRolled | ChargeFinished | ObjectiveAssigned
    | CpChanged | ModifierApplied | ModifiersExpired | AbilityResolved | RulingRequested | MagicRolled
    | MagicResolved | AbilityDamage | ModelsReturned | ManifestationPlaced | ManifestationRemoved | AbilityWindowClosed
    | DamageWindowOpened | CoherencyLosses | CommandSpent | ManeuverStarted | ManeuverFinished
    | RallyRolled | RallySpent | FightStarted | FightPositioned | FightFinished | FightTierChanged
    | OpponentWindowOpened | StrikeApplied | DamagePoolsReady | DamagePoolFinished
    | PowerThroughStarted | PowerThroughFinished | ReserveSetUp | ReserveDestroyed
    | PriorityDecided | UnderdogDetermined | ObjectivesResolved | PrimaryScored | BattleTacticCompleted | SnipersActivated
    | UnitRelocated | RelocationProtected | UnitHealed | ShardsActivated | BacklashQueued | BacklashReleased
    | UnitDestroyed | ChargeDiceReduced | ChargeRerollResolved
    | RuleModifiersApplied | AbilityActivated | DamagePlanOpened | DamagePoolSelected | DamagePoolClosed
    | FactionTerrainPlaced | FactionTerrainDestroyed | RoundAbilitiesChanged | TerrainAbilityUsed
    | ReplacementCreated | TransitHazardRolled | RaisingTheHeat | SimmeringRage | RageExpired | PlaceOfPowerRolled
    | PlaceOfPowerChosen | AqshyTurnPassed | PainWindowOpened | PainResolved | EruptionStarted | EruptionRolled
    | TerrainAssigned | TerrainControlResolved | ObjectiveRemoved | BattleMarkChosen | EmberstoneCached
    | EmberstoneAugmented | AqshyTwistOpened | AqshyTwistResolved,
    Field(discriminator="kind"),
]


class RecordedEvent(Data):
    seq: Positive
    effect: Payload


class Commit(Data):
    kind: Literal["commit"] = "commit"
    command: Command
    events: Annotated[tuple[RecordedEvent, ...], Field(min_length=1)]
    commentary: str = ""
    taunt: str = ""
