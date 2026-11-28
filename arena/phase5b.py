"""Offline five-round acceptance matches for each original v10 battleplan."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path

from . import season_v10
from .demo import FIXTURES, load_battle
from .judge import compile_exports
from .live import Proposal, run_match
from .model import ObjectivesResolved
from .render import render
from .replay import presentation_timeline, restore
from .tts.loopback import ScenePeer, loopback
from .tts.playback import TTSPresenter

ROSTERS = tuple(FIXTURES / "new_recruit" / f"{faction}-380.json" for faction in ("stormcast", "skaven"))


class SeasonScript:
    async def choose(self, decision, feedback):
        if feedback:
            raise RuntimeError(feedback)
        actions = tuple(action.command for action in decision.actions)
        state = decision.state
        if state.phase == "priority":
            return Proposal(actions[0])
        if state.pending or state.magic and state.magic.step == "counter":
            return Proposal(actions[-1])
        if state.charge:
            return Proposal(next((cmd for cmd in actions if cmd.destination is not None), actions[-1]))
        if state.maneuver or state.fight or state.pools or state.damage_window or state.power_through:
            return Proposal(actions[0])
        preferred = {
            "move": ("move", "begin_maneuver"), "shooting": ("activate_snipers", "declare_attack"),
            "charge": ("begin_charge",), "combat": ("begin_fight",),
            "hero": ("invoke_ability",), "end_turn": ("invoke_ability",),
        }.get(state.phase, ())
        for kind in preferred:
            for cmd in actions:
                if cmd.kind != kind:
                    continue
                if kind in {"move", "begin_maneuver", "begin_charge"} and season_v10.has_ability(
                    state, state.get_unit(cmd.unit_id), season_v10.SNIPERS
                ):
                    continue
                if kind == "begin_maneuver" and cmd.maneuver != "retreat":
                    continue
                return Proposal(cmd)
        return Proposal(actions[-1])


async def verify_tts(entries):
    peer = ScenePeer()
    captions = []
    async with loopback(peer) as (_, bridge):
        presenter = TTSPresenter(bridge, 0)
        initial = entries[0][1]
        await presenter.start(initial)
        middle = len(entries) // 2
        for event, state, narration in entries[1:middle]:
            ack = await presenter.advance(event, state, narration)
            captions.append(ack["caption"])
        await presenter.close()
    async with loopback(peer) as (_, bridge):
        presenter.bridge = bridge
        state = entries[middle - 1][1]
        assert (await bridge.request("inspect"))["version"] == state.version
        await presenter.recover(state, "断线重连")
        duplicate = await presenter.duplicate()
        assert duplicate["duplicate"] and duplicate["version"] == state.version
        for event, state, narration in entries[middle:]:
            ack = await presenter.advance(event, state, narration)
            captions.append(ack["caption"])
        final = await bridge.request("inspect")
        await presenter.close()
    assert final["scene_protocol"] == 2 and final["version"] == entries[-1][1].version
    assert all(any(word in caption for caption in captions) for word in ("先行动", "劣势方", "初始目标点", "主目标得分"))
    return {"protocol": final["scene_protocol"], "events": len(captions), "final_version": final["version"],
            "reconnected": True, "duplicate": duplicate["duplicate"], "chinese_captions": sorted(set(
                caption for caption in captions if any(word in caption for word in ("先行动", "劣势方", "目标点归属", "主目标", "完成", "射程 +6"))
            ))}


def count_stalwart(entries):
    applications = 0
    for (_, before, _), (event, _, _) in zip(entries, entries[1:]):
        if not isinstance(event.effect, ObjectivesResolved):
            continue
        pack = before.ability_pack
        baseline_pack = pack.model_copy(update={"season_abilities": tuple(
            ability for ability in pack.season_abilities if ability.id != season_v10.STALWART)})
        baseline = season_v10.contests(before.model_copy(update={"ability_pack": baseline_pack}))
        applications += sum(current.control != plain.control
                            for current, plain in zip(event.effect.objectives, baseline, strict=True))
    return applications


async def run_map(output, key, pack, seed):
    plan, board = season_v10.preset(key)
    tactics = season_v10.select_cards(plan.season, ("midline", "charge-and-claim"), ("wings", "defence"))
    initial = load_battle(plan, red_roster=ROSTERS[0], blue_roster=ROSTERS[1], rules_revision=10,
                          season_board=board, tactics=tactics).model_copy(update={"ability_pack": pack})
    path = output / "replay.jsonl"
    final, _ = await run_match(path, {side: SeasonScript() for side in ("red", "blue")}, seed, initial=initial)
    entries = tuple(presentation_timeline(path))
    assert restore(path) == final and (final.battle_round, final.turn, final.phase) == (5, 10, "complete")
    events = Counter(event.effect.kind for event, _, _ in entries if event)
    assert events["priority_decided"] == 5 and events["underdog_determined"] == 5
    assert events["objectives_resolved"] == 11 and events["primary_scored"] == 10 and events["snipers_activated"]
    render(final, output / "final.png")
    report = {"battleplan": key, "name": plan.season.name, "seed": seed, "revision": 10, "rounds": final.battle_round,
              "turns": final.turn, "deepseek_calls": 0, "vp": final.vp.model_dump(), "primary_vp": final.primary_vp.model_dump(),
              "tactic_vp": final.tactic_vp.model_dump(), "tactics": [row.model_dump() for row in final.tactics],
              "initial_models": sum(len(unit.models) for unit in initial.units), "stalwart_applications": count_stalwart(entries),
              "events": dict(events), "replay_restored": True, "tts": await verify_tts(entries)}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


async def run(output, seed):
    paths = [output / key / "replay.jsonl" for key in season_v10.MAP_IDS]
    if any(path.exists() for path in paths):
        raise ValueError("choose a fresh output directory for the acceptance runs")
    pack = await compile_exports(*ROSTERS, version="phase5b-local")
    assert len(pack.season_abilities) == 2 and len(pack.native_rules) == 6
    results = [await run_map(output / key, key, pack, seed) for key in season_v10.MAP_IDS]
    assert sum(report["stalwart_applications"] for report in results) > 0
    (output / "ability-pack.json").write_text(pack.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (output / "report.json").write_text(json.dumps({"maps": results, "deepseek_calls": 0},
                                                  ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for report in results:
        print(f'{report["name"]}：{report["rounds"]} 轮 · {report["vp"]} · TCP {report["tts"]["events"]} 事件', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("output/phase5b/acceptance"))
    parser.add_argument("--seed", type=int, default=12)
    args = parser.parse_args()
    asyncio.run(run(args.output, args.seed))


if __name__ == "__main__":
    main()
