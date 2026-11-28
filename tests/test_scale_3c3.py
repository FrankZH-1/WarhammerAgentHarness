import asyncio
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from PIL import Image

from arena.agent import DeepSeekPlayer, ModelChoice, usage_metrics
from arena.benchmark_3c3 import check_recovery, measure_transport, paid_test
from arena.demo import load_scenario
from arena.engine import Engine, apply_event
from arena.live import choose_actions
from arena.match_cli import summarize
from arena.model import LiveState, Moved, RecordedEvent
from arena.prompt import MatchPrompt, dynamic_context
from arena.render import render_png
from arena.replay import presentation_timeline
from arena.scale_3c3 import build_replay, decisions, scenario, tabletop
from arena.tts.loopback import loopback
from arena.tts.playback import TTSPresenter
from arena.tts.scene import SceneLayout, project
from arena.tts.transport import Bridge, BridgeError, HOST, MAX_CALLBACK
from arena.visuals import action_cue


class PromptAndImageTests(TestCase):
    def test_canonical_system_is_shared_by_both_sides_and_phases(self):
        windows = decisions(120)
        shared = MatchPrompt.build(windows[0].state, ModelChoice.model_json_schema())
        players = [DeepSeekPlayer("", match_prompt=shared), DeepSeekPlayer("")]
        requests = [players[n % 2].build_request(window, "Try again") for n, window in enumerate(windows)]
        self.assertEqual({request["messages"][0]["content"] for request in requests}, {shared.system})
        self.assertIn("Return only JSON", shared.system)
        spec = json.loads(shared.system.split("\n", 1)[1])
        self.assertTrue(any(feature["obscuring"] for feature in spec["board"]["terrain"]))
        self.assertEqual(len(spec["units"]), 24)
        self.assertLess(len(spec["loadouts"]), 24)
        user = json.loads(requests[-1]["messages"][-1]["content"])
        self.assertEqual(user["previous_error"], "Try again")
        self.assertEqual(user["previous_action"]["step"], 7)
        self.assertEqual(user["legal_actions"], {str(i): a.label for i, a in enumerate(windows[-1].actions, 1)})
        self.assertNotIn("/line/", requests[-1]["messages"][-1]["content"])
        self.assertLessEqual(len(user["distances"]), 4)

    def test_png_remains_last_and_renders_movement_from_committed_before_state(self):
        before, effects = scenario(60)
        movement = effects[0]
        after = apply_event(before, RecordedEvent(seq=1, effect=movement))
        cue = action_cue(movement, before, after)
        self.assertEqual(cue.source, before.get_unit(movement.unit_id).position)
        self.assertEqual(cue.target, after.get_unit(movement.unit_id).position)
        decision = replace(choose_actions(Engine(after, Random(0), lambda _: None)), action_cue=cue)
        with Image.open(BytesIO(render_png(after, focus_unit_id=cue.unit_id, action_cue=cue))) as image:
            self.assertEqual(image.size, (1024, 768))
        request = DeepSeekPlayer("", vision=True).build_request(decision)
        self.assertEqual([row["type"] for row in request["messages"][1]["content"]], ["text", "image_url"])

    def test_partial_provider_fields_remain_unknown_and_report_coverage(self):
        self.assertEqual(usage_metrics({"prompt_tokens": 50, "prompt_cache_hit_tokens": 20})["uncached_input_tokens"], 30)
        self.assertIsNone(usage_metrics({"prompt_tokens": 50})["uncached_input_tokens"])
        rows = [{"status": "accepted", "model": "deepseek-flash", "latency_ms": 60, "side": "red", "window": "one",
                 "prompt_tokens": 50, "cached_tokens": 20, "uncached_input_tokens": 30, "completion_tokens": 3},
                {"status": "rejected", "model": "deepseek-flash", "latency_ms": 120, "side": "red", "window": "one",
                 "prompt_tokens": 30}]
        totals = summarize(rows, None)
        self.assertEqual((totals["cache_hit_rate"], totals["cache_hit_rate_reported_calls"]), (.4, 1))
        self.assertEqual((totals["uncached_input_tokens"], totals["latency_p95_ms"], totals["model_legal_rate"]), (30, 120, .5))
        self.assertIsNone(totals["estimated_cost_usd"])
        self.assertIsNone(summarize([], None)["uncached_input_tokens"])

    def test_paid_benchmark_stops_after_provider_failure(self):
        cell = decisions(60)[0]
        fake = {"60-stable": ([(cell, DeepSeekPlayer("").build_request(cell))] * 8, {})}
        with (TemporaryDirectory() as temp, patch("arena.benchmark_3c3.read_api_key", return_value="test"),
              patch("arena.benchmark_3c3.request_completion", side_effect=ValueError("HTTP 402")) as calls):
            report = paid_test(fake, True, Path(temp))
        self.assertEqual((report["status"], report["requests"], calls.call_count), ("interrupted", 1, 1))
        self.assertIsNone(report["cells"]["60-stable"]["all"]["prompt_tokens"])


class SceneTests(IsolatedAsyncioTestCase):
    async def test_benchmark_frames_have_strict_delta_ack_and_recover(self):
        for count in (60, 120):
            with self.subTest(count=count), TemporaryDirectory() as temp:
                path = Path(temp) / "fixture.jsonl"
                final = build_replay(path, count)
                rows = tuple(presentation_timeline(path))
                self.assertEqual(rows[-1][1], final)
                delta_metrics = await measure_transport(rows, full=False, repetitions=1)
                full_metrics = await measure_transport(rows, full=True, repetitions=1)
                self.assertLess(delta_metrics["callback_mean_bytes"], full_metrics["callback_mean_bytes"])
                self.assertGreater(delta_metrics["snapshot_callback_headroom_bytes"], 0)
                self.assertTrue(all((await check_recovery(rows)).values()))

    async def test_grave_return_reuses_object_and_manifestations_are_removed(self):
        state, effects = scenario(60)
        board_object = "objective/" + state.board.objectives[0].id
        casualty = effects[3].removed_model_ids[0]
        key = f"model/{casualty}"
        async with loopback() as (peer, bridge):
            presenter = TTSPresenter(bridge)
            initial = await presenter.start(state)
            guid = initial["objects"][key]["guid"]
            for index, effect in enumerate(effects, 1):
                event = RecordedEvent(seq=index, effect=effect)
                state = apply_event(state, event)
                response = await presenter.advance(event, state)
                if index == 1:
                    self.assertEqual(peer.paths[-1]["order"], "sequential")
                    self.assertTrue(all(len(row["legs"]) == 2 for row in peer.paths[-1]["routes"]))
                if index == 3:
                    self.assertEqual(peer.cue["kind"], "shoot")
                if index == 4:
                    self.assertIsNone(peer.cue)
                    self.assertGreater(response["objects"][key]["z"], state.board.height * .4 / 2)
                if index == 6:
                    self.assertEqual(response["objects"][key]["guid"], guid)
                    self.assertLess(response["objects"][key]["z"], state.board.height * .4 / 2)
                if index == 8:
                    self.assertIn("model/reserve:scale-orb/1", response["objects"])
                    self.assertEqual(peer.cue["kind"], "summon")
                if index == 9:
                    self.assertEqual(response["removed_keys"], ["model/reserve:scale-orb/1"])
                    self.assertNotIn("model/reserve:scale-orb/1", peer.objects)
                self.assertEqual(peer.objects[board_object]["guid"], initial["objects"][board_object]["guid"])

    async def test_unit_keys_and_model_keys_can_coexist_and_yaw_is_projected(self):
        state = tabletop(60)
        single = load_scenario().units[0].model_copy(update={"id": "unit-test-single", "position": (29, 3)})
        state = state.model_copy(update={"units": (*state.units, single)})
        actors = project(state, SceneLayout.build(state)).actors
        self.assertIn("unit/unit-test-single", actors)
        self.assertEqual(sum(key.startswith("model/") for key in actors), 60)
        keyed = f"model/{state.units[1].models[0].model_id}"
        self.assertEqual(actors[keyed]["yaw"], 270)
        self.assertGreater(actors[keyed]["scale"][0], actors[keyed]["scale"][2])
        async with loopback() as (peer, bridge):
            response = await TTSPresenter(bridge).start(state)
            self.assertEqual(response["objects"][keyed]["yaw"], 270)
            self.assertEqual(peer.objects["unit/unit-test-single"]["locked"], True)

    async def test_legacy_single_model_path_keeps_old_unit_key(self):
        state = LiveState.model_validate(load_scenario().model_dump())
        unit = state.units[0]
        event = RecordedEvent(seq=1, effect=Moved(unit_id=unit.id, destination=(10, 22)))
        async with loopback() as (_, bridge):
            presenter = TTSPresenter(bridge)
            await presenter.start(state)
            result = await presenter.advance(event, apply_event(state, event))
        self.assertEqual(set(result["objects"]), {f"unit/{unit.id}"})

    async def test_oversized_callback_fails_instead_of_timing_out(self):
        async def send(reader, writer):
            await reader.read()
            _, callback = await asyncio.open_connection(HOST, bridge.callback_port)
            callback.write(b"{" + b"x" * MAX_CALLBACK)
            await callback.drain()
            callback.close()
            await callback.wait_closed()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_server(send, HOST, 0) as server:
            async with Bridge(tts_port=server.sockets[0].getsockname()[1], editor_port=0, timeout=2) as bridge:
                with self.assertRaisesRegex(BridgeError, "exceeds 262144 bytes"):
                    await bridge.request("inspect")

    async def test_standalone_player_freezes_prompt_on_first_forced_window_without_calling_provider(self):
        opening = decisions(60)[0]
        decision = replace(opening, actions=(opening.actions[-1],))
        player = DeepSeekPlayer("")
        with patch.object(player, "_request", side_effect=AssertionError("forced action called provider")):
            await player.choose(decision, "")
        self.assertEqual(player.match_prompt, MatchPrompt.build(decision.state, ModelChoice.model_json_schema()))

    async def test_waypoint_animation_survives_an_unchanged_terminal_pose(self):
        state = LiveState.model_validate(load_scenario().model_dump())
        unit = state.units[0]
        event = RecordedEvent(seq=1, effect=Moved(unit_id=unit.id, destination=unit.position,
                                                  waypoints=((unit.position[0] + 1, unit.position[1]),)))
        async with loopback() as (peer, bridge):
            presenter = TTSPresenter(bridge)
            await presenter.start(state)
            result = await presenter.advance(event, apply_event(state, event))
        key = f"unit/{unit.id}"
        self.assertIn(key, result["objects"])
        self.assertEqual(peer.paths[0]["routes"][0]["key"], key)
        self.assertEqual(len(peer.paths[0]["routes"][0]["legs"]), 2)

    async def test_old_single_model_save_negotiates_legacy_full_protocol(self):
        from arena.tts.loopback import ScenePeer

        class LegacyPeer(ScenePeer):
            def handle(self, operation, body):
                if operation == "inspect":
                    return {"session": self.session, "version": self.version, "objects": {}}
                if operation not in {"snapshot", "advance"} or "scene_protocol" in body or "state" not in body:
                    raise ValueError("legacy operation mismatch")
                if operation == "snapshot":
                    self.board = body["board"]
                    self.build_static(self.board)
                state = body["state"]
                for row in state["units"]:
                    x, y = row["position"]
                    key = f"unit/{row['id']}"
                    self.objects[key] = self.entry(key, ((x - self.board["width"] / 2) * .4, 1.29,
                                                        (y - self.board["height"] / 2) * .4),
                                                   description=f"{row['health']}/{row['max_health']} HP")
                self.version, self.session = state["version"], body["session"]
                return {"session": self.session, "version": self.version, "objects": self.objects,
                        "health": " ".join(f"{row['id']} {row['health']}/{row['max_health']}" for row in state["units"]),
                        "score": f"RED {state['vp']['red']} VP  |  BLUE {state['vp']['blue']} VP  |  Event {self.version}",
                        "caption": body.get("caption", ""), "camera_directed": 0}

        state = LiveState.model_validate(load_scenario().model_dump())
        event = RecordedEvent(seq=1, effect=Moved(unit_id=state.units[0].id, destination=(10, 22)))
        async with loopback(LegacyPeer()) as (_, bridge):
            presenter = TTSPresenter(bridge)
            self.assertNotIn("scene_protocol", await presenter.start(state))
            result = await presenter.advance(event, apply_event(state, event))
        self.assertEqual(result["version"], 1)
        self.assertIn(f"unit/{state.units[0].id}", result["objects"])
