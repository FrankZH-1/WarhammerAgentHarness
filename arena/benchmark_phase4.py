"""Reproducible Phase 4 benchmarks. Network calls require an explicit mode."""
import argparse
import asyncio
import json
from math import ceil
from pathlib import Path
from random import Random
from time import monotonic
from uuid import uuid4

from .attack_v8 import behind
from .agent import DEFAULT_MODEL, DeepSeekPlayer, ModelServiceError, read_api_key
from .demo import DEFAULT_SEED, load_battle
from .engine import Engine
from .live import Action, Decision, choose_actions, play_window, run_match
from .match_cli import summarize
from .model import AbilityPack, BaseSize, Battleplan, EndPhase, Obstacle
from .move_preview import preview
from .render import render
from .replay import presentation_timeline
from .scale_3c3 import tabletop
from .squadplay import update_models
from .tactics import Tactics, control
from .tool_agent import ApiBudget, BudgetExhausted, ToolAgentPlayer, build_prompt

FIXTURES = Path(__file__).with_name("fixtures") / "new_recruit"
PACK = Path("output/batch2-v8/ability-pack.json")
ARCHIVE = Path("output/phase3c3/deepseek-v8-live/replay.jsonl")


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def opening():
    state = load_battle(Battleplan(), Path("arena/fixtures/battle-table.json"),
                        red_roster=FIXTURES / "stormcast-380.json", blue_roster=FIXTURES / "skaven-380.json")
    pack = AbilityPack.model_validate_json(PACK.read_bytes())
    assert pack.source_hashes == tuple(source.source_sha256 for source in state.roster_sources)
    return state.model_copy(update={"rules_revision": 8, "ability_pack": pack})


def tactical_rows(player):
    return getattr(player, "tool_rows", ()), getattr(player, "window_rows", ())


def reports(players, wall):
    sides = {}
    for side, player in players.items():
        tools, windows = tactical_rows(player)
        sides[side] = {"summary": summarize(player.calls, wall, tools=tools, windows=windows),
                       "calls": player.calls, "tools": tools, "windows": windows,
                       "mode": "tool-ai" if isinstance(player, ToolAgentPlayer) else "ai"}
    rows = [row for value in sides.values() for row in value["calls"]]
    tools = [row for value in sides.values() for row in value["tools"]]
    windows = [row for value in sides.values() for row in value["windows"]]
    return {"summary": summarize(rows, wall, tools=tools, windows=windows), "calls": rows, "tools": tools,
            "windows": windows, "sides": sides}


def cp_efficiency(path):
    counts = {side: {"spent": 0, "observable_effect": 0} for side in ("red", "blue")}
    transcript = list(presentation_timeline(path))
    for index, (event, state, _) in enumerate(transcript):
        effect = event.effect if event else None
        if not effect or effect.kind != "command_spent":
            continue
        counts[effect.side]["spent"] += effect.cost
        later = [(row.effect, view) for row, view, _ in transcript[index+1:] if row]
        useful = False
        if effect.order == "rally":
            spend = next((item for item, _ in later if item.kind == "rally_spent" and item.unit_id == effect.unit_id), None)
            useful = bool(spend and (spend.healed or spend.model_ids))
        elif effect.order == "redeploy":
            for item, view in later:
                if item.kind == "maneuver_finished":
                    useful = (view.get_unit(effect.unit_id).position != state.get_unit(effect.unit_id).position
                              and control(view) != control(state))
                    break
        elif effect.order in {"all_out_attack", "all_out_defence"} and state.pending:
            attacker, target = state.pending.attacker_id, state.pending.target_id
            # At CommandSpent the phase ledger has already changed. Remove just
            # that spend so its marginal effect can be evaluated.
            prior = state.model_copy(update={"phase_commands": tuple(row for row in state.phase_commands if row != effect),
                                            "cp": state.cp.change(effect.side, 1)})
            result = Tactics(Decision(prior, effect.side, ())).simulate_combat(attacker, target)
            delta = result["commands"][effect.order]["damage_delta"]
            useful = delta is not None and abs(delta) > 1e-9
        counts[effect.side]["observable_effect"] += int(useful)
    for row in counts.values():
        row["rate"] = row["observable_effect"] / row["spent"] if row["spent"] else None
    return counts


async def mirror(output, key, budget, tool_side, rounds=2):
    path = output / f"mirror-{tool_side}-tool"
    path.mkdir(exist_ok=True)
    initial = opening()
    players = {side: ToolAgentPlayer(key, budget=budget, system=build_prompt(initial), call_limit=450, rounds=rounds)
               if side == tool_side else DeepSeekPlayer(key, vision=True, space_vision_only=True, budget=budget, call_limit=450)
               for side in ("red", "blue")}
    wall = None
    error = None
    state = None
    try:
        state, wall = await run_match(path / "replay.jsonl", players, DEFAULT_SEED, initial=initial)
        render(state, path / "final.png")
    except (BudgetExhausted, ModelServiceError, ValueError) as exc:
        error = str(exc)
    report = reports(players, wall)
    report.update(status="complete" if state is not None else "stopped", error=error,
                  vp=state.vp.model_dump() if state else None, seed=DEFAULT_SEED, model=DEFAULT_MODEL, max_tool_rounds=rounds)
    if state is not None:
        report["cp_efficiency"] = cp_efficiency(path / "replay.jsonl")
    save(path / "metrics.json", report)
    print(path.name, report["status"], report["vp"], flush=True)
    return {name: report[name] for name in ("status","error","vp","summary","cp_efficiency","seed","model","max_tool_rounds") if name in report} | {
        "sides": {side: {"mode": entry["mode"], **entry["summary"]} for side, entry in report["sides"].items()}}


async def mirrors(output, key):
    budget = ApiBudget(450, 1.20)
    results = await asyncio.gather(*(mirror(output, key, budget, side) for side in ("red", "blue")))
    save(output / "mirror-summary.json", {"matches": list(results), "requests": budget.attempts,
                                         "peak_usd_with_reservations": budget.reserved})


def synthetic_decision(state, unit_id):
    cmd = EndPhase(id=uuid4().hex, state_version=state.version, window_id=state.window_id, side=state.active_side)
    return Decision(state, state.active_side, (Action("End phase", cmd),), (unit_id,))


def latencies():
    result = {}
    for count in (33, 60, 120):
        if count == 33:
            state = opening()
            hero, _, cavalry, _, clanrats, _ = state.units
        else:
            state = tabletop(count)
            hero, cavalry = state.units[:2]
            clanrats = next(unit for unit in opening().units if unit.name == "Clanrats")
            dx, dy = 49 - clanrats.position[0], 20 - clanrats.position[1]
            clanrats = update_models(clanrats, tuple(model.model_copy(update={
                "position": (model.position[0]+dx, model.position[1]+dy)}) for model in clanrats.models))
            half = len(state.units) // 2
            state = state.model_copy(update={"units": (*state.units[:half-2], *state.units[half:-2], clanrats)})
        from .geometry import validate_setup
        validate_setup(state)
        assert sum(len(unit.models) for unit in state.units) == count
        fixtures = (
            ("ordinary", hero, ((hero.position[0], hero.position[1]+2), (hero.position[0], hero.position[1]+8))),
            ("ellipse", cavalry, ((cavalry.position[0]+1, cavalry.position[1]+1), (cavalry.position[0], cavalry.position[1]+3))),
            ("clanrats", clanrats, ((clanrats.position[0], clanrats.position[1]+1), (clanrats.position[0], clanrats.position[1]+2))),
        )
        summary = {}
        for label, unit, points in fixtures:
            available = state.model_copy(update={"phase": "move", "active_side": unit.side})
            decision = synthetic_decision(available, unit.id)
            for full in (False, True):
                samples, statuses, partial = [], {}, 0
                for n in range(8):
                    start = monotonic()
                    args = {"unit_id": unit.id, "destination": points[n % 2], "formation": "keep"}
                    item = Tactics(decision).validate_and_repair_move(**args) if full else preview(decision, **args)[0]
                    samples.append((monotonic()-start)*1000)
                    statuses[item["status"]] = statuses.get(item["status"], 0) + 1
                    partial += int(item.get("tactics", {}).get("analysis_complete") is False)
                summary[label + ("_with_tactics" if full else "")] = {"p95_ms": round(sorted(samples)[ceil(.95*len(samples))-1],2),
                            "max_ms": round(max(samples),2), "statuses": statuses, "samples": len(samples),
                            "partial_tactical_reports": partial if full else None}
        # The oval must pivot before entering the 1.6-inch-wide passage.
        actor = hero.models[0].model_copy(update={"base": BaseSize(length_mm=90, width_mm=35),
                                                 "position": (6., 41.), "angle_degrees": 90.})
        narrow = update_models(hero.model_copy(update={"move": 14.}), (actor,))
        remaining = tuple(unit for unit in state.units if unit.id != hero.id)
        if len(hero.models) > 1:
            marker = update_models(hero.model_copy(update={"id": hero.id + "-reserve"}), hero.models[1:])
            remaining = (*remaining, marker)
        walls = tuple(Obstacle(name=f"narrow-{i}", vertices=((10,y),(16,y),(16,z),(10,z)))
                      for i, (y,z) in enumerate(((38.2, 40.2), (41.8,43.8))))
        narrow_state = state.model_copy(update={"units": (narrow, *remaining),
                                               "board": state.board.model_copy(update={
                                                   "obstacles": (*state.board.obstacles, *walls)}),
                                               "phase": "move", "active_side": narrow.side})
        decision = synthetic_decision(narrow_state, narrow.id)
        samples, statuses = [], {}
        for _ in range(8):
            start = monotonic()
            item = Tactics(decision).validate_and_repair_move(unit_id=narrow.id, destination=(13., 41.))
            samples.append((monotonic()-start)*1000)
            statuses[item["status"]] = statuses.get(item["status"], 0) + 1
        summary["ellipse_narrow_with_tactics"] = {"p95_ms": round(max(samples),2), "max_ms": round(max(samples),2),
                                                   "statuses": statuses, "samples": len(samples)}
        decision = synthetic_decision(state.model_copy(update={"phase": "move"}), hero.id)
        samples = []
        for _ in range(8):
            behind.cache_clear()
            start = monotonic()
            Tactics(decision).assess_threat_map()
            samples.append((monotonic() - start) * 1000)
        summary["threat_map"] = {"p95_ms": round(max(samples), 2), "samples": len(samples)}
        result[count] = summary
    from .phase4_puzzles import positions
    case = positions()[2]
    decision = synthetic_decision(case.state, case.state.units[1].id)
    tools = Tactics(decision)
    report = {}
    for label, proposal in (
        ("original", None),
        ("partial_cover_proposal", tools.validate_and_repair_move(
            unit_id=decision.movable[0], destination=(31., 22.), waypoints=((33.,22.),),
            formation="compact")["proposal_id"]),
    ):
        samples = []
        for _ in range(8):
            behind.cache_clear()
            start = monotonic()
            tools.assess_threat_map(tuple(unit.id for unit in case.state.units), proposal)
            samples.append((monotonic() - start) * 1000)
        report[label] = {"p95_ms": round(max(samples), 2), "samples": len(samples)}
    result["jezzails_threat_map"] = report
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("latency", "mirrors", "puzzles"))
    parser.add_argument("--output", type=Path, default=Path("output/phase4"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.mode == "latency":
        save(args.output / "latency.json", latencies())
    elif args.mode == "mirrors":
        asyncio.run(mirrors(args.output, read_api_key()))
    else:
        from .phase4_puzzles import puzzles
        asyncio.run(puzzles(args.output, read_api_key()))


if __name__ == "__main__":
    main()
