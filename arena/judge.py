import asyncio
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field

from . import warscroll_v11
from .agent import DEFAULT_MODEL, ModelServiceError, request_completion
from .magic import spec_for
from .model import AbilityPack, AbilitySpec, BattleState, DamageEffect, Data, JudgeCall, ResolveMagicJudge, ReturnEffect, SeasonAbility, WarscrollAbility, Side, StatEffect, StrikeEffect


@dataclass(frozen=True)
class SourceRule:
    id: str
    name: str
    side: Side
    owner_id: str | None
    profile: str
    fields: dict[str, str]

    @property
    def digest(self) -> str:
        return sha256(json.dumps(self.fields, sort_keys=True).encode()).hexdigest()


def source_rules(node: dict, side: Side, owner_id: str | None = None, *, include_faction_terrain=False):
    if node.get("type") == "unit":
        if not include_faction_terrain and any(category.get("name") == "FACTION TERRAIN" for category in node.get("categories", ())):
            return
        owner_id = f"{side}:{node['id']}"
    for profile in node.get("profiles", ()):
        if profile["typeName"].startswith("Ability"):
            yield SourceRule(profile["id"], profile["name"], side, owner_id, profile["typeName"], {
                field["name"]: field.get("$text", "").strip() for field in profile["characteristics"]
            })
    for group in (node.get("forces", ()), node.get("selections", ())):
        for child in group:
            yield from source_rules(child, side, owner_id, include_faction_terrain=include_faction_terrain)


def supported_spec(rule: SourceRule) -> AbilitySpec | None:
    fields = rule.fields
    timing, effect, declare = (fields.get(key, "") for key in ("Timing", "Effect", "Declare"))
    shared = {"id": rule.id, "name": rule.name, "side": rule.side, "owner_id": rule.owner_id, "source_hash": rule.digest}
    if rule.profile == "Ability (Spell)" and timing == "Your Hero Phase":
        damage = re.fullmatch(r"Target takes (D3|D6|[1-6]) mortal damage\.", effect, re.I)
        value = fields.get("Casting Value", "")
        parts = declare.splitlines()
        # Verify the matched export's full declare/effect text before exposing
        # either primitive to the Judge.
        selected = re.fullmatch(r'- \*\*Select:\*\* target: visible to the caster, within (12|18)" of it; pick 1 enemy unit',
                                parts[1]) if len(parts) == 3 else None
        if selected and value == "6" and parts[2] == "- **Result:** 2D6 for the casting roll":
            actor = " ".join(parts[0].split())
            if (rule.id == "614c-a95c-49a9-a0bc" and selected[1] == "12"
                    and actor == "- **Restriction:** the caster is a friendly **^^Stormcast Eternals Wizard^^**"
                    and effect == "- **Result:** the target's attacks get −1 to wound rolls\n- **Duration:** ends when your next turn begins"):
                return AbilitySpec(**shared, kind="spell", threshold=6, target="enemy", range=12, visible=True,
                                   until_caster_next_turn=True, caster_keyword="STORMCAST ETERNALS", effect=StatEffect(stat="wound", delta=-1))
            if (rule.id == "245b-3151-8e02-551f" and selected[1] == "18"
                    and actor == "- **Restriction:** the caster is a friendly **^^Skaven Wizard^^**"
                    and effect == "- **Result:** **^^Strike-last^^** is granted to the target\n- **Duration:** remainder of the current turn"):
                return AbilitySpec(**shared, kind="spell", threshold=6, target="enemy", range=18, visible=True,
                                   caster_keyword="SKAVEN", effect=StrikeEffect(order="last"))
        if damage and value.isdigit() and len(parts) == 3 and re.fullmatch(
            r"- \*\*Restriction:\*\* the caster is a friendly \*\*\^\^[^\n]+ Wizard\^\^\*\*", parts[0]
        ) and parts[2] in {"- **Result:** casting roll of 2D6", "- **Result:** 2D6 for the casting roll"}:
            target = parts[1].removeprefix("- **Select:** ")
            reach = re.fullmatch(r'target: visible to the caster, within (\d+)" of it; pick 1 enemy unit', target)
            nearest = target == ("the target is the visible enemy unit closest to the caster, ignoring units already "
                                 "chosen by this ability during the current turn; tied for closest: you decide which")
            if nearest or reach:
                amount = damage[1].upper()
                return AbilitySpec(**shared, kind="spell", threshold=int(value),
                                   target="nearest_enemy" if nearest else "enemy", range=int(reach[1]) if reach else 120,
                                   visible=True, once_per_turn="Unlimited" not in fields.get("Keywords", ""),
                                   exclude_used_targets=nearest,
                                   effect=DamageEffect(amount=int(amount) if amount.isdigit() else amount))
    if timing in {"End of Any Turn", "End of Your Turn"} and rule.owner_id:
        count = re.fullmatch(r"(D3|D6|[1-6]) casualties may be brought back into this unit\.", effect, re.I)
        if count and not declare:
            amount = count[1].upper()
            return AbilitySpec(**shared, kind="end_turn", any_turn=timing == "End of Any Turn",
                               effect=ReturnEffect(amount=int(amount) if amount.isdigit() else amount))
    return None


class JudgeChoice(Data):
    option: Annotated[int, Field(ge=0, le=4)]
    reason: Annotated[str, Field(min_length=1, max_length=240)]


class CompileChoice(Data):
    answer: Literal["supported", "defer"]
    effect: DamageEffect | ReturnEffect | StatEffect | StrikeEffect | None = None
    reason: Annotated[str, Field(min_length=1, max_length=240)]


class DeepSeekJudge:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, timeout: float = 25, call_limit: int = 24):
        self.api_key, self.model, self.timeout, self.call_limit = api_key, model, timeout, call_limit
        self.calls: list[JudgeCall] = []

    async def ask(self, stage, ability_id: str, instructions: str, context: dict, schema):
        if len(self.calls) >= self.call_limit:
            return None
        start = monotonic()
        usage = {}
        choice = None
        status = "rejected"
        payload = {"model": self.model, "stream": False, "thinking": {"type": "disabled"}, "max_tokens": 350,
                   "temperature": 0, "response_format": {"type": "json_object"}, "messages": [
                       {"role": "system", "content": instructions},
                       {"role": "user", "content": json.dumps({"data": context, "schema": schema.model_json_schema()})},
                   ]}
        try:
            result = await asyncio.wait_for(asyncio.to_thread(request_completion, self.api_key, self.timeout, payload),
                                            timeout=self.timeout + 1)
            usage = result.get("usage") or {}
            choice = schema.model_validate_json(result["choices"][0]["message"]["content"])
            status = "deferred" if getattr(choice, "option", None) == 0 or getattr(choice, "answer", None) == "defer" else "accepted"
        except (ValueError, TypeError, LookupError, OSError, ModelServiceError):
            pass
        self.calls.append(JudgeCall(stage=stage, model=self.model, ability_id=ability_id, status=status,
                                    latency_ms=round((monotonic() - start) * 1000),
                                    prompt_tokens=usage.get("prompt_tokens"), cached_tokens=usage.get("prompt_cache_hit_tokens"),
                                    completion_tokens=usage.get("completion_tokens")))
        return choice

    async def runtime(self, state: BattleState) -> ResolveMagicJudge | None:
        ticket = state.magic
        assert ticket and ticket.step == "judge"
        caster, target = state.get_unit(ticket.caster_id), state.get_unit(ticket.target_id)
        spec = spec_for(state, caster, ticket.ability_id)
        choice = await self.ask("runtime", spec.id, "Choose only an approved option, or 0 to defer. Return JSON with a short public reason.",
                                {"ability": spec.name, "turn": state.turn, "roll": ticket.total,
                                 "target_health": target.health, "options": [effect.model_dump(mode="json") for effect in spec.judge_choices]},
                                JudgeChoice)
        if choice is None or choice.option == 0:
            return None
        if choice.option > len(spec.judge_choices):
            self.calls[-1] = self.calls[-1].model_copy(update={"status": "rejected"})
            return None
        return ResolveMagicJudge(id=uuid4().hex, state_version=state.version, window_id=state.window_id,
                                 side=caster.side, option=choice.option, reason=choice.reason, judge_model=self.model)


# Pin reviewed export text as well as the profile ID. A changed warscroll remains deferred.
SEASON_SOURCE = {
    "1cbc-55af-afbf-6165": "b7bdc6436c0cbc71e50e8e74356df0be85c83e88db017eadf4a0ac21e445beb0",
    "826-ccd8-49f5-d5e8": "f89d5bdd05183e1ffc1bb49c0c7baa2d93781fd4b358070c8585829d5d1f581a",
}
NATIVE_ROLE_IDS = {"cfed-845b-b46c-fc6d", "1ec9-5b34-74df-6e40"}


def compile_reviewed(root, side, entries, unresolved, native, revision=12):
    from .model import ReviewedRule
    from .primitives_v12 import keyword, magic_spec, reviewed_catalog

    formations = set()
    unit_entries = {}

    def visit(node):
        if node.get("type") == "unit":
            unit_entries[f"{side}:{node['id']}"] = node.get("entryId", "").rsplit("::", 1)[-1]
        if node.get("name") == "Battle Formation":
            formations.update(child["name"] for child in node.get("selections", ()))
        for child in (*node.get("forces", ()), *node.get("selections", ())):
            visit(child)
    visit(root)
    factions = {keyword(force["catalogueName"]) for force in root["forces"]}
    rows = []
    for rule in source_rules(root, side, include_faction_terrain=True):
        if rule.id in NATIVE_ROLE_IDS:
            native.append(f"{side}: {rule.name} [{rule.id}] / {rule.owner_id}")
            continue
        if rule.id in {"3bc-444a-5cf8-e4d", "ef81-53a1-5559-5aa1"}:
            continue
        record = reviewed_catalog(revision).get(rule.id)
        if (record is None or record.digest != rule.digest or factions != {record.faction}
                or bool(rule.owner_id) != (record.scope != "army")
                or record.owner_entry != unit_entries.get(rule.owner_id)
                or record.selection is not None and record.selection not in formations):
            unresolved.append(f"{side}: {rule.name} [{rule.id}] / unreviewed source, owner, or selection")
            continue
        row = ReviewedRule(id=rule.id, source_hash=rule.digest, side=side, owner_id=rule.owner_id,
                           selection=record.selection)
        if row not in rows:
            rows.append(row)
            if spec := magic_spec(row, revision):
                entries.append(spec)
    return rows


async def compile_exports(red: Path, blue: Path, version: str, judge: DeepSeekJudge | None = None, *, rules_revision=10) -> AbilityPack:
    entries, unresolved, hashes, season, native, warscroll, reviewed = [], [], [], [], [], [], []
    if rules_revision >= 12 and judge is not None:
        raise ValueError(f"v{rules_revision} compilation uses the local reviewed directory")
    for side, path in (("red", red), ("blue", blue)):
        data = path.read_bytes()
        hashes.append(sha256(data).hexdigest())
        root = json.loads(data)["roster"]
        if root.get("gameSystemName") != "Age of Sigmar 4.0":
            raise ValueError("expected AoS 4 New Recruit export")
        if rules_revision >= 12:
            reviewed.extend(compile_reviewed(root, side, entries, unresolved, native, rules_revision))
            continue
        for rule in source_rules(root, side):
            if rule.id in {"3bc-444a-5cf8-e4d", "ef81-53a1-5559-5aa1"}:
                continue  # Guarded Hero and Musician are core engine rules.
            if rule.id in NATIVE_ROLE_IDS:
                native.append(f"{side}: {rule.name} [{rule.id}] / {rule.owner_id}")
                continue
            if rule.owner_id and SEASON_SOURCE.get(rule.id) == rule.digest:
                season.append(SeasonAbility(id=rule.id, owner_id=rule.owner_id, side=side, source_hash=rule.digest))
                continue
            if rules_revision >= 11 and rule.id in warscroll_v11.SOURCES:
                if (warscroll_v11.SOURCES[rule.id] == rule.digest
                        and (rule.owner_id is not None) == (rule.id in warscroll_v11.UNIT_ABILITIES)):
                    warscroll.append(WarscrollAbility(id=rule.id, owner_id=rule.owner_id, side=side, source_hash=rule.digest))
                else:
                    unresolved.append(f"{side}: {rule.name} [{rule.id}] / warscroll text or owner changed")
                continue
            spec = supported_spec(rule)
            if spec is None:
                unresolved.append(f"{side}: {rule.name} [{rule.id}] / unsupported effect or timing")
                continue
            if judge:
                proposal = await judge.ask("compile", rule.id,
                                           "Translate only the printed effect into a named primitive. Prefer defer for ambiguity. Return JSON.",
                                           {"rule": rule.name, "fields": rule.fields}, CompileChoice)
                if proposal is None or proposal.answer != "supported" or proposal.effect != spec.effect:
                    if proposal is not None and proposal.answer == "supported":
                        judge.calls[-1] = judge.calls[-1].model_copy(update={"status": "rejected"})
                    unresolved.append(f"{side}: {rule.name} [{rule.id}] / Judge proposal failed local verification")
                    continue
            entries.append(spec)
    return AbilityPack(version=version, source="New Recruit exports", source_hashes=tuple(hashes),
                       compiler=judge.model if judge else "local-v1", entries=tuple(entries), unresolved=tuple(unresolved), season_abilities=tuple(season), native_rules=tuple(native), warscroll_abilities=tuple(warscroll), reviewed_rules=tuple(reviewed))
