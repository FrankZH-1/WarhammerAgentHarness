"""Offline contract tests for native v13 session storage and CLI."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena.brain import probe, session
from arena.brain.accept_b2a import FIXTURES
from arena.engine import Engine
from arena.live import Action, Decision, choose_actions
from arena.model import CacheEmberstone, PendingMagic, PendingRuling, SelectDamagePool, SpendRally
from arena.replay import MatchplayBattleHeader, timeline, restore
from test_brain_b2a import extra_states


def arguments(*values):
    parser = argparse.ArgumentParser()
    session.configure(parser)
    return parser.parse_args([str(value) for value in values])


def start_args(root, *, opponent="manual", extra=()):
    return ("start", "--dir", root, "--battlepack", "aqshy-2026-27", "--battleplan-id", "into_the_fire",
            "--seat", "red", "--opponent", opponent, "--red-roster", FIXTURES / "stormcast-380.json",
            "--blue-roster", FIXTURES / "skaven-380.json", "--seed", "12", *extra)


def response(*args):
    stream = StringIO()
    with redirect_stdout(stream):
        status = session.dispatch(arguments(*args))
    return status, json.loads(stream.getvalue())


def subprocess_response(*args):
    proc = subprocess.run([sys.executable, "-B", "-m", "arena", "session", *map(str, args)],
                          capture_output=True, text=True, timeout=30, check=False)
    if not proc.stdout:
        raise AssertionError(proc.stderr)
    return proc.returncode, json.loads(proc.stdout)


def journal_rows(root):
    return [json.loads(line) for line in (root / session.JOURNAL).read_text().splitlines()]


def next_args(root, view, *extra):
    return ("commit", root, "--window-id", view["window_id"], "--option", "1", "--seat", view["decision_side"], *extra)


class StorageTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        status, self.view = response(*start_args(self.root, extra=("--no-auto-advance",)))
        self.assertEqual(status, 0, self.view)

    def files(self):
        return {path.name: path.read_bytes() for path in self.root.iterdir() if path.is_file()}

    def dice_window(self):
        view = self.view
        for _ in range(20):
            snapshot = session.read_snapshot(self.root)
            before = self.files()
            scratch = snapshot.trial_engine()
            initial_dice = scratch._rng.getstate()
            scratch.submit(snapshot.decision.actions[0].command)
            self.assertEqual(self.files(), before)
            if scratch._rng.getstate() != initial_dice:
                return view, before
            status, view = response(*next_args(self.root, view))
            self.assertEqual(status, 0, view)
        self.fail("could not reach a dice window")

    def test_public_json_no_private_fields_and_read_only_observation(self):
        before = self.files()
        self.assertEqual((self.root / session.CURSOR).stat().st_mode & 0o777, 0o600)
        _, after = subprocess_response("state", self.root, "--no-auto-advance")
        self.assertEqual(self.view, after)
        self.assertEqual(before, self.files())
        _, tool = subprocess_response("tool", self.root, "window_info")
        _, bad = response("tool", self.root, "window_info", "--args", '{"bad":NaN}')
        self.assertEqual(bad["reason"], "invalid_tool_arguments")
        _, unknown = response("tool", self.root, "missing")
        self.assertEqual(unknown["reason"], "unknown_tool")
        _, rendered = response("state", self.root, "--no-auto-advance", "--render-png")
        self.assertEqual(rendered["png_path"], "latest.png")
        self.assertTrue((self.root / "latest.png").read_bytes().startswith(b"\x89PNG"))
        _, committed = response(*next_args(self.root, self.view))

        for document in (self.view, after, tool, bad, unknown, rendered, committed, json.loads(before[session.METADATA])):
            text = json.dumps(document)
            for private in ("seed", "rng_state", session.CURSOR, session.WAL, str(self.root), str(FIXTURES)):
                self.assertNotIn(private, text)
        self.assertEqual(set(json.loads(before[session.METADATA])), set(session.PUBLIC_METADATA))
        self.assertEqual(journal_rows(self.root)[0]["format_version"], 13)

    def test_session_parser_errors_are_machine_readable(self):
        for args in ((), ("unknown-mode",), ("state", self.root, "--not-supported"), ("commit", self.root)):
            with self.subTest(args=args):
                self.assertEqual(subprocess_response(*args), (2, {"status": "error", "reason": "invalid_arguments"}))

    def test_auto_pass_wall_and_step_budget_leave_next_window_uncommitted(self):
        with session.session_lock(self.root):
            local = session._load(self.root)
            self.assertEqual(asyncio.run(session._advance(local, seconds=0)), "auto_time_limit")
            self.assertEqual(len(journal_rows(self.root)), 1)
            self.assertEqual(asyncio.run(session._advance(local, max_steps=1)), "auto_step_limit")
            self.assertEqual(len(journal_rows(self.root)), 2)

    def test_stale_invalid_proposal_seat_binding_and_proposal_expiry(self):
        before = self.files()
        for args, reason in (
            (("commit", self.root, "--window-id", "stale", "--option", "1"), "stale_window"),
            (("commit", self.root, "--window-id", self.view["window_id"], "--proposal-id", "absent"), "invalid_proposal"),
            (("commit", self.root, "--window-id", self.view["window_id"], "--option", "2"), "invalid_option"),
            (("commit", self.root, "--window-id", self.view["window_id"], "--option", "1", "--seat", "blue"),
             "unauthorized_seat"),
        ):
            status, result = subprocess_response(*args)
            self.assertEqual((status, result["reason"]), (1, reason))
        self.assertEqual(before, self.files())
        snapshot = session.read_snapshot(self.root)
        command = snapshot.decision.actions[0].command
        first, other = session.save_proposals(self.root, snapshot, (command, command))
        self.assertEqual(session.read_proposal(self.root, snapshot, first), command)
        status, new = response("commit", self.root, "--window-id", self.view["window_id"], "--proposal-id", first)
        self.assertEqual(status, 0, new)
        with self.assertRaisesRegex(session.SessionError, "stale_window"):
            session.read_proposal(self.root, snapshot, other)
        _, stale = response("commit", self.root, "--window-id", new["window_id"], "--proposal-id", other,
                            "--seat", new["decision_side"])
        self.assertEqual(stale["reason"], "invalid_proposal")

    def test_proposal_publication_checks_scope_again_after_running_trial(self):
        snapshot = session.read_snapshot(self.root)
        verified = session.checked_trial

        def finish_other_client(state, command):
            status, _ = response(*next_args(self.root, self.view))
            self.assertEqual(status, 0)
            return verified(state, command)

        with patch.object(session, "checked_trial", side_effect=finish_other_client):
            with self.assertRaisesRegex(session.SessionError, "stale_window"):
                session.save_proposal(self.root, snapshot, snapshot.decision.actions[0].command)
        self.assertEqual(json.loads((self.root / session.PROPOSALS).read_text())["proposals"], {})

    def test_same_request_concurrent_processes_share_one_commit(self):
        args = next_args(self.root, self.view, "--request-id", "overlap")
        lock_inode = (self.root / session.LOCK).stat().st_ino
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: subprocess_response(*args), range(2)))
        self.assertTrue(all(status == 0 for status, _ in outcomes), outcomes)
        self.assertEqual(sum(view.get("request_replayed", False) for _, view in outcomes), 1)
        self.assertEqual(len(journal_rows(self.root)), 2)
        self.assertEqual((self.root / session.LOCK).stat().st_ino, lock_inode)
        _, wrong = response(*args, "--commentary", "different")
        self.assertEqual(wrong["reason"], "request_id_conflict")

    def test_complete_wal_tail_recovers_rng_and_receipt(self):
        view, files = self.dice_window()
        cursor = files[session.CURSOR]
        args = next_args(self.root, view, "--request-id", "durable")
        with patch.object(session, "_finish", side_effect=OSError("simulated power loss")):
            self.assertEqual(response(*args)[1]["status"], "recovery_required")
        wal = json.loads((self.root / session.WAL).read_text())
        self.assertNotEqual(wal["after"]["rng_state"], wal["before"]["rng_state"])
        self.assertEqual((self.root / session.CURSOR).read_bytes(), cursor)
        self.assertEqual((self.root / session.WAL).stat().st_mode & 0o777, 0o600)
        journal = (self.root / session.JOURNAL).read_bytes()
        self.assertTrue(journal.endswith(wal["record"].encode()))
        before = self.files()
        self.assertEqual(response("state", self.root)[1]["reason"], "pending_transaction")
        self.assertEqual(before, self.files())
        status, recovered = subprocess_response(*args)
        self.assertEqual(status, 0, recovered)
        self.assertTrue(recovered["request_replayed"])
        self.assertEqual(json.loads((self.root / session.CURSOR).read_text()), wal["after"])
        self.assertEqual(journal, (self.root / session.JOURNAL).read_bytes())
        self.assertFalse((self.root / session.WAL).exists())
        self.assertEqual(restore(self.root / session.JOURNAL).version, recovered["state_version"])

    def test_torn_wal_tail_retries_same_command_without_consuming_rng(self):
        actual_append = session._append

        def tear(path, content):
            actual_append(path, content[:len(content)//2])
            raise OSError("simulated torn write")

        start, _ = self.dice_window()
        expected_length = len(journal_rows(self.root)) + 1
        args = next_args(self.root, start, "--request-id", "torn")
        with patch.object(session, "_append", side_effect=tear):
            self.assertEqual(response(*args)[1]["status"], "recovery_required")
        wal = json.loads((self.root / session.WAL).read_text())
        self.assertNotEqual(wal["after"]["rng_state"], wal["before"]["rng_state"])
        restored, view = subprocess_response(*args)
        self.assertEqual(restored, 0, view)
        self.assertNotIn("request_replayed", view)
        self.assertEqual(len(journal_rows(self.root)), expected_length)
        self.assertEqual(json.loads((self.root / session.CURSOR).read_text()), wal["after"])
        self.assertFalse((self.root / session.WAL).exists())

    def test_middle_corruption_stops_without_writing(self):
        response(*next_args(self.root, self.view))
        journal = self.root / session.JOURNAL
        data = journal.read_bytes()
        changed = data.replace(b'"ruleset":', b'"rulesEx":', 1)
        self.assertNotEqual(data, changed)
        journal.write_bytes(changed)
        before = self.files()
        status, outcome = subprocess_response("state", self.root, "--auto-advance")
        self.assertEqual((status, outcome["status"], outcome["reason"]), (1, "recovery_required", "replay_digest_mismatch"))
        self.assertEqual(before, self.files())

    def test_wal_rejects_mismatched_tail_instead_of_truncating(self):
        append = session._append

        def damage_tail(path, record):
            append(path, b"?" + record[1:20])
            raise OSError("simulated corrupt tail")

        args = next_args(self.root, self.view)
        with patch.object(session, "_append", side_effect=damage_tail):
            self.assertEqual(response(*args)[1]["status"], "recovery_required")
        before = self.files()
        self.assertEqual(response(*args)[1]["reason"], "replay_tail_mismatch")
        self.assertEqual(before, self.files())

    def test_authority_snapshot_trial_does_not_touch_durable_dice(self):
        view, before = self.dice_window()
        status, view = response(*next_args(self.root, view))
        self.assertEqual(status, 0, view)
        self.assertNotEqual(json.loads((self.root / session.CURSOR).read_text())["rng_state"],
                            json.loads(before[session.CURSOR])["rng_state"])

    def test_fixed_command_sequence_matches_continuous_engine(self):
        initial = restore(self.root / session.JOURNAL)
        expected = []
        engine = Engine(initial, Random(12), expected.append)
        view = self.view
        for _ in range(14):
            snapshot = session.read_snapshot(self.root)
            engine.submit(snapshot.decision.actions[0].command)
            status, view = subprocess_response(*next_args(self.root, view))
            self.assertEqual(status, 0, view)
            self.assertEqual(restore(self.root / session.JOURNAL), engine.state)
        self.assertEqual([row["events"] for row in journal_rows(self.root)[1:]],
                         [json.loads(session._record(commit))["events"] for commit in expected])
        self.assertNotEqual(engine._rng.getstate(), Random(12).getstate())
        self.assertEqual(session._rng(json.loads((self.root / session.CURSOR).read_text())["rng_state"]).getstate(),
                         engine._rng.getstate())

    def test_manual_authorizes_each_current_seat_without_automating_its_strategy(self):
        status, view = response("state", self.root, "--auto-advance")
        self.assertEqual(status, 0, view)
        self.assertEqual(view["decision_kind"], "aqshy_setup")
        self.assertGreater(len(view["legal_actions"]), 1)
        _, after = response(*next_args(self.root, view, "--auto-advance"))
        for _ in range(8):
            if after["decision_side"] == "blue":
                break
            _, after = response(*next_args(self.root, after, "--auto-advance"))
        else:
            self.fail("no blue strategy window")
        refused, wrong = response("commit", self.root, "--window-id", after["window_id"], "--option", "1")
        self.assertEqual((refused, wrong["reason"]), (1, "unauthorized_seat"))
        accepted, later = response(*next_args(self.root, after, "--no-auto-advance"))
        self.assertEqual(accepted, 0, later)
        self.assertGreater(later["state_version"], after["state_version"])


class RoutingTests(unittest.TestCase):
    def test_own_reaction_stops_on_opponent_turn_with_or_without_micro(self):
        for _, state in timeline(probe.OFFICIAL):
            if state.decision_kind == "reaction":
                decision = choose_actions(Engine(state, Random(0), lambda _: None))
                if decision.side != state.active_side and len(decision.actions) > 1:
                    break
        else:
            self.fail("missing opponent-turn reaction with an available choice")
        for micro in (False, True):
            self.assertEqual(session.automation(decision, seat=decision.side, opponent="pure-search", auto_micro=micro),
                             ("stop", None))
        self.assertEqual(session.automation(decision, seat=state.active_side, opponent="script", auto_micro=True),
                         ("script", None))

    def test_micro_only_whitelist_and_rally_mixed_menu_stops(self):
        damage = dict(extra_states())["allocate_damage"]
        decision = choose_actions(Engine(damage, Random(0), lambda _: None))
        self.assertTrue(damage.choose_casualties)
        self.assertGreater(len(decision.actions), 1)
        self.assertEqual(session.automation(decision, seat=decision.side, opponent="script", auto_micro=True),
                         ("pure-search", None))
        self.assertEqual(session.automation(decision, seat=decision.side, opponent="script", auto_micro=False),
                         ("stop", None))
        self.assertEqual(session.automation(decision, seat=decision.side, opponent="manual", auto_micro=True),
                         ("stop", None))
        pool = damage.model_copy(update={"damage_window": None})
        self.assertEqual(pool.decision_kind, "select_damage_pool")
        from arena.battle import decision_side
        side = decision_side(pool)
        pool_keys = {"side": side, "window_id": pool.window_id, "state_version": pool.version}
        pool_menu = Decision(pool, side, tuple(Action(key, SelectDamagePool(id=key, pool_id=key, **pool_keys))
                                              for key in ("pool-one", "pool-two")))
        self.assertEqual(session.automation(pool_menu, seat=side, opponent="script", auto_micro=True),
                         ("pure-search", None))
        phase = damage.model_copy(update={"damage_window": None, "damage_plan": None, "pain_window": None,
                                          "pending": None, "phase": "hero"})
        from arena.model import RallyRolled
        phase = phase.model_copy(update={"rally": RallyRolled(unit_id=phase.units[0].id, rolls=(6,) * 6)})
        side = phase.units[0].side
        keys = {"side": side, "window_id": phase.window_id, "state_version": phase.version}
        plain = Decision(phase, side, (Action("heal", SpendRally(id="heal", heal=1, **keys)),
                                      Action("discard", SpendRally(id="discard", **keys))))
        self.assertEqual(session.automation(plain, seat=side, opponent="script", auto_micro=True),
                         ("pure-search", None))
        mixed = replace(plain, actions=(*plain.actions, Action("ember", CacheEmberstone(
            id="stone", unit_id=phase.units[0].id, **keys))))
        self.assertEqual(session.automation(mixed, seat=side, opponent="script", auto_micro=True),
                         ("stop", "rally_player_choice"))

    def test_referee_status_never_offers_commands(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            response(*start_args(root, extra=("--no-auto-advance",)))
            with session.session_lock(root):
                template = session._load(root)
            initial = template.engine.state
            for update, kind in (
                ({"ruling": PendingRuling(unit_id=initial.units[0].id, ability_id="test")}, "ruling"),
                ({"magic": PendingMagic(caster_id=initial.units[0].id, target_id=initial.units[0].id,
                                        ability_id="test", total=8, step="judge")},
                 "magic_judge"),
            ):
                snapshot = session._Session(root, template.metadata, initial.model_copy(update=update),
                                            Random(0), template.replay)
                with self.subTest(kind=kind), patch.object(session, "_load", return_value=snapshot):
                    status, view = response("state", root, "--auto-advance")
                    self.assertEqual((status, view["status"], view["decision_kind"], view["legal_actions"]),
                                     (0, "referee_required", kind, []))
                    self.assertEqual(response(*next_args(root, view))[1]["status"], "referee_required")


class IntegrationTests(unittest.TestCase):
    def test_five_round_cli_casualty_session_and_replay(self):
        committed = []

        class ObservedEngine(Engine):
            def submit(self, command, **kwargs):
                result = super().submit(command, **kwargs)
                committed.append(self.state)
                return result

        with (TemporaryDirectory() as directory, patch.object(session, "Engine", ObservedEngine),
              patch("socket.create_connection", side_effect=AssertionError("network"))):
            root = Path(directory)
            status, view = response(*start_args(root, opponent="pure-search", extra=("--choose-casualties",)))
            for _ in range(300):
                self.assertEqual(status, 0, view)
                if view["status"] == "complete":
                    break
                self.assertEqual(view["status"], "awaiting_action", view)
                old = view["window_id"]
                if view["decision_side"] == "red":
                    status, view = response(*next_args(root, view))
                else:
                    status, view = response("state", root, "--auto-advance")
                self.assertNotEqual(view.get("window_id"), old, view)
            else:
                self.fail("never completed")
            replay = restore(root / "replay.jsonl")
            self.assertEqual(replay, committed[-1])
            final = subprocess_response("state", root, "--no-auto-advance")[1]
            self.assertEqual((final["status"], final["battle_round"], final["turn"], final["vp"], final["legal_actions"]),
                             ("complete", 5, 10, replay.vp.model_dump(), []))
            self.assertEqual((final["state_version"], final["glorious_victory"]),
                             (replay.version, replay.glorious_victory.model_dump()))
            rows = journal_rows(root)
            self.assertTrue(MatchplayBattleHeader.model_validate_json(json.dumps(rows[0])).initial.choose_casualties)
            self.assertTrue(any(row["command"]["kind"] == "allocate_damage" for row in rows[1:]))

    def test_baseline_whitelist_skips_new_sessions_and_fails_missing_or_changed_member(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = probe.OFFICIAL.read_bytes()
            baseline = root / "tests" / "fixture.jsonl"
            different = root / "output" / "sessions" / "new" / "replay.jsonl"
            for path in (baseline, different):
                path.parent.mkdir(parents=True)
                path.write_bytes(source)
            with patch.object(probe, "ROOT", root):
                frozen = probe.replay_manifest()
                self.assertEqual(tuple(frozen), ("tests/fixture.jsonl",))
                self.assertEqual(probe.replay_manifest(frozen), frozen)
                baseline.write_bytes(b"broken")
                self.assertEqual(probe.replay_manifest(frozen), {})
                baseline.unlink()
                self.assertEqual(probe.replay_manifest(frozen), {})
