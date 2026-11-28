import asyncio
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from arena.agent import DeepSeekPlayer
from arena.demo import load_scenario
from arena.engine import Engine
from arena.live import TerminalPlayer, ScriptPlayer, choose_actions, run_match
from arena.match_cli import summarize
from arena.model import LiveState
from arena.replay import restore
from arena.tts.player import TTSPlayer


class LiveEngineTests(TestCase):
    def test_cost_estimates_requires_complete_usage(self):
        row = {
            "side": "red", "window": "1:move:0", "model": "deepseek-flash", "status": "accepted",
            "prompt_tokens": 1_000_000, "cached_tokens": 500_000, "completion_tokens": 100_000,
        }
        self.assertEqual(summarize([row], 1)["estimated_cost_usd"], {"off_peak": 0.1365, "peak": 0.273})
        self.assertIsNone(summarize([row, {**row, "cached_tokens": None}], 1)["estimated_cost_usd"])

    def test_move_does_not_end_phase_and_stale_command_is_rejected(self):
        state = LiveState.model_validate(load_scenario().model_dump())
        journal = []
        engine = Engine(state, Random(12), journal.append)
        old = choose_actions(engine)
        first = old.move("R1", 21, 22)
        commit = engine.submit(first)
        self.assertEqual(engine.submit(first), commit)
        self.assertEqual(len(journal), 1)
        self.assertEqual(engine.state.phase, "move")
        with self.assertRaisesRegex(ValueError, "stale"):
            engine.submit(old.actions[-1].command)
        second = choose_actions(engine).move("R2", 15, 30)
        engine.submit(second)
        self.assertEqual(engine.state.acted_units, ("R1", "R2"))
        engine.submit(choose_actions(engine).actions[-1].command)
        self.assertEqual(engine.state.phase, "attack")
        self.assertEqual(engine.state.acted_units, ())


class LiveFlowTests(IsolatedAsyncioTestCase):
    async def test_terminal_invalid_move_and_v2_roundtrip(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "replay.jsonl"
            commands = iter(["R1 70 22", "R1 21 22", "R2 15 30"] + ["1"] * 20)
            state, _ = await run_match(
                path, {"red": TerminalPlayer(lambda _: next(commands)), "blue": ScriptPlayer()}, 12,
            )
            self.assertEqual(restore(path), state)
            records = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(records[0]["format_version"], 2)
            self.assertEqual(records[1]["command"]["destination"], [21.0, 22.0])
            self.assertEqual(state.turn, 2)
            self.assertEqual(state.phase, "complete")

    async def test_model_shape_unauthorized_option_and_timeout_fall_back(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "replay.jsonl"
            player = DeepSeekPlayer("fake-key-for-test", vision=True, call_limit=3)
            actual_response = {"choices": [{"message": {"content": '{"option":999}'}}],
                               "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
            with patch.object(player, "_request", side_effect=[
                {"choices": [{"message": {"content": "bad JSON"}}]},
                actual_response, TimeoutError("timeout injected"),
            ]) as stub:
                state, _ = await run_match(path, {"red": player, "blue": ScriptPlayer()}, 12)
            self.assertEqual(state.phase, "complete")
            self.assertEqual(stub.call_count, 3)
            self.assertTrue(stub.call_args_list[0].args[0]["messages"][1]["content"][1]
                            ["image_url"]["url"].startswith("data:image/png;base64,"))
            self.assertEqual([row["status"] for row in player.calls[:4]],
                             ["rejected", "rejected", "rejected", "fallback"])
            self.assertEqual(restore(path), state)

    async def test_tts_player_ignores_stale_input_and_returns_a_custom_move(self):
        state = LiveState.model_validate(load_scenario().model_dump())
        decision = choose_actions(Engine(state, Random(12), lambda _: None))

        class FakePresenter:
            session = "active-session"

            def __init__(self):
                self.bridge = self
                self.player_actions = asyncio.Queue()

            async def request(self, _operation, **_payload):
                return {}

            async def flush(self):
                pass

        presenter = FakePresenter()
        action = {
            "session": presenter.session, "window_id": state.window_id, "state_version": state.version,
            "side": "red", "source": "host", "unit_id": "R1", "destination": [21, 22],
        }
        presenter.player_actions.put_nowait({**action, "session": "previous-session"})
        presenter.player_actions.put_nowait(action)
        result = await TTSPlayer(presenter).choose(decision, "")
        self.assertEqual(result.command.destination, (21, 22))
