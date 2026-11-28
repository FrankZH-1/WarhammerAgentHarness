import json
from functools import partial
from math import cos, pi, sin
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from arena.battle import battle_changes
from arena.engine import Engine
from arena.formation import BasePose, path_distance_bounds, validate_model_path
from arena.formation_solver import Planner, plan_formation
from arena.geometry import validate_path, vertical_travel
from arena.live import choose_actions
from arena.magic import return_slots
from arena.model import (
    BaseSize, BattleState, BeginCharge, ChargeFinished, FinishCharge, ModelMove,
    ModelsReturned, Obstacle, PhaseChanged, TerrainRegion,
)
from arena.replay import AoS2026NovemberHeader, append_record, presentation_timeline, restore
from arena.squadplay import in_combat, update_models
from arena.tts.playback import cues
from test_formation_play import BOARD, command, opponent, squad


OVAL = BaseSize(length_mm=90, width_mm=35)
ROUND = BaseSize(length_mm=40, width_mm=40)


def wall(x0, y0, x1, y1):
    return Obstacle(name="wall", vertices=((x0, y0), (x1, y0), (x1, y1), (x0, y1)))


class PivotTests(TestCase):
    def test_round_and_oval_pay_arc_length_at_a_stationary_pivot(self):
        start = BasePose(position=(5, 5))
        end = BasePose(position=(5, 5), angle_degrees=90)
        for base in (ROUND, OVAL):
            with self.subTest(base=base):
                arc = base.semiaxes[0] * pi / 2
                self.assertEqual(path_distance_bounds(base, (start, end)), (arc, arc))
                self.assertEqual(validate_model_path(BOARD, base, (start, end), arc, {}), 0)
                with self.assertRaisesRegex(ValueError, "allowance"):
                    validate_model_path(BOARD, base, (start, end), arc - .0001, {})
                with self.assertRaisesRegex(ValueError, "allowance"):
                    validate_model_path(BOARD, base, (start, end, start), arc, {})

    def test_translation_and_rotation_over_multiple_segments_use_the_same_point(self):
        poses = (BasePose(position=(4, 4)), BasePose(position=(6, 4), angle_degrees=90),
                 BasePose(position=(6, 6)))
        lower, upper = path_distance_bounds(OVAL, poses, 256)
        separate = sum(path_distance_bounds(OVAL, poses[i:i + 2], 128)[0] for i in (0, 1))
        self.assertLess(upper, separate)
        self.assertGreater(lower, 4)
        one_leg_lower, one_leg_upper = path_distance_bounds(OVAL, poses[:2], 256)
        self.assertGreater(one_leg_lower, 2)
        self.assertLess(one_leg_upper, 2 + OVAL.semiaxes[0] * pi / 2)
        self.assertEqual(validate_model_path(BOARD, OVAL, poses, upper, {}), 0)
        with self.assertRaisesRegex(ValueError, "allowance"):
            validate_model_path(BOARD, OVAL, poses, lower - .0001, {})

    def test_rotation_budget_also_pays_for_climbing_up_and_down(self):
        terrain = TerrainRegion(id="ridge", kind="unstable", height=2,
                                vertices=((8, 4), (10, 4), (10, 8), (8, 8)))
        board = BOARD.model_copy(update={"terrain": (terrain,)})
        start = BasePose(position=(5, 6))
        pivot = BasePose(position=(5, 6), angle_degrees=90)
        end = BasePose(position=(13, 6), angle_degrees=90)
        self.assertEqual(vertical_travel(board, (start.position, pivot.position, end.position), 0, 0), 4)
        budget = 12 + OVAL.semiaxes[0] * pi / 2
        self.assertEqual(validate_model_path(board, OVAL, (start, pivot, end), budget, {}), 0)
        with self.assertRaisesRegex(ValueError, "allowance"):
            validate_model_path(board, OVAL, (start, pivot, end), budget - .001, {})


class FormationRuleTests(TestCase):
    def test_same_unit_swap_needs_a_route_around_the_model_that_has_not_moved(self):
        unit = squad(((5, 5), (6.4, 5)))
        state = BattleState(board=BOARD, units=(unit,), phase="move")
        first, second = unit.models
        swap = (ModelMove(model_id=first.model_id, destination=second.position),
                ModelMove(model_id=second.model_id, destination=first.position))
        planner = Planner(state, unit, unit.move, 3)
        with self.assertRaisesRegex(ValueError, "overlaps model"):
            planner.manual(swap)
        plan = planner.manual((swap[0].model_copy(update={"destination": (5, 6.25)}),
                               swap[1]))
        self.assertEqual(plan.placements[1].position, first.position)
        # Move the right-hand model out around the left one, then use its vacated spot.
        plan = planner.manual((swap[1].model_copy(update={"destination": (4, 5), "waypoints": ((6.4, 6.25), (4, 6.25))}),
                               swap[0].model_copy(update={"destination": (5.45, 5)})))
        self.assertEqual(plan.placements[0].position, (4, 5))

    def test_group_translation_records_front_model_first(self):
        unit = squad(((5, 5), (6.4, 5)))
        state = BattleState(board=BOARD, units=(unit,), phase="move")
        plan = plan_formation(state, unit, (7.1, 5), (), unit.move, 3, "keep")
        self.assertTrue(plan.sequential)
        self.assertEqual([route.model_id for route in plan.routes], [unit.models[1].model_id, unit.models[0].model_id])
        self.assertEqual(Planner(state, unit, unit.move, 3).manual(plan.routes).placements, plan.placements)

    def test_coherency_crosses_platform_edge_even_with_more_than_three_inches_height_difference(self):
        platform = TerrainRegion(id="high", kind="platform", height=4, elevation=4,
                                 vertices=((6, 3), (10, 3), (10, 8), (6, 8)))
        board = BOARD.model_copy(update={"terrain": (platform,)})
        unit = squad(((5.4, 5), (6.6, 5)))
        unit = update_models(unit, (unit.models[0], unit.models[1].model_copy(update={"elevation": 4})))
        state = BattleState(board=board, units=(unit,), phase="move")
        plan = plan_formation(state, unit, (6, 6), (), unit.move, 3, "keep")
        self.assertEqual({place.elevation for place in plan.placements}, {0, 4})

    def test_automatic_formation_pivots_ellipse_before_narrow_opening(self):
        board = BOARD.model_copy(update={"obstacles": (wall(10, 5, 16, 9.2), wall(10, 10.8, 16, 15))})
        unit = squad(((6, 10),))
        unit = update_models(unit, (unit.models[0].model_copy(update={"base": OVAL, "angle_degrees": 90}),))
        state = BattleState(board=board, units=(unit,), phase="move")
        with self.assertRaisesRegex(ValueError, "wall"):
            plan_formation(state, unit, (13, 10), (), 14, 3, "keep")
        plan = plan_formation(state, unit, (13, 10), (), 14, 3, "auto")
        self.assertEqual(plan.placements[0].angle_degrees % 180, 0)
        self.assertEqual(Planner(state, unit, 14, 3).manual(plan.routes).placements, plan.placements)
        with self.assertRaisesRegex(ValueError, "no legal"):
            plan_formation(state, unit, (13, 10), (), 7, 3, "auto")

    def test_normal_path_ignores_continuously_hidden_enemy_but_detects_visible_midpath(self):
        board = BOARD.model_copy(update={"obstacles": (wall(4, 9, 16, 9.2),)})
        enemy = opponent((10, 10))
        for unit in (squad(((5, 8),)), opponent((5, 8)).model_copy(update={"id": "red", "side": "red", "move": 12})):
            with self.subTest(roster=bool(unit.models)):
                state = BattleState(board=board, units=(unit, enemy), phase="move")
                self.assertEqual(validate_path(state, unit, (15, 8), enemy_clearance=3), 0)
                visible = state.model_copy(update={"board": BOARD})
                with self.assertRaisesRegex(ValueError, "combat range"):
                    validate_path(visible, unit, (15, 8), enemy_clearance=3)
                slit = board.model_copy(update={"obstacles": (wall(4, 9, 9.95, 9.2), wall(10.05, 9, 16, 9.2))})
                with self.assertRaisesRegex(ValueError, "combat range"):
                    validate_path(state.model_copy(update={"board": slit}), unit, (15, 8), enemy_clearance=3)
                flying = unit.model_copy(update={"keywords": ("FLY",)})
                self.assertEqual(validate_path(visible, flying, (15, 8), enemy_clearance=3), 0)
                with self.assertRaisesRegex(ValueError, "combat range"):
                    validate_path(visible, flying, (10, 8), enemy_clearance=3)
        tall_enemy = enemy.model_copy(update={"elevation": 10})
        self.assertTrue(in_combat(BattleState(board=BOARD, units=(unit, tall_enemy)),
                                 unit.model_copy(update={"position": (10, 8)}), 3))

    def test_returns_anchor_only_to_models_that_started_the_phase_in_play(self):
        unit = squad(((5, 5), (5, 6.2), (5, 7.4)))
        unit = update_models(unit, (unit.models[0], *(model.model_copy(update={"damage_taken": 2})
                                                     for model in unit.models[1:])))
        state = BattleState(board=BOARD, units=(unit,), phase="score")
        first, second = return_slots(state, unit, 2)
        self.assertEqual(first.position, (5, 6.2))
        self.assertNotEqual(second.position, (5, 7.4))
        state = state.model_copy(update=battle_changes(state, ModelsReturned(unit_id=unit.id, models=(first,))))
        unit = state.get_unit(unit.id)
        self.assertEqual(return_slots(state, unit, 1), (second,))
        state = state.model_copy(update=battle_changes(state, PhaseChanged(phase="move")))
        self.assertEqual(return_slots(state, unit, 1)[0].position, (5, 7.4))

    def test_the_seventh_model_needs_two_neighbours_that_started_the_phase_in_play(self):
        unit = squad(((5, 6), (5, 7.15), (6.1, 6), (6.1, 7.15), (7.2, 6.575), (3.85, 6), (3.85, 7.15)))
        unit = update_models(unit, (*unit.models[:5], *(model.model_copy(update={"damage_taken": 2})
                                                       for model in unit.models[5:])))
        state = BattleState(board=BOARD, units=(unit,), phase="score")
        placements = return_slots(state, unit, 2)
        self.assertEqual(placements[0].position, (3.85, 6))
        self.assertNotIn((3.85, 7.15), [place.position for place in placements])


class ChargeRuleTests(TestCase):
    def declare(self, unit, enemies, *, board=BOARD, rolls=(6, 6), hint=None, persist=lambda _: None):
        engine = Engine(BattleState(board=board, units=(unit, *enemies), phase="charge"), Random(0), persist)
        with patch.object(engine, "roll_d6", return_value=rolls) as roll:
            engine.submit(command(engine, BeginCharge, unit.side, unit_id=unit.id, target_id=hint))
        roll.assert_called_once_with(2)
        return engine

    def test_over_twelve_inches_can_declare_and_exact_half_inch_can_succeed(self):
        unit = opponent((5, 5)).model_copy(update={"id": "red", "side": "red", "radius": .5})
        enemy = opponent((18.5, 5)).model_copy(update={"radius": .5})
        engine = self.declare(unit, (enemy,))
        self.assertIsNone(engine.state.charge.target_id)
        self.assertTrue(any(isinstance(a.command, FinishCharge) and a.command.destination
                            for a in choose_actions(engine).actions))
        with self.assertRaisesRegex(ValueError, "within 0.5"):
            engine.submit(command(engine, FinishCharge, "red", destination=(16.999, 5)))
        result = engine.submit(command(engine, FinishCharge, "red", destination=(17, 5)))
        self.assertIs(result.events[-1].effect.succeeded, True)

    def test_insufficient_roll_keeps_position_and_records_forfeit(self):
        unit = squad(((5, 5),))
        engine = self.declare(unit, (opponent((18, 5)),), rolls=(1, 1))
        pending = engine.state
        with self.assertRaisesRegex(ValueError, "no legal"):
            engine.submit(command(engine, FinishCharge, "red", destination=(16.75, 5)))
        self.assertEqual(engine.state, pending)
        result = engine.submit(command(engine, FinishCharge, "red"))
        self.assertEqual([event.effect for event in result.events], [ChargeFinished(unit_id=unit.id, succeeded=False)])
        self.assertEqual(engine.state.get_unit(unit.id), unit)

    def test_half_inch_contact_at_a_non_cardinal_circle_angle(self):
        unit = squad(((6, 6),))
        radius = unit.models[0].base.semiaxes[0]
        enemy = opponent((10, 5)).model_copy(update={"radius": radius})
        engine = self.declare(unit, (enemy,))
        gap = 2 * radius + .5
        point = (10 - gap * cos(.437), 5 + gap * sin(.437))
        result = engine.submit(command(engine, FinishCharge, "red", destination=point))
        self.assertTrue(result.events[-1].effect.succeeded)

    def test_enemy_only_needs_to_be_visible_at_the_end_of_the_charge(self):
        board = BOARD.model_copy(update={"obstacles": (wall(8, 3, 8.4, 7),)})
        unit = squad(((5, 5),))
        enemy = opponent((10, 5))
        engine = self.declare(unit, (enemy,), board=board)
        outcome = engine.submit(command(engine, FinishCharge, "red", destination=(10, 6.3),
                                        waypoints=((7.4, 7.6), (9, 7.6))))
        self.assertTrue(outcome.events[-1].effect.succeeded)

    def test_near_hidden_model_does_not_borrow_visibility_from_another_model(self):
        unit = opponent((5, 8)).model_copy(update={"id": "red", "side": "red", "radius": .45})
        hidden = squad(((10, 9.2), (11.35, 9.2))).model_copy(update={"id": "hidden", "side": "blue"})
        other = opponent((14, 8))
        board = BOARD.model_copy(update={"obstacles": (wall(9.8, 8.52, 10.2, 8.6),)})
        engine = self.declare(unit, (hidden, other), board=board, hint=hidden.id)
        with self.assertRaisesRegex(ValueError, "visible enemy model"):
            engine.submit(command(engine, FinishCharge, "red", destination=(10, 8)))
        outcome = engine.submit(command(engine, FinishCharge, "red", destination=(12.7, 8)))
        self.assertTrue(outcome.events[-1].effect.succeeded)

    def test_single_charge_can_engage_two_units(self):
        unit = squad(((5, 5),))
        enemies = (opponent((10, 5)), opponent((10, 7)).model_copy(update={"id": "also"}))
        engine = self.declare(unit, enemies)
        engine.submit(command(engine, FinishCharge, "red", destination=(9, 5)))
        landed = engine.state.get_unit(unit.id)
        for enemy in enemies:
            self.assertTrue(in_combat(engine.state.model_copy(update={"units": (landed, enemy)}), landed, 3))

    def test_static_manifestation_does_not_prevent_declaring_and_is_valid_charge_contact(self):
        unit = squad(((7, 5),))
        manifestation = opponent((10, 5)).model_copy(update={"id": "reserve:static", "move": 0., "summons": "static"})
        engine = self.declare(unit, (manifestation,), rolls=(2, 2))
        self.assertEqual(validate_path(engine.state, unit, (12, 5), enemy_clearance=3), 0)
        with self.assertRaisesRegex(ValueError, "no legal"):
            engine.submit(command(engine, FinishCharge, "red", destination=manifestation.position))
        result = engine.submit(command(engine, FinishCharge, "red", destination=(8.7, 5)))
        self.assertTrue(result.events[-1].effect.succeeded)

    def test_v7_replays_targetless_charge_without_dice_or_null_caption(self):
        unit = squad(((5, 5),))
        state = BattleState(board=BOARD, units=(unit, opponent((10, 5))), phase="charge")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "replay.jsonl"
            with path.open("w", encoding="utf-8") as stream:
                write = partial(append_record, stream)
                write(AoS2026NovemberHeader(initial=state))
                engine = self.declare(unit, (state.units[1],), persist=write)
                engine.submit(command(engine, FinishCharge, "red", destination=(8.7, 5)))
            header = json.loads(path.read_text().splitlines()[0])
            self.assertEqual((header["format_version"], header["ruleset"]), (7, "aos4-2026-11-movement"))
            with patch.object(Engine, "roll_d6", side_effect=AssertionError("replay rolled dice")):
                self.assertEqual(restore(path), engine.state)
                captions = [cues(event, recovered)["caption"] for event, recovered, _ in presentation_timeline(path)]
            self.assertIn("squad 冲锋掷骰 6 + 6", captions)
            self.assertIn("squad 冲锋成功", captions)
            self.assertTrue(all("None" not in caption for caption in captions))

    def test_archived_replays_cover_every_legacy_version(self):
        root = Path(__file__).resolve().parents[1] / "output"
        fixtures = (
            "phase1/replay.jsonl", "phase3/ai-vs-ai/replay.jsonl", "phase3b/acceptance/replay.jsonl",
            "phase3c/roster-acceptance/replay.jsonl", "phase3c2/deepseek-reviewed/replay.jsonl",
            "phase3c/formation-verified/replay.jsonl",
        )
        for version, relative in enumerate(fixtures, start=1):
            path = root / relative
            with self.subTest(version=version):
                with path.open(encoding="utf-8") as stream:
                    self.assertEqual(json.loads(stream.readline())["format_version"], version)
                    expected_events = sum(len(json.loads(line)["events"]) for line in stream)
                with patch.object(Engine, "roll_d6", side_effect=AssertionError("legacy replay rolled dice")):
                    events = list(presentation_timeline(path))
                self.assertEqual(len(events) - 1, expected_events)
                self.assertEqual(events[-1][1].version, expected_events)
