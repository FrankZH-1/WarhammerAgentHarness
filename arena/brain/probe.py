"""Execute fixed B1 acceptance scenarios without models, TTS, or network."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import ceil, dist
from pathlib import Path
import platform
from random import Random
from statistics import mean, median
from time import perf_counter_ns

import pydantic
import shapely

from .. import aqshy, aqshy_registry, primitives_v12, season_v10, terrain_v12
from ..battle import decision_side
from ..engine import Engine, apply_event
from ..geometry import board_polygons
from ..live import Decision
from ..model import (BaseSize, BattleState, BattleTacticCompleted, Board, ConditionalWardRule, Counters, FactionTerrainProfile,
                     ModelWeapon, Modifier, Obstacle, Objective, ObjectiveRemoved, ObjectivesResolved, PendingCharge,
                     PrimaryScored, RecordedEvent, TerrainControlResolved, TerrainRegion, TurnLedger, Weapon, WeaponDelta, WeaponFilter)
from ..phase5a import unit as training_unit
from ..replay import RECORD, presentation_timeline, restore
from ..squadplay import update_models
from .candidates import MoveSample, _route_hints, propose_attack_allocations, propose_moves, sample_moves
from .evaluator import Evaluator, damage_forecast, expected_damage
from .knowledge import MatchKnowledge, ValuationTable, board_topology, topology_overlay

ROOT = Path(__file__).resolve().parents[2]
OFFICIAL = ROOT / "tests/fixtures/matchplay-v13-aqshy-official.jsonl"
ORIGINAL = ROOT / "tests/fixtures/matchplay-v13-base.jsonl"
SPLIT = ROOT / "tests/fixtures/matchplay-v13-random-split.jsonl"
DIAGNOSTICS = {
    105: ROOT / "output/phase5e2b1/acceptance/replay.jsonl",
    153: ROOT / "output/stress_2000pt/m5/run/replay.jsonl",
}


def rosters():
    imported = ROOT / "arena/fixtures/new_recruit"
    return {"red": (imported / "stormcast-380.json").read_bytes(),
            "blue": (imported / "skaven-380.json").read_bytes()}


def recorded_action(path, predicate):
    """Return the state before a persisted commit and the full matching commit."""
    with path.open() as stream:
        next(stream)
        match = next((RECORD.validate_json(line) for line in stream if predicate(json.loads(line))), None)
    if match is None:
        raise ValueError(f"missing fixed action in {path}")
    return next((state, match) for _, state, _ in presentation_timeline(path)
                if state.version == match.command.state_version)


def move_window(path, side=None):
    state, _ = recorded_action(path, lambda row: row["command"]["kind"] == "move" and
                               (side is None or row["command"]["side"] == side))
    return state


def _board():
    return Board(width=60., height=44., objectives=(Objective(id="center", center=(17., 10.),
                                                              marker_diameter_mm=40., contest_range_inches=3.),))


def _state(*units, **changes):
    plan, _ = season_v10.preset()
    return BattleState(board=_board(), units=units, battleplan=plan, phase="move", turn=1,
                       rules_revision=13).model_copy(update=changes)


def _frame(state, unit_id, *, movable=True):
    return Decision(state, decision_side(state), (), (unit_id,) if movable else ())


@dataclass(frozen=True)
class MovementCase:
    name: str
    decision: Decision
    unit_id: str
    samples: tuple[MoveSample, ...]
    expected: str
    seconds: float = 1.


def movement_cases(official=None, original=None):
    if official is None:
        official = move_window(OFFICIAL)
    if original is None:
        original = move_window(ORIGINAL)
    cases = []
    for name, state in (("official_380", official), ("original_v13", original)):
        unit = next(unit for unit in state.units if unit.side == state.active_side and unit.on_field and unit.move)
        decision = _frame(state, unit.id)
        cases.append(MovementCase(name, decision, unit.id, sample_moves(decision, unit.id, limit=9), "covered"))
    walker = training_unit("walker", "red", (10., 10.))
    state = _state(walker)
    cases.append(MovementCase("ordinary", _frame(state, walker.id), walker.id,
                              (MoveSample("direct", (12., 10.)),), "covered"))
    cases.append(MovementCase("repair", _frame(state, walker.id), walker.id,
                              (MoveSample("just_outside_allowance", (16.15, 10.)),), "covered"))
    walls = (Obstacle(name="corner", vertices=((11.5, 9.6), (12.5, 9.6), (12.5, 10.4), (11.5, 10.4))),
             Obstacle(name="upper", vertices=((10., 11.9), (14., 11.9), (14., 12.2), (10., 12.2))),
             Obstacle(name="lower", vertices=((10., 8.), (14., 8.), (14., 8.12), (10., 8.12))))
    narrow = state.model_copy(update={"board": state.board.model_copy(update={"obstacles": walls})})
    detour = _route_hints(walker.position, (14., 10.), board_polygons(narrow.board), .5)
    if not detour:
        raise ValueError("expected a visibility detour in the fixed corridor")
    cases.append(MovementCase("narrow_detour", _frame(narrow, walker.id), walker.id,
                              (MoveSample("topology_detour", (14., 10.), detour),), "covered"))
    mixed = training_unit("mixed", "red", (10., 10.), extra=((11.45, 10.),))
    oval = mixed.models[1].model_copy(update={"base": BaseSize(length_mm=44., width_mm=26.), "angle_degrees": 25.})
    mixed = update_models(mixed, (mixed.models[0], oval))
    cases.append(MovementCase("mixed_oval", _frame(_state(mixed), mixed.id), mixed.id,
                              (MoveSample("keep_formation", (12.725, 11.), formation="keep"),), "covered"))
    grid = tuple((10. + 1.2*x, 10. + 1.2*y) for x in range(5) for y in range(4))
    twenty = training_unit("twenty", "red", grid[0], extra=grid[1:])
    cases.append(MovementCase("20_model_coherency", _frame(_state(twenty), twenty.id), twenty.id,
                              (MoveSample("keep_formation", (13.4, 12.8), formation="keep"),), "covered"))
    lone = walker.model_copy(update={"models": (), "max_health": 5})
    enemy = training_unit("out_of_charge_range", "blue", (45., 30.))
    charge = _state(lone, enemy, phase="charge", charge=PendingCharge(unit_id=lone.id, rolls=(1, 1)))
    cases.append(MovementCase("no_charge_landing", _frame(charge, lone.id), lone.id,
                              (MoveSample("impossible_charge", (10.1, 10.)),), "unsolved"))
    cases.append(MovementCase("deadline", _frame(state, walker.id), walker.id,
                              (MoveSample("budget_exhausted", (10.1, 10.)),), "timeout", 0.))
    return tuple(cases)


def _recheck(state, command):
    branch = Engine(state, Random(12), lambda _: None)
    return branch.submit(command)


def movement_report(cases):
    rows = []
    coverage = Counter()
    for case in cases:
        attempts = propose_moves(case.decision, case.unit_id, case.samples, seconds=case.seconds)
        if len(attempts) != len(case.samples):
            raise ValueError(f"missing candidate audits for {case.name}")
        start = case.decision.state.get_unit(case.unit_id).position
        solved = False
        observed = set()
        for attempt in attempts:
            error = None
            accepted = None
            if attempt.command:
                try:
                    _recheck(case.decision.state, attempt.command)
                except ValueError as exc:
                    error, accepted = str(exc), False
                else:
                    accepted = solved = True
            observed.add(attempt.status)
            rows.append({"case": case.name, "status": attempt.status, "sample": asdict(attempt.sample),
                         "landing": attempt.landing, "offset_inches": attempt.offset_inches,
                         "full_denominator_inches": attempt.offset_inches if accepted else dist(start, attempt.sample.anchor),
                         "command": attempt.command.model_dump(mode="json") if attempt.command else None,
                         "accepted": accepted, "recheck_error": error, "reasons": attempt.reasons})
        if case.expected == "covered":
            coverage["expected_feasible"] += 1
            coverage["covered"] += solved
        elif observed != {case.expected}:
            coverage["boundary_mismatch"] += 1
    successes = [row for row in rows if row["command"]]
    accepted = sum(row["accepted"] for row in successes)
    measured = [row["offset_inches"] for row in successes]
    full = [row["full_denominator_inches"] for row in rows]
    return {"attempts": rows, "counts": dict(Counter(row["status"] for row in rows)), "total_attempts": len(rows),
            "legal_numerator": accepted, "legal_denominator": len(successes), "legality": accepted / len(successes) if successes else 0.,
            "coverage": dict(coverage), "feasible_coverage": coverage["covered"] / coverage["expected_feasible"],
            "accepted_only_mean_inches": mean(measured) if measured else None,
            "accepted_only_max_inches": max(measured, default=None),
            "full_mean_inches": mean(full), "full_max_inches": max(full),
            "failed_offset_policy": "no committed landing: distance from original centre to sampled anchor; actual offset is null"}


def score_gold(path):
    state, commit = recorded_action(path, lambda row: any(
        event["effect"]["kind"] == "battle_tactic_completed" for event in row["events"]))
    projection = Evaluator(ValuationTable.build(state)).evaluate(state, state.active_side).projection
    actual = [e.effect for e in commit.events]
    objectives = next(e.objectives for e in actual if isinstance(e, ObjectivesResolved))
    terrain = next((e.terrain for e in actual if isinstance(e, TerrainControlResolved)), ())
    primary = tuple(sum(e.vp for e in actual if isinstance(e, PrimaryScored) and e.side == side) for side in ("red", "blue"))
    cards = tuple(sum(e.vp for e in actual if isinstance(e, BattleTacticCompleted) and e.side == side) for side in ("red", "blue"))
    differences = [abs(value - wanted) for row, other in zip(projection.objectives, objectives, strict=True)
                   for value, wanted in ((row.control.red, other.control.red), (row.control.blue, other.control.blue))]
    differences += [abs(value - wanted) for row, other in zip(projection.terrain, terrain, strict=True)
                    for value, wanted in ((row.control.red, other.control.red), (row.control.blue, other.control.blue))]
    return {"window": state.window_id, "control_max_abs_error": max(differences, default=0),
            "control_exact": projection.objectives == objectives and projection.terrain == terrain,
            "primary": primary, "tactics": cards,
            "primary_vp_abs_error": sum(abs(a-b) for a, b in zip(projection.primary, primary, strict=True)),
            "card_vp_abs_error": sum(abs(a-b) for a, b in zip(projection.tactics, cards, strict=True))}


def forecast_fixture(*, attacks=1, rules_revision=13):
    gun = ModelWeapon(name="probe rifle", mode="ranged", traits=("Crit (Mortal)",),
                      weapon=Weapon(range=14, attacks=attacks, hit=4, wound=4, damage=1))
    attacker = training_unit("gun", "red", (6., 8.), weapons=(gun,))
    target = training_unit("target", "blue", (12., 8.))
    return _state(attacker, target, phase="shooting", rules_revision=rules_revision)


def damage_gold():
    state = forecast_fixture()
    pmf = damage_forecast(state, "gun", "target", attack_mode="ranged", ability_source="shoot")
    # A 6 deals direct mortal damage. 4 and 5 require a 4+ wound and
    # a failed 6+ save. Exactly one point is possible.
    gold = 1/6 + (2/6) * (3/6) * (5/6)
    ward = primitives_v12.modifier("target", "probe", "blue", "round", ConditionalWardRule(ward=4, damage_kind="mortal"))
    warded = state.model_copy(update={"rule_modifiers": (ward,)})
    ward_pmf = damage_forecast(warded, "gun", "target", attack_mode="ranged", ability_source="shoot")
    ward_gold = (1/6) * (3/6) + (2/6) * (3/6) * (5/6)
    return {"plain": {"expected_damage": expected_damage(pmf), "gold": gold,
                      "absolute_error": abs(expected_damage(pmf) - gold), "mass_error": abs(sum(pmf) - 1)},
            "conditional_mortal_ward": {"expected_damage": expected_damage(ward_pmf), "gold": ward_gold,
                                        "absolute_error": abs(expected_damage(ward_pmf) - ward_gold),
                                        "mass_error": abs(sum(ward_pmf) - 1)}}


def attack_report():
    state, _ = recorded_action(SPLIT, lambda row: row["command"]["kind"] == "declare_attack")
    before, _ = recorded_action(SPLIT, lambda row: row["command"]["kind"] == "begin_attack")
    attacker = state.attack_counts.attacker_id
    v9 = forecast_fixture(attacks=3, rules_revision=9)
    v9 = v9.model_copy(update={"units": (*v9.units, training_unit("second", "blue", (12., 11.)))})
    variants = {}
    for name, snapshot, attacker_id in (("v9_split", v9, "gun"), ("random_begin", before, attacker),
                                        ("locked_split", state, attacker)):
        proposals = propose_attack_allocations(snapshot, attacker_id)
        rows = []
        for candidate in proposals.candidates:
            command = candidate.command
            try:
                _recheck(snapshot, command)
            except ValueError as exc:
                error = str(exc)
            else:
                error = None
            rows.append({"command": command.model_dump(mode="json"), "expected_damage": candidate.expected_damage,
                         "accepted": error is None, "error": error})
        variants[name] = {"candidates": rows, "rejected": proposals.rejected,
                          "offers_split": any(len({entry["target_id"] for entry in row["command"].get("allocations", ())}) > 1
                                              for row in rows)}
    return variants


def cache_cases():
    state = forecast_fixture()
    target = state.get_unit("target")
    base = target.models[0]
    far = update_models(target, (base.model_copy(update={"position": (30., 8.)}),))
    height = update_models(target, (base.model_copy(update={"angle_degrees": 35., "elevation": 2.,
                                                           "base": BaseSize(length_mm=40., width_mm=25.4)}),))
    casualties = update_models(target, (base.model_copy(update={"damage_taken": base.max_health}),))
    buff = Modifier(target_id="gun", stat="hit", delta=1, source="probe", expires_after_turn=state.turn)
    return state, {
        "same_seq_position": state.model_copy(update={"units": (state.units[0], far)}),
        "base_yaw_elevation": state.model_copy(update={"units": (state.units[0], height)}),
        "casualty": state.model_copy(update={"units": (state.units[0], casualties)}),
        "phase": state.model_copy(update={"phase": "score", "turn": 2, "cp": Counters(red=2)}),
        "same_seq_modifier": state.model_copy(update={"modifiers": (buff,)}),
    }


def overlay_cases():
    state = forecast_fixture()
    pack = aqshy_registry.load("avalanche_of_ash", "red")
    official = state.model_copy(update={"board": aqshy.board_for(pack.plan), "battleplan": aqshy.settings(pack),
                                        "phase": "priority", "turn": 0})
    target_id = official.board.objectives[0].id
    # Use the persisted event type and its normal fold path.
    official = official.model_copy(update={"turn_ledger": TurnLedger()})
    removed = apply_event(official, RecordedEvent(seq=official.version+1, effect=ObjectiveRemoved(objective_id=target_id)))
    feature = FactionTerrainProfile(id="probe-terrain", side="blue", name="Probe terrain", kind="synthetic_portal",
                                    footprint=((-1., -1.), (1., -1.), (1., 1.), (-1., 1.)), footprint_source="synthetic",
                                    max_health=2, save=4, keywords=("FACTION TERRAIN",), impassable=True, obscuring=True)
    terrain = terrain_v12.construct(feature, (10., 8.), 0., "portal")
    with_terrain = state.model_copy(update={"units": (*state.units, terrain), "terrain_profiles": (feature,)})
    destroyed = terrain.model_copy(update={"damage_taken": terrain.max_health})
    without = with_terrain.model_copy(update={"units": (*state.units, destroyed)})
    manifestation = state.units[-1].model_copy(update={"id": "manifestation", "summons": "spell"})
    summoned = state.model_copy(update={"units": (state.units[0], manifestation)})
    banished = summoned.model_copy(update={"units": (state.units[0],)})
    return (("twist_objective", official, removed), ("terrain_destroyed", with_terrain, without),
            ("manifestation_removed", summoned, banished))


def cache_report():
    initial, states = cache_cases()
    pairs = [(name, initial, modified) for name, modified in states.items()]
    overlays = overlay_cases()
    pairs.extend(overlays)
    far = states["same_seq_position"]
    range_buff = primitives_v12.modifier("gun", "probe_range", "red", "round",
                                         WeaponDelta(stat="range", delta=14, weapons=WeaponFilter(mode="ranged")))
    pairs.append(("same_pose_range_modifier", far, far.model_copy(update={"rule_modifiers": (range_buff,)})))
    open_official = overlays[0][1].model_copy(update={"board": initial.board, "phase": "shooting"})
    cover = TerrainRegion(id="probe-obscuring", vertices=((11., 7.), (13., 7.), (13., 9.), (11., 9.)),
                          kind="area", obscuring=True)
    obscured = open_official.model_copy(update={"board": initial.board.model_copy(update={"terrain": (cover,)})})
    pairs.append(("same_pose_obscuring", open_official, obscured))
    rows = {}
    for name, base, alternate in pairs:
        table = ValuationTable.build(base)
        warm = Evaluator(table)
        original = warm.evaluate(base, "red")
        before = warm.cache_info()
        actual = warm.evaluate(alternate, "red")
        after = warm.cache_info()
        cold = Evaluator(table).evaluate(alternate, "red")
        rows[name] = {"isolated_miss": after.misses == before.misses + 1, "cold_equals_warm": actual == cold,
                      "repeat_equals": warm.evaluate(alternate, "red") == cold, "same_version": base.version == alternate.version}
        if name in {"same_seq_position", "same_seq_modifier", "same_pose_range_modifier", "same_pose_obscuring"}:
            rows[name]["exposure_changed"] = actual.exposure != original.exposure
        if name in {"twist_objective", "terrain_destroyed"}:
            topology = board_topology(base)
            rows[name]["static_reused"] = topology is board_topology(alternate)
            rows[name]["overlay_changed"] = topology_overlay(base, topology) != topology_overlay(alternate, topology)
    return rows


def _timing(state, table, samples=120):
    count = sum(len(unit.living_models) for unit in state.units if unit.on_field)
    evaluator = Evaluator(table)
    start = perf_counter_ns()
    evaluator.evaluate(state, "red")
    cold = (perf_counter_ns() - start) / 1e6
    times = []
    for _ in range(samples):
        start = perf_counter_ns()
        evaluator.evaluate(state, "red")
        times.append((perf_counter_ns() - start) / 1e6)
    return {"models": count, "window": state.window_id, "samples": samples, "cold_ms": cold,
            "hot_p50_ms": median(times), "hot_p95_ms": sorted(times)[ceil(.95*samples)-1],
            "cache_hits": evaluator.cache_info().hits}


def replay_manifest(paths=None):
    records = {}
    discovery = paths is None
    if discovery:
        paths = (str(path.relative_to(ROOT)) for root in (ROOT / "tests", ROOT / "output")
                 for path in sorted(root.rglob("*.jsonl")))
    for name in paths:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 2:
            continue
        if discovery and relative.parts[0] == "output" and (
            relative.parts[1].startswith("brain_b") or relative.parts[1] == "sessions"
        ):
            continue
        path = ROOT / relative
        if not path.is_file() or not path.resolve().is_relative_to(ROOT.resolve()):
            continue
        try:
            raw = path.read_bytes()
            header = json.loads(raw.splitlines()[0])
            records[name] = {
                "sha256": sha256(raw).hexdigest(), "version": header["format_version"],
                "config_sha256": header.get("config_sha256"),
                "final_sha256": sha256(restore(path).model_dump_json().encode()).hexdigest(),
            }
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            if discovery:
                raise
    return records


def run(replay_before=None):
    official, original = move_window(OFFICIAL), move_window(ORIGINAL)
    knowledge = MatchKnowledge.build(official, rosters())
    movement = movement_report(movement_cases(official, original))
    scores = {name: score_gold(path) for name, path in (("official", OFFICIAL), ("original", ORIGINAL))}
    damage = damage_gold()
    attacks = attack_report()
    cache = cache_report()
    performance = {"33": _timing(official, knowledge.valuations)}
    for count, path in DIAGNOSTICS.items():
        performance[str(count)] = {"status": "missing local diagnostic"} if not path.exists() else (
            _timing(diagnostic := move_window(path), ValuationTable.build(diagnostic)))
    replay = None
    if replay_before is not None:
        before = json.loads(replay_before.read_text())
        after = replay_manifest(before)
        differences = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
        replay = {"expected": len(before), "verified": len(after), "changed": differences}
    passed = (movement["legality"] == movement["feasible_coverage"] == 1 and movement["full_mean_inches"] <= .5
              and not movement["coverage"].get("boundary_mismatch")
              and all(row["control_exact"] and row["primary_vp_abs_error"] == row["card_vp_abs_error"] == 0
                      for row in scores.values()) and all(max(row["absolute_error"], row["mass_error"]) < 1e-12 for row in damage.values())
              and all(row["candidates"] and all(c["accepted"] for c in row["candidates"]) for row in attacks.values())
              and attacks["v9_split"]["offers_split"] and attacks["locked_split"]["offers_split"]
              and all(row["isolated_miss"] and row["cold_equals_warm"] and row["repeat_equals"]
                      and row.get("static_reused", True) and row.get("overlay_changed", True)
                      and row.get("exposure_changed", True) for row in cache.values())
              and performance["33"]["models"] == 33 and performance["33"]["hot_p95_ms"] < 3
              and (replay is None or replay["expected"] == replay["verified"] == 48 and not replay["changed"]))
    return {"passed": passed, "movement": movement, "scoring": scores, "damage": damage, "attacks": attacks,
            "cache": cache, "performance": performance, "replays": replay, "model_requests": 0,
            "points": [{"key": key, **asdict(record)} for key, record in knowledge.valuations.entries.items()],
            "separate_costs": [asdict(row) for row in knowledge.valuations.costs],
            "machine": {"platform": platform.platform(), "processor": platform.processor(),
                        "python": platform.python_version(), "pydantic": pydantic.__version__,
                        "shapely": shapely.__version__, "geos": shapely.geos_version_string}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output/brain_b1/report.json")
    parser.add_argument("--replay-before", type=Path, help="pre-change SHA/config/final manifest for all 48 replays")
    args = parser.parse_args()
    report = run(args.replay_before)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    print(f"{'PASS' if report['passed'] else 'FAIL'}: {args.output}")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
