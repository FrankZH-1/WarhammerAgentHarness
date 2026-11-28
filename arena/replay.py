from collections.abc import Iterator
import json
from pathlib import Path
from typing import Annotated, Literal, TextIO

from pydantic import Field, TypeAdapter, model_validator

from .engine import apply_event
from .rules_v13 import check_legacy_payload, legacy_omissions
from .model import BattleState, Commit, Data, LiveState, RecordedEvent, State


class Header(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[1] = 1
    initial: State


class LiveHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[2] = 2
    initial: LiveState
    ruleset: Literal["arena-short-match"] = "arena-short-match"


class BattleHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[3] = 3
    initial: BattleState
    ruleset: Literal["arena-battle"] = "arena-battle"


class SquadHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[4] = 4
    initial: BattleState
    ruleset: Literal["arena-squad-battle"] = "arena-squad-battle"


class AbilityHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[5] = 5
    initial: BattleState
    ruleset: Literal["arena-ability-battle"] = "arena-ability-battle"


class FormationHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[6] = 6
    initial: BattleState
    ruleset: Literal["arena-formation-battle"] = "arena-formation-battle"


class AoS2026NovemberHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[7] = 7
    initial: BattleState
    ruleset: Literal["aos4-2026-11-movement"] = "aos4-2026-11-movement"


class CoreBattleHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[8] = 8
    initial: BattleState
    ruleset: Literal["aos4-2026-11-combat"] = "aos4-2026-11-combat"


class AdvancedBattleHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[9] = 9
    initial: BattleState
    ruleset: Literal["aos4-2026-11-advanced"] = "aos4-2026-11-advanced"


class SeasonBattleHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[10] = 10
    initial: BattleState
    ruleset: Literal["aos4-2026-11-season"] = "aos4-2026-11-season"
    config_sha256: str

    @model_validator(mode="after")
    def check_configuration(self):
        from .season_v10 import config_digest, validate_initial
        if self.initial.rules_revision != 10 or config_digest(self.initial) != self.config_sha256:
            raise ValueError("v10 replay configuration hash mismatch")
        validate_initial(self.initial)
        return self


class WarscrollBattleHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[11] = 11
    initial: BattleState
    ruleset: Literal["aos4-2026-11-warscrolls"] = "aos4-2026-11-warscrolls"
    config_sha256: str

    @model_validator(mode="after")
    def check_configuration(self):
        from .season_v10 import config_digest, validate_initial
        if self.initial.rules_revision != 11 or config_digest(self.initial) != self.config_sha256:
            raise ValueError("v11 replay configuration hash mismatch")
        validate_initial(self.initial)
        return self


class PrimitivesBattleHeader(Data):
    kind: Literal["header"] = "header"
    format_version: Literal[12] = 12
    ruleset: Literal["aos4-2026-11-formations-terrain"] = "aos4-2026-11-formations-terrain"
    initial: BattleState
    config_sha256: str

    @model_validator(mode="after")
    def check_configuration(self):
        from .primitives_v12 import validate_pack
        from .season_v10 import config_digest, validate_initial
        if self.initial.rules_revision != self.format_version or config_digest(self.initial) != self.config_sha256:
            raise ValueError(f"v{self.format_version} replay configuration hash mismatch")
        if self.format_version == 12:
            check_legacy_payload(self.initial)
        validate_initial(self.initial)
        validate_pack(self.initial)
        from .terrain_v12 import validate_initial as validate_terrain
        validate_terrain(self.initial)
        return self


class MatchplayBattleHeader(PrimitivesBattleHeader):
    format_version: Literal[13] = 13
    ruleset: Literal["aos4-2026-11-matchplay-foundation"] = "aos4-2026-11-matchplay-foundation"


Record = Annotated[Header | Commit, Field(discriminator="kind")]
RECORD = TypeAdapter(Record)
HEADERS = {1: Header, 2: LiveHeader, 3: BattleHeader, 4: SquadHeader, 5: AbilityHeader, 6: FormationHeader,
           7: AoS2026NovemberHeader, 8: CoreBattleHeader, 9: AdvancedBattleHeader, 10: SeasonBattleHeader, 11: WarscrollBattleHeader, 12: PrimitivesBattleHeader, 13: MatchplayBattleHeader}


def merge_omissions(left, right):
    left = dict.fromkeys(left, True) if isinstance(left, set) else left
    right = dict.fromkeys(right, True) if isinstance(right, set) else right
    merged = left | right
    for key in left.keys() & right.keys():
        if left[key] is True or right[key] is True:
            merged[key] = True
        elif isinstance(left[key], (dict, set)) and isinstance(right[key], (dict, set)):
            merged[key] = merge_omissions(left[key], right[key])
        else:
            raise ValueError("incompatible replay omission rules")
    return merged


def append_record(stream: TextIO, record: Record | LiveHeader | BattleHeader | SquadHeader | AbilityHeader
                  | FormationHeader | AoS2026NovemberHeader | CoreBattleHeader | AdvancedBattleHeader | SeasonBattleHeader | WarscrollBattleHeader | PrimitivesBattleHeader | MatchplayBattleHeader,
                  *, revision: int | None = None) -> None:
    omit = {key: True for key in ("commentary", "taunt") if isinstance(record, Commit) and not getattr(record, key)}
    if isinstance(record, Commit) and record.command.kind == "select_damage_pool":
        unused = "target_id" if record.command.pool_id else "pool_id"
        omit["command"] = {unused: True}
    elif not isinstance(record, Commit) and isinstance(record.initial, BattleState) and record.initial.rules_revision < 12:
        omit = {"initial": {"damage_plan": True, "rule_modifiers": True, "rule_uses": True,
                            "terrain_profiles": True, "army_traits": True, "round_abilities": True,
                            "terrain_phase_uses": True, "replaced_units": True,
                            "units": {"__all__": {"terrain_profile", "terrain_yaw", "is_replacement", "replacement_of"}},
                            "ability_pack": {"reviewed_rules"}}}
    if revision is None:
        revision = 12 if isinstance(record, Commit) else record.format_version
    if revision < 13:
        check_legacy_payload(record)
    omit = merge_omissions(omit, legacy_omissions(record, legacy=revision < 13))
    stream.write(record.model_dump_json(exclude=omit) + "\n")
    stream.flush()


def commit_commentary(commit: Commit) -> str:
    return " / ".join(text for text in (commit.commentary, commit.taunt) if text)


def presentation_timeline(path: Path) -> Iterator[tuple[RecordedEvent | None, State, str]]:
    with path.open(encoding="utf-8") as stream:
        line = stream.readline()
        raw = json.loads(line)
        if not isinstance(raw, dict) or raw.get("kind") != "header":
            raise ValueError("replay must start with a header")
        version = raw.get("format_version")
        if type(version) is not int or version not in HEADERS:
            raise ValueError(f"unsupported replay format {version!r}")
        header = HEADERS[version].model_validate_json(line)

        state = header.initial
        if version < 13:
            check_legacy_payload(state)
        if version >= 8 and state.rules_revision != version:
            raise ValueError(f"v{version} replay requires the v{version} battle state")
        yield None, state, ""
        seen: set[str] = set()
        for number, line in enumerate(stream, start=2):
            try:
                commit = RECORD.validate_json(line)
                if not isinstance(commit, Commit):
                    raise ValueError("unexpected replay header")
                command = commit.command
                from .primitives_v12 import check_command_revision
                check_command_revision(state, command)
                if command.id in seen:
                    raise ValueError("duplicate command in replay")
                if command.state_version != state.version or command.window_id != state.window_id:
                    raise ValueError("command does not match the preceding event")
                for index, event in enumerate(commit.events):
                    state = apply_event(state, event)
                    yield event, state, commit_commentary(commit) if index == 0 else ""
                seen.add(command.id)
            except ValueError as exc:
                raise ValueError(f"invalid replay at line {number}: {exc}") from exc


def timeline(path: Path) -> Iterator[tuple[RecordedEvent | None, State]]:
    for event, state, _ in presentation_timeline(path):
        yield event, state


def restore(path: Path) -> State:
    for _, state in timeline(path):
        final = state
    return final
