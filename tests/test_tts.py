import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from xml.etree import ElementTree

from arena.demo import load_scenario
from arena.tts.loopback import loopback
from arena.tts.playback import PlaybackController, TTSPresenter, board_payload
from arena.tts.table import write_save
from arena.tts.transport import Bridge, BridgeError, HOST, NAMESPACE


class TableTests(TestCase):
    def test_self_contained_test_save_has_required_hud(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "TS_Save_1.json"
            write_save(path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            hud = ElementTree.fromstring(f"<UI>{saved['XmlUI']}</UI>")
            ids = {element.attrib.get("id") for element in hud.iter()}
            self.assertTrue({
                "arena_caption", "arena_score", "arena_health", "arena_status",
                "arena_play_pause", "arena_step", "arena_slower", "arena_faster", "arena_pace",
            } <= ids)
            for fn in ("function onExternalMessage", "function togglePause", "function stepPlayback",
                       "function slowerPlayback", "function fasterPlayback"):
                self.assertIn(fn, saved["LuaScript"])
            self.assertEqual(saved["ObjectStates"], [])
            with self.assertRaises(FileExistsError):
                write_save(path)

    def test_test_board_obstacle_placement_follows_footprint(self):
        board = board_payload(load_scenario().board)
        self.assertEqual((board["width"], board["height"]), (60, 44))
        self.assertEqual(board["terrain"][0]["blocks"], [[12.0, 18.0, 17.0, 19.0]])
        self.assertEqual(len(board["terrain"][1]["blocks"]), 3)
        self.assertEqual(len(board["objectives"]), 3)


class TransportTests(IsolatedAsyncioTestCase):
    async def test_uses_callback_socket_and_correlates_fragmented_responses(self):
        received = []

        async def fake_tts(reader, writer):
            wire = await reader.read()
            message = json.loads(wire)
            body = message["customMessage"]
            received.append(body["operation"])
            if body["operation"] == "inspect":
                self.assertIn("中文战报".encode(), wire)
                self.assertEqual(json.loads(body["body"])["text"], "中文战报")
            writer.close()
            await writer.wait_closed()
            response = {
                "namespace": NAMESPACE, "id": body["id"], "ok": body["operation"] == "inspect",
                "body": json.dumps({"error": "Event gap", "version": 8}),
            }
            _, callback = await asyncio.open_connection(HOST, editor_port)
            data = json.dumps({"messageID": 4, "customMessage": response}).encode()
            callback.write(data[:15])
            await callback.drain()
            await asyncio.sleep(0.01)
            callback.write(data[15:])
            await callback.drain()
            callback.close()
            await callback.wait_closed()

        async with await asyncio.start_server(fake_tts, HOST, 0) as server:
            tts_port = server.sockets[0].getsockname()[1]
            async with Bridge(tts_port=tts_port, editor_port=0, timeout=1) as bridge:
                editor_port = bridge._server.sockets[0].getsockname()[1]
                self.assertEqual((await bridge.request("inspect", text="中文战报"))["version"], 8)
                with self.assertRaisesRegex(BridgeError, "Event gap"):
                    await bridge.request("advance")
        self.assertEqual(received, ["inspect", "advance"])

    async def test_playback_controls_support_step_pause_and_pace_changes(self):
        state = load_scenario()
        async with loopback() as (peer, bridge):
            presenter = TTSPresenter(bridge, pace=0.45)
            await presenter.start(state)
            controller = PlaybackController(presenter, pace=0.45, paused=True)
            await controller.sync()
            self.assertEqual(peer.playback["button"], "继续")
            self.assertEqual(peer.playback["label"], "暂停 | 0.45秒")

            # Ignore stale session controls; accept current session step + pace adjustments.
            bridge.playback_controls.put_nowait({"session": "wrong", "action": "step"})
            waiter = asyncio.create_task(controller.wait_next())
            await asyncio.sleep(0.02)
            self.assertFalse(waiter.done())

            # Adjust speed while paused, then step once.
            bridge.playback_controls.put_nowait({"session": presenter.session, "action": "slower"})
            await asyncio.sleep(0.02)
            self.assertFalse(waiter.done())
            self.assertEqual(controller.pace, 0.8)
            self.assertEqual(peer.playback["label"], "暂停 | 0.8秒")

            bridge.playback_controls.put_nowait({"session": presenter.session, "action": "step"})
            await asyncio.wait_for(waiter, timeout=1)
            self.assertTrue(controller.paused)

            # Next wait stays paused until Resume is clicked, then resumes immediately.
            waiter2 = asyncio.create_task(controller.wait_next())
            await asyncio.sleep(0.02)
            self.assertFalse(waiter2.done())
            bridge.playback_controls.put_nowait({"session": presenter.session, "action": "faster"})
            bridge.playback_controls.put_nowait({"session": presenter.session, "action": "toggle_pause"})
            await asyncio.wait_for(waiter2, timeout=1)
            self.assertFalse(controller.paused)
            self.assertEqual(controller.pace, 0.45)
            self.assertEqual(peer.playback["button"], "暂停")
            self.assertEqual(peer.playback["label"], "播放 | 0.45秒")
