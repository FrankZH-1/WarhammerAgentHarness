from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from uuid import uuid4

from arena.demo import load_battle
from arena.engine import Engine
from arena.geometry import landing_elevation, validate_path
from arena.live import ScriptPlayer, choose_actions, run_match
from arena.model import (
    Ability, AbilityResolved, AllocateObjective, AttackResolved, Battleplan, BeginCharge, ChoosePriority,
    DeclareAttack, EndPhase, FinishCharge, Modifier, Move, Moved, Objective, PriorityRolled, React, ResolveRuling,
    RollPriority, RoundStarted, Scored, TurnStarted,
)
from arena.replay import restore, timeline


def command(state, command_type, side, **values):
    return command_type(id=uuid4().hex, state_version=state.version, window_id=state.window_id,
                        side=side, **values)


def place(state, **positions):
    return state.model_copy(update={"units": tuple(
        unit.model_copy(update={"position": positions[unit.id]}) if unit.id in positions else unit
        for unit in state.units
    )})


class BattleEngineTests(TestCase):
    def setUp(self):
        self.initial = load_battle(Battleplan())

    def test_priority_winner_chooses_and_can_get_consecutive_turns(self):
        initial = self.initial.model_copy(update={"battle_round": 2, "turn": 2, "active_side": "blue"})
        engine = Engine(initial, Random(0), lambda _: None)
        with patch.object(engine, "roll_d6", return_value=(2, 5)):
            commit = engine.submit(command(initial, RollPriority, "blue"))
        self.assertEqual(commit.events[0].effect, PriorityRolled(red=2, blue=5, winner="blue"))
        self.assertEqual(engine.state.cp.model_dump(), {"red": 1, "blue": 1})
        with self.assertRaisesRegex(ValueError, "wrong side"):
            engine.submit(command(engine.state, ChoosePriority, "red", first_side="red"))
        engine.submit(command(engine.state, ChoosePriority, "blue", first_side="blue"))
        self.assertEqual((engine.state.turn, engine.state.active_side, engine.state.round_first), (3, "blue", "blue"))

    def test_terrain_landing_depends_on_full_base_and_records_height(self):
        state = self.initial.model_copy(update={"phase": "move", "turn": 1})
        engine = Engine(state, Random(0), lambda _: None)
        mover = state.get_unit("R1")
        with self.assertRaisesRegex(ValueError, "entirely on one flat level"):
            validate_path(state, mover, (18.2, 22))
        with self.assertRaisesRegex(ValueError, "exceeds the movement allowance"):
            validate_path(state, mover, (22, 22))
        commit = engine.submit(command(state, Move, "red", unit_id="R1", destination=(20.5, 22)))
        self.assertEqual(commit.events[0].effect, Moved(unit_id="R1", destination=(20.5, 22), elevation=1.5))
        self.assertEqual(engine.state.get_unit("R1").elevation, 1.5)
        for terminal in ((26, 18), (28.2, 18)):
            with self.subTest(terminal=terminal), self.assertRaisesRegex(ValueError, "no_stop"):
                validate_path(state, mover, terminal, allowance=40)
        self.assertEqual(validate_path(state, mover, (30, 12), allowance=40), 0)
        across = place(state, R1=(23.5, 18))
        with self.assertRaisesRegex(ValueError, "exceeds the movement allowance"):
            validate_path(across, across.get_unit("R1"), (29.5, 18), allowance=8)
        self.assertEqual(validate_path(across, across.get_unit("R1"), (29.5, 18), allowance=10), 0)

        unstable = next(region for region in state.board.terrain if region.kind == "unstable")
        at_threshold = unstable.model_copy(update={"height": 1})
        small_ridge = state.board.model_copy(update={"terrain": (at_threshold,)})
        self.assertEqual(landing_elevation(small_ridge, (26, 18), mover.radius), 0)

    def test_charge_requires_separate_legal_placement(self):
        state = self.initial.model_copy(update={"phase": "charge", "turn": 1})
        state = place(state, R1=(34, 22), B1=(29, 22), B2=(45, 22))
        engine = Engine(state, Random(0), lambda _: None)
        engine.submit(command(state, BeginCharge, "red", unit_id="R1", target_id="B1"))
        pending = engine.state
        self.assertEqual(pending.charge.rolls, (4, 4))
        with self.assertRaisesRegex(ValueError, "finish or forfeit"):
            engine.submit(command(pending, EndPhase, "red"))
        with self.assertRaisesRegex(ValueError, "charge must finish within"):
            engine.submit(command(pending, FinishCharge, "red", destination=(32, 22)))
        self.assertEqual(engine.state, pending)
        engine.submit(command(pending, FinishCharge, "red", destination=(30.6, 22)))
        self.assertIsNone(engine.state.charge)
        self.assertEqual(engine.state.acted_units, ("R1",))

    def test_waypoints_validate_the_whole_route_and_are_logged(self):
        state = self.initial.model_copy(update={"phase": "move", "turn": 1})
        mover = state.get_unit("R1").model_copy(update={"move": 12.0})
        state = state.model_copy(update={"units": (mover, *state.units[1:])})
        engine = Engine(state, Random(0), lambda _: None)
        with self.assertRaisesRegex(ValueError, "obstacle"):
            engine.submit(command(state, Move, "red", unit_id="R1", destination=(14, 17)))
        waypoints = ((11.0, 22.0), (11.0, 17.0))
        commit = engine.submit(command(state, Move, "red", unit_id="R1", destination=(14, 17), waypoints=waypoints))
        self.assertEqual(commit.events[0].effect.waypoints, waypoints)

    def test_combat_alternates_after_two_reaction_passes_and_caps_modifiers(self):
        state = place(self.initial, R1=(31.8, 22), B1=(29, 22))
        modifiers = tuple(Modifier(target_id=uid, stat=stat, delta=3, source=stat, expires_after_turn=1)
                          for uid, stat in (("R1", "hit"), ("R1", "wound"), ("B1", "save")))
        state = state.model_copy(update={"phase": "combat", "turn": 1, "combat_side": "red", "modifiers": modifiers})
        engine = Engine(state, Random(0), lambda _: None)
        engine.submit(command(state, DeclareAttack, "red", attacker_id="R1", target_id="B1"))
        engine.submit(command(engine.state, React, "blue", choice="pass"))
        with patch.object(engine, "roll_d6", side_effect=[(1, 4), (5,), (1,), (5,)]):
            commit = engine.submit(command(engine.state, React, "red", choice="pass"))
        result = commit.events[-1].effect
        self.assertIsInstance(result, AttackResolved)
        self.assertEqual((result.hit_modifier, result.wound_modifier, result.save_modifier), (1, 1, 1))
        self.assertEqual((result.damage_pool, result.blocked_damage, result.damage_allocated), (1, 1, 0))
        self.assertEqual(choose_actions(engine).side, "blue")
        self.assertIsNone(engine.state.pending)

    def test_unit_contests_only_the_objective_chosen_for_it(self):
        points = (Objective(id="left", center=(13, 22), radius=3.5),
                  Objective(id="right", center=(15, 22), radius=3.5))
        board = self.initial.board.model_copy(update={"objectives": points})
        state = self.initial.model_copy(update={"board": board, "phase": "score", "turn": 1})
        engine = Engine(state, Random(0), lambda _: None)
        decision = choose_actions(engine)
        self.assertTrue(all(isinstance(action.command, AllocateObjective) for action in decision.actions))
        engine.submit(decision.select(2))
        commit = engine.submit(command(engine.state, EndPhase, "red"))
        scored = commit.events[0].effect
        self.assertIsInstance(scored, Scored)
        self.assertEqual([(point.objective_id, point.control.red) for point in scored.objectives], [("left", 0), ("right", 2)])


class BattleReplayTests(IsolatedAsyncioTestCase):
    async def test_five_rounds_without_tts_replay_to_identical_state(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "replay.jsonl"
            script = {"red": ScriptPlayer(), "blue": ScriptPlayer()}
            final, _ = await run_match(path, script, 12, initial=load_battle(Battleplan()))
            with path.open(encoding="utf-8") as stream:
                self.assertIn('"format_version":8', stream.readline())
            with (patch.object(Engine, "roll_d6", side_effect=AssertionError("replay must not roll again")),
                  patch.object(Engine, "roll_die", side_effect=AssertionError("replay must not roll again")),
                  patch("arena.battle.plan_formation", side_effect=AssertionError("replay must not plan routes"))):
                self.assertEqual(restore(path), final)
            effects = [event.effect for event, _ in timeline(path) if event]
            self.assertEqual(sum(isinstance(effect, RoundStarted) for effect in effects), 4)
            self.assertEqual(sum(isinstance(effect, TurnStarted) for effect in effects), 10)
            self.assertTrue(any(isinstance(effect, Moved) and effect.elevation == 1.5 for effect in effects))
            self.assertEqual((final.battle_round, final.turn, final.phase), (5, 10, "complete"))

    async def test_unknown_ability_reaches_local_referee_and_records_reason(self):
        initial = load_battle(Battleplan(rounds=1))
        unknown = Ability(id="custom", label="Custom ability")
        unit = initial.get_unit("R1").model_copy(update={"abilities": (unknown,)})
        initial = initial.model_copy(update={"units": (unit, *initial.units[1:])})

        async def referee(state):
            self.assertEqual(state.ruling.ability_id, "custom")
            ruling = command(state, ResolveRuling, state.active_side, stat="hit", reason="Use the local hit modifier")
            with self.assertRaisesRegex(ValueError, "only the local referee"):
                Engine(state, Random(0), lambda _: None).submit(ruling)
            return ruling

        with TemporaryDirectory() as directory:
            script = {"red": ScriptPlayer(), "blue": ScriptPlayer()}
            path = Path(directory) / "unresolved.jsonl"
            with self.assertRaisesRegex(ValueError, "stopped for manual ruling on custom"):
                await run_match(path, script, 12, initial=initial)
            self.assertEqual(restore(path).ruling.ability_id, "custom")
            path = Path(directory) / "resolved.jsonl"
            final, _ = await run_match(path, script, 12, initial=initial, referee=referee)
            self.assertEqual(restore(path), final)
            rulings = [event.effect for event, _ in timeline(path)
                       if event and isinstance(event.effect, AbilityResolved) and event.effect.ability_id == "custom"]
            self.assertEqual(rulings[0].reason, "Use the local hit modifier")
