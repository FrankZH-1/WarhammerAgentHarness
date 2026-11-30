"""Run original Phase 4 positions and paired v13 games with local players only."""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from math import ceil
from pathlib import Path
from platform import machine, python_version, system
from random import Random
from tempfile import mkdtemp
from unittest.mock import patch

from .. import match_cli
from ..engine import Engine
from ..live import choose_actions, play_window
from ..phase4_puzzles import positions
from ..replay import restore
from .accept_b2a import FIXTURES, MAPS
from .player import BrainPlayer, summarize
from .probe import ROOT


def puzzles():
    async def run():
        rows = []
        for case in positions():
            engine = Engine(case.state, Random(1729), lambda _: None)
            decision = choose_actions(engine)
            player = BrainPlayer(decision.side)
            commit = await play_window(engine, decision, player)
            action = commit.command
            rows.append({
                "name": case.name, "rules_revision": case.state.rules_revision, "window": case.state.decision_kind,
                "action": action.model_dump(mode="json", exclude={"id"}),
                "effects": [row.effect.model_dump(mode="json") for row in commit.events],
                "score": int(case.score(action, case.state, engine.state)),
                "brain_metrics": summarize((player,)),
            })
        return rows
    return asyncio.run(run())


def game(task):
    opponent, map_id, search_side, output = task
    baseline_side = "blue" if search_side == "red" else "red"
    illegal = []

    class AuditedEngine(Engine):
        def submit(self, command, **kwargs):
            try:
                return super().submit(command, **kwargs)
            except ValueError as error:
                illegal.append({"window": self.state.window_id, "side": command.side, "reason": str(error)})
                raise RuntimeError("Live engine rejected a command") from error

    class PairedBrain(BrainPlayer):
        def __init__(self, side, **kwargs):
            super().__init__(side, search=side == search_side, **kwargs)

    parser = argparse.ArgumentParser()
    match_cli.configure(parser)
    args = parser.parse_args([
        "--rules", "13", "--battlepack", "aqshy-2026-27", "--battleplan-id", map_id,
        "--red-roster", str(FIXTURES / "stormcast-380.json"), "--blue-roster", str(FIXTURES / "skaven-380.json"),
        f"--{search_side}", "brain", f"--{baseline_side}", "brain" if opponent == "b2a" else "script",
        "--seed", "12", "--output", str(output),
    ])
    row = {"opponent": opponent, "map": map_id, "brain_side": search_side, "seed": 12,
           "illegal_submissions_both_sides": illegal}
    try:
        with (patch("arena.live.Engine", AuditedEngine), patch("arena.match_cli.BrainPlayer", PairedBrain),
              patch("arena.match_cli.read_api_key", side_effect=AssertionError("API disabled"))):
            final = asyncio.run(match_cli.match(args))
        journal = output / "replay.jsonl"
        metrics = json.loads((output / "metrics.json").read_text())
        row.update(
            red_vp=final.vp.red, blue_vp=final.vp.blue, winner=final.glorious_victory.winner,
            net_vp=final.vp.for_side(search_side) - final.vp.for_side(baseline_side),
            rounds=final.battle_round, turns=final.turn, finished=final.phase == "complete",
            event_count=final.version, restored_exactly=restore(journal) == final,
            journal=str(journal.relative_to(ROOT)) if journal.is_relative_to(ROOT) else str(journal),
            wall_seconds=metrics["summary"]["wall_seconds"], judge_calls=metrics["summary"]["judge_calls"],
            match_model_calls=metrics["summary"]["model_calls"], brain_metrics=metrics["brain_metrics"],
        )
    except Exception as error:
        # Keep failed games in the denominator alongside their audit evidence.
        row["error"] = f"{type(error).__name__}: {error}"
    return row


def suite(rows):
    completed = [row for row in rows if "error" not in row]
    outcomes = Counter("draw" if row["winner"] is None else "win" if row["winner"] == row["brain_side"] else "loss"
                       for row in completed)
    passed = (len(completed) == len(rows) == 6 and all(
        row["finished"] and row["rounds"] == 5 and row["turns"] == 10 and row["restored_exactly"]
        and not row["illegal_submissions_both_sides"] and not row["judge_calls"] and not row["match_model_calls"]
        and not any(row["brain_metrics"][key] for key in ("fallbacks", "illegal_submissions", "model_calls"))
        for row in completed))
    diagnostics = Counter()
    by_window = {}
    windows = [window for row in completed for window in row["brain_metrics"]["windows"]
               if window["search_ms"] is not None]
    for window in windows:
        diagnostics.update(window["search_diagnostics"])
        row = by_window.setdefault(window["decision_kind"], Counter())
        row.update(window["search_diagnostics"])
        row["windows"] += 1
        row["truncations"] += window["budget_truncations"]
        row["nodes"] += window["nodes_expanded"]
    ms = sorted(window["search_ms"] for window in windows)
    return {
        "passed": passed, "outcomes": dict(outcomes), "failed_games": len(rows) - len(completed),
        "illegal_submissions": sum(len(row["illegal_submissions_both_sides"]) for row in rows),
        "fallbacks": sum(row["brain_metrics"]["fallbacks"] for row in completed),
        "model_calls": sum(row["match_model_calls"] for row in completed),
        "win_rate": outcomes["win"] / len(completed) if completed else None,
        "net_vp_mean": sum(row["net_vp"] for row in completed) / len(completed) if completed else None,
        "pairs": {map_id: {row["brain_side"]: row["net_vp"] for row in completed if row["map"] == map_id}
                  for map_id in MAPS},
        "search_ms": {"total": sum(ms), "p95": ms[ceil(.95 * len(ms)) - 1] if ms else None, "samples": len(ms)},
        "budget_truncations": sum(window["budget_truncations"] for window in windows),
        "nodes_expanded": sum(window["nodes_expanded"] for window in windows),
        "max_depth_reached": max((window["max_depth_reached"] for window in windows), default=0),
        "search_diagnostics": dict(diagnostics),
        "search_by_window": {key: dict(value) for key, value in sorted(by_window.items())}, "games": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "output/brain_b2b")
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=3)
    args = parser.parse_args()
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    puzzles_report = puzzles()
    score = sum(row["score"] for row in puzzles_report)
    print(f"Phase 4 v8: {score}/{len(puzzles_report)}", flush=True)
    run = Path(mkdtemp(prefix="run-", dir=root))
    tasks = [(opponent, map_id, side, run / opponent / map_id / side)
             for opponent in ("script", "b2a") for map_id in MAPS for side in ("red", "blue")]
    results = {}
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(game, task): task for task in tasks}
        for finished in as_completed(futures):
            task = futures[finished]
            results[task] = row = finished.result()
            print(f"B2b vs {task[0]} | {task[1]} | {task[2]} | {row.get('error') or row['net_vp']}", flush=True)
    suites = {name: suite([results[task] for task in tasks if task[0] == name]) for name in ("script", "b2a")}
    passed = score >= 7 and len(puzzles_report) == 8 and all(row["passed"] for row in suites.values())
    path = root / "report.json"
    host = {"system": system(), "machine": machine(), "python": python_version(), "jobs": args.jobs}
    path.write_text(json.dumps({"passed": passed, "host": host, "puzzle_score": score, "puzzles": puzzles_report, **suites},
                               indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(f"{'PASS' if passed else 'FAIL'} {path}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
