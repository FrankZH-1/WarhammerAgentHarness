"""Offline v12 acceptance: terrain lifecycle, replacement, and Protocol 2."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from math import isclose
from uuid import uuid4

from . import primitives_v12 as rules, season_v10, terrain_v12 as terrain
from .geometry import validate_setup
from .judge import compile_exports
from .live import Proposal, run_match
from .model import (
    ArmyTraitGrant, BattleState, CloseAbilityWindow, ChoosePriority, DeclareAttack, EndPhase,
    ModelWeapon, Move, PlaceFactionTerrain, TerrainPlacement, TerrainSetup, UseTunnels, UseVermintide, Weapon,
)
from .new_recruit import import_roster
from .phase5a import unit
from .phase5b import ROSTERS
from .render import render
from .replay import presentation_timeline, restore
from .tts.loopback import ScenePeer, loopback
from .tts.playback import TTSPresenter
from .tts.scene import world
from .tts.transport import MAX_CALLBACK

GNAWHOLE = "blue:5fo6mop"
RIDER = "red:kd40s9"
CLANRATS = "blue:bl6d6kf"
SWORD = ModelWeapon(name="合成演练战刃", mode="melee", weapon=Weapon(range=3, attacks=1, hit=4, wound=5, damage=1))
CANNON = ModelWeapon(name="合成验收火炮", mode="ranged",
                    weapon=Weapon(range=60, attacks=44, hit=2, wound=2, rend=6, damage=2))


def group(key, side, x, y, count, *, cols=4, **fields):
    points = tuple((x + 1.05 * (i % cols), y + 1.05 * (i // cols)) for i in range(count))
    return unit(key, side, points[0], extra=points[1:], **fields)


def setup(pack, *, large=False):
    plan, board = season_v10.preset()
    red = (
        unit(RIDER, "red", (20, 8), 15, weapons=(SWORD,), name="Stormstrike Palladors",
             keywords=("STORMCAST ETERNALS", "WARRIOR CHAMBER")),
        unit("red-anchor", "red", (19, 4), name="合成验证锚点（非官方导出）", keywords=("STORMCAST ETERNALS",)),
        unit("red-cross", "red", (4, 7), 5, keywords=("FLY",), ward=5).model_copy(update={"move": 35.}),
        unit("red-left", "red", (10, 8), weapons=(CANNON,)),
        unit("red-right", "red", (50, 8), weapons=(CANNON,)),
        unit("red:k9hq5c8", "red", (24, 6), name="Knight-Arcanum", keywords=("STORMCAST ETERNALS", "HERO")),
        group("red:ak6yuwp", "red", 28, 5, 5, name="Liberators", keywords=("STORMCAST ETERNALS", "WARRIOR CHAMBER")),
        group("red-guard", "red", 36, 4, 30 if large else 10, cols=6 if large else 5, weapons=(SWORD,), keywords=("STORMCAST ETERNALS",)),
    )
    blue = (
        group(CLANRATS, "blue", 52, 33, 40 if large else 20, cols=7 if large else 5, health=1,
              name="Clanrats", keywords=("SKAVEN", "INFANTRY", "VERMINUS"), weapons=(SWORD,)),
        group("blue:vw867sa", "blue", 33, 38, 3, name="Warplock Jezzails", keywords=("SKAVEN", "INFANTRY")),
        unit("blue:95cy6n", "blue", (45, 39), name="Grey Seer", keywords=("SKAVEN", "HERO")),
        unit("blue-worker", "blue", (15, 38), keywords=("SKAVEN", "INFANTRY"), name="地道斥候"),
        unit("blue-claw", "blue", (24, 34), 14, keywords=("SKAVEN", "INFANTRY", "VERMINUS"), name="战团先锋",
             weapons=(SWORD,)).model_copy(update={"move": 40.}),
        group("blue-guard", "blue", 2, 38, 13, cols=4,
              keywords=("SKAVEN", "INFANTRY"), weapons=(SWORD,)),
    )
    # Large fixture uses another legal blue formation clear of the initial hole.
    if large:
        blue = (*blue[:-1], group("blue-guard", "blue", 1.5, 32.0, 33, cols=5,
                                  keywords=("SKAVEN", "INFANTRY"), weapons=(SWORD,)))
    tactics = season_v10.select_cards(plan.season, ("midline", "charge-and-claim"), ("wings", "defence"))
    state = BattleState(board=board, battleplan=plan, rules_revision=12, tactics=tactics,
                        units=(*red, *blue), choose_casualties=True, ability_pack=pack)
    profiles = import_roster(ROSTERS[1].read_bytes(), "blue", include_faction_terrain=True).faction_terrain
    return terrain.configure(state, profiles, TerrainSetup(placements=(TerrainPlacement(profile_id=GNAWHOLE, position=(10.,38.)),),
        army_traits=(ArmyTraitGrant(side="blue", reviewed_rule_key=terrain.SPLINTERS),)))


class AcceptancePlayer:
    async def choose(self, decision, feedback):
        if feedback:
            raise ValueError(feedback)
        state, side = decision.state, decision.side
        options = tuple(action.command for action in decision.actions)
        rev = state.battle_round
        fields = dict(id=uuid4().hex, state_version=state.version, window_id=state.window_id, side=side)

        def find(kind, **values):
            return next((cmd for cmd in options if isinstance(cmd, kind) and
                         all(getattr(cmd, key) == value for key, value in values.items())), None)

        if state.round_abilities:
            point = {1:(5.,28.), 2:(19.,36.), 3:(10.,38.)}.get(rev)
            if point:
                return Proposal(PlaceFactionTerrain(**fields, rule_key=terrain.SPLINTERS, position=point))
        if priority := find(ChoosePriority, first_side="blue"):
            return Proposal(priority)
        if state.phase == "move" and not state.opponent_window and not state.maneuver:
            if rev == 1 and side == "blue":
                if f"{rules.TUNNELS}:{GNAWHOLE}" not in state.terrain_phase_uses:
                    worker = state.get_unit("blue-worker")
                    return Proposal(UseTunnels(**fields, source_terrain_id=GNAWHOLE, target_unit_id=worker.id,
                        dest_terrain_id=f"{GNAWHOLE}:round-1", positions=terrain.translated(worker,(9.5,28.))))
                if "blue-claw" not in state.acted_units:
                    return Proposal(Move(**fields, unit_id="blue-claw", destination=(23.,11.),
                                         waypoints=((28.,30.), (28.,11.))))
            if rev in (1,2) and side == "red" and "red-cross" not in state.acted_units:
                return Proposal(Move(**fields, unit_id="red-cross", destination=(4.,34.) if rev==1 else (4.,18.)))
        if state.phase == "shooting" and not state.opponent_window and not state.pending and not state.damage_plan and side == "red":
            shots = ((("red-right", CLANRATS),) if rev == 1 else
                     (("red-left", GNAWHOLE), ("red-right", terrain.replacement_id(CLANRATS))) if rev == 2 else ())
            for shooter, target in shots:
                if attack := find(DeclareAttack, attacker_id=shooter, target_id=target):
                    return Proposal(attack)
        if rev == 1 and state.phase == "charge" and side == "blue" and not state.opponent_window:
            if state.charge and state.charge.unit_id == "blue-claw":
                from .model import FinishCharge
                return Proposal(FinishCharge(**fields, destination=(21.4,8.)))
            if charge := next((cmd for cmd in options if cmd.kind == "begin_charge" and cmd.unit_id == "blue-claw"), None):
                return Proposal(charge)
        if state.phase == "combat" and state.fight_tier == "pre":
            if claw := next((cmd for cmd in options if cmd.kind == "activate_ability" and cmd.ability_id == rules.CLAW), None):
                return Proposal(claw)
        if rev == 2 and side == "blue" and state.phase == "end_turn" and not state.damage_plan and CLANRATS not in state.replaced_units:
            original = state.get_unit(CLANRATS)
            models = terrain.preferred_models(original)
            positions = tuple({"model_id": model.model_id,
                               "position": (23.+(i%2)*1.17, 33.7+(i//2)*1.17)} for i, model in enumerate(models))
            return Proposal(UseVermintide.model_validate_json(json.dumps(dict(fields, source_terrain_id=GNAWHOLE,
                target_unit_id=CLANRATS, dest_terrain_id=f"{GNAWHOLE}:round-2",
                selected_model_ids=tuple(m.model_id for m in models), positions=positions))))
        preferred = next((cmd for cmd in options if cmd.kind == "react" and cmd.choice == "pass"), None)
        preferred = preferred or next((cmd for cmd in options if cmd.kind == "pile_in" and cmd.destination is None), None)
        preferred = preferred or find(EndPhase) or find(CloseAbilityWindow)
        if not options:
            raise ValueError(f"acceptance has no legal action in {state.decision_kind}")
        return Proposal(preferred or options[0])


async def verify_tts(entries, large):
    peer = ScenePeer()
    metrics = []
    reconnect_index = next(i for i,(event, _, _) in enumerate(entries)
                           if event and event.effect.kind == "replacement_created")
    shown_terrain = moved_grave = removed_terrain = spawned_replacement = False
    async def deliver(presenter, event, state, caption):
        nonlocal shown_terrain, moved_grave, removed_terrain, spawned_replacement
        ack = await presenter.advance(event, state, caption)
        effect = event.effect
        if effect.kind == "faction_terrain_placed":
            shown_terrain |= f"unit/{effect.unit.id}" in ack["objects"]
        elif effect.kind == "faction_terrain_destroyed":
            removed_terrain |= f"unit/{effect.unit_id}" not in peer.objects
        elif effect.kind == "replacement_created":
            spawned_replacement |= all(f"model/{model.model_id}" in ack["objects"] for model in effect.unit.models)
        elif effect.kind == "unit_destroyed" and state.get_unit(effect.unit_id).is_replacement:
            unit = state.get_unit(effect.unit_id)
            for model in unit.models:
                key = f"model/{model.model_id}"
                expected = world(state.board, presenter._layout.slots[key])
                actual = peer.objects[key]
                assert all(isclose(actual[axis], value, abs_tol=1e-6) for axis, value in zip("xyz", expected))
            moved_grave = True

    async with loopback(peer) as (_, bridge):
        presenter = TTSPresenter(bridge, 0)
        await presenter.start(entries[0][1])
        for event, state, narration in entries[1:reconnect_index+1]:
            await deliver(presenter, event, state, narration)
        metrics.extend(bridge.measurements)
        await presenter.close()
    async with loopback(peer) as (_, bridge):
        presenter.bridge = bridge
        inspected = await bridge.request("inspect")
        assert inspected["version"] == entries[reconnect_index][1].version
        await presenter.recover(entries[reconnect_index][1], "替换单位进场 · 断线重连")
        for event, state, narration in entries[reconnect_index+1:]:
            await deliver(presenter,event,state,narration)
        assert (await presenter.duplicate())["duplicate"]
        assert peer.version == entries[-1][1].version
        await presenter.close()
        metrics.extend(bridge.measurements)
    assert shown_terrain and moved_grave and removed_terrain and spawned_replacement
    async with loopback(ScenePeer()) as (_, bridge):
        scale = TTSPresenter(bridge, 0)
        await scale.start(large)
        from .model import FactionTerrainPlaced, RecordedEvent
        from .engine import apply_event
        feature = terrain.construct(large.terrain_profiles[0], (5.,28.), 0., f"{GNAWHOLE}:capacity")
        terrain.validate_feature(large, feature, initial=False)
        event = RecordedEvent(seq=large.version+1, effect=FactionTerrainPlaced(unit=feature))
        await scale.advance(event, apply_event(large, event))
        await bridge.request("inspect")
        assert (await scale.duplicate())["duplicate"]
        await scale.close()
        capacity = list(bridge.measurements)
    def sizes(rows, operation):
        matches = [row for row in rows if row["operation"] == operation]
        return {key: max(row[key] for row in matches) for key in ("request_bytes", "callback_bytes")}
    capacity_sizes = {op:sizes(capacity,op) for op in ("snapshot","inspect","advance")}
    assert max(row["callback_bytes"] for row in capacity_sizes.values()) < MAX_CALLBACK
    return {"protocol":2,"reconnected":True,"duplicate_final":True,"terrain_upserts":shown_terrain,
            "terrain_removed":removed_terrain,"replacement_upserts":spawned_replacement,"replacement_grave":moved_grave,
            "snapshot_max":sizes(metrics,"snapshot"),"advance_max":sizes(metrics,"advance"),
            "capacity":{"models":sum(len(unit.models) for unit in large.units),"bytes":capacity_sizes,
                        "max_callback":MAX_CALLBACK,"reserved_replacement_slots":len([key for key in scale._layout.slots
                                                                                     if ":replacement/" in key])}}


async def run(output, seed):
    pack = await compile_exports(*ROSTERS, version="phase5d-v12-local", rules_revision=12)
    state = setup(pack)
    validate_setup(state)
    path = output / "replay.jsonl"
    final, _ = await run_match(path, {side:AcceptancePlayer() for side in ("red","blue")}, seed, initial=state)
    entries = tuple(presentation_timeline(path))
    assert restore(path) == final and (final.battle_round, final.turn, final.phase) == (5,10,"complete")
    events = Counter(event.effect.kind for event, _, _ in entries if event)
    detail = {"claw_picked":0,"synchronised_strikes_attacks":0,"tunnels":0,"vermintide":0,
              "replacement_destroyed":0}
    for event, current, _ in entries:
        if event is None:
            continue
        effect = event.effect
        detail["claw_picked"] += effect.kind == "ability_activated" and effect.ability_id == rules.CLAW
        detail["synchronised_strikes_attacks"] += effect.kind == "attack_resolved" and effect.melee_attacker_id == RIDER and effect.hit_modifier == 1
        detail["tunnels"] += effect.kind == "terrain_ability_used" and effect.ability_id == rules.TUNNELS
        detail["vermintide"] += effect.kind == "terrain_ability_used" and effect.ability_id == rules.VERMINTIDE
        detail["replacement_destroyed"] += effect.kind == "unit_destroyed" and current.get_unit(effect.unit_id).is_replacement
    assert all(detail.values()), detail
    assert events["faction_terrain_placed"] == 3 and events["faction_terrain_destroyed"] >= 1
    assert events["transit_hazard_rolled"] >= 1
    large = setup(pack,large=True)
    validate_setup(large)
    report = {"revision":12,"scenario":"合成扩容验证局，含合成雷铸锚点和火炮","seed":seed,
              "rounds":5,"turns":10,"initial_models":sum(len(row.models) for row in state.units),
              "vp":final.vp.model_dump(),"deepseek_calls":0,"events":dict(events),**detail,
              "tts":await verify_tts(entries,large)}
    render(final,output/"final.png")
    (output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(report,ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("output/phase5d/acceptance"))
    parser.add_argument("--seed",type=int,default=8)
    args=parser.parse_args()
    asyncio.run(run(args.output,args.seed))


if __name__ == "__main__":
    main()
