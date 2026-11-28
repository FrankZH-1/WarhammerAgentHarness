import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import TestCase

from PIL import Image

from arena.demo import DEFAULT_SEED, load_scenario, run_demo
from arena.engine import Engine
from arena.model import (
    AttackResolved, DeclareAttack, Move, React, Score, State,
)
from arena.replay import RECORD, restore
from arena.spectator import MockSpectator


def command_args(state: State, command_id: str, side="red") -> dict:
    return {"id": command_id, "state_version": state.version,
            "window_id": state.window_id, "side": side}


class PhaseOneTests(TestCase):
    def setUp(self):
        self.initial = load_scenario()
        self.commits = []
        self.engine = Engine(self.initial, Random(DEFAULT_SEED), self.commits.append)

    def move(self):
        return self.engine.submit(Move(
            **command_args(self.initial, "move"), unit_id="R1", destination=(21.0, 22.0),
        ))

    def declare_attack(self):
        self.move()
        return self.engine.submit(DeclareAttack(
            **command_args(self.engine.state, "attack"), attacker_id="R1", target_id="B1",
        ))

    def react(self, command_id, side, choice):
        return self.engine.submit(React(
            **command_args(self.engine.state, command_id, side), choice=choice,
        ))

    def test_rejects_path_through_obstacle_with_clear_destination(self):
        with self.assertRaisesRegex(ValueError, "intersects obstacle"):
            self.engine.submit(Move(
                **command_args(self.initial, "cross-wall"), unit_id="R1", destination=(14.0, 17.0),
            ))
        self.assertEqual(self.engine.state, self.initial)
        self.assertEqual(self.commits, [])

    def test_rejects_overlap_and_excessive_distance(self):
        for destination, message in [((15.0, 27.0), "intersects unit"), ((23.0, 22.0), "exceeds")]:
            with self.subTest(destination=destination), self.assertRaisesRegex(ValueError, message):
                self.engine.submit(Move(
                    **command_args(self.initial, "invalid"), unit_id="R1", destination=destination,
                ))
        self.assertEqual(self.engine.state.version, 0)

    def test_duplicate_commands_and_stale_windows(self):
        commit = self.move()
        self.assertEqual(self.engine.submit(commit.command), commit)
        self.assertEqual(self.engine.state.version, 1)
        self.assertEqual(len(self.commits), 1)
        with self.assertRaisesRegex(ValueError, "different request"):
            self.engine.submit(commit.command.model_copy(update={"destination": (20.0, 22.0)}))
        with self.assertRaisesRegex(ValueError, "window is stale"):
            self.engine.submit(commit.command.model_copy(update={"id": "old-window"}))

    def test_out_of_range_attack_is_rejected(self):
        self.move()
        with self.assertRaisesRegex(ValueError, "out of range"):
            self.engine.submit(DeclareAttack(
                **command_args(self.engine.state, "too-far"), attacker_id="R1", target_id="B2",
            ))
        self.assertEqual(self.engine.state.phase, "attack")
        self.assertEqual(self.engine.state.version, 1)

    def test_reaction_resets_pass_count_and_ward_filters_damage_points(self):
        self.declare_attack()
        with self.assertRaisesRegex(ValueError, "no reaction window"):
            self.react("too-early", "blue", "guard")
        self.react("red-pass", "red", "pass")
        guard = self.react("blue-guard", "blue", "guard")
        self.assertEqual(self.engine.submit(guard.command), guard)
        self.assertEqual(self.engine.state.cp.blue, 0)
        self.react("red-pass-again", "red", "pass")
        self.assertEqual(self.engine.state.phase, "reaction")
        self.assertEqual(self.engine.state.get_unit("B1").health, 5)
        commit = self.react("blue-pass", "blue", "pass")
        outcome = commit.events[-1].effect
        self.assertIsInstance(outcome, AttackResolved)
        self.assertEqual((outcome.damage_pool, outcome.blocked_damage, outcome.damage_allocated), (2, 1, 1))
        self.assertEqual(len(outcome.ward_rolls), 2)
        self.assertEqual(self.engine.submit(commit.command), commit)
        self.assertEqual(self.engine.state.get_unit("B1").health, 4)
        self.assertEqual(self.engine.state.phase, "score")

        score = self.engine.submit(Score(**command_args(self.engine.state, "score")))
        self.assertEqual(self.engine.submit(score.command), score)
        self.assertEqual((self.engine.state.vp.red, self.engine.state.vp.blue), (1, 1))

    def test_spectator_gap_requires_resync(self):
        viewer = MockSpectator()
        viewer.connect(self.initial)
        later = self.declare_attack().events[0]
        self.assertFalse(viewer.receive(later))
        self.assertFalse(viewer.online)
        self.assertEqual(viewer.state, self.initial)
        viewer.connect(self.engine.state)
        self.assertFalse(viewer.receive(later))
        next_event = self.react("red-pass", "red", "pass").events[0]
        self.assertTrue(viewer.receive(next_event))
        self.assertEqual(viewer.state, self.engine.state)

    def test_demo_is_reproducible_and_validates_replay_sequence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            left, right = root / "left", root / "right"
            result = run_demo(left)
            self.assertEqual(result, run_demo(right))
            self.assertTrue(result.spectator_reconnected)
            self.assertEqual(result.final, restore(left / "replay.jsonl"))
            self.assertEqual(result.final, State.model_validate_json((left / "final.json").read_bytes()))
            for artifact in ("initial.png", "final.png", "final.json", "replay.jsonl"):
                self.assertEqual((left / artifact).read_bytes(), (right / artifact).read_bytes())
            for artifact in ("initial.png", "final.png"):
                with Image.open(left / artifact) as image:
                    self.assertEqual(image.size, (1024, 768))
                    image.verify()

            lines = (left / "replay.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 8)
            self.assertEqual(RECORD.validate_json(lines[0]).initial, self.initial)
            record = json.loads(lines[1])
            record["events"][0]["seq"] = 2
            lines[1] = json.dumps(record)
            corrupt = root / "invalid.jsonl"
            corrupt.write_text("\n".join(lines), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid replay at line 2"):
                restore(corrupt)
