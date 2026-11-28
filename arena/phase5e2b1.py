"""Reproduce the offline Aqshy five-round acceptance match."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from time import monotonic

from . import aqshy, season_v10
from .live import Proposal, run_match
from .model import (
    AqshianObjective, AqshianTerrain, BattleplanSpec, BattleState, BeginCharge, DeploymentZone, EndPhase,
    FinishCharge, Move, ModelWeapon, PileIn, Territory, Weapon,
)
from .phase5a import unit
from .replay import restore, timeline


def fixture():
    lands = (season_v10.rectangle(0., 0., 60., 19.), season_v10.rectangle(0., 25., 60., 19.))
    terrain = tuple(AqshianTerrain(id=f"T{index + 1}", size="small" if index % 2 == 0 else "medium",
                                   place_of_power=index in (0, 4), cover=True, obscuring=index in (2, 6),
                                   kind="unstable", height=1.5,
                                   vertices=season_v10.rectangle(x - 1.5, y - 1., 3., 2.))
                    for index, (x, y) in enumerate((x, y) for y in (10., 34.) for x in (7., 20., 40., 53.)))
    points = tuple(AqshianObjective(id=f"O{index + 1}", center=center, objective_type=key)
                   for index, (center, key) in enumerate(zip(
        ((30., 5.), (15., 22.), (30., 22.), (45., 22.), (30., 39.)),
        ("sun_seekers", "golden_lions", "heldenhain", "golden_lions", "sun_seekers"), strict=True)))
    spec = BattleplanSpec(id="aqshy-season-smoke", terrain=terrain, objectives=points, territories=tuple(
        Territory(side=side, vertices=land) for side, land in zip(("red", "blue"), lands, strict=True)),
        deployment_zones=tuple(DeploymentZone(side=side, vertices=land)
                               for side, land in zip(("red", "blue"), lands, strict=True)))
    pack = aqshy.compile_pack(spec, "red")
    squads = tuple(unit(f"{side}-{index}", side, (x, y), health=1,
                        extra=tuple((x + n * 1.05, y) for n in range(1, 5)))
                   for side, rows in (("red", (3., 5.)), ("blue", (38., 41.)))
                   for index, (x, y) in enumerate((x, y) for y in rows for x in (3., 13., 23., 35., 48.)))
    blade = ModelWeapon(name="Smoke-test blade", mode="melee", traits=("Crit (Mortal)",),
                        weapon=Weapon(range=3, attacks=1, hit=4, wound=4, damage=1))
    specialists = (unit("red-hero", "red", (7., 12.), health=18, keywords=("HERO", "WIZARD (1)")),
                   unit("blue-hero", "blue", (7., 32.), health=18, keywords=("HERO",)),
                   unit("red-blade", "red", (28., 18.3), health=60, weapons=(blade,), ward=5),
                   unit("blue-blade", "blue", (28., 25.5), health=60, weapons=(blade,)),
                   unit("blue-wing", "blue", (30.1, 25.5), health=60))
    return BattleState(board=aqshy.board_for(spec), battleplan=aqshy.settings(pack), units=(*squads, *specialists),
                       rules_revision=13)


class SmokePlayer:
    async def choose(self, decision, feedback):
        if feedback:
            raise RuntimeError(feedback)
        state = decision.state
        assert isinstance(state, BattleState)
        side = decision.side

        def direct(cls, **params):
            return Proposal(cls(id=f"smoke-{state.version + 1}", side=side,
                                state_version=state.version, window_id=state.window_id, **params))

        if state.decision_kind == "move":
            hero = state.get_unit("red-hero")
            if side == "red" and state.turn == 1 and hero.id not in state.acted_units:
                return direct(Move, unit_id=hero.id, destination=(10.5, 15.))
            return direct(EndPhase)
        if state.decision_kind == "charge":
            if side == "red" and state.turn == 1 and "red-blade" not in state.acted_units:
                return direct(BeginCharge, unit_id="red-blade")
            return direct(EndPhase)
        if state.decision_kind == "charge_place":
            if state.charge.unit_id == "red-blade" and sum(state.charge.rolls) >= 6:
                return direct(FinishCharge, destination=(28., 24.1))
            return direct(FinishCharge)
        if state.decision_kind == "pile_in":
            return direct(PileIn)

        # run_match already generated options for the other windows.
        choices = tuple(row.command for row in decision.actions)
        for kind, rule in (
            ("choose_place_of_power", lambda cmd: cmd.choice == "ignite_fury"),
            ("eruption_of_fury", lambda cmd: cmd.spend == min(3, state.rage_dice.for_side(side))),
            ("fight_through_the_pain", lambda cmd: cmd.spend == 1),
            ("react", lambda cmd: cmd.choice == "pass"),
            ("end_phase", lambda cmd: state.decision_kind in {"charge_opponent", "move_opponent"}),
        ):
            if selected := next((cmd for cmd in choices if cmd.kind == kind and rule(cmd)), None):
                return Proposal(selected)
        return Proposal(choices[0])


def acceptance(output, seed, golden=None):
    initial = fixture()
    output.mkdir(parents=True, exist_ok=True)
    path = output / "replay.jsonl"
    start = monotonic()
    final, match_time = asyncio.run(run_match(path, {"red": SmokePlayer(), "blue": SmokePlayer()}, seed, initial=initial))
    if restore(path) != final:
        raise ValueError("Aqshy replay did not restore the complete final state")
    events = Counter()
    lost = set()
    previous = initial
    for event, state in timeline(path):
        if event:
            events[event.effect.kind] += 1
            after = {row.terrain_id: row.owner for row in state.terrain_control}
            for row in previous.terrain_control:
                if row.owner and not after.get(row.terrain_id):
                    lost.add(row.terrain_id)
        previous = state
    required = {"raising_the_heat", "simmering_rage", "place_of_power_rolled", "pain_resolved",
                "eruption_started", "eruption_rolled", "terrain_control_resolved"}
    if not required <= events.keys() or not lost or final.turn != 10:
        raise ValueError(f"acceptance did not exercise all specified rules: missing {required - events.keys()}, lost {lost}")
    report = {"rules_revision": final.rules_revision, "rounds": final.battle_round, "turns": final.turn,
              "models": sum(len(item.models) for item in initial.units), "events": final.version,
              "seed": seed, "match_seconds": round(match_time, 3), "validation_seconds": round(monotonic() - start, 3),
              "event_counts": dict(sorted(events.items())), "terrain_control_lost": sorted(lost),
              "replay_matches_every_field": True, "config_sha256": season_v10.config_digest(initial)}
    (output / "battlepack.json").write_text(initial.battleplan.battlepack.model_dump_json(indent=2) + "\n")
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    if golden is not None:
        with golden.open("xb") as stream:
            stream.write(path.read_bytes())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("output/phase5e2b1/acceptance"))
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--golden", type=Path)
    args = parser.parse_args()
    print(json.dumps(acceptance(args.output, args.seed, args.golden), indent=2))
