"""Run the offline B2a acceptance matrix through the actual match adapter."""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from math import ceil, dist
from pathlib import Path
import json
from random import Random
from time import perf_counter_ns
from unittest.mock import patch

from .. import match_cli
from ..battle import decision_side
from ..engine import Engine
from ..live import Decision, choose_actions
from .compiler import WINDOW_ACTIONS
from ..replay import restore
from .candidates import MoveSample, propose_moves, sample_moves
from .probe import OFFICIAL, ROOT, move_window, recorded_action

MAPS = ("into_the_fire", "bloodstained_coasts", "avalanche_of_ash")
FIXTURES = ROOT / "arena/fixtures/new_recruit"


def multimodel_report():
    rows = []
    for side, count, name in (("red", 5, "Liberators"), ("red", 3, "Palladors"), ("blue", 20, "Clanrats")):
        opening = move_window(OFFICIAL, side)
        unit_id = next(unit.id for unit in opening.units if unit.side == side and len(unit.models) == count)
        state, commit = recorded_action(OFFICIAL, lambda row: (
            row["command"]["kind"] == "move" and row["command"]["unit_id"] == unit_id))
        unit = state.get_unit(unit_id)
        assert len(unit.living_models) == count
        decision = Decision(state, decision_side(state), (), (unit.id,))
        witness = commit.command
        samples = (MoveSample("historical_witness", witness.destination, witness.waypoints, witness.formation),
                   *sample_moves(decision, unit.id, limit=7))
        attempts = propose_moves(decision, unit.id, samples, seconds=2.)
        rows_for_unit = []
        for attempt in attempts:
            accepted, centroid = None, None
            if attempt.command is not None:
                branch = Engine(state, Random(12), lambda _: None)
                commit = branch.submit(attempt.command)
                moved = next(event.effect for event in commit.events if event.effect.kind == "moved")
                assert len(moved.model_positions) == count
                centroid = tuple(sum(row.position[i] for row in moved.model_positions) / count for i in range(2))
                assert centroid == attempt.landing
                accepted = True
            rows_for_unit.append({"kind": attempt.sample.kind, "status": attempt.status, "anchor": attempt.sample.anchor,
                                  "landing": centroid, "actual_offset_inches": dist(attempt.sample.anchor, centroid)
                                  if centroid is not None else None, "accepted": accepted, "reasons": attempt.reasons})
        offsets = [row["actual_offset_inches"] for row in rows_for_unit if row["accepted"]]
        rows.append({"unit": name, "id": unit.id, "models": count, "window": state.window_id,
                     "oval_models": sum(m.base.length_mm != m.base.width_mm for m in unit.living_models),
                     "counts": dict(Counter(row["status"] for row in rows_for_unit)), "accepted": len(offsets),
                     "emitted": sum(row["accepted"] is not None for row in rows_for_unit),
                     "sample_count": len(samples), "actual_offset_mean_inches": sum(offsets) / len(offsets) if offsets else None,
                     "actual_offset_max_inches": max(offsets, default=None), "attempts": rows_for_unit})
    return rows


def _game(task):
    map_id, side, seed, output = task
    illegal = []
    menu_ms = []

    def audited_menu(engine):
        start = perf_counter_ns()
        decision = choose_actions(engine)
        if decision.side == side:
            menu_ms.append((perf_counter_ns() - start) / 1e6)
        return decision

    class AuditedEngine(Engine):
        def submit(self, command, **kwargs):
            try:
                return super().submit(command, **kwargs)
            except ValueError as exc:
                illegal.append({"window": self.state.window_id, "side": command.side, "reason": str(exc)})
                # Never let ScriptPlayer loop on a rejected first action.
                raise RuntimeError(f"live submission rejected: {map_id}/{side}: {exc}") from exc

    parser = argparse.ArgumentParser()
    match_cli.configure(parser)
    args = parser.parse_args([
        "--rules", "13", "--battlepack", "aqshy-2026-27", "--battleplan-id", map_id,
        "--red-roster", str(FIXTURES / "stormcast-380.json"), "--blue-roster", str(FIXTURES / "skaven-380.json"),
        f"--{side}", "brain", "--brain-profile", "pure-search", "--seed", str(seed), "--output", str(output),
    ])
    # Keep the same engine class in speculative branches. Instrument only
    # arena.live.Engine, so real submissions from both players are counted.
    with (patch("arena.live.Engine", AuditedEngine), patch("arena.live.choose_actions", audited_menu),
          patch("arena.match_cli.read_api_key", side_effect=AssertionError("offline"))):
        final = asyncio.run(match_cli.match(args))
    journal = output / "replay.jsonl"
    restored = restore(journal)
    metrics = json.loads((output / "metrics.json").read_text())
    outcome = final.glorious_victory
    return {"map": map_id, "brain_side": side, "seed": seed, "red_vp": final.vp.red, "blue_vp": final.vp.blue,
            "net_vp": final.vp.for_side(side) - final.vp.for_side("red" if side == "blue" else "blue"),
            "winner": outcome.winner, "result": outcome.result, "rounds": final.battle_round, "turns": final.turn,
            "finished": final.phase == "complete", "event_count": final.version, "restored_exactly": restored == final,
            "illegal_submissions_both_sides": illegal, "journal": str(journal.relative_to(ROOT)) if journal.is_relative_to(ROOT) else str(journal),
            "wall_seconds": metrics["summary"]["wall_seconds"],
            "brain_menu_ms": {"sample_count": len(menu_ms), "total": sum(menu_ms),
                              "p95": sorted(menu_ms)[ceil(.95 * len(menu_ms))-1] if menu_ms else None},
            "judge_calls": metrics["summary"]["judge_calls"],
            "match_model_calls": metrics["summary"]["model_calls"], "brain_metrics": metrics["brain_metrics"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "output/brain_b2a")
    parser.add_argument("--seed", type=int, default=12)
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=3)
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    tasks = [(map_id, side, args.seed, args.root / map_id / side) for map_id in MAPS for side in ("red", "blue")]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        games = list(pool.map(_game, tasks))
    multimodel = multimodel_report()
    outcomes = Counter("draw" if row["winner"] is None else "win" if row["winner"] == row["brain_side"] else "loss"
                       for row in games)
    passed = (all(row["finished"] and row["rounds"] == 5 and row["turns"] == 10 and row["restored_exactly"]
                  and not row["illegal_submissions_both_sides"] and not row["judge_calls"] and not row["match_model_calls"]
                  and not any(row["brain_metrics"][key] for key in ("fallbacks", "illegal_submissions", "model_calls"))
                  for row in games)
              and all(row["accepted"] == row["emitted"] > 0 for row in multimodel))
    observed = sorted({kind for game in games for kind in game["brain_metrics"]["by_decision_kind"]})
    report = {"passed": passed, "games": games, "multimodel": multimodel, "outcomes": dict(outcomes),
              "windows_observed": observed, "windows_not_observed": sorted(WINDOW_ACTIONS.keys() - set(observed)),
              "win_rate": outcomes["win"] / len(games), "net_vp_mean": sum(row["net_vp"] for row in games) / len(games),
              "pairs": {map_id: {row["brain_side"]: row["net_vp"] for row in games if row["map"] == map_id}
                        for map_id in MAPS}}
    path = args.root / "report.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(f"{'PASS' if passed else 'FAIL'}: {path}")
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
