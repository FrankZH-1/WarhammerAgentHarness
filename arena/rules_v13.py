"""Pure rules and version guards for the match-play attack sequence."""
import re
from typing import Literal

from pydantic import BaseModel

from .model import (
    TurnLedger, CardProgress, BattleTacticCompleted, BattleTacticCard,
    Battleplan, DamagePlan, SeasonConfig, Data, AbilityDamage, AttackCountsRolled, AttackDeclared, BattleState, BeginAttack, AttackPool, AttackResolved, AttackRollDelta, ConditionalWardRule,
    CoveringFire, DamageComponent, DamageSource, DeclareAttack, DeploymentZone, FactionTerrainProfile,
    ModelDiceDamageEffect, PendingAttack, PrayerModifiersEffect, Territory,
    ReserveSpec, WardResolution, Weapon, ModelWeapon, WeaponRolls,
    WeaponTraitGrant,
)

class MovementExclusionAura(Data):
    target: Literal["enemy_manifestation"] = "enemy_manifestation"


class MagicRollModifier(Data):
    roll: Literal["summon_cast", "banish"]
    delta: int


CRITS = ("Crit (Auto-wound)", "Crit (Mortal)", "Crit (2 Hits)")
ANTI_KEYS = frozenset({
    "INFANTRY", "CAVALRY", "MONSTER", "HERO", "WIZARD", "PRIEST", "WAR MACHINE",
    "BEAST", "MANIFESTATION", "FACTION TERRAIN", "CHARGE",
})
ANTI = re.compile(r"Anti-(.+?) \(\+([1-9][0-9]*) Rend\)", re.IGNORECASE)
CHARGE_DAMAGE = "Charge (+1 Damage)"


def keyword(value):
    return re.sub(r" \([0-9]+\)$", "", " ".join(value.upper().replace("-", " ").split()))


def is_manifestation(unit):
    return bool(unit.summons) or any(keyword(tag) == "MANIFESTATION" for tag in unit.keywords)


def anti_profile(trait):
    match = ANTI.fullmatch(trait)
    if match and (tag := keyword(match[1])) in ANTI_KEYS:
        return tag, int(match[2])
    return None


def anti_rend(traits, target, charged):
    tags = {keyword(tag) for tag in target.keywords} - {"CHARGE"}
    if charged:
        tags.add("CHARGE")
    if is_manifestation(target):
        tags.add("MANIFESTATION")
    if target.faction_terrain:
        tags.add("FACTION TERRAIN")
    ratings = {}
    for trait in traits:
        if (profile := anti_profile(trait)) and profile[0] in tags:
            tag, amount = profile
            ratings[tag] = max(amount, ratings.get(tag, 0))
    return sum(ratings.values())


def damage_source(unit, ability_id):
    return DamageSource(unit_id=unit.id, is_manifestation=is_manifestation(unit),
                        is_faction_terrain=unit.faction_terrain, ability_id=ability_id)


def mortal_components(state, unit, ability_id, amount):
    if state.rules_revision < 13:
        return ()
    return (DamageComponent(amount=amount, kind="mortal", source=damage_source(unit, ability_id)),)


def effective_ward_threshold(state, target, *, kind, source_is_manifestation, ward_allowed=True):
    if not ward_allowed:
        return None
    thresholds = [target.ward] if target.ward is not None else []
    if getattr(state, "rules_revision", 0) >= 13:
        from .primitives_v12 import unit_reviews

        temporary = (row.effect for row in state.rule_modifiers if row.unit_id == target.id
                     and isinstance(row.effect, ConditionalWardRule))
        passive = (review.ward for review in unit_reviews(state, target) if review.ward is not None)
        thresholds.extend(
            effect.ward for effect in (*temporary, *passive)
            if (effect.damage_kind is None or effect.damage_kind == kind)
            and (effect.source_is_manifestation is None or effect.source_is_manifestation == source_is_manifestation)
        )
    return min(thresholds, default=None)


def effective_ward(state, target, component):
    return effective_ward_threshold(state, target, kind=component.kind,
                                    source_is_manifestation=component.source.is_manifestation,
                                    ward_allowed=component.ward_allowed)


def resolve_wards(engine, state, target, components):
    result = []
    for component in components:
        threshold = effective_ward(state, target, component)
        rolls = engine.roll_d6(component.amount) if threshold is not None and component.amount else ()
        result.append(WardResolution(**component.model_dump(), ward_threshold=threshold, ward_rolls=rolls,
                                     blocked=sum(die >= threshold for die in rolls) if threshold is not None else 0))
    return tuple(result)


# Fields added to shared wire models in v13. Legacy omission must be recursive
# because these models occur inside both headers and damage-allocation events.
V13_OPTIONAL = {
    DeploymentZone: ("components",),
    Territory: ("components",),
    Battleplan: ("battlepack",),
    BattleState: ("attack_counts", "fury_level", "rage_dice", "aqshy_turn", "channelled_heroes",
                  "dizzy_heroes", "eruptions_used", "eruption", "pain_window", "terrain_control",
                  "terrain_assignments", "removed_objective_ids", "battle_marks", "emberstone", "emberstone_cache_used",
                  "coveted_pair", "flaming_terrain", "twist_first", "twist_resume", "glorious_victory"),
    TurnLedger: ("damage_phases", "deaths", "starting_engaged"),
    AttackPool: ("direct_allocation", "direct_d3_count"),
    ModelWeapon: ("choice_group",),
    DeclareAttack: ("attack_id", "weapon_choices"),
    CoveringFire: ("weapon_choices",),
    PendingAttack: ("attack_id", "attack_mode", "ability_source"),
    AttackDeclared: ("attack_id", "attack_mode", "ability_source"),
}


V13_FIELDS = {
    DeclareAttack: ("crit_choices",), CoveringFire: ("crit_choices",),
    AttackDeclared: ("crit_choices",), PendingAttack: ("crit_choices",),
    AttackPool: ("components",), ReserveSpec: ("move", "keywords"),
    AttackResolved: ("ward_resolutions",), AbilityDamage: ("ward_resolutions",),
    WeaponRolls: ("selected_crit", "mortal_damage_rolls"),
}


def check_legacy_payload(value):
    from .aqshy import COMMANDS, EVENTS
    from . import aqshy_official
    from .aqshy_registry import CARD_IDS
    if ((isinstance(value, (CardProgress, BattleTacticCompleted)) and value.card_id in CARD_IDS)
            or isinstance(value, BattleTacticCard) and value.id in CARD_IDS):
        raise ValueError("official Aqshy tactics require v13")
    if isinstance(value, (*COMMANDS, *EVENTS, *aqshy_official.COMMANDS, *aqshy_official.EVENTS)) or (
        isinstance(value, DamagePlan) and value.continuation == "eruption"
        or isinstance(value, SeasonConfig) and value.source != "original"
        or getattr(value, "phase", None) == "start_turn"
    ):
        raise ValueError("Aqshy rules require v13")
    if isinstance(value, FactionTerrainProfile) and value.kind == "stormreach_portal":
        raise ValueError("this faction terrain profile requires v13")
    if isinstance(value, (BeginAttack, AttackCountsRolled, WeaponTraitGrant, ConditionalWardRule, PrayerModifiersEffect, ModelDiceDamageEffect)) or isinstance(value, AttackRollDelta) and value.stat == "save":
        raise ValueError("rule modifier requires v13")
    if isinstance(value, Weapon) and (isinstance(value.attacks, str)
                                     or isinstance(value.damage, str) and value.damage not in ("D3", "D6")):
        raise ValueError("this weapon dice expression requires v13")
    if isinstance(value, BaseModel):
        if any(getattr(value, key) for key in (*V13_FIELDS.get(type(value), ()), *V13_OPTIONAL.get(type(value), ()))):
            raise ValueError("attack or damage fields require v13")
        for key in type(value).model_fields:
            check_legacy_payload(getattr(value, key))
    elif isinstance(value, (tuple, list)):
        for item in value:
            check_legacy_payload(item)


def legacy_omissions(value, *, legacy=True):
    if isinstance(value, BaseModel):
        result = dict.fromkeys(V13_FIELDS.get(type(value), ()) if legacy else (), True)
        result.update({key: True for key in V13_OPTIONAL.get(type(value), ()) if not getattr(value, key)})
        for key in type(value).model_fields:
            if key not in result and (nested := legacy_omissions(getattr(value, key), legacy=legacy)):
                result[key] = nested
        return result
    if isinstance(value, (tuple, list)):
        return {i: nested for i, item in enumerate(value) if (nested := legacy_omissions(item, legacy=legacy))}
    return {}
