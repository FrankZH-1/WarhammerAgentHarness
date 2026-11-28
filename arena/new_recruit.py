from dataclasses import dataclass
from hashlib import sha256
import json
import re
from collections import Counter

from .dice import parse as parse_dice
from .model import FactionTerrainProfile, ModelWeapon, RosterSource, Side, Weapon
from .rules_v13 import CHARGE_DAMAGE, anti_profile
from .roster import BaseCatalog, ModelGroup, PreparedRoster, Roster, RosterUnit, base_catalog, match_name, prepare_roster

NUMERIC = re.compile(r'^[0-9]+$')
LEGACY_HANDLED_TRAITS = {"Companion", "Crit (Auto-wound)", "Crit (Mortal)"}
HANDLED_TRAITS = LEGACY_HANDLED_TRAITS | {"Crit (2 Hits)", "Shoot in Combat", CHARGE_DAMAGE}
WARD = re.compile(r"Ward\s*\(([1-6])\+\)", re.IGNORECASE)
SPECIAL_WEAPONS = {"warp lightning cannon": "single-target, direct mortal damage and overload"}
TOKEN_MODELS = {
    "plaguepack": {"skritter"},
    "lord-terminos": {"memorian"},
    "lord-imperatant": {"gryph-hound"},
    "knight-judicator with gryph-hounds": {"gryph-hound", "gryph-hounds"},
}


class UnsupportedExport(ValueError):
    pass


def handled_trait(trait, rules_revision=13):
    if rules_revision < 13:
        return trait in LEGACY_HANDLED_TRAITS
    return trait in HANDLED_TRAITS or anti_profile(trait) is not None


@dataclass(frozen=True)
class UnitProfile:
    move: int
    health: int
    save: int
    control: int
    keywords: tuple[str, ...]
    group_weapons: dict[str, tuple[ModelWeapon, ...]]
    ward: int | None = None


@dataclass(frozen=True)
class ImportedRoster:
    prepared: PreparedRoster
    profiles: dict[str, UnitProfile]
    faction_terrain: tuple[FactionTerrainProfile, ...] = ()
    point_breakdown: dict | None = None


def values(profile: dict) -> dict[str, str]:
    return {entry["name"]: entry["$text"].strip() for entry in profile["characteristics"] if "$text" in entry}


def number(text: str, suffix: str = "", *, dash: bool = False) -> int:
    if dash and text in {"-", "–", "—"}:
        return 0
    if suffix and not text.endswith(suffix):
        raise ValueError(f"expected a number ending in {suffix!r}, received {text!r}")
    digits = text.removesuffix(suffix)
    if not NUMERIC.fullmatch(digits):
        raise ValueError(f"unsupported numerical profile {text!r}")
    return int(digits)


def categories(node: dict) -> tuple[str, ...]:
    return tuple(item["name"] for item in node.get("categories", ()))


def weapon_option(profile: dict, rules_revision=12) -> ModelWeapon:
    stats = values(profile)
    ranged = profile["typeName"] == "Ranged Weapon"
    damage = stats["Dmg"]
    attacks = stats["Atk"]
    def dice(value):
        if NUMERIC.fullmatch(value):
            return number(value)
        parse_dice(value)
        return value
    traits = stats.get("Ability", "-").replace("**^^", "").replace("^^**", "").replace("\xa0", " ")
    return ModelWeapon(name=profile["name"], mode="ranged" if ranged else "melee",
                       choice_group=profile.get("weaponChoiceGroup") if rules_revision >= 13 else None, weapon=Weapon(
        range=number(stats["Rng"], '"') if ranged else 3,
        attacks=dice(attacks) if rules_revision >= 13 else number(attacks),
        hit=number(stats["Hit"], "+"), wound=number(stats["Wnd"], "+"),
        rend=number(stats["Rnd"], dash=True),
        damage=dice(damage) if rules_revision >= 13 else damage if damage in {"D3", "D6"} else number(damage),
    ), traits=tuple(value.strip() for value in traits.split(",") if value.strip() not in {"", "-"}))


def model_variant(group, roles, variants):
    if len(variants) <= 1 and "default" in variants:
        return "default"
    labels = (group["name"], *roles, *categories(group))
    names = {re.sub(r"[^a-z0-9]+", "_", match_name(label)).strip("_").replace("censer", "censor")
             for label in labels}
    matches = [variant for variant in variants - {"default"}
               if any(re.search(rf"(?:^|_){variant}(?:_|$)", name) for name in names)]
    if len(matches) == 1:
        return matches[0]
    if not matches and "default" in variants:
        return "default"
    raise ValueError(f"model group {group['id']} ({group['name']}): missing or ambiguous official base variant")


def parse_unit(node: dict, deferred: list[str], rules_revision: int, variants=None) -> tuple[RosterUnit, UnitProfile]:
    name = node["name"]
    try:
        if node["number"] != 1:
            raise ValueError("unit selection must have instance count 1")
        unit_profiles = [profile for profile in node["profiles"] if profile["typeName"] == "Unit"]
        if len(unit_profiles) != 1:
            raise ValueError("expected exactly one Unit profile")
        stats = values(unit_profiles[0])
        if rules_revision >= 13 and match_name(name) in SPECIAL_WEAPONS:
            raise UnsupportedExport(f"{node['id']} / {name}: unsupported weapon rules ({SPECIAL_WEAPONS[match_name(name)]})")
        groups = []
        by_group = {}
        for group in node.get("selections", ()):
            if group["type"] != "model":
                continue
            if rules_revision >= 13 and (match_name(group["name"]) in TOKEN_MODELS.get(match_name(name), ())
                                         or "TOKEN" in {tag.upper() for tag in categories(group)}):
                continue
            roles, weapons = [], []
            entries = (group, *selections_in(group)) if rules_revision >= 13 else group.get("selections", ())
            for entry in entries:
                recognized = False
                if "Command Model" in categories(entry):
                    roles.append(entry["name"])
                    recognized = True
                for profile in entry.get("profiles", ()):
                    if profile["typeName"] in {"Ranged Weapon", "Melee Weapon"}:
                        try:
                            weapons.append(weapon_option(profile, rules_revision))
                        except (KeyError, ValueError) as exc:
                            if rules_revision >= 13:
                                raise UnsupportedExport(f"{node['id']} / group {group['id']} / weapon {profile['name']}: {exc}") from exc
                            raise
                        recognized = True
                if recognized and entry.get("number", group["number"]) != group["number"]:
                    raise ValueError(f"cannot assign {entry['name']} to part of model group {group['id']}")
                if not recognized and entry is not group and not (rules_revision >= 13 and entry.get("selections")):
                    deferred.append(f"{name}: model option {entry['name']}")
            if not weapons:
                raise ValueError(f"no supported weapon profiles in model group {group['id']}")
            by_group[group["id"]] = tuple(weapons)
            groups.append(ModelGroup(id=group["id"], count=group["number"], roles=tuple(roles),
                                     weapons=tuple(item.name for item in weapons),
                                     base_variant=model_variant(group, roles, variants) if variants else "default"))
            deferred.extend(f"{name}: {item.name} / {trait}" for item in weapons
                            for trait in item.traits if not handled_trait(trait, rules_revision))
        deferred.extend(f"{name}: {p['name']}" for p in node["profiles"] if p["typeName"].startswith("Ability"))
        ward = None
        if rules_revision >= 13:
            if match_name(name) == "plaguepack":
                counts = Counter()
                for group in groups:
                    counts[group.base_variant] += group.count
                if counts != {"plague_deacon": 1, "plague_censor_bearer": 1, "plague_monk": 3}:
                    raise ValueError("Plaguepack needs one Deacon, one Censer Bearer and three Plague Monks")
            options = {int(match[1]) for tag in (*categories(node), stats.get("Ward", ""))
                       if (match := WARD.fullmatch(tag.strip()))}
            if match := re.fullmatch(r"([1-6])\+", stats.get("Ward", "")):
                options.add(int(match[1]))
            ward = min(options, default=None)
        return RosterUnit(id=node["id"], name=name, groups=tuple(groups), model_count=sum(g.count for g in groups)), UnitProfile(
            move=number(stats["Move"], '"'), health=number(stats["Health"]), save=number(stats["Save"], "+"),
            control=number(stats["Control"]), keywords=categories(node), group_weapons=by_group, ward=ward,
        )
    except UnsupportedExport:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"New Recruit unit {name!r}: {exc}") from exc


def parse_faction_terrain(node, side, revision=12):
    unit_profile = next((p for p in node.get("profiles", ()) if p["typeName"] == "Unit"), None)
    stats = values(unit_profile) if unit_profile else {}
    if revision >= 13 and node["name"] == "Stormreach Portal":
        tags = ("FACTION TERRAIN", "ORDER", "STORMCAST ETERNALS")
        if (node["number"] != 1 or any(stats.get(key) != value for key, value in
                                       {"Move": "-", "Health": "8", "Save": "4+", "Control": "-"}.items())
                or set(categories(node)) != set(tags)):
            raise ValueError(f"unreviewed faction terrain profile {node['name']} [{node['id']}]")
        return FactionTerrainProfile(id=f"{side}:{node['id']}", side=side, name=node["name"], kind="stormreach_portal",
                                    footprint=((-2.5, -1.5), (2.5, -1.5), (2.5, 1.5), (-2.5, 1.5)),
                                    footprint_source="approximate", max_health=8, save=4,
                                    keywords=tags, impassable=True)
    expected = {"Move": "-", "Health": "6", "Save": "4+", "Control": "-"}
    keywords = ("FACTION TERRAIN", "CHAOS", "SKAVEN")
    if (node.get("entryId", "").rsplit("::", 1)[-1] != "a177-dc85-8fd5-3509" or node["name"] != "Gnawhole"
            or node["number"] != 1 or stats != expected or set(categories(node)) != set(keywords)):
        raise ValueError(f"unreviewed faction terrain profile {node['name']} [{node['id']}]")
    vertices = ((-2.4, -2.5), (2.2, -2.5), (3., -1.25), (3., 1.25),
                (2.4, 2.5), (-2.2, 2.5), (-3., 1.25), (-3., -1.25))
    return FactionTerrainProfile(id=f"{side}:{node['id']}", side=side, name=node["name"], kind="gnawhole",
                                footprint=vertices, footprint_source="approximate", max_health=6, save=4,
                                keywords=keywords, pass_across=True, transit_damage="volatile_ground")


def collect(node: dict, units: list[dict], selections: list[str], deferred: list[str], terrain=None) -> None:
    for child in node.get("selections", ()):
        if child.get("type") == "unit":
            if "FACTION TERRAIN" in categories(child):
                if terrain is None:
                    deferred.append(f"Faction terrain: {child['name']}")
                else:
                    terrain.append(child)
            else:
                units.append(child)
                for option in child.get("selections", ()):
                    if option.get("type") == "upgrade":
                        selections.append(f"{child['name']}: {option['name']}")
                        if option["name"] != "General":
                            deferred.append(f"{child['name']}: {option['name']}")
        else:
            if node.get("name") in {"Battle Formation", "Spell Lore", "Prayer Lore", "Manifestation Lore"}:
                selections.append(f"{node['name']}: {child['name']}")
            deferred.extend(f"Army ability: {p['name']}" for p in child.get("profiles", ())
                            if p["typeName"].startswith("Ability"))
            collect(child, units, selections, deferred, terrain)
    for force in node.get("forces", ()):
        if node.get("gameSystemName") and force.get("name"):
            selections.append(f"Export battlepack: {force['name']}")
        collect(force, units, selections, deferred, terrain)


def points(node: dict) -> int:
    return sum(cost["value"] for cost in node.get("costs", ()) if cost.get("typeId") == "points")


def selections_in(node):
    for child in (*node.get("selections", ()), *node.get("forces", ())):
        yield child
        yield from selections_in(child)


def auxiliaries(node, inherited=False):
    inherited = inherited or match_name(node.get("name", "")) in {"auxiliary", "auxiliaries", "auxiliary units"}
    inherited = inherited or any(match_name(tag) in {"auxiliary", "auxiliary unit"} for tag in categories(node))
    if node.get("type") == "unit":
        if inherited and "FACTION TERRAIN" not in categories(node):
            yield node["id"]
        return
    for child in (*node.get("selections", ()), *node.get("forces", ())):
        yield from auxiliaries(child, inherited)


def regiment_drops(roster, units):
    known = {unit["id"] for unit in units}
    result, used = [], set()
    for force in roster["forces"]:
        for regiment in force.get("forces", ()):
            if match_name(regiment.get("name", "")) not in {"regiment", "general's regiment"}:
                continue
            members = [row["id"] for row in selections_in(regiment) if row.get("id") in known]
            if members:
                result.append({"name": regiment["name"], "unit_ids": members})
                used.update(members)
    result.extend({"name": "Deploy Unit", "unit_ids": [row["id"]]} for row in units if row["id"] not in used)
    return result


def audited_points(roster, units, parsed, terrain, profiles):
    ledger = []
    extra = tuple(auxiliaries(roster))
    auxiliary_costs = {unit_id: 20 * index for index, unit_id in enumerate(extra)}
    upgrades = tuple({"node_id": node["id"], "name": node["name"], "points": points(node)}
                     for node in selections_in(roster) if node.get("type") == "upgrade" and points(node)
                     and not any(points(child) for child in selections_in(node)))
    for node, (unit, _) in zip(units, parsed, strict=True):
        row = profiles.get(match_name(node["name"]))
        if row is None or row.points is None or row.unit_size is None:
            value = points(node)
        else:
            scale, excess = divmod(unit.model_count, row.unit_size)
            if excess or scale not in ((1, 2) if row.reinforceable else (1,)):
                raise ValueError(f"{unit.id} / {unit.name}: {unit.model_count} models, official unit size {row.unit_size}")
            value = row.points * scale
            paid_children = sum(item["points"] for item in upgrades
                                if any(item["node_id"] == child["id"] for child in selections_in(node)))
            addon = auxiliary_costs.get(unit.id, 0)
            if points(node) not in {value, value + paid_children, value + addon, value + paid_children + addon}:
                raise ValueError(f"{unit.id} / {unit.name}: export points {points(node)}, official base {value}")
        ledger.append({"node_id": unit.id, "name": unit.name, "models": unit.model_count, "points": value})
    terrain_ledger = [{"node_id": node["id"], "name": node["name"],
                       "points": {"Stormreach Portal": 20, "Gnawhole": 0}.get(node["name"], points(node))}
                      for node in terrain]
    for node, row in zip(terrain, terrain_ledger, strict=True):
        if points(node) != row["points"]:
            raise ValueError(f"{node['id']} / {node['name']}: export points differ from official faction terrain points")
    surcharge = [{"node_id": unit_id, "points": cost} for unit_id, cost in auxiliary_costs.items()]
    total = sum(row["points"] for group in (ledger, terrain_ledger, upgrades, surcharge) for row in group)
    displayed = points(roster)
    if displayed not in {total, total - sum(row["points"] for row in surcharge)}:
        raise ValueError(f"roster points differ: export {displayed}, computed {total} including auxiliary surcharges")
    return {"computed": total, "export": displayed, "units": ledger, "faction_terrain": terrain_ledger,
            "enhancements": upgrades, "auxiliaries": surcharge, "deployment_drops": regiment_drops(roster, units)}


def import_roster(data: bytes, side: Side, *, catalogue: BaseCatalog | None = None,
                  include_faction_terrain: bool = False, rules_revision: int = 12) -> ImportedRoster:
    if catalogue is None:
        catalogue = base_catalog(rules_revision)
    try:
        roster = json.loads(data)["roster"]
        if roster.get("gameSystemName") != "Age of Sigmar 4.0" or "newrecruit.eu" not in roster.get("generatedBy", ""):
            raise ValueError("expected a New Recruit AoS 4 export")
        factions = {force["catalogueName"] for force in roster["forces"]}
        if len(factions) != 1:
            raise ValueError("expected one faction per roster")
        faction = factions.pop()
        nodes, selections, deferred = [], [], []
        terrain = [] if include_faction_terrain or rules_revision >= 13 else None
        collect(roster, nodes, selections, deferred, terrain)
        features = tuple(parse_faction_terrain(node, side, rules_revision)
                         for node in (terrain or ()) if include_faction_terrain)
        if len(features) > 1:
            raise ValueError("only one initial faction terrain profile may be selected per army")
        declared_points = points(roster)
        if rules_revision < 13 and declared_points != sum(points(node) for node in nodes):
            raise ValueError("roster points differ from imported unit points; check unsupported paid options")
        variants, official = {}, {}
        if rules_revision >= 13:
            if not include_faction_terrain:
                deferred.extend(f"Faction terrain: {node['name']}" for node in terrain)
            for row in catalogue.profiles:
                if match_name(row.faction) == match_name(faction) and row.profile == "standard":
                    name = match_name(row.unit)
                    variants.setdefault(name, set()).add(row.model_variant)
                    official.setdefault(name, row)
        parsed = tuple(parse_unit(node, deferred, rules_revision, variants.get(match_name(node["name"]))) for node in nodes)
        breakdown = audited_points(roster, nodes, parsed, terrain, official) if rules_revision >= 13 else None
        if breakdown:
            declared_points = breakdown["computed"]
        source = RosterSource(side=side, name=roster["name"], faction=faction, source_sha256=sha256(data).hexdigest(),
                              points=declared_points, game_system_revision=roster["gameSystemRevision"],
                              catalogue_revisions=tuple(sorted({f["catalogueRevision"] for f in roster["forces"]})),
                              base_catalog=catalogue.version, selections=tuple(dict.fromkeys(selections)),
                              deferred=tuple(dict.fromkeys(deferred)))
        prepared = prepare_roster(Roster(side=side, faction=faction, source=roster["generatedBy"],
                                         units=tuple(unit for unit, _ in parsed)), catalogue)
        return ImportedRoster(prepared.model_copy(update={"export": source}),
                              {unit.id: profile for unit, profile in parsed}, features, breakdown)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError(f"invalid New Recruit export: {exc}") from exc
