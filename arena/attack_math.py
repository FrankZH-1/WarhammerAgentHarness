"""The attack stages shared by sampled combat and deterministic forecasts."""
from dataclasses import dataclass
from functools import lru_cache
from math import comb

from . import dice, rules_v13
from .attack_v8 import attack_profiles
from .model import ModelWeapon
from .squadplay import in_range_weapons


def succeeds(die, threshold, delta):
    return die != 1 and die + delta >= threshold


@dataclass(frozen=True)
class AttackBatch:
    model_id: str
    slot: ModelWeapon
    attacks: int | str
    hit: int
    wound: int
    save: int
    slot_id: int = 0
    terrain_penalty: int = 0
    revision: int = 12
    selected_crit: str | None = None
    damage_bonus: int = 0
    attacks_modifier: int = 0


def batches(state, attacker, target, *, covering=False, profiles=None, slot_ids=None, attack_mode=None, ability_source=None):
    revision = state.rules_revision
    covering = covering or ability_source == "covering_fire"
    official = revision >= 8
    melee = attack_mode == "melee" if attack_mode is not None else state.phase == "combat"
    v12 = state.rules_revision >= 12
    if v12:
        from .primitives_v12 import aura_effects, effective_traits, keyword, matches_weapon, roll_delta, stat_delta
        auras = tuple(aura_effects(state, attacker)) if melee else ()
        beast = any(keyword(tag) == "BEAST" for tag in attacker.keywords)
    if profiles is None:
        profiles = attack_profiles(state, attacker, target, covering=covering, **({"attack_mode": attack_mode} if attack_mode else {})) if official else (
            (key, slot, 0) for key, slot in in_range_weapons(state, attacker, target, state.battleplan.combat_range))
    champions = {model.model_id for model in attacker.living_models if "Champion" in model.roles}

    def delta(unit, stat, companion=False):
        return sum(mod.delta for mod in state.modifiers if mod.target_id == unit.id
                   and mod.stat == stat and (mod.scope == "next_turn" or mod.expires_after_turn >= state.turn)
                   and (not companion or mod.delta <= 0 or mod.source == "all_out_attack"))

    indexed = {model.model_id: model.weapons for model in attacker.living_models}
    used_slots = set()
    for row, (key, slot, penalty) in enumerate(profiles):
        slot_id = slot_ids[row] if slot_ids is not None else next((i for i, candidate in enumerate(indexed.get(key, ()))
                        if candidate is slot and (key, i) not in used_slots), 0)
        used_slots.add((key, slot_id))
        companion = "Companion" in slot.traits
        incoming = int(11 <= state.rules_revision < 12 and any(
            row.unit_id == target.id and row.battle_round == state.battle_round for row in state.incoming_hit_penalties))
        attacks_modifier = int(key in champions and (not companion or v12 and beast))
        hit = delta(attacker, "hit", official and companion) + penalty - int(covering) - incoming
        wound = delta(attacker, "wound", official and companion)
        rend = slot.weapon.rend
        if v12:
            attacks_modifier += stat_delta(state, attacker, slot, "attacks")
            rend = max(0, rend + stat_delta(state, attacker, slot, "rend"))
            hit += (sum(effect.delta for effect in auras if matches_weapon(effect.weapons, slot, effect.delta))
                    + roll_delta(state, attacker, slot, "outgoing", "hit")
                    + roll_delta(state, target, slot, "incoming", "hit"))
            wound += (roll_delta(state, attacker, slot, "outgoing", "wound")
                      + roll_delta(state, target, slot, "incoming", "wound"))
        save_bonus = delta(target, "save")
        damage_bonus = 0
        critical = None
        if revision >= 13:
            traits = effective_traits(state, attacker, slot)
            if traits != slot.traits:
                slot = slot.model_copy(update={"traits": traits})
            rend += rules_v13.anti_rend(traits, target, target.id in state.charged_units)
            damage_bonus = int(rules_v13.CHARGE_DAMAGE in traits and attacker.id in state.charged_units)
            save_bonus += roll_delta(state, target, slot, "incoming", "save")
            critical = next((trait for trait in rules_v13.CRITS if trait in traits), None)
        base_attacks = slot.weapon.attacks
        attacks = max(1, base_attacks + attacks_modifier) if isinstance(base_attacks, int) else base_attacks
        yield AttackBatch(key, slot, attacks, max(-1, min(1, hit)), max(-1, min(1, wound)),
                          min(1, save_bonus - max(0, rend)), slot_id, penalty, revision, critical, damage_bonus, attacks_modifier)


def hit_kind(die, batch):
    if batch.revision >= 13:
        critical = batch.selected_crit if die == 6 else None
        if critical == "Crit (Mortal)":
            return "mortal"
        if not succeeds(die, batch.slot.weapon.hit, batch.hit):
            return "miss"
        if critical == "Crit (2 Hits)":
            return "two_hits"
        return "auto_wound" if critical == "Crit (Auto-wound)" else "hit"
    if not succeeds(die, batch.slot.weapon.hit, batch.hit):
        return "miss"
    if die == 6:
        if "Crit (Mortal)" in batch.slot.traits:
            return "mortal"
        if "Crit (Auto-wound)" in batch.slot.traits:
            return "auto_wound"
    return "hit"


def binomial(count, chance):
    return tuple(comb(count, n) * chance ** n * (1 - chance) ** (count - n) for n in range(count + 1))


def damage_values(damage):
    return tuple(value for value, _ in dice.parse(damage).pmf)


@lru_cache(maxsize=512)
def damage_distribution(damage, ward, damage_bonus=0):
    values = dice.parse(damage).pmf
    results = [0.] * (values[-1][0] + damage_bonus + 1)
    for raw, weight in values:
        value = raw + damage_bonus
        retained = (ward - 1) / 6 if ward else 1.
        for loss, chance in enumerate(binomial(value, retained)):
            results[loss] += chance * weight
    return tuple(results)


def convolve(left, right, cap):
    result = [0.] * (min(cap, len(left) + len(right) - 2) + 1)
    for base, first in enumerate(left):
        for extra, second in enumerate(right):
            result[min(base + extra, cap)] += first * second
    return result


def attack_die(batch, save, normal_ward, mortal_ward=None):
    weapon = batch.slot.weapon
    wound = sum(succeeds(die, weapon.wound, batch.wound) for die in range(1, 7)) / 6
    fail = sum(not succeeds(die, save, batch.save) for die in range(1, 7)) / 6
    kinds = tuple(hit_kind(die, batch) for die in range(1, 7))
    normal = damage_distribution(weapon.damage, normal_ward, batch.damage_bonus)
    if batch.revision < 13:
        through = (kinds.count("hit") * wound * fail + kinds.count("auto_wound") * fail + kinds.count("mortal")) / 6
        result = [chance * through for chance in normal]
        result[0] += 1 - through
        return result

    mortal = damage_distribution(weapon.damage, mortal_ward, batch.damage_bonus)
    per_hit = [value * wound * fail for value in normal]
    per_hit[0] += 1 - wound * fail
    per_auto_wound = [value * fail for value in normal]
    per_auto_wound[0] += 1 - fail
    per_kind = {"hit": per_hit, "miss": (1.,), "auto_wound": per_auto_wound, "mortal": mortal}
    if "two_hits" in kinds:
        per_kind["two_hits"] = convolve(per_hit, per_hit, 2 * (len(per_hit) - 1))
    distributions = tuple(per_kind[kind] for kind in kinds)
    result = [0.] * max(map(len, distributions))
    for distribution in distributions:
        for index, probability in enumerate(distribution):
            result[index] += probability / 6
    return result


def attack_distribution(state, attacker, target, profiles=None, *, attack_mode=None, ability_source=None):
    """Distribution of allocated damage with overkill folded into remaining HP."""
    result = [1.]
    normal_ward = mortal_ward = target.ward
    if state.rules_revision >= 13:
        manifestation = rules_v13.is_manifestation(attacker)
        normal_ward, mortal_ward = (rules_v13.effective_ward_threshold(
            state, target, kind=kind, source_is_manifestation=manifestation) for kind in ("normal", "mortal"))
    active = batches(state, attacker, target, attack_mode=attack_mode, ability_source=ability_source) \
        if profiles is None else profiles
    for batch in active:
        one = attack_die(batch, target.save, normal_ward, mortal_ward)
        if isinstance(batch.attacks, int):
            for _ in range(batch.attacks):
                result = convolve(result, one, target.health)
            continue
        counts = {}
        for raw, weight in dice.parse(batch.attacks).pmf:
            count = max(1, raw + batch.attacks_modifier)
            counts[count] = counts.get(count, 0.) + weight
        subtotal, mixed = [1.], [0.] * (min(target.health, max(counts) * (len(one)-1)) + 1)
        for count in range(1, max(counts) + 1):
            subtotal = convolve(subtotal, one, target.health)
            if (weight := counts.get(count)):
                for damage, chance in enumerate(subtotal):
                    mixed[damage] += chance * weight
        result = convolve(result, mixed, target.health)
    return tuple(result)
