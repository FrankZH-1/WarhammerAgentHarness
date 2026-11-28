from dataclasses import dataclass
from functools import partial
import json
from pathlib import Path
from random import Random

from pydantic import TypeAdapter

from .engine import Engine
from .formation import Deployment, validate_clearance
from .geometry import validate_board, validate_setup
from .model import (
    Ability, Battleplan, BattleState, Board, Counters, DeclareAttack, Move, React, Score, Side, State, Unit, Weapon,
)
from .render import render
from .new_recruit import import_roster
from .replay import Header, append_record, restore
from .spectator import MockSpectator
from .squadplay import deploy_roster, occupied_models

FIXTURES = Path(__file__).with_name("fixtures")
DEFAULT_SEED = 12


@dataclass(frozen=True)
class DemoResult:
    final: State
    spectator_reconnected: bool


def read_roster(path: Path, side: Side) -> tuple[Unit, ...]:
    return read_native_roster(path.read_bytes(), side)


def read_native_roster(data: bytes, side: Side) -> tuple[Unit, ...]:
    units = TypeAdapter(tuple[Unit, ...]).validate_json(data)
    if any(unit.side != side for unit in units):
        raise ValueError("a unit is assigned to the wrong roster")
    return units


def load_scenario() -> State:
    board = Board.model_validate_json((FIXTURES / "table.json").read_bytes())
    state = State(board=board, units=read_roster(FIXTURES / "red.json", "red") + read_roster(FIXTURES / "blue.json", "blue"))
    validate_setup(state)
    return state


def load_battle(battleplan: Battleplan, board_path: Path | None = None, *, red_roster: Path | None = None,
                blue_roster: Path | None = None, deployment: Deployment | None = None, reserve_rules=None,
                rules_revision=7, season_board: Board | None = None, tactics=(), terrain_setup=None) -> BattleState:
    reserve_rules = reserve_rules or {}
    original = load_scenario()
    board = season_board or Board.model_validate_json((board_path or FIXTURES / "battle-table.json").read_bytes())
    if rules_revision < 10 and any(point.radius is None for point in board.objectives):
        raise ValueError("physical objective markers require v10 rules")
    training_abilities = {
        "R1": (Ability(id="steady", label="Steady aim", stat="hit", delta=1, cp_cost=1),),
        "B1": (Ability(id="brace", label="Brace", stat="save", delta=1, cp_cost=1),),
    }
    units = tuple(unit.model_copy(update={
        "melee": Weapon(range=battleplan.combat_range, attacks=2, hit=4, wound=4, damage=1),
        "abilities": training_abilities.get(unit.id, ()),
    }) for unit in original.units)
    selected = {}
    imported = {}
    for side, path in (("red", red_roster), ("blue", blue_roster)):
        if path is None:
            selected[side] = tuple(unit for unit in units if unit.side == side)
            continue
        data = path.read_bytes()
        document = json.loads(data)
        if isinstance(document, dict) and "roster" in document:
            imported[side] = import_roster(data, side, include_faction_terrain=rules_revision >= 12,
                                           rules_revision=rules_revision)
        else:
            selected[side] = read_native_roster(data, side)
    for side, roster in selected.items():
        selected[side] = tuple(unit.model_copy(update={"location": "reserve", "reserve_arrival": reserve_rules[unit.id]})
                               if unit.id in reserve_rules else unit for unit in roster)
    configured_ids = {unit.id for roster in selected.values() for unit in roster}
    configured_ids.update(f"{side}:{key}" for side, roster in imported.items() for key in roster.profiles)
    if unknown := reserve_rules.keys() - configured_ids:
        raise ValueError(f"unknown reserve unit IDs: {', '.join(sorted(unknown))}")
    validate_board(board)
    manual = {}
    if deployment is not None:
        expected = {model.model_id for side, roster in imported.items() for model in roster.prepared.models
                    if f"{side}:{model.unit_id}" not in reserve_rules}
        supplied = {pose.model_id for pose in deployment.placements}
        if supplied != expected or len(supplied) != len(deployment.placements):
            raise ValueError("deployment requires each imported model ID exactly once across both sides")
        for side, roster in imported.items():
            ids = {model.model_id for model in roster.prepared.models if f"{side}:{model.unit_id}" not in reserve_rules}
            if ids:
                manual[side] = deployment.model_copy(update={"placements": tuple(pose for pose in deployment.placements if pose.model_id in ids)})
    zones = {}
    if rules_revision >= 10:
        from .season_v10 import deployment_area
        if battleplan.season is None:
            raise ValueError("v10 requires a season battleplan")
        zones = {side: deployment_area(battleplan.season, side) for side in ("red", "blue")}
    auto_sides = {side for side, path in (("red", red_roster), ("blue", blue_roster)) if path is None and side in zones}
    occupied = {record[0]: record[3] for side, roster in selected.items() if side not in auto_sides
                for unit in roster for record in occupied_models(unit)}
    for side in ("red", "blue"):
        if side in auto_sides:
            selected[side] = deploy_training(board, selected[side], zones[side], occupied)
    if rules_revision >= 13:
        from .deployment_v13 import SearchLimit, deployment_order, in_submission_order, plan_armies
        from .deployment_v13 import terrain_reservations, validate_armies
        from .model import TerrainSetup

        for side in auto_sides:
            for unit in selected[side]:
                occupied.update({row[0]: row[3] for row in occupied_models(unit)})
        skeleton = BattleState(board=board, units=tuple(unit for roster in selected.values() for unit in roster),
                               battleplan=battleplan, rules_revision=13)
        profiles = tuple(feature for roster in imported.values() for feature in roster.faction_terrain)
        try:
            terrain_setup, fixed = terrain_reservations(skeleton, profiles, terrain_setup or TerrainSetup(),
                                                        automatic=False, first=battleplan.initial_tie_side)
        except SearchLimit as exc:
            raise ValueError(str(exc)) from exc
        occupied.update(fixed)
        armies = tuple(roster.prepared.model_copy(update={"models": tuple(
            model for model in roster.prepared.models if f"{side}:{model.unit_id}" not in reserve_rules)})
            for side, roster in imported.items())
        if any(army.models for army in armies):
            if deployment is None:
                planned = plan_armies(board, armies, zones, occupied)
                if planned.status != "ok":
                    raise ValueError(f"deployment {planned.status}: {planned.detail}")
                deployment = planned.deployment
            drops = {side: roster.point_breakdown["deployment_drops"] for side, roster in imported.items()}
            steps = deployment_order(drops, terrain_setup, battleplan.initial_tie_side)
            deployment = in_submission_order(deployment, armies, steps)
            enemy_territories = None
            if battleplan.battlepack and battleplan.battlepack.config_version == 2:
                from .season_v10 import polygons
                enemy_territories = polygons(battleplan.season, board)
            validate_armies(board, armies, zones, deployment, occupied, enemy_territories=enemy_territories)
            by_id = {pose.model_id: pose for pose in deployment.placements}
            for army in armies:
                if army.models:
                    manual[army.side] = deployment.model_copy(update={
                        "placements": tuple(by_id[record.model_id] for record in army.models)})
    exact = battleplan.battlepack and battleplan.battlepack.config_version == 2
    for side, roster in imported.items():
        # The common validator has already checked official deployments against
        # the actual territories and exact distance from every submitted base.
        zone = None if exact else zones.get(side)
        selected[side] = deploy_roster(board, roster, occupied, deployment=manual.get(side), reserve_rules=reserve_rules, zone=zone)
    sources = tuple(roster.prepared.export for roster in imported.values() if roster.prepared.export is not None)
    state = BattleState(board=board, units=selected["red"] + selected["blue"], round_first=battleplan.initial_tie_side,
                        battleplan=battleplan, cp=Counters(), roster_sources=sources,
                        active_side=battleplan.initial_tie_side if rules_revision >= 10 else "red",
                        rules_revision=rules_revision, tactics=tactics)
    if rules_revision >= 12:
        from .model import TerrainSetup
        from .terrain_v12 import configure
        state = configure(state, tuple(feature for roster in imported.values() for feature in roster.faction_terrain),
                          terrain_setup or TerrainSetup())
    if rules_revision >= 10:
        from .season_v10 import validate_initial
        validate_initial(state)
    validate_setup(state)
    return state


def deploy_training(board, units, zone, occupied):
    placed = []
    for unit in units:
        if not unit.on_field:
            placed.append(unit)
            continue
        for y in range(2, int(board.height), 2):
            for x in range(2, int(board.width), 2):
                point = (float(x), float(y)) if unit.side == "red" else (board.width - x, board.height - y)
                candidate = unit.model_copy(update={"position": point, "elevation": 0.})
                key, _, _, shape = occupied_models(candidate)[0]
                if not zone.covers(shape):
                    continue
                try:
                    validate_clearance(board, shape, occupied)
                except ValueError:
                    continue
                occupied[key] = shape
                placed.append(candidate)
                break
            else:
                continue
            break
        else:
            raise ValueError(f"cannot deploy training unit {unit.id}")
    return tuple(placed)


def run_demo(output: Path, seed: int = DEFAULT_SEED) -> DemoResult:
    initial = load_scenario()
    output.mkdir(parents=True, exist_ok=True)
    render(initial, output / "initial.png")
    journal = output / "replay.jsonl"
    viewer = MockSpectator()
    viewer.connect(initial)

    with journal.open("w", encoding="utf-8") as stream:
        append_record(stream, Header(initial=initial))
        engine = Engine(initial, Random(seed), partial(append_record, stream))
        actions = (
            (Move, "red", {"unit_id": "R1", "destination": (21.0, 22.0)}),
            (DeclareAttack, "red", {"attacker_id": "R1", "target_id": "B1"}),
            (React, "red", {"choice": "pass"}),
            (React, "blue", {"choice": "guard"}),
            (React, "red", {"choice": "pass"}),
            (React, "blue", {"choice": "pass"}),
            (Score, "red", {}),
        )
        for index, (command_type, side, arguments) in enumerate(actions, start=1):
            current = engine.state
            command = command_type(
                id=f"demo-{index}", side=side, state_version=current.version,
                window_id=current.window_id, **arguments,
            )
            commit = engine.submit(command)
            for event in commit.events:
                viewer.receive(event)
            if index == 1:
                if viewer.state != engine.state:
                    raise RuntimeError("spectator did not receive the move")
                viewer.disconnect()

        final = engine.state
        if viewer.state is None or viewer.state.version >= final.version:
            raise RuntimeError("disconnected spectator unexpectedly advanced")
        viewer.connect(final)
        if viewer.receive(commit.events[-1]):
            raise RuntimeError("spectator accepted a duplicate score event")

    if restore(journal) != final or viewer.state != final:
        raise RuntimeError("replay or spectator state diverged")
    render(final, output / "final.png")
    (output / "final.json").write_text(final.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return DemoResult(final=final, spectator_reconnected=viewer.online)
