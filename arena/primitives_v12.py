"""Reviewed v12 rule metadata and pure, context-specific rule queries."""
from dataclasses import dataclass, replace
from types import MappingProxyType
from itertools import combinations
from math import sqrt
from typing import Annotated, Literal, Mapping

from pydantic import Field

from shapely import union_all

from . import warscroll_v11 as legacy
from .geometry import EPSILON, board_polygons
from .model import (
    AbilityActivated, AbilitySpec, ActivateAbility, ActivateSnipers, AttackRollDelta, BattleState,
    ConditionalWardRule, ModelDiceDamageEffect, PrayerModifiersEffect, WeaponTraitGrant, ChargeDiceDelta, ChargeDiceEffect, ChargeDiceReduced, DamageEffect, Data, HealEffect,
    RelocateEffect, RelocationProtected, ReturnEffect, RuleModifier, StatEffect, StrikeEffect,
    RuleModifiersApplied, SelectDamagePool, SnipersActivated, WeaponDelta, WeaponFilter,
)
from .rules_v13 import MagicRollModifier, MovementExclusionAura, is_manifestation
from .squadplay import occupied_models, separation, visible

CLAW = "ed84-8b06-6ddb-8e45"
SYNC = "2e6e-9b41-9d38-a395"
SNIPERS = "826-ccd8-49f5-d5e8"
STALWART = "1cbc-55af-afbf-6165"
VOLATILE = "6fab-6d2e-bb4f-7588"
TUNNELS = "a81b-3802-2d67-c5a7"
VERMINTIDE = "9d13-1e94-8089-8cac"
THUNDERSHOCK = "614c-a95c-49a9-a0bc"


def enabled(state):
    return isinstance(state, BattleState) and state.rules_revision >= 12


def keyword(value):
    return " ".join(value.upper().replace("-", " ").split())


class UnitPredicate(Data):
    all_keywords: tuple[str, ...] = ()
    any_keywords: tuple[str, ...] = ()
    none_keywords: tuple[str, ...] = ()
    exclude_summons: bool = True
    exclude_faction_terrain: bool = True
    charged: bool = False

    def matches(self, state, unit):
        tags = {keyword(tag) for tag in unit.keywords}
        manifestation = is_manifestation(unit) if state.rules_revision >= 13 else bool(unit.summons)
        return (unit.on_field and not (self.exclude_summons and manifestation)
                and not (self.exclude_faction_terrain and unit.faction_terrain)
                and set(self.all_keywords) <= tags
                and (not self.any_keywords or bool(tags.intersection(self.any_keywords)))
                and not tags.intersection(self.none_keywords)
                and (not self.charged or unit.id in state.charged_units))


class SpatialConstraint(Data):
    mode: Literal["within", "wholly_within"]
    inches: Annotated[float, Field(gt=0, le=120)]
    visible: bool = False
    measure: Literal["elevation", "horizontal"] = "elevation"

    def matches(self, state, anchors, target):
        """Each anchor is one unit. Only base shapes within that unit may be combined."""
        from .obscuring import blocks_visibility

        if state.rules_revision >= 13:
            from .attack_v8 import targeting_rows
            rows_for = lambda unit: targeting_rows(state, unit)
        else:
            rows_for = occupied_models
        rows = rows_for(target)
        if not rows:
            return False
        walls = board_polygons(state.board) if self.visible else ()
        reach = self.inches + EPSILON
        for anchor in anchors:
            sources = rows_for(anchor)
            if self.visible and blocks_visibility(state, anchor, target, sources, rows):
                continue
            if not any((separation(left, right) if self.measure == "elevation"
                        else left[3].distance(right[3])) <= reach
                       and (not self.visible or (state.rules_revision >= 13 and anchor.id == target.id) or visible(left, right, walls))
                       for left in sources for right in rows):
                continue
            if self.mode == "within":
                return True
            if all(union_all([
                src[3].buffer(sqrt(max(0., reach ** 2 - dz ** 2)), quad_segs=64)
                for src in sources
                if (dz := abs(src[2] - row[2]) if self.measure == "elevation" else 0.) <= reach
            ]).covers(row[3]) for row in rows):
                return True
        return False


class TargetFilter(Data):
    side: Literal["friendly", "enemy"]
    units: UnitPredicate = UnitPredicate()
    spatial: SpatialConstraint | None = None

    def matches(self, state, source, target):
        return ((source.side == target.side) == (self.side == "friendly") and self.units.matches(state, target)
                and (self.spatial is None or self.spatial.matches(state, (source,), target)))


class PlacementSpec(Data):
    enemy_gap: Annotated[float, Field(ge=0, le=120)]
    destination_anchor: SpatialConstraint | None = None


class PassiveControlRule(Data):
    territory: Literal["friendly", "enemy", "neutral"]
    delta: int


class DestroyedFriendlyUnit(Data):
    keyword: str

    def matches(self, state, unit):
        candidates = {row.id for row in state.units if not row.faction_terrain and not row.summons}
        return any(death.side == unit.side and death.unit_id in candidates
                   and self.keyword in {keyword(tag) for tag in death.keywords} for death in state.destruction_history)


class ChargeReroll(Data):
    condition: DestroyedFriendlyUnit


class ConditionalStrikeFirst(Data):
    condition: DestroyedFriendlyUnit
    requires_charged: bool = True


class ActivatedAbilitySpec(Data):
    phase: Literal["shooting", "combat"]
    selector: UnitPredicate
    source: Literal["unit", "army"]
    max_targets: Literal[1, 3]
    requires_stationary: bool = False
    effect: WeaponDelta


class AuraRule(Data):
    recipients: UnitPredicate
    anchors: UnitPredicate
    spatial: SpatialConstraint
    effect: AttackRollDelta


@dataclass(frozen=True)
class Review:
    digest: str
    faction: str
    scope: Literal["unit", "army", "terrain"]
    selection: str | None = None
    owner_entry: str | None = None
    target: TargetFilter | None = None
    placement: PlacementSpec | None = None
    control: PassiveControlRule | None = None
    reroll: ChargeReroll | None = None
    strike: ConditionalStrikeFirst | None = None
    activation: ActivatedAbilitySpec | None = None
    aura: AuraRule | None = None
    magic: Mapping | None = None
    enhanced_target: TargetFilter | None = None
    movement_exclusion: MovementExclusionAura | None = None
    magic_rolls: tuple[MagicRollModifier, ...] = ()
    ward: ConditionalWardRule | None = None


SKAVEN = "SKAVEN"
STORMCAST = "STORMCAST ETERNALS"
VENGEANCE = DestroyedFriendlyUnit(keyword="WARRIOR CHAMBER")
FRIENDLY_STORMCAST = TargetFilter(side="friendly", units=UnitPredicate(all_keywords=(STORMCAST,)),
                                 spatial=SpatialConstraint(mode="wholly_within", inches=12, visible=True))
def spell(name, threshold, range, effect, **overrides):
    return dict(name=name, kind="spell", threshold=threshold, range=range, visible=True, effect=effect,
                **({"target": "enemy"} | overrides))


REVIEWED = {
    "b918-ea95-5c6e-1dd5": Review("46598a358ede62cdeb8ddd8d1c8b9a778e94f3fb781e925378f2cdbdad460497", STORMCAST, "army",
        magic=spell("Lightning Blast", 5, 120, DamageEffect(amount="D3"), target="nearest_enemy",
                    once_per_turn=False, exclude_used_targets=True)),
    THUNDERSHOCK: Review("4ef34c9e191f7ae9b12c5e7cce0293a9dd0d61c2fd12c0a8035549c5877dd510", STORMCAST, "army",
        magic=spell("Thundershock", 6, 12, StatEffect(stat="wound", delta=-1),
                    until_caster_next_turn=True, caster_keyword=STORMCAST)),
    "458f-fce-ae73-9aa6": Review("65068e13825e88c355350a7018a5b6eadbb879922fd87b161c939a63a40f071f", SKAVEN, "unit", owner_entry="605a-d055-1afc-a02c",
        magic=dict(name="Seething Swarm", kind="end_turn", effect=ReturnEffect(amount="D3"), any_turn=True)),
    "245b-3151-8e02-551f": Review("4fd7df344a0ceb59703d9ae4175137ebea0c518a3c8258723f1ca057f4f09554", SKAVEN, "army",
        magic=spell("Warpgale", 6, 18, StrikeEffect(order="last"), caster_keyword=SKAVEN)),
    "eb4e-6a9d-87cb-b436": Review("35a8db88b8318db8b4d26a9d36606809a249e8fed220b7b959b5f0bde13ef59d", SKAVEN, "army",
        magic=spell("Wither", 6, 13, DamageEffect(amount="D3"))),
    STALWART: Review("b7bdc6436c0cbc71e50e8e74356df0be85c83e88db017eadf4a0ac21e445beb0", STORMCAST, "unit", owner_entry="e914-877f-21fe-8db9",
                     control=PassiveControlRule(territory="friendly", delta=3)),
    SNIPERS: Review("f89d5bdd05183e1ffc1bb49c0c7baa2d93781fd4b358070c8585829d5d1f581a", SKAVEN, "unit", owner_entry="160-3400-6da6-eb08",
        activation=ActivatedAbilitySpec(phase="shooting", selector=UnitPredicate(all_keywords=(SKAVEN,)), source="unit",
            max_targets=1, requires_stationary=True, effect=WeaponDelta(stat="range", delta=6,
                weapons=WeaponFilter(mode="ranged", names=("WARPLOCK JEZZAIL", "WARPLOCK JEZZAILS"))))),
    legacy.SHARDS: Review(legacy.SOURCES[legacy.SHARDS], SKAVEN, "unit", owner_entry="a451-d214-7ed8-75ca"),
    legacy.VENGEANCE: Review(legacy.SOURCES[legacy.VENGEANCE], STORMCAST, "unit", owner_entry="75e5-05cd-3163-7335",
                            reroll=ChargeReroll(condition=VENGEANCE), strike=ConditionalStrikeFirst(condition=VENGEANCE)),
    legacy.SKITTERLEAP: Review(legacy.SOURCES[legacy.SKITTERLEAP], SKAVEN, "army", placement=PlacementSpec(enemy_gap=9),
        target=TargetFilter(side="friendly", units=UnitPredicate(all_keywords=(SKAVEN, "HERO")),
                            spatial=SpatialConstraint(mode="wholly_within", inches=13, visible=True)),
        magic=spell("Skitterleap", 6, 13, RelocateEffect(), target="friendly", caster_keyword=SKAVEN, once_per_turn=False)),
    legacy.TRANSLOCATION: Review(legacy.SOURCES[legacy.TRANSLOCATION], STORMCAST, "army",
        target=FRIENDLY_STORMCAST, placement=PlacementSpec(enemy_gap=9),
        magic=dict(name="Translocation", kind="prayer", threshold=4, target="friendly", range=12, visible=True,
                   caster_keyword=STORMCAST, effect=RelocateEffect(), enhanced_at=8, enhanced_effect=RelocateEffect(protected=True))),
    legacy.HEALING_STORM: Review(legacy.SOURCES[legacy.HEALING_STORM], STORMCAST, "army", target=FRIENDLY_STORMCAST,
        magic=dict(name="Healing Storm", kind="prayer", threshold=4, target="friendly", range=12, visible=True,
                   caster_keyword=STORMCAST, once_per_turn=False, effect=HealEffect(), enhanced_at=8, enhanced_effect=HealEffect(group=True))),
    legacy.STARFALL: Review(legacy.SOURCES[legacy.STARFALL], STORMCAST, "army",
        target=TargetFilter(side="enemy", units=UnitPredicate(any_keywords=("INFANTRY", "CAVALRY")),
                            spatial=SpatialConstraint(mode="within", inches=18, visible=True)),
        magic=spell("Starfall", 7, 18, ChargeDiceEffect(), caster_keyword=STORMCAST)),
    VOLATILE: Review("12552050533fe88545305045bf21181a0aa80856faf09990c5ba63bf5fe4706d", SKAVEN, "terrain",
                     owner_entry="a177-dc85-8fd5-3509"),
    TUNNELS: Review("cf4d8133c94c860cd1f8da2444bfa454dbfbbdf40ef06e82ea062656b9acb81f", SKAVEN, "terrain",
                    owner_entry="a177-dc85-8fd5-3509"),
    VERMINTIDE: Review("8e1367b9e5f1e5f27b13f2a66a049cbdc8764771634c3e3daf41f40eb95ed407", SKAVEN, "terrain",
                       owner_entry="a177-dc85-8fd5-3509"),
    CLAW: Review("793329a783c850868d738a0b535ba792d178b8ef1e6d00551cdb8ae3c5506658", SKAVEN, "army", "Claw-horde",
        activation=ActivatedAbilitySpec(phase="combat", selector=UnitPredicate(all_keywords=("VERMINUS", SKAVEN), charged=True),
            source="army", max_targets=3, effect=WeaponDelta(stat="rend", delta=1, weapons=WeaponFilter(mode="melee")))),
    SYNC: Review("dbbcbd25264baadab4da179e9905b9aa53ea45f1b75ae1c0d217c8c44c6f5a42", STORMCAST, "army", "Thunderhead Host",
        aura=AuraRule(recipients=UnitPredicate(all_keywords=("WARRIOR CHAMBER", STORMCAST)),
            anchors=UnitPredicate(all_keywords=(STORMCAST,), none_keywords=("HERO", "BEAST", "WARRIOR CHAMBER")),
            spatial=SpatialConstraint(mode="wholly_within", inches=12),
            effect=AttackRollDelta(direction="outgoing", stat="hit", delta=1, weapons=WeaponFilter(mode="melee")))),
}


V12_REVIEWED = MappingProxyType({key: replace(rule, magic=MappingProxyType(dict(rule.magic)))
                                 if rule.magic is not None else rule for key, rule in REVIEWED.items()})
LORESEEKERS = "1aa8-9222-74e7-3a87"
BLESS_WEAPONS = "a212-6778-13b7-6956"
FILTH_CRUST = "f4dd-d5cd-fbbb-aa9"
RABID_TOUGH = "df68-5cb3-fdcd-92c2"
BILE_TORRENT = "4d8c-ca04-b33-21b9"
LIGHTNING_BLAST = "b918-ea95-5c6e-1dd5"
WITHER = "eb4e-6a9d-87cb-b436"
WARPGALE = "245b-3151-8e02-551f"

MELEE_PRAYER = WeaponFilter(mode="melee", companion="exclude")
BLESS_ATTACKS = WeaponDelta(stat="attacks", delta=1, weapons=MELEE_PRAYER)
FILTH_WOUND = AttackRollDelta(direction="outgoing", stat="wound", delta=1, weapons=MELEE_PRAYER)
RABID_WOUND = AttackRollDelta(direction="incoming", stat="wound", delta=-1)


def prayer(faction, name, threshold, selector, effect, enhanced_at, enhanced_effect, *, unlimited=False):
    return MappingProxyType(dict(kind="prayer", name=name, threshold=threshold, target=selector.side,
        range=selector.spatial.inches, visible=True, caster_keyword=faction, effect=effect,
        enhanced_at=enhanced_at, enhanced_effect=enhanced_effect, once_per_turn=not unlimited))


def reviewed_enemy(inches, *, keywords=()):
    return TargetFilter(side="enemy",
        units=UnitPredicate(any_keywords=keywords, exclude_summons=False, exclude_faction_terrain=False),
        spatial=SpatialConstraint(mode="within", inches=inches, visible=True))


STORMCAST_INFANTRY = TargetFilter(side="friendly", units=UnitPredicate(all_keywords=(STORMCAST, "INFANTRY")),
                                 spatial=FRIENDLY_STORMCAST.spatial)
SKAVEN_INFANTRY = TargetFilter(side="friendly", units=UnitPredicate(all_keywords=(SKAVEN, "INFANTRY")),
                              spatial=SpatialConstraint(mode="wholly_within", inches=13, visible=True))
BILE_TARGET = reviewed_enemy(13)

V13_REVIEWED = MappingProxyType({
    **V12_REVIEWED,
    LIGHTNING_BLAST: replace(V12_REVIEWED[LIGHTNING_BLAST], target=reviewed_enemy(120)),
    WITHER: replace(V12_REVIEWED[WITHER], target=reviewed_enemy(13)),
    THUNDERSHOCK: replace(V12_REVIEWED[THUNDERSHOCK], target=reviewed_enemy(12)),
    WARPGALE: replace(V12_REVIEWED[WARPGALE], target=reviewed_enemy(18)),
    legacy.STARFALL: replace(V12_REVIEWED[legacy.STARFALL], target=reviewed_enemy(18, keywords=("INFANTRY", "CAVALRY"))),
    LORESEEKERS: Review("0229b99b3b95351e8f2daa2a1eafcc6f42e79634b186d8b7e9822fc66785be59", STORMCAST, "unit",
        owner_entry="3335-9e70-ec3d-f966", movement_exclusion=MovementExclusionAura(),
        magic_rolls=(MagicRollModifier(roll="summon_cast", delta=1), MagicRollModifier(roll="banish", delta=1)),
        ward=ConditionalWardRule(ward=4, damage_kind="mortal", source_is_manifestation=True)),
    BLESS_WEAPONS: Review("0ce620e98228c23f2a675a7fe06ef0b57b1806fd5c5e86e1bf1d66adfcc34167", STORMCAST, "army",
        target=STORMCAST_INFANTRY, enhanced_target=FRIENDLY_STORMCAST,
        magic=prayer(STORMCAST, "Bless Weapons", 6, STORMCAST_INFANTRY, PrayerModifiersEffect(modifiers=(BLESS_ATTACKS,)),
                     12, PrayerModifiersEffect(modifiers=(BLESS_ATTACKS,), group=True))),
    FILTH_CRUST: Review("e00ac718c96e0dc7e482cdb699aeca173fe873f34fb1c32250b19d558632eba7", SKAVEN, "army",
        target=SKAVEN_INFANTRY,
        magic=prayer(SKAVEN, "Filth-crust", 4, SKAVEN_INFANTRY, PrayerModifiersEffect(modifiers=(FILTH_WOUND,)),
                     8, PrayerModifiersEffect(modifiers=(FILTH_WOUND, WeaponTraitGrant(
                         trait="Crit (Mortal)", weapons=MELEE_PRAYER))), unlimited=True)),
    RABID_TOUGH: Review("2930739cb18e1447e48b14c5b9e58cae09dceb35cd0378caeb2a6cb728abc63e", SKAVEN, "army",
        target=SKAVEN_INFANTRY,
        magic=prayer(SKAVEN, "Rabid-tough", 5, SKAVEN_INFANTRY, PrayerModifiersEffect(modifiers=(RABID_WOUND,)),
                     8, PrayerModifiersEffect(modifiers=(RABID_WOUND, AttackRollDelta(
                         direction="incoming", stat="save", delta=1))))),
    BILE_TORRENT: Review("4c0962af5cc9b830012cda7602b8e9ae5b6c76dbef843f307b696fa51a5f9a0f", SKAVEN, "army",
        target=BILE_TARGET, magic=prayer(SKAVEN, "Bile-torrent", 4, BILE_TARGET, ModelDiceDamageEffect(success=5),
                                       8, ModelDiceDamageEffect(success=4))),
})


def reviewed_catalog(revision):
    return V13_REVIEWED if revision >= 13 else V12_REVIEWED


def magic_spec(row, revision=12):
    spec = reviewed_catalog(revision)[row.id].magic
    return AbilitySpec(id=row.id, side=row.side, owner_id=row.owner_id, source_hash=row.source_hash, **spec) if spec else None


def approved(state, rule_id=None, side=None):
    if not enabled(state) or state.ability_pack is None:
        return ()
    return tuple(row for row in state.ability_pack.reviewed_rules
                 if (rule_id is None or row.id == rule_id) and (side is None or row.side == side))


def validate_pack(state):
    pack = state.ability_pack
    if pack is None:
        return
    if pack.season_abilities or pack.warscroll_abilities:
        raise ValueError(f"compile the ability pack with --rules {state.rules_revision}")
    if state.roster_sources and pack.source_hashes and pack.source_hashes != tuple(
        source.source_sha256 for source in state.roster_sources
    ):
        raise ValueError(f"v{state.rules_revision} ability pack was compiled for different roster files")
    catalog = reviewed_catalog(state.rules_revision)
    seen = set()
    roster = {entry.side: entry for entry in state.roster_sources}
    for row in pack.reviewed_rules:
        spec = catalog.get(row.id)
        key = row.side, row.id, row.owner_id
        source = roster.get(row.side)
        if (key in seen or spec is None or spec.digest != row.source_hash or row.selection != spec.selection
                or bool(row.owner_id) != (spec.scope != "army")):
            raise ValueError(f"invalid reviewed v{state.rules_revision} ability identity")
        if source is not None and (keyword(source.faction) != spec.faction or
                spec.selection and f"Battle Formation: {spec.selection}" not in source.selections):
            raise ValueError(f"reviewed v{state.rules_revision} ability does not match the army selection")
        if spec.scope == "terrain":
            profile = next((item for item in state.terrain_profiles if item.id == row.owner_id), None)
            if profile is None or profile.side != row.side or profile.kind != "gnawhole":
                raise ValueError("reviewed terrain ability needs its imported Gnawhole profile")
        elif row.owner_id:
            unit = state.get_unit(row.owner_id)
            if unit.side != row.side or spec.faction not in {keyword(tag) for tag in unit.keywords}:
                raise ValueError(f"reviewed v{state.rules_revision} ability does not match its owner")
        seen.add(key)
    for spec in pack.entries:
        row = next((row for row in pack.reviewed_rules if (row.id, row.side, row.owner_id)
                    == (spec.id, spec.side, spec.owner_id)), None)
        if row is None or spec != magic_spec(row, state.rules_revision):
            raise ValueError(f"v{state.rules_revision} ability entry differs from its reviewed specification")


def owns(state, unit, rule_id):
    return any(row.owner_id == (unit.replacement_of or unit.id) for row in approved(state, rule_id, unit.side))


def unit_reviews(state, unit):
    if not enabled(state) or not unit.on_field:
        return ()
    catalog = reviewed_catalog(state.rules_revision)
    return tuple(catalog[row.id] for row in approved(state, side=unit.side)
                 if row.owner_id == (unit.replacement_of or unit.id))


def magic_roll_delta(state, caster, roll):
    if state.rules_revision < 13:
        return 0
    return sum(mod.delta for review in unit_reviews(state, caster) for mod in review.magic_rolls if mod.roll == roll)


def magic_filter(state, spec, *, enhanced=False):
    review = reviewed_catalog(state.rules_revision).get(spec.id) if enabled(state) else None
    return (review.enhanced_target if enhanced else review.target) if review else None


def placement(spec, revision=12):
    return reviewed_catalog(revision)[spec.id].placement


def effects(state, unit):
    return (row.effect for row in state.rule_modifiers if row.unit_id == unit.id)


def modifier(unit_id, source, side, expires, effect):
    return RuleModifier(unit_id=unit_id, source=source, source_side=side, expires=expires, effect=effect)


def matches_weapon(rule, slot, delta, *, defender_save=False):
    companion = not defender_save and "Companion" in slot.traits
    return ((rule.mode is None or rule.mode == slot.mode)
            and (not rule.names or keyword(slot.name) in rule.names)
            and (not companion or rule.companion == "include" or rule.companion == "default" and delta < 0))


def stat_delta(state, unit, slot, stat):
    return sum(effect.delta for effect in effects(state, unit)
               if isinstance(effect, WeaponDelta) and effect.stat == stat
               and matches_weapon(effect.weapons, slot, effect.delta))


def roll_delta(state, unit, slot, direction, stat):
    return sum(effect.delta for effect in effects(state, unit)
               if isinstance(effect, AttackRollDelta) and effect.direction == direction and effect.stat == stat
               and matches_weapon(effect.weapons, slot, effect.delta, defender_save=stat == "save"))


def effective_traits(state, unit, slot):
    from .model import WeaponTraitGrant
    if state.rules_revision < 13:
        return slot.traits
    grants = (effect.trait for effect in effects(state, unit) if isinstance(effect, WeaponTraitGrant)
              and matches_weapon(effect.weapons, slot, 1))
    from .aqshy_official import gateway
    bonus = ("Anti-charge (+1 Rend)",) if gateway(state, unit, slot) else ()
    return tuple(dict.fromkeys((*slot.traits, *grants, *bonus)))


def aura_effects(state, unit):
    for row in approved(state, side=unit.side):
        rule = reviewed_catalog(state.rules_revision)[row.id].aura
        if rule and rule.recipients.matches(state, unit) and rule.spatial.matches(
            state, (anchor for anchor in state.units if anchor.id != unit.id
                    and anchor.side == unit.side and rule.anchors.matches(state, anchor)), unit
        ):
            yield rule.effect


def aura_applies(state, unit):
    return any(aura_effects(state, unit))


def control_bonus(state, unit, zone):
    territory = "friendly" if zone == unit.side else "neutral" if zone == "neutral" else "enemy"
    return sum(rule.delta for row in approved(state, side=unit.side) if row.owner_id == unit.id
               and (rule := reviewed_catalog(state.rules_revision)[row.id].control) and rule.territory == territory)


def charge_reroll(state, unit):
    return any(rule.condition.matches(state, unit) for row in approved(state, side=unit.side)
               if row.owner_id == unit.id and (rule := reviewed_catalog(state.rules_revision)[row.id].reroll))


def strike_first(state, unit):
    return any(rule.condition.matches(state, unit) for row in approved(state, side=unit.side)
               if row.owner_id == unit.id and (rule := reviewed_catalog(state.rules_revision)[row.id].strike)
               and (not rule.requires_charged or unit.id in state.charged_units))


def may_move(state, unit):
    if getattr(state, "rules_revision", 0) >= 13 and is_manifestation(unit) and unit.move == 0:
        return False
    return not enabled(state) or not unit.faction_terrain or unit.move > 0


def may_attack(state, unit, mode):
    return (not enabled(state) or not unit.faction_terrain
            or bool(unit.melee if mode == "melee" else unit.weapon)
            or any(slot.mode == mode for model in unit.living_models for slot in model.weapons))


def activation_targets(state, row, spec):
    if (state.phase != spec.phase or state.opponent_window or state.active_side != row.side
            or state.phase == "combat" and state.fight_tier != "pre"
            or row.owner_id is None and (row.side, row.id, None) in state.rule_uses):
        return ()
    result = tuple(sorted(unit.id for unit in state.units if unit.side == row.side
                          and (row.owner_id is None or (unit.replacement_of or unit.id) == row.owner_id)
                          and (row.side, row.id, unit.id) not in state.rule_uses and spec.selector.matches(state, unit)))
    if spec.requires_stationary:
        ledger = state.turn_ledger
        if ledger is None:
            return ()
        used = set(ledger.move_units + ledger.setup_units + state.set_up_this_turn)
        result = tuple(key for key in result if key not in used)
    return result


def sniper_available(state, unit):
    return any(activation_targets(state, row, reviewed_catalog(state.rules_revision)[row.id].activation)
               for row in approved(state, SNIPERS, unit.side) if row.owner_id == (unit.replacement_of or unit.id))


def activation_options(state, side, budget):
    remaining = budget
    for row in approved(state, side=side):
        spec = reviewed_catalog(state.rules_revision)[row.id].activation
        if not spec or not remaining:
            continue
        targets = activation_targets(state, row, spec)
        if spec.source == "unit":
            if targets:
                yield f"{targets[0]} Warpstone Snipers", dict(ability_id=row.id, source_id=targets[0])
                remaining -= 1
        else:
            options = (choice for size in range(min(spec.max_targets, len(targets)), 0, -1)
                       for choice in combinations(targets, size))
            for _, target_ids in zip(range(remaining), options):
                yield "Claw-picked: " + ", ".join(target_ids), dict(ability_id=row.id, target_ids=target_ids)
                remaining -= 1


def activate(state, command):
    review = reviewed_catalog(state.rules_revision).get(command.ability_id)
    spec = review.activation if review else None
    owner = state.get_unit(command.source_id) if command.source_id else None
    origin = owner.replacement_of or owner.id if owner else None
    row = next((row for row in approved(state, command.ability_id, command.side) if row.owner_id == origin), None)
    if row is None or spec is None:
        raise ValueError("invalid v12 ability activation")
    targets = activation_targets(state, row, spec)
    ids = command.target_ids if spec.source == "army" else (command.source_id,) if not command.target_ids else ()
    if not 1 <= len(ids) <= spec.max_targets or len(set(ids)) != len(ids) or not set(ids) <= set(targets):
        raise ValueError("activation requires distinct eligible targets in this window")
    return (AbilityActivated(ability_id=row.id, side=row.side, source_id=command.source_id, target_ids=ids),
            RuleModifiersApplied(modifiers=tuple(modifier(key, row.id, row.side, "turn", spec.effect) for key in ids)))


EVENTS = (RuleModifiersApplied, AbilityActivated)
REPLACED_EVENTS = (SnipersActivated, RelocationProtected, ChargeDiceReduced)


def check_command_revision(state, command):
    from .rules_v13 import check_legacy_payload
    if getattr(state, "rules_revision", 0) < 13:
        check_legacy_payload(command)
    from .terrain_v12 import COMMANDS
    if getattr(state, "rules_revision", 0) < 13 and getattr(command, "crit_choices", None) is not None:
        raise ValueError("explicit critical choices require v13")
    if isinstance(command, (ActivateAbility, *COMMANDS)) and not enabled(state):
        raise ValueError("ability activation requires v12")
    if isinstance(command, ActivateSnipers) and enabled(state):
        raise ValueError("use ActivateAbility in v12")
    if isinstance(command, SelectDamagePool) and bool(command.pool_id) != enabled(state):
        raise ValueError("damage pool key does not match the rules revision")


def changes(state, effect):
    from .model import RoundStarted, TurnStarted
    if isinstance(effect, RuleModifiersApplied):
        return {"rule_modifiers": (*state.rule_modifiers, *effect.modifiers)}
    if isinstance(effect, AbilityActivated):
        return {"rule_uses": (*state.rule_uses, (effect.side, effect.ability_id, effect.source_id))}
    if isinstance(effect, TurnStarted):
        return {"rule_uses": (), "rule_modifiers": tuple(
            row for row in state.rule_modifiers if row.expires == "round"
            or row.expires == "next_turn" and row.source_side != effect.side)}
    if isinstance(effect, RoundStarted):
        return {"rule_modifiers": tuple(row for row in state.rule_modifiers if row.expires != "round")}
    return {}
