from functools import partial
import json
from math import dist
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from uuid import uuid4

from arena.casualties import damage_events
from arena.demo import load_battle
from arena.engine import Engine
from arena.formation import Deployment, Placement, validate_coherency
from arena.formation_solver import Planner, plan_formation
from arena.geometry import edge_distance
from arena.live import TerminalPlayer, choose_actions
from arena.model import (
    AbilityDamage, AllocateDamage, BaseSize, BattleModel, BattleState, Battleplan, BeginCharge, Board, CoherencyLosses,
    DamageWindowOpened, DeclareAttack, FinishCharge, ModelMove, Move, Objective, Obstacle, React, Unit, Weapon,
)
from arena.replay import FormationHeader, append_record, restore
from arena.squadplay import occupied_models, update_models


BOARD = Board(width=40, height=25, objectives=(Objective(id="goal", center=(18, 11), radius=2),))
GATE = BOARD.model_copy(update={"obstacles": (
    Obstacle(name="lower wall", vertices=((8, 6), (12, 6), (12, 9.35), (8, 9.35))),
    Obstacle(name="upper wall", vertices=((8, 10.65), (12, 10.65), (12, 14), (8, 14))),
)})


def squad(positions, *, wounded=None):
    models = tuple(BattleModel(model_id=f"red/squad/{i}", position=point, max_health=2, weapons=(),
                               damage_taken=int(i == wounded), base=BaseSize(length_mm=25, width_mm=25))
                   for i, point in enumerate(positions))
    return update_models(Unit(id="squad", side="red", position=models[0].position, radius=.5, move=18, control=1, save=5,
                              max_health=len(models) * 2, damage_taken=sum(m.damage_taken for m in models),
                              weapon=None, models=models), models)


def opponent(position):
    profile = Weapon(range=3, attacks=1, hit=3, wound=3, damage=2)
    return Unit(id="opponent", side="blue", position=position, radius=25 / 50.8, move=6, control=1, save=5,
                max_health=4, weapon=profile, melee=profile)


def command(engine, command_type, side, **fields):
    state = engine.state
    return command_type(id=uuid4().hex, state_version=state.version, window_id=state.window_id, side=side, **fields)


class FormationPlayTests(TestCase):
    def test_reforms_at_gate_and_records_replayable_detours(self):
        unit = squad(((4.0, 9.0), (4.0, 10.0), (4.0, 11.0)))
        state = BattleState(board=GATE, units=(unit,), phase="move")
        with TemporaryDirectory() as temp:
            replay = Path(temp) / "replay.jsonl"
            with replay.open("w") as stream:
                write = partial(append_record, stream)
                write(FormationHeader(initial=state))
                engine = Engine(state, Random(0), write)
                target = {"unit_id": unit.id, "destination": (10.0, 10.0)}
                with self.assertRaisesRegex(ValueError, "overlaps obstacle"):
                    engine.submit(command(engine, Move, "red", formation="keep", **target))
                self.assertEqual(engine.state, state)
                move = engine.submit(command(engine, Move, "red", **target)).events[0].effect
                self.assertEqual(move.movement_order, "sequential")
                self.assertTrue(any(route.waypoints for route in move.model_paths))
                self.assertEqual(Planner(state, unit, unit.move, state.battleplan.combat_range).manual(
                    move.model_paths,
                ).placements, move.model_positions)
                self.assertEqual({model.position[1] for model in engine.state.units[0].living_models}, {10.0})
            self.assertEqual(restore(replay), engine.state)

    def test_spread_layout_preserves_coherency_for_5_7_and_20(self):
        for count in (5, 7, 20):
            with self.subTest(count=count):
                unit = squad(tuple((5 + i // 4 * 1.04, 5 + i % 4 * 1.04) for i in range(count)))
                state = BattleState(board=BOARD, units=(unit,), phase="move")
                plan = plan_formation(state, unit, (16., 10.), (), 18, 0, "spread")
                self.assertTrue(plan.sequential)
                self.assertEqual(len(plan.routes), count)
                planned = {p.model_id: p.position for p in plan.placements}
                self.assertTrue(any(abs(dist(a.position, b.position) - dist(planned[a.model_id], planned[b.model_id])) > .01
                                    for a in unit.models for b in unit.models))
                offsets = {p.model_id: p.model_dump() for p in plan.placements}
                moved = update_models(unit, tuple(m.model_copy(update=offsets[m.model_id]) for m in unit.models))
                validate_coherency({record[0]: record[3] for record in occupied_models(moved)}, .5, 7)

    def test_charge_uses_the_solver_and_requires_contact(self):
        unit = squad(((4.0, 9.0), (4.0, 10.0), (4.0, 11.0)))
        enemy = opponent((12.55, 10.0))
        state = BattleState(board=GATE, units=(unit, enemy), phase="charge", turn=1)
        engine = Engine(state, Random(0), lambda _: None)
        with patch.object(engine, "roll_d6", return_value=(5, 5)):
            engine.submit(command(engine, BeginCharge, "red", unit_id=unit.id, target_id=enemy.id))
        options = choose_actions(engine)
        self.assertTrue(any(isinstance(action.command, FinishCharge) and action.command.destination for action in options.actions))
        with self.assertRaisesRegex(ValueError, "no legal"):
            engine.submit(command(engine, FinishCharge, "red", destination=(5.0, 10.0)))
        result = engine.submit(command(engine, FinishCharge, "red", destination=(10.0, 10.0)))
        self.assertEqual(result.events[0].effect.movement_order, "sequential")
        self.assertLessEqual(edge_distance(engine.state.get_unit(unit.id), enemy), state.battleplan.charge_finish_range)
        self.assertIsNone(engine.state.charge)

    def test_rolls_before_casualty_choice_and_rejects_unnecessary_losses(self):
        unit = squad(((10., 10.), (11.1, 10.), (12.2, 10.)))
        enemy = opponent((14., 10.))
        state = BattleState(board=BOARD, units=(unit, enemy), active_side="blue", phase="combat", turn=1,
                            combat_side="blue", choose_casualties=True)
        engine = Engine(state, Random(0), lambda _: None)
        engine.submit(command(engine, DeclareAttack, "blue", attacker_id=enemy.id, target_id=unit.id))
        engine.submit(command(engine, React, "red", choice="pass"))
        with patch.object(engine, "roll_d6", side_effect=[(5,), (5,), (1,)]):
            pending = engine.submit(command(engine, React, "blue", choice="pass"))
        self.assertIsInstance(pending.events[-1].effect, DamageWindowOpened)
        self.assertEqual(engine.state.get_unit(unit.id).health, 6)
        self.assertEqual(choose_actions(engine).side, "red")
        with self.assertRaisesRegex(ValueError, "more models than necessary"):
            engine.submit(command(engine, AllocateDamage, "red", model_ids=(unit.models[1].model_id,)))
        with patch.object(engine, "roll_d6", side_effect=AssertionError("already rolled")):
            outcome = engine.submit(command(engine, AllocateDamage, "red", model_ids=(unit.models[0].model_id,)))
        self.assertEqual(outcome.events[0].effect.removed_model_ids, (unit.models[0].model_id,))
        self.assertIsNone(engine.state.damage_window)

    def test_wounded_link_requires_the_minimum_extra_removal(self):
        unit = squad(((10., 10.), (11.1, 10.), (12.2, 10.)), wounded=1)
        damage = AbilityDamage(target_id=unit.id, amount=1)
        with self.assertRaisesRegex(ValueError, "already wounded"):
            damage_events(unit, damage, (unit.models[0].model_id,))
        ordinary, extra = damage_events(unit, damage)
        self.assertEqual(ordinary.removed_model_ids, (unit.models[1].model_id,))
        self.assertIsInstance(extra, CoherencyLosses)
        self.assertEqual(len(extra.model_ids), 1)

    def test_real_manual_deployment_checks_both_sides(self):
        root = Path(__file__).resolve().parents[1] / "arena" / "fixtures" / "new_recruit"
        red, blue = root / "stormcast-380.json", root / "skaven-380.json"
        initial = load_battle(Battleplan(), red_roster=red, blue_roster=blue)
        poses = tuple(Placement(model_id=m.model_id, position=m.position) for unit in initial.units for m in unit.models)
        deployment = Deployment(placements=poses)
        self.assertEqual(load_battle(Battleplan(), red_roster=red, blue_roster=blue, deployment=deployment), initial)
        crossing = tuple(pose.model_copy(update={"position": poses[0].position}) if pose.model_id == initial.units[3].models[0].model_id
                         else pose for pose in poses)
        with self.assertRaisesRegex(ValueError, "overlaps model"):
            load_battle(Battleplan(), red_roster=red, blue_roster=blue, deployment=Deployment(placements=crossing))


class TerminalFormationTests(IsolatedAsyncioTestCase):
    async def test_manual_paths_run_from_the_terminal_input(self):
        unit = squad(((4.0, 9.0), (4.0, 10.0), (4.0, 11.0)))
        state = BattleState(board=GATE, units=(unit,), phase="move")
        engine = Engine(state, Random(0), lambda _: None)
        paths = plan_formation(state, unit, (10.0, 10.0), (), 18, 0, "column").routes
        load = json.dumps([path.model_dump(mode="json") for path in paths])
        proposal = await TerminalPlayer(lambda _: f"models squad {load}").choose(choose_actions(engine), "")
        result = engine.submit(proposal.command)
        self.assertEqual(result.events[0].effect.model_paths, paths)
        self.assertNotEqual(engine.state.version, state.version)
