import json
from pathlib import Path
from typing import Annotated, Literal, Self
import unicodedata

from pydantic import Field, model_validator

from .model import BaseSize, Data, Positive, RosterSource, Side

FIXTURES = Path(__file__).with_name("fixtures")
Label = Annotated[str, Field(min_length=1)]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]


def match_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return " ".join("".join("-" if unicodedata.category(c) == "Pd" else "'" if c in "‘’" else c
                            for c in value).casefold().split())


class BaseProfile(Data):
    faction: Label
    unit: Label
    profile: Label = "standard"
    model_variant: Label = "default"
    base: BaseSize
    page: Positive
    unit_size: Positive | None = None
    points: Annotated[int, Field(ge=0)] | None = None
    reinforceable: bool = True

    @property
    def key(self) -> tuple[str, str, str, str]:
        return tuple(match_name(value) for value in (self.faction, self.unit, self.profile, self.model_variant))


class BaseCatalog(Data):
    version: Label
    source: Label
    profiles: tuple[BaseProfile, ...]

    @model_validator(mode="after")
    def validate_keys(self) -> Self:
        if len({row.key for row in self.profiles}) != len(self.profiles):
            raise ValueError("duplicate base profile in the catalog")
        return self


def base_catalog(revision=13, path=FIXTURES / "base_sizes.json"):
    catalog = BaseCatalog.model_validate_json(path.read_bytes())
    if revision < 13 and catalog.version == "battle-profiles-2026-11":
        return catalog.model_copy(update={"version": "battle-profiles-2026-11-sample",
                                          "profiles": catalog.profiles[:7]})
    return catalog


class ModelGroup(Data):
    id: Key
    count: Positive
    roles: tuple[Label, ...] = ()
    weapons: tuple[Label, ...]
    base_variant: Label = "default"
    base: BaseSize | None = None

    @model_validator(mode="after")
    def validate_options(self) -> Self:
        if len({match_name(role) for role in self.roles}) != len(self.roles):
            raise ValueError("a model cannot list the same role twice")
        return self


class RosterUnit(Data):
    id: Key
    name: Label
    profile: Label = "standard"
    model_count: Positive
    groups: Annotated[tuple[ModelGroup, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_groups(self) -> Self:
        if len({group.id for group in self.groups}) != len(self.groups):
            raise ValueError(f"duplicate model group ID in {self.id}")
        if sum(group.count for group in self.groups) != self.model_count:
            raise ValueError(f"{self.id}: model groups do not add up to its declared model count")
        return self


class Roster(Data):
    """Local normalized input for the deployment preflight."""

    schema_version: Literal[1] = 1
    side: Side
    faction: Label
    source: Label
    units: Annotated[tuple[RosterUnit, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_ids(self) -> Self:
        if len({unit.id for unit in self.units}) != len(self.units):
            raise ValueError("duplicate roster unit instance ID")
        return self


class ModelRecord(Data):
    model_id: Label
    unit_id: Key
    group_id: Key
    unit_name: Label
    profile: Label
    base_variant: Label
    roles: tuple[Label, ...]
    weapons: tuple[Label, ...]
    base: BaseSize
    base_source: Label


class PreparedRoster(Data):
    side: Side
    faction: Label
    source: Label
    base_catalog: Label
    models: tuple[ModelRecord, ...]
    export: RosterSource | None = None


def prepare_roster(roster: Roster, catalog: BaseCatalog) -> PreparedRoster:
    official = {row.key: row for row in catalog.profiles}
    models = []
    for unit in roster.units:
        for group in unit.groups:
            key = tuple(match_name(piece) for piece in (roster.faction, unit.name, unit.profile, group.base_variant))
            profile = official.get(key)
            label = f"{unit.id} ({unit.name}, profile {unit.profile}), group {group.id} ({group.base_variant})"
            if profile is not None:
                if group.base is not None and group.base != profile.base:
                    raise ValueError(f"{label}: provided base conflicts with catalog {catalog.version}")
                base, source = profile.base, f"{catalog.source}#page={profile.page}"
            elif group.base is not None:
                base, source = group.base, roster.source
            else:
                raise ValueError(f"{label}: missing base size in roster and catalog {catalog.version}")
            models.extend(ModelRecord(
                model_id=f"{roster.side}/{unit.id}/{group.id}/{index}", unit_id=unit.id, group_id=group.id,
                unit_name=unit.name, profile=unit.profile, base_variant=group.base_variant,
                roles=group.roles, weapons=group.weapons, base=base, base_source=source,
            ) for index in range(1, group.count + 1))
    return PreparedRoster(side=roster.side, faction=roster.faction, source=roster.source, base_catalog=catalog.version,
                          models=tuple(models))


def load_roster(path: Path, catalog_path: Path = FIXTURES / "base_sizes.json", *, side: Side | None = None) -> PreparedRoster:
    contents = path.read_bytes()
    document = json.loads(contents)
    catalog = BaseCatalog.model_validate_json(catalog_path.read_bytes())
    if isinstance(document, dict) and "roster" in document:
        if side is None:
            raise ValueError("use --side red or --side blue for a New Recruit export")
        from .new_recruit import import_roster

        return import_roster(contents, side, catalogue=base_catalog(12, catalog_path)).prepared
    prepared = prepare_roster(Roster.model_validate_json(contents), catalog)
    if side is not None and side != prepared.side:
        raise ValueError("requested side differs from manifest")
    return prepared
