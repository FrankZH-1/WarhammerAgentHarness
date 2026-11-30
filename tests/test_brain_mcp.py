"""Real stdio MCP and symlinked CLI checks for the local v13 Harness bridge."""

from itertools import product
import json
import os
from pathlib import Path
from queue import Empty, Queue
from random import Random
import re
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
import unittest

from arena.brain import tools
from arena.engine import Engine
from arena.replay import HEADERS, RECORD, restore
from test_brain_session import start_args, subprocess_response
from test_brain_tools import SCREEN, championship, store_fixture, unit

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents" / "skills" / "warhammer-commander"
SCRIPT = SKILL / "scripts" / "arena_cli.sh"
TACTICAL_MODELS = {
    "intel_brief": tools.IntelArgs, "evaluate_strike": tools.StrikeArgs, "design_screen": tools.ScreenArgs,
    "design_hold_or_stage": tools.HoldArgs, "simulate_double_turn_risk": tools.DoubleArgs,
    "evaluate_micro_and_cp": tools.MicroArgs,
}
TYPES = {"session_state", "session_commit", *TACTICAL_MODELS}
END = object()


class Client:
    """A subprocess with a drain thread so a missing response fails with a deadline."""

    def __init__(self, test, *, timeout=20):
        self.test = test
        self.timeout = timeout
        self.serial = 0
        self.responses = Queue()
        self.stderr = TemporaryFile()
        self.process = subprocess.Popen([sys.executable, "-B", "-m", "arena.brain.mcp_server"], cwd=ROOT,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr)
        test.addCleanup(self.close)
        self.reader = Thread(target=self.read_responses, daemon=True)
        self.reader.start()

    def read_responses(self):
        for line in self.process.stdout:
            self.responses.put(line)
        self.responses.put(END)

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)
        self.reader.join(timeout=5)
        self.process.stdout.close()
        self.stderr.close()

    def read(self):
        try:
            response = self.responses.get(timeout=self.timeout)
        except Empty:
            self.test.fail(f"MCP response timed out after {self.timeout} seconds (request {self.serial})")
        self.test.assertIsNot(response, END, "MCP exited before returning a response")
        value = json.loads(response.decode("utf-8"))
        for item in value if isinstance(value, list) else (value,):
            self.test.assertEqual(item["jsonrpc"], "2.0")
        return value

    def send(self, item):
        self.send_bytes(json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")

    def send_bytes(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def call(self, method, params=None):
        self.serial += 1
        request = {"jsonrpc": "2.0", "id": self.serial, "method": method}
        if params is not None:
            request["params"] = params
        self.send(request)
        response = self.read()
        self.test.assertEqual(response["id"], self.serial)
        return response

    def initialize(self, version="2025-03-26"):
        result = self.call("initialize", {"protocolVersion": version, "capabilities": {},
                                          "clientInfo": {"name": "offline-test", "version": "1"}})["result"]
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def tool(self, name, root, *, error=False, **arguments):
        reply = self.call("tools/call", {"name": name, "arguments": {"session_dir": str(root), **arguments}})
        self.test.assertIn("result", reply, reply)
        result = reply["result"]
        self.test.assertEqual(error, result.get("isError", False), result)
        self.test.assertEqual(len(result["content"]), 1)
        self.test.assertEqual("text", result["content"][0]["type"])
        payload = json.loads(result["content"][0]["text"], parse_constant=lambda constant: self.test.fail(constant))
        raw = json.dumps(payload, ensure_ascii=False)
        for token in ('"seed"', '"rng"', '"rng_state"', ".engine_", ".session.lock", str(root)):
            self.test.assertNotIn(token, raw)
        public_data = {key: value for key, value in payload.items() if key != "recent_events"}
        for key in ('"rolls"', '"die"'):
            self.test.assertNotIn(key, json.dumps(public_data))
        if error:
            self.test.assertEqual({"status", "reason"}, set(payload))
        return payload


class ProtocolTests(unittest.TestCase):
    def test_supported_versions_fallback_and_notifications_silent(self):
        client = Client(self)
        for version, expected in (("2024-11-05", "2024-11-05"), ("2025-03-26", "2025-03-26"),
                                  ("2025-06-18", "2025-06-18"), ("2099-01-01", "2025-06-18")):
            with self.subTest(version=version):
                result = client.initialize(version)
                self.assertEqual(expected, result["protocolVersion"])
                self.assertEqual({"tools": {}}, result["capabilities"])
                self.assertEqual("warhammer-arena", result["serverInfo"]["name"])
                client.send({"jsonrpc": "2.0", "method": "notifications/unknown", "params": {"note": "你好"}})
                with self.assertRaises(Empty):
                    client.responses.get(timeout=.05)
                self.assertEqual({}, client.call("ping")["result"])

    def test_parse_request_method_and_parameter_errors(self):
        client = Client(self)
        for raw, code in ((b"{\n", -32700), (b"\xff\n", -32700), (b'{"n":NaN}\n', -32700),
                          (b'{"n":1e999}\n', -32700), (b"[]\n", -32600),
                          (b'{"jsonrpc":"1.0","id":0,"method":"ping"}\n', -32600),
                          (b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n', -32600)):
            with self.subTest(raw=raw):
                client.send_bytes(raw)
                reply = client.read()
                self.assertIsNone(reply["id"])
                self.assertEqual(code, reply["error"]["code"])
        self.assertEqual(-32601, client.call("missing")["error"]["code"])
        for method, params in (("initialize", {"protocolVersion": True}), ("ping", []), ("tools/list", {"cursor": "bad"}),
                               ("tools/call", {}), ("tools/call", {"name": "session_state", "arguments": []})):
            with self.subTest(method=method, params=params):
                self.assertEqual(-32602, client.call(method, params)["error"]["code"])
        client.send({"jsonrpc": "2.0", "method": "ping", "id": "字符串"})
        self.assertEqual("字符串", client.read()["id"])

    def test_batch_reads_baseline_and_rejects_batch_in_june_version(self):
        client = Client(self)
        client.initialize()
        batch = [{"jsonrpc": "2.0", "method": "notifications/unknown"},
                 {"jsonrpc": "2.0", "id": 14, "method": "ping"}]
        client.send(batch)
        self.assertEqual([{"jsonrpc": "2.0", "id": 14, "result": {}}], client.read())
        client.initialize("2025-06-18")
        client.send(batch)
        self.assertEqual(-32600, client.read()["error"]["code"])

    def test_catalog_matches_existing_models_and_cross_field_validators(self):
        client = Client(self)
        client.initialize()
        listed = client.call("tools/list")["result"]["tools"]
        self.assertEqual(8, len(listed))
        catalog = {row["name"]: row["inputSchema"] for row in listed}
        self.assertEqual(TYPES, set(catalog))
        for name, schema in catalog.items():
            with self.subTest(tool=name):
                self.assertEqual("object", schema["type"])
                self.assertFalse(schema["additionalProperties"])
                self.assertIn("session_dir", schema["required"])
                self.assertEqual("string", schema["properties"]["session_dir"]["type"])
                if name in TACTICAL_MODELS:
                    model = TACTICAL_MODELS[name].model_json_schema()
                    actual = {key: value for key, value in schema["properties"].items() if key != "session_dir"}
                    if name == "simulate_double_turn_risk":
                        self.assertTrue(actual["draft_proposal_ids"].pop("uniqueItems"))
                    self.assertEqual(model["properties"], actual)
                    self.assertEqual(set(model.get("required", [])), set(schema["required"]) - {"session_dir"})
        self.assertEqual([{"required": ["option"]}, {"required": ["proposal_id"]}],
                         catalog["session_commit"]["oneOf"])
        self.assertEqual(2, len(catalog["design_hold_or_stage"]["oneOf"]))
        self.assertEqual(["unit_id"], catalog["evaluate_micro_and_cp"]["then"]["required"])

    def test_real_calls_all_eight_and_opaque_tool_failures(self):
        client = Client(self)
        client.initialize()
        with TemporaryDirectory(prefix="战术 H3 ") as tmp:
            root = Path(tmp)
            store_fixture(root, championship())
            initial = client.tool("session_state", root, render_png=True, auto_advance=False)
            self.assertEqual("latest.png", initial["png_path"])
            self.assertTrue((root / "latest.png").is_file())
            inputs = {
                "intel_brief": {"side": "red"},
                "evaluate_strike": {"unit_id": "r-lance", "target_id": "b-archers", "after_move": False},
                "design_screen": SCREEN,
                "design_hold_or_stage": {"unit_id": "r-screen", "objective_id": "center"},
                "simulate_double_turn_risk": {"draft_proposal_ids": []},
                "evaluate_micro_and_cp": {"kind": "retreat", "unit_id": "r-screen"},
            }
            responses = {name: client.tool(name, root, **args) for name, args in inputs.items()}
            self.assertTrue(all(row["status"] == "ok" for row in responses.values()))
            key = responses["design_screen"]["result"]["proposal_id"]
            self.assertIn(key, responses["design_screen"]["proposal_ids"])
            submitted = client.tool("session_commit", root, window_id=initial["window_id"], proposal_id=key,
                                    commentary="屏护完成", request_id="test-screen", auto_advance=False)
            self.assertGreater(submitted["state_version"], initial["state_version"])
            retried = client.tool("session_commit", root, window_id=initial["window_id"], proposal_id=key,
                                  commentary="屏护完成", request_id="test-screen", auto_advance=False)
            self.assertTrue(retried["request_replayed"])
            cases = (
                ("session_start", {}, "unknown_tool"),
                ("window_info", {}, "unknown_tool"),
                ("session_state", {"render_png": 1}, "invalid_tool_arguments"),
                ("session_state", {"seed": 12}, "invalid_tool_arguments"),
                ("session_commit", {"window_id": initial["window_id"], "option": True}, "invalid_tool_arguments"),
                ("session_commit", {"window_id": initial["window_id"], "option": 1, "proposal_id": key},
                 "invalid_tool_arguments"),
                ("session_commit", {"window_id": initial["window_id"], "option": 1}, "stale_window"),
                ("design_hold_or_stage", {"unit_id": "r-screen"}, "invalid_tool_arguments"),
                ("simulate_double_turn_risk", {"draft_proposal_ids": ["x", "x"]}, "invalid_tool_arguments"),
                ("evaluate_micro_and_cp", {"kind": "split_attack"}, "invalid_tool_arguments"),
            )
            for name, args, reason in cases:
                with self.subTest(tool=name, reason=reason):
                    self.assertEqual(reason, client.tool(name, root, error=True, **args)["reason"])
            missing = client.tool("session_state", root / "missing", error=True)
            self.assertIn(missing["status"], {"error", "recovery_required"})

    def test_staging_footprints_encode_as_json_booleans(self):
        client = Client(self)
        client.initialize()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = championship()
            screen = unit("r-screen", "red", (8., 14.), health=1)
            store_fixture(root, state.model_copy(update={"units": (*state.units[:2], screen, *state.units[3:])}))
            result = client.tool("design_hold_or_stage", root, unit_id="r-screen", behind_ally_id="r-main")
            self.assertTrue(result["proposal_ids"])
            for landing in result["result"]["landings"]:
                self.assertIs(landing["behind_ally"], True)


class HarnessSkillTests(unittest.TestCase):
    def test_frontmatter_and_single_skill_entrypoint(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        match = re.fullmatch(r"---\nname: ([a-z0-9-]+)\ndescription: ([^\n]+)\n---\n(.+)", text, re.DOTALL)
        self.assertIsNotNone(match)
        name, description, body = match.groups()
        self.assertEqual(SKILL.name, name)
        self.assertTrue(description.startswith("Run an existing local Warhammer"))
        self.assertIn("scripts/arena_cli.sh", body)
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_cli_launcher_direct_and_linked_from_outside_repository(self):
        with TemporaryDirectory(prefix="战锤 H3 链接 ") as tmp:
            root = Path(tmp)
            session_dir = root / "session data"
            session_dir.mkdir()
            store_fixture(session_dir, championship())
            launches = [SCRIPT]
            for harness in (".codex", ".dsh"):
                home_skills = root / harness / "skills"
                home_skills.mkdir(parents=True)
                link = home_skills / SKILL.name
                link.symlink_to(os.path.relpath(SKILL, home_skills.resolve()), target_is_directory=True)
                launches.append(link / "scripts" / SCRIPT.name)
            file_link = root / "arena link"
            file_link.symlink_to(os.path.relpath(launches[1], root))
            launches.append(file_link)
            for executable in launches:
                with self.subTest(executable=executable):
                    help_text = subprocess.check_output([executable, "session", "--help"], cwd=root, timeout=20, text=True)
                    self.assertIn("{start,state,tool,commit}", help_text)
                    view = subprocess.check_output([executable, "session", "state", "session data", "--no-auto-advance"],
                                                   cwd=root, timeout=20)
                    self.assertEqual("move", json.loads(view)["decision_kind"])


class MatchTests(unittest.TestCase):
    def two_move_commit(self, client, root, view):
        intel = client.tool("intel_brief", root)["result"]
        objective = "O1"
        self.assertIn(objective, {row["objective_id"] for row in intel["objectives"]})
        second, first = view["movable_units"][:2]

        def placements(unit_id, **anchor):
            result = client.tool("design_hold_or_stage", root, unit_id=unit_id, **anchor)
            self.assertEqual(view["window_id"], result["window_id"])
            self.assertTrue(result["proposal_ids"], result)
            return result["proposal_ids"]

        for lead, follow in product(placements(first, behind_ally_id=second, min_gap=1.),
                                    placements(second, objective_id=objective)):
            risk = client.tool("simulate_double_turn_risk", root, draft_proposal_ids=[lead, follow], cp_reserve=1)["result"]
            if not risk["conflicts"] and risk["comparison_complete"] and risk["expected_damage_delta"] <= 2.:
                break
        else:
            self.fail("no simultaneously legal draft pair")

        client.tool("session_commit", root, window_id=view["window_id"], proposal_id=lead, auto_advance=False)
        newer = client.tool("session_state", root, auto_advance=False)
        self.assertNotEqual(newer["window_id"], view["window_id"])
        denied = client.tool("session_commit", root, error=True, window_id=view["window_id"], proposal_id=follow)
        self.assertEqual("stale_window", denied["reason"])
        denied = client.tool("session_commit", root, error=True, window_id=newer["window_id"], proposal_id=follow)
        self.assertEqual("invalid_proposal", denied["reason"])
        self.assertIn(second, newer["movable_units"])
        view = newer
        fresh = placements(second, objective_id=objective)[0]
        self.assertNotEqual(follow, fresh)
        return client.tool("session_commit", root, window_id=newer["window_id"], proposal_id=fresh)

    def test_full_official_five_rounds_and_native_replay(self):
        # The inherited engine may spend longer generating an authoritative
        # late-game menu than the small protocol smoke fixtures take.
        client = Client(self, timeout=60)
        client.initialize()
        with TemporaryDirectory(prefix="arena-h3-match-") as directory:
            root = Path(directory)
            exit_code, start = subprocess_response(*start_args(root, opponent="pure-search", extra=("--choose-casualties",)))
            self.assertEqual(exit_code, 0, start)
            view = client.tool("session_state", root, auto_advance=False)
            exercised = False
            for _ in range(300):
                if view["status"] == "complete":
                    break
                self.assertEqual("awaiting_action", view["status"], view)
                self.assertNotEqual("automatic_action_failed", view.get("reason"))
                old_window = view["window_id"]
                if view["decision_side"] != "red":
                    view = client.tool("session_state", root, auto_advance=True)
                elif not exercised and view["decision_kind"] == "move" and len(view["movable_units"]) >= 2:
                    view = self.two_move_commit(client, root, view)
                    exercised = True
                else:
                    view = client.tool("session_commit", root, window_id=old_window, option=1)
                self.assertNotEqual(old_window, view["window_id"], view)
            else:
                self.fail("MCP match did not complete")
            self.assertTrue(exercised)
            journal = root / "replay.jsonl"
            self.assertEqual(view, client.tool("session_state", root, auto_advance=False))
            restored = restore(journal)
            self.assertEqual(("complete", 5, 10, restored.vp.model_dump(), restored.version, []),
                             (view["status"], view["battle_round"], view["turn"], view["vp"],
                              view["state_version"], view["legal_actions"]))
            self.assertEqual(restored.glorious_victory.model_dump(), view["glorious_victory"])
            # Re-execute the original commands with the CLI's fixed test seed.
            # The resulting events and full state must agree with native restore.
            with journal.open(encoding="utf-8") as stream:
                header = HEADERS[13].model_validate_json(next(stream))
                engine = Engine(header.initial, Random(12), lambda commit: None)
                for line in stream:
                    record = RECORD.validate_json(line)
                    actual = engine.submit(record.command, commentary=record.commentary, taunt=record.taunt)
                    self.assertEqual(record, actual)
            self.assertEqual(restored, engine.state)


if __name__ == "__main__":
    unittest.main()
