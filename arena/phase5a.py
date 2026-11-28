"""Deterministic, offline five-round acceptance match and TCP presentation check."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from uuid import uuid4

from .geometry import validate_setup
from .live import Proposal, run_match
from .model import (
    AbilityPack, AbilitySpec, AttackAllocation, BaseSize, BattleModel, Battleplan, BattleState, Board,
    DeclareAttack, FinishCharge, FinishPowerThrough, ModelPosition, ModelWeapon, Objective, ReserveArrival,
    ReserveDestroyed, ReserveSetUp, SetUpReserve, StatEffect, Unit, Weapon,
)
from .render import render
from .replay import presentation_timeline, restore
from .squadplay import update_models
from .tts.loopback import ScenePeer, loopback
from .tts.playback import TTSPresenter


def unit(key, side, xy, health=5, *, weapons=(), extra=(), **fields):
    base = BaseSize(length_mm=25.4, width_mm=25.4)
    models = tuple(BattleModel(model_id=f"{key}/{i}", position=point, base=base, max_health=health, weapons=weapons)
                   for i, point in enumerate((xy, *extra), 1))
    return update_models(Unit(id=key, side=side, position=xy, radius=.5, move=6, max_health=health * len(models),
                              control=1, save=6, weapon=None, models=models, **fields), models)


def fixture(rounds=5):
    board = Board(width=60, height=44, objectives=(
        Objective(id="center", center=(30., 22.), radius=3.), Objective(id="flank", center=(44., 13.), radius=3.)))
    bow = ModelWeapon(name="战弓", mode="ranged", weapon=Weapon(range=19, attacks=4, hit=3, wound=3, damage=1))
    companion = ModelWeapon(name="伴兽投矛", mode="ranged", traits=("Companion",),
                            weapon=Weapon(range=19, attacks=2, hit=3, wound=3, damage=1))
    rifle = ModelWeapon(name="火枪", mode="ranged", weapon=Weapon(range=30, attacks=12, hit=2, wound=2, damage=2))
    units = (
        unit("r-bow", "red", (8.,10.), weapons=(bow, companion), name="解放者"),
        unit("r-decoy", "red", (17.,10.), 30, name="苦修圣徒"),
        unit("r-bruiser", "red", (40.,12.), 8, name="风暴圣骑"),
        unit("r-low", "red", (34.5,22.), 4, name="神罚巡游者"),
        unit("r-wizard", "red", (44.,37.), 6, keywords=("WIZARD (1)",), name="奥法骑士"),
        unit("r-arrival", "red", (0.,0.), 1, location="reserve", reserve_arrival=ReserveArrival(), name="解放者预备队"),
        unit("r-wait", "red", (0.,0.), 2, location="reserve", reserve_arrival=ReserveArrival(), name="未到预备队"),
        unit("b-ward", "blue", (15.,10.), 5, extra=((15.,11.2),), ward=6, name="氏族鼠"),
        unit("b-other", "blue", (15.,14.), 5, extra=((15.,15.2),), ward=6, name="鼠巨魔"),
        unit("b-guns", "blue", (22.,10.), weapons=(rifle,), name="次元抬枪小组"),
        unit("b-charge", "blue", (30.,22.), 6, name="骑乘啮兽的尖爪领主"),
        unit("b-low", "blue", (45.,12.), 4, ward=6, name="氏族鼠先锋"),
        unit("b-wizard", "blue", (30.,35.), 5, keywords=("WIZARD (1)",), name="灰先知"),
    )
    spell = AbilitySpec(id="fixture-wither", name="凋零术", side="blue", kind="spell", source_hash="phase5a-fixture",
                       threshold=3, owner_id="b-wizard", effect=StatEffect(stat="save", delta=1))
    state = BattleState(board=board, units=units, battleplan=Battleplan(rounds=rounds), rules_revision=9,
                        ability_pack=AbilityPack(version="phase5a-fixture", source="local", entries=(spell,)),
                        choose_casualties=True)
    validate_setup(state)
    return state


class AcceptancePlayer:
    async def choose(self, decision, feedback):
        if feedback:
            raise RuntimeError(feedback)
        state, side = decision.state, decision.side
        options = tuple(action.command for action in decision.actions)
        first = state.turn == 1
        def find(kind, **values):
            return next((action for action in options if action.kind == kind and
                         all(getattr(action, key, None) == value for key,value in values.items())), None)
        def custom(command, **fields):
            return command(id=uuid4().hex, side=side, state_version=state.version, window_id=state.window_id, **fields)

        choice = find("choose_priority", first_side="red")
        if first and choice is None:
            if state.phase == "move" and not state.opponent_window and side == "red" and state.get_unit("r-arrival").location == "reserve":
                choice = custom(SetUpReserve, unit_id="r-arrival", positions=(
                    ModelPosition(model_id="r-arrival/1", position=(8.,27.)),))
            elif state.phase == "shooting" and not state.opponent_window and side == "red" and not state.pending and not state.pools and "r-bow" not in state.acted_units:
                rows = tuple(AttackAllocation(model_id="r-bow/1", weapon_slot_id=slot,
                                              target_id=target, attack_count=count)
                             for slot,target,count in ((0,"b-ward",2),(0,"b-other",2),(1,"b-other",2)))
                choice = custom(DeclareAttack, attacker_id="r-bow", allocations=rows)
            elif state.charge and state.charge.unit_id in {"r-bruiser","b-charge"}:
                target = (43.65,12.) if side == "red" else (33.15,22.)
                choice = custom(FinishCharge, destination=target) if sum(state.charge.rolls) >= 4 else options[-1]
            elif state.power_through:
                choice = custom(FinishPowerThrough, destination=(43.65,13.5))
            else:
                choice = (find("invoke_ability", intervention=True) or find("covering_fire", unit_id="b-guns")
                          or find("counter_charge", unit_id="b-charge") or find("begin_charge", unit_id="r-bruiser")
                          or find("power_through", unit_id="r-bruiser") or find("react", choice="all_out_attack")
                          or find("react", choice="all_out_defence", target_id="r-decoy")
                          or find("unbind", wizard_id="r-wizard") or find("select_damage_pool", target_id="b-other"))
        if state.turn == 2 and choice is None:
            choice = find("declare_attack", attacker_id="b-guns", target_id="r-arrival")
        return Proposal(choice or options[-1])


async def verify_tts(entries):
    peer = ScenePeer()
    captions = []
    upserts = []
    grave = False
    async with loopback(peer) as (_, bridge):
        presenter = TTSPresenter(bridge, 0)
        initial = entries[0][1]
        await presenter.start(initial)
        assert "model/r-arrival/1" not in peer.objects and "model/r-wait/1" not in peer.objects
        assert "model/r-arrival/1" in presenter._layout.slots
        for event, state, narration in entries[1:]:
            ack = await presenter.advance(event, state, narration)
            captions.append(ack["caption"])
            if isinstance(event.effect, ReserveSetUp):
                upserts.extend(key for key in ack["objects"] if key.startswith("model/" + event.effect.unit_id))
            if state.get_unit("r-arrival").location == "field" and not state.get_unit("r-arrival").health:
                grave = presenter._scene.actors["model/r-arrival/1"]["zone"] == "grave"
            if isinstance(event.effect, ReserveDestroyed):
                assert "model/r-wait/1" not in peer.objects
        await presenter.close()
    async with loopback(peer) as (_, bridge):
        presenter.bridge = bridge
        assert (await bridge.request("inspect"))["version"] == entries[-1][1].version
        await presenter.recover(entries[-1][1], "断线重连")
        # Advance an identical final revision using the cached snapshot.
        duplicate = await presenter.duplicate()
        await presenter.close()
    assert duplicate["duplicate"]
    words = ("掩护射击", "反冲锋", "法术干预", "强行突破", "分火", "预备队空降", "未进场")
    assert upserts and grave and all(any(word in line for line in captions) for word in words)
    return {"events": len(captions), "reserve_upserts": upserts, "graveyard_confirmed": grave,
            "localized_captions": list(words), "reconnected": True, "duplicate": duplicate["duplicate"]}


async def run(output, seed):
    path = output / "replay.jsonl"
    final, _ = await run_match(path, {side: AcceptancePlayer() for side in ("red", "blue")}, seed, initial=fixture())
    assert restore(path) == final and (final.battle_round, final.turn, final.phase) == (5, 10, "complete")
    entries = tuple(presentation_timeline(path))
    commands = Counter(row.effect.order for row, _, _ in entries if row and row.effect.kind == "command_spent")
    events = Counter(row.effect.kind for row, _, _ in entries if row)
    split = sum(len({attack.target_id for attack in event.effect.allocations}) > 1
                for event, _, _ in entries if event and event.effect.kind == "attack_declared")
    assert split and events["reserve_set_up"] and events["reserve_destroyed"]
    assert all(commands[order] for order in ("covering_fire", "counter_charge", "magical_intervention", "power_through"))
    assert events["power_through_finished"]
    render(final, output / "final.png")
    report = {"revision": final.rules_revision, "seed": seed, "rounds": final.battle_round, "turns": final.turn,
              "vp": final.vp.model_dump(), "commands": commands, "split_attacks": split, "events": events,
              "tts": await verify_tts(entries)}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("output/phase5a/acceptance"))
    parser.add_argument("--seed", type=int, default=12)
    args = parser.parse_args()
    asyncio.run(run(args.output, args.seed))


if __name__ == "__main__":
    main()
