"""Offline v11 five-round capacity acceptance on Diagonal Breakthrough."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from uuid import uuid4

from . import season_v10, warscroll_v11
from .battle import movement
from .combat_v8 import order_of
from .geometry import validate_setup
from .judge import compile_exports
from .live import Proposal, run_match
from .model import (
    BaseSize, BattleState, Counters, ModelWeapon, Move, ReserveArrival, UnitHealed, UnitRelocated, Weapon,
)
from .phase5a import unit
from .phase5b import ROSTERS
from .render import render
from .replay import presentation_timeline, restore
from .squadplay import update_models
from .tts.loopback import ScenePeer, loopback
from .tts.playback import TTSPresenter

PAL = "red:kd40s9"
GREY = "blue:95cy6n"
SKIRMISHER = "red-screen"
PRIEST = "red-priest"
WIZARD = "red:k9hq5c8"
BEACON = "blue-beacon"


def group(key, side, x, y, count, *, cols=4, **fields):
    points = tuple((x + 1.18 * (i % cols), y + 1.18 * (i // cols)) for i in range(count))
    return unit(key, side, points[0], extra=points[1:], **fields)


def fixture(pack):
    plan, board = season_v10.preset("diagonal-breakthrough")
    axes = BaseSize(length_mm=90., width_mm=52.)
    sword = ModelWeapon(name="护卫长矛", mode="melee", weapon=Weapon(range=3, attacks=2, hit=3, wound=3, damage=1))
    palladors = unit(PAL, "red", (26.4, 2.5), extra=((26.4, 4.8), (26.4, 7.1)), name="Stormstrike Palladors",
                     keywords=("STORMCAST ETERNALS", "WARRIOR CHAMBER", "CAVALRY"), weapons=(sword,))
    palladors = update_models(palladors, tuple(model.model_copy(update={"base": axes}) for model in palladors.models))
    palladors = palladors.model_copy(update={"move": 12.})
    rifle = ModelWeapon(name="Warplock Jezzail", mode="ranged", weapon=Weapon(range=52, attacks=5, hit=2, wound=2, damage=2))
    priest = unit(PRIEST, "red", (18., 7.), name="雷铸祭司", keywords=("STORMCAST ETERNALS", "HERO", "PRIEST (1)"))
    wounded = unit(WIZARD, "red", (16.5, 9.5), name="Knight-Arcanum",
                   keywords=("STORMCAST ETERNALS", "HERO", "WIZARD (1)"))
    wounded = update_models(wounded, (wounded.models[0].model_copy(update={"damage_taken": 3}),))
    screen = unit(SKIRMISHER, "red", (14., 7.), health=1, name="战士军团斥候",
                  keywords=("STORMCAST ETERNALS", "WARRIOR CHAMBER", "INFANTRY"))
    actors = (
        priest, wounded, screen, palladors,
        group("red:ak6yuwp", "red", 7., 13., 5, name="Liberators", keywords=("STORMCAST ETERNALS", "WARRIOR CHAMBER")),
        group("red-guard", "red", 5., 4., 10, name="雷铸护卫", weapons=(sword,), keywords=("STORMCAST ETERNALS", "INFANTRY")),
        group("red-reserve", "red", 0., 0., 5, name="雷铸预备队", location="reserve", reserve_arrival=ReserveArrival()),
        unit(GREY, "blue", (53., 39.), name="Grey Seer", keywords=("SKAVEN", "HERO", "WIZARD (1)"), ward=5),
        group("blue:bl6d6kf", "blue", 52., 32., 20, cols=5, name="Clanrats", keywords=("SKAVEN", "INFANTRY")),
        group("blue:vw867sa", "blue", 45., 37., 3, name="Warplock Jezzails", weapons=(rifle,), keywords=("SKAVEN",)),
        group("blue-guard", "blue", 54., 24., 10, name="鼠人护卫", weapons=(sword,), keywords=("SKAVEN", "INFANTRY")),
        unit(BEACON, "blue", (47., 32.), 20, name="鼠人前锋", keywords=("SKAVEN", "INFANTRY")).model_copy(update={"move": 24.}),
    )
    cards = season_v10.select_cards(plan.season, ("midline", "charge-and-claim"), ("wings", "defence"))
    state = BattleState(board=board, battleplan=plan, rules_revision=11, tactics=cards,
                        units=actors, cp=Counters(), choose_casualties=True, ability_pack=pack)
    validate_setup(state)
    season_v10.validate_initial(state)
    return state


class CapacityPlayer:
    async def choose(self, decision, feedback):
        if feedback:
            raise RuntimeError(feedback)
        state, side = decision.state, decision.side
        commands = tuple(action.command for action in decision.actions)

        def find(kind, **values):
            return next((cmd for cmd in commands if cmd.kind == kind and
                         all(getattr(cmd, key, None) == value for key, value in values.items())), None)

        def route(key, destinations):
            actor = state.get_unit(key)
            if key not in decision.movable:
                return None
            for dest in destinations:
                try:
                    movement(state, actor, dest, (), actor.move, state.battleplan.combat_range, formation="keep")
                except ValueError:
                    continue
                return Move(id=uuid4().hex, state_version=state.version, window_id=state.window_id,
                            side=side, unit_id=key, destination=dest, formation="keep")
            return None

        choice = None
        if state.phase == "priority":
            choice = find("choose_priority", first_side="red")
        elif state.magic:
            if state.magic.step == "chant":
                choice = find("resolve_chant", spend=True)
            elif state.magic.step == "discard":
                index = state.magic.dice.index(min(state.magic.dice))
                choice = find("discard_cast_die", index=index)
        elif state.charge:
            if state.charge.reroll_pending:
                choice = find("resolve_charge_reroll", reroll=True)
            else:
                choice = next((cmd for cmd in commands if cmd.kind == "finish_charge" and cmd.destination is not None), None)
        elif not state.pending and not state.pools and not state.damage_window and not state.backlash:
            if state.phase == "hero" and not state.opponent_window:
                if side == "red":
                    if state.get_unit(WIZARD).health < state.get_unit(WIZARD).max_health:
                        choice = find("invoke_ability", caster_id=PRIEST, target_id=WIZARD, ability_id=warscroll_v11.HEALING_STORM)
                    choice = choice or find("invoke_ability", caster_id=PRIEST, target_id=PRIEST, ability_id=warscroll_v11.TRANSLOCATION)
                else:
                    choice = (find("activate_shards", unit_id=GREY) or
                              find("invoke_ability", caster_id=GREY, target_id=GREY, ability_id=warscroll_v11.SKITTERLEAP))
            elif state.phase == "move" and not state.opponent_window:
                if side == "blue" and state.battle_round == 1:
                    choice = route(BEACON, ((34., 15.), (36., 17.), (35., 16.)))
                if side == "red":
                    choice = find("set_up_reserve", unit_id="red-reserve")
                    if choice is None and state.battle_round >= 2 and state.get_unit(BEACON).on_field:
                        choice = route(PAL, ((30., 11.5), (29.5, 12.), (29., 11.), (29., 8.)))
            elif state.phase == "shooting" and side == "blue":
                choice = find("declare_attack", attacker_id="blue:vw867sa", target_id=SKIRMISHER)
            elif state.phase == "charge" and side == "red":
                if state.battle_round >= 2:
                    choice = find("begin_charge", unit_id=PAL)
            elif state.phase == "combat":
                choice = find("begin_fight", unit_id=PAL)
        if not commands:
            raise RuntimeError(f"no menu action for {state.window_id}")
        return Proposal(choice or commands[-1])


async def verify_tts(entries):
    peer, metrics = ScenePeer(), []
    pending = next(i for i, (_, state, _) in enumerate(entries) if state.magic and state.magic.step == "relocate")
    captions = []
    teleported = healed = False
    async with loopback(peer) as (_, bridge):
        presenter = TTSPresenter(bridge, 0)
        await presenter.start(entries[0][1])
        for event, state, narration in entries[1:pending + 1]:
            captions.append((await presenter.advance(event, state, narration))["caption"])
        metrics.extend(bridge.measurements)
        await presenter.close()
    async with loopback(peer) as (_, bridge):
        presenter.bridge = bridge
        assert (await bridge.request("inspect"))["version"] == entries[pending][1].version
        await presenter.recover(entries[pending][1], "重设落位窗口 · 断线重连")
        duplicate = await presenter.duplicate()
        assert duplicate["duplicate"]
        for event, state, narration in entries[pending + 1:]:
            effect = event.effect
            before = peer.objects.copy()
            health_hud = peer.hud["health"]
            ack = await presenter.advance(event, state, narration)
            captions.append(ack["caption"])
            if isinstance(effect, UnitRelocated):
                for pose in effect.positions:
                    key = f"model/{pose.model_id}"
                    after = peer.objects[key]
                    assert before[key]["guid"] == after["guid"]
                    if any(before[key][axis] != after[axis] for axis in ("x", "y", "z", "yaw")):
                        assert ack["objects"][key]["guid"] == after["guid"]
                        teleported = True
            if isinstance(effect, UnitHealed) and effect.amount:
                unit = state.get_unit(effect.unit_id)
                assert any(before[f"model/{model.model_id}"]["description"] !=
                           peer.objects[f"model/{model.model_id}"]["description"] for model in unit.living_models)
                assert peer.hud["health"] != health_hud
                healed = True
        metrics.extend(bridge.measurements)
        await presenter.close()
    assert teleported and healed and peer.version == entries[-1][1].version
    excerpts = [word for word in ("等待重设落位", "重设落位", "恢复", "全灭", "复仇冲锋重掷", "鼠跃术", "治疗风暴")
                if any(word in line for line in captions)]
    assert len(excerpts) == 7
    def sizes(operation):
        rows = [row for row in metrics if row["operation"] == operation]
        return {key: max(row[key] for row in rows) for key in ("request_bytes", "callback_bytes")}
    return {"protocol": 2, "events": len(captions), "pending_window_reconnected": True, "duplicate": True,
            "same_guids": teleported, "healing_updated_hud": healed, "localized": excerpts,
            "snapshot_max_bytes": sizes("snapshot"), "advance_max_bytes": sizes("advance")}


def results(entries):
    events = Counter(event.effect.kind for event, _, _ in entries if event)
    death_index = next(event.seq for event, _, _ in entries if event and
                       event.effect.kind == "unit_destroyed" and event.effect.unit_id == SKIRMISHER)
    reroll_index = next(event.seq for event, _, _ in entries if event and event.effect.kind == "charge_reroll_resolved"
                        and event.effect.unit_id == PAL and event.effect.rerolled)
    assert reroll_index > death_index
    first = any(event and event.effect.kind == "charge_finished" and event.effect.unit_id == PAL
                and event.effect.succeeded and order_of(state, state.get_unit(PAL)) == "first"
                for event, state, _ in entries)
    opened_first = any(event and event.effect.kind == "fight_tier_changed" and PAL in event.effect.first_units
                       for event, _, _ in entries)
    assert first and opened_first and all(events[kind] for kind in ("unit_relocated", "unit_healed", "reserve_set_up"))
    return dict(events=events, warrior_chamber_destroyed_at=death_index, reroll_at=reroll_index, strike_first=first, entered_first_fight_tier=opened_first)


async def run(output, seed):
    pack = await compile_exports(*ROSTERS, version="phase5c-v11-local", rules_revision=11)
    assert len(pack.warscroll_abilities) == 6
    initial = fixture(pack)
    path = output / "replay.jsonl"
    final, _ = await run_match(path, {side: CapacityPlayer() for side in ("red", "blue")}, seed, initial=initial)
    entries = tuple(presentation_timeline(path))
    assert restore(path) == final and (final.battle_round, final.turn, final.phase) == (5, 10, "complete")
    report = {"revision": 11, "scenario": "约 60 模合成扩容样本", "seed": seed, "rounds": 5, "turns": 10,
              "initial_models": sum(len(unit.models) for unit in initial.units), "deepseek_calls": 0,
              "vp": final.vp.model_dump(), "replay_restored": True, **results(entries),
              "tts": await verify_tts(entries)}
    render(final, output / "final.png")
    (output / "ability-pack.json").write_text(pack.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("output/phase5c/acceptance"))
    parser.add_argument("--seed", type=int, default=12)
    args = parser.parse_args()
    asyncio.run(run(args.output, args.seed))


if __name__ == "__main__":
    main()
