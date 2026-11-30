"""Offline L2 contract, hard-budget races and real five-round match integration."""
import argparse
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from arena import match_cli
from arena.brain.accept_b2a import FIXTURES
from arena.brain.compiler import route_window, signature
from arena.brain.intents import PhasePlan, PlanError, UnitIntent, validate_phase_plan
from arena.brain.llm import (BrainBudget, CallAudit, DeepSeekClient, LLMError, PNG_SIGNATURE, Usage,
                             build_request, prompt_token_bound)
from arena.brain.operational import OperationalPlanner
from arena.brain.player import BrainPlayer, summarize
from arena.brain.probe import _state, forecast_fixture, training_unit
from arena.engine import Engine
from arena.live import ScriptPlayer, choose_actions, play_window
from arena.model import Counters
from arena.replay import restore


def engine(state):
    return Engine(state, Random(12), lambda _: None)


def packet(plan=None, *, usage=True):
    return {"id": "mock-01", "model": "deepseek-flash",
            "choices": [{"finish_reason": "stop", "message": {
                "content": (plan or PhasePlan(phase="shooting", activation_order=(), unit_intents=())).model_dump_json(),
                "reasoning_content": "PRIVATE_REASONS_SHOULD_NEVER_LEAVE_TRANSPORT"}}],
            **({"usage": {"prompt_tokens": 120, "prompt_cache_hit_tokens": 90, "completion_tokens": 40,
                          "completion_tokens_details": {"reasoning_tokens": 30}}} if usage else {})}


def two_attackers():
    start = forecast_fixture()
    left, target = start.units
    right = training_unit("right", "red", (6., 10.), weapons=left.models[0].weapons)
    other = training_unit("other", "blue", (12., 10.))
    return start.model_copy(update={"units": (left, right, target, other), "cp": Counters()})


class IntentTests(unittest.TestCase):
    def test_valid_plan_and_every_cross_field_boundary(self):
        state = two_attackers()
        row = UnitIntent(unit_id="gun", role="射手", goal="hold_objective", target_objective_id="center",
                         protect_unit_id="right", target_unit_id="target")
        plan = PhasePlan(phase="shooting", activation_order=("gun", "right"), unit_intents=(row,),
                         focus_fire_order=("target",))
        self.assertIs(validate_phase_plan(plan, state, "red"), plan)
        for changes in ({"unit_id": "fiction"}, {"unit_id": "target"}, {"target_unit_id": "fiction"},
                        {"target_unit_id": "right"}, {"protect_unit_id": "fiction"},
                        {"protect_unit_id": "target"}, {"protect_unit_id": "gun"},
                        {"target_objective_id": "fiction"}):
            with self.subTest(changes=changes), self.assertRaises(PlanError):
                validate_phase_plan(plan.model_copy(update={"unit_intents": (row.model_copy(update=changes),)}), state, "red")
        for changes in ({"activation_order": ("target",)}, {"activation_order": ("gun", "gun")},
                        {"focus_fire_order": ("right",)}, {"focus_fire_order": ("fiction",)}):
            with self.subTest(changes=changes), self.assertRaises(PlanError):
                validate_phase_plan(plan.model_copy(update=changes), state, "red")
        for changes in ({"acted_units": ("gun",)}, {"removed_objective_ids": ("center",)},
                        {"phase": "move"}, {"active_side": "blue"}):
            with self.subTest(changes=changes), self.assertRaises(PlanError):
                validate_phase_plan(plan, state.model_copy(update=changes), "red")


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.state = forecast_fixture()
        self.data = build_request("规则", "动态")
        self.budget = BrainBudget()

    def call(self, fake, *, audit=None):
        return DeepSeekClient(transport=fake).phase_plan(self.data, self.state, "red", self.budget, audit=audit)

    def test_native_http_payload_thinking_and_image_gates(self):
        data = build_request("规则", "上下文", thinking=True, reasoning_effort="max", top_p=.95,
                             png=PNG_SIGNATURE, temperature=.2, frequency_penalty=.4, presence_penalty=.4)
        self.assertEqual(data["thinking"], {"type": "enabled"})
        self.assertEqual(data["reasoning_effort"], "max")
        self.assertEqual(data["top_p"], .95)
        self.assertEqual(data["max_tokens"], 2048)
        self.assertEqual(data["response_format"], {"type": "json_object"})
        self.assertFalse({"temperature", "frequency_penalty", "presence_penalty"} & data.keys())
        self.assertTrue(data["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        text = build_request("规则", "上下文")
        self.assertEqual(prompt_token_bound(data) - prompt_token_bound(text), 1024 + 32)
        self.assertEqual(text["thinking"], {"type": "disabled"})
        self.assertEqual(text["max_tokens"], 600)
        for kwargs, reason in (({"model": "deepseek-v4-pro", "png": PNG_SIGNATURE}, "vision_unsupported"),
                               ({"png": b"random"}, "invalid_png"),
                               ({"top_p": .99}, "invalid_top_p"),
                               ({"thinking": True, "top_p": .94}, "invalid_top_p"),
                               ({"thinking": True, "reasoning_effort": "medium"}, "invalid_reasoning_effort")):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(LLMError, reason):
                build_request("规则", "动态", **kwargs)

        def fake(request, timeout):
            self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertEqual(json.loads(request.data), data)
            return packet()

        client = DeepSeekClient(transport=fake)
        self.assertEqual(client.phase_plan(data, self.state, "red", self.budget).phase, "shooting")
        with self.assertRaisesRegex(LLMError, "vision_unsupported"):
            client.phase_plan({**data, "model": "deepseek-v4-pro"}, self.state, "red", self.budget)
        self.assertEqual(self.budget.snapshot()["calls"], 1)

    def test_only_content_is_consumed_and_reasoning_is_not_double_billed(self):
        audit = CallAudit()
        self.call(lambda *_: packet(), audit=audit)
        snapshot = self.budget.snapshot()
        peak = (90 * .006 + 30 * .30 + 40 * 1.20) / 1_000_000
        self.assertAlmostEqual(snapshot["confirmed_peak_usd"], peak)
        self.assertAlmostEqual(snapshot["soft_forecast_usd"], 2 * peak)
        self.assertEqual(snapshot["unconfirmed_reserved_usd"], 0)
        self.assertEqual(audit.data["reasoning_tokens"], 30)
        self.assertEqual(audit.data["request_id"], "mock-01")
        self.assertNotIn("PRIVATE_REASONS", str(audit.data))

    def test_bad_response_with_usage_still_settles_before_decline(self):
        for expected in ("truncated", "empty_content", "invalid_json", "schema_error", "invalid_plan", "refused"):
            payload = packet()
            choice = payload["choices"][0]
            message = choice["message"]
            if expected == "truncated":
                choice["finish_reason"] = "length"
            elif expected == "empty_content":
                message["content"] = " "
                message["reasoning_content"] = packet()["choices"][0]["message"]["content"]
            elif expected == "invalid_json":
                message["content"] = '{"phase":'
            elif expected == "schema_error":
                message["content"] = '{"phase":"shooting","activation_order":[],"unit_intents":[],"extra":"bad"}'
            elif expected == "invalid_plan":
                message["content"] = PhasePlan(phase="shooting", activation_order=("fiction",), unit_intents=()).model_dump_json()
            else:
                message["refusal"] = "refuse"
            with self.subTest(expected=expected), self.assertRaisesRegex(LLMError, expected):
                self.call(lambda *_: payload)
        self.assertEqual(self.budget.snapshot()["confirmed_calls"], 6)
        self.assertEqual(self.budget.snapshot()["unconfirmed_reserved_usd"], 0)

    def test_empty_missing_usage_timeout_and_http_keep_reserved_funds(self):
        for expected, response in (("empty_response", None), ("missing_usage", packet(usage=False)),
                                   ("timeout", TimeoutError()), ("timeout", URLError(TimeoutError())),
                                   ("http_error", HTTPError("https://test", 403, "forbidden", None, None)),
                                   ("http_error", HTTPError("https://test", 503, "unavailable", None, None))):
            def fake(*_):
                if isinstance(response, Exception):
                    raise response
                return response

            with self.subTest(expected=expected), self.assertRaisesRegex(LLMError, expected) as failure:
                self.call(fake)
            if isinstance(response, HTTPError):
                self.assertEqual(failure.exception.status, response.code)
                self.assertEqual(failure.exception.retryable, response.code >= 500)
        snapshot = self.budget.snapshot()
        self.assertEqual(snapshot["confirmed_peak_usd"], 0)
        self.assertGreater(snapshot["unconfirmed_reserved_usd"], 0)
        self.assertEqual(snapshot["calls"], 6)


class BudgetTests(unittest.TestCase):
    def test_concurrent_caps_reserve_then_settle_and_free_headroom(self):
        data = build_request("x", "y", max_tokens=200)
        unit = BrainBudget().reserve("red", data).ceiling
        budget = BrainBudget(per_side_usd=unit, total_usd=2 * unit, max_calls=10)
        barrier = Barrier(8)

        def claim(index):
            barrier.wait()
            try:
                return budget.reserve(("red", "blue")[index % 2], data)
            except LLMError as error:
                return error.reason

        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = tuple(pool.map(claim, range(8)))
        tickets = tuple(claim for claim in claims if claim != "usd_limit")
        self.assertEqual({ticket.side for ticket in tickets}, {"red", "blue"})
        self.assertEqual(len(tickets), 2)
        self.assertAlmostEqual(budget.snapshot()["unconfirmed_reserved_usd"], float(unit * 2))
        with ThreadPoolExecutor(max_workers=2) as pool:
            tuple(pool.map(lambda ticket: budget.settle(ticket, Usage(0, 0, 0, 0)), tickets))
        self.assertEqual(budget.snapshot()["unconfirmed_reserved_usd"], 0)
        budget.reserve("red", data)
        with self.assertRaises(ValueError):
            budget.settle(tickets[0], None)

    def test_total_side_call_retry_limits_apply_even_without_usd_caps(self):
        data = build_request("x", "y")
        unit = BrainBudget().reserve("red", data).ceiling
        limited = BrainBudget(total_usd=unit)
        limited.reserve("red", data)
        with self.assertRaisesRegex(LLMError, "usd_limit"):
            limited.reserve("blue", data)
        uncapped = BrainBudget(max_retries=0, max_calls=2, max_calls_per_side=1)
        ticket = uncapped.reserve("red", data, operation="round")
        uncapped.settle(ticket, None)
        with self.assertRaisesRegex(LLMError, "retry_limit"):
            uncapped.reserve("red", data, operation="round")
        with self.assertRaisesRegex(LLMError, "call_limit"):
            uncapped.reserve("red", data, operation="other")
        uncapped.reserve("blue", data)
        self.assertEqual(uncapped.snapshot()["calls"], 2)
        with self.assertRaisesRegex(LLMError, "invalid_max_tokens"):
            BrainBudget().reserve("red", {**data, "max_tokens": -1})

    def test_provider_overrun_stops_new_reservations(self):
        data = build_request("x", "y", max_tokens=10)
        budget = BrainBudget()
        ticket = budget.reserve("red", data)
        budget.settle(ticket, Usage(20000, 0, 100, 0))
        self.assertEqual(budget.snapshot()["reservation_overruns"], 1)
        with self.assertRaisesRegex(LLMError, "usd_limit"):
            budget.reserve("blue", data)


class OperationalTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_plan_changes_engine_activation_and_focus_and_cleans_commentary(self):
        state = two_attackers()
        d = choose_actions(engine(state))
        plan = PhasePlan(phase="shooting", activation_order=("right", "gun"), unit_intents=(),
                         focus_fire_order=("other",), commentary_theme_zh="<b>压制后排</b>")
        requests = []

        def fake(request, _):
            requests.append(json.loads(request.data))
            return packet(plan)

        client = DeepSeekClient(transport=fake)
        operational = OperationalPlanner(client, BrainBudget(), profile="competitive")
        e = engine(state)
        player = BrainPlayer("red", profile="competitive", operational=operational)
        pure = await BrainPlayer("red").choose(d, "")
        commit = await play_window(e, d, player)
        self.assertNotEqual(signature(commit.command), signature(pure.command))
        self.assertEqual(commit.command.attacker_id, "right")
        self.assertEqual(commit.command.target_id, "other")
        self.assertIn("集中火力", commit.commentary)
        self.assertIn("‹b›", commit.commentary)
        self.assertNotIn("<", commit.commentary)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["thinking"], {"type": "enabled"})
        # Resolve the real attack continuations and verify the second
        # activation uses the same L2 plan and enemy focus.
        script = ScriptPlayer()
        for _ in range(12):
            following = choose_actions(e)
            if following.state.decision_kind == "shooting":
                second = await play_window(e, following, player)
                self.assertEqual((second.command.attacker_id, second.command.target_id), ("gun", "other"))
                break
            await play_window(e, following, player if following.side == "red" else script)
        else:
            self.fail("shooting never resumed after the first attack")
        self.assertEqual(len(requests), 1)

    async def test_stale_targets_and_turn_scope_allow_only_one_replan(self):
        original = two_attackers()
        pending = []
        captured = []

        def fake(request, _):
            captured.append(json.loads(request.data))
            return packet(pending.pop(0))

        plan = OperationalPlanner(DeepSeekClient(transport=fake), BrainBudget(), max_retries=0)
        first = PhasePlan(phase="shooting", activation_order=("right", "gun"), unit_intents=(),
                          focus_fire_order=("target",))
        second = first.model_copy(update={"focus_fire_order": ("other",)})
        pending.extend((first, second, first.model_copy(update={"focus_fire_order": ()})))

        async def advise(state):
            decision = choose_actions(engine(state))
            return await plan.advise(decision, route_window(decision))

        self.assertIsNotNone(await advise(original))
        consumed = original.model_copy(update={"acted_units": ("right",)})
        self.assertEqual((await advise(consumed)).plan.activation_order, ("gun",))
        first_dead = original.model_copy(update={"units": tuple(u for u in original.units if u.id != "target")})
        self.assertEqual((await advise(first_dead)).plan.focus_fire_order, ("other",))
        both_dead = first_dead.model_copy(update={"units": tuple(u for u in first_dead.units if u.id != "other")})
        # Supply a live substitute to keep a strategy window open.
        both_dead = both_dead.model_copy(update={"units": (*both_dead.units, training_unit("new", "blue", (12., 8.)))})
        self.assertIsNone(await advise(both_dead))
        self.assertIsNone(await advise(both_dead))
        self.assertEqual(len(captured), 2)
        changed_turn = both_dead.model_copy(update={"turn": original.turn + 1})
        self.assertIsNotNone(await advise(changed_turn))
        self.assertEqual(len(captured), 3)
        self.assertEqual(len({row["messages"][0]["content"] for row in captured}), 1)
        self.assertEqual(sum(row.get("reason") == "stale_plan" for row in plan.trace), 2)

    async def test_invalid_service_and_budget_degrade_to_exact_b2b_and_skip_micro_windows(self):
        state = two_attackers()
        for outcome in ("timeout", "usd_limit", "schema_error", "invalid_plan", "vision_unsupported"):
            calls = []

            def fake(request, _):
                calls.append(request)
                if outcome == "timeout":
                    raise TimeoutError()
                if outcome == "schema_error":
                    bad = packet()
                    bad["choices"][0]["message"]["content"] = "{}"
                    return bad
                return packet(PhasePlan(phase="shooting", activation_order=("invented",), unit_intents=()))

            with self.subTest(outcome=outcome):
                budget = BrainBudget(max_retries=1, total_usd=0 if outcome == "usd_limit" else None)
                e = engine(state)
                d = choose_actions(e)
                operational = OperationalPlanner(DeepSeekClient(transport=fake), budget,
                                                  vision=outcome == "vision_unsupported",
                                                  model="deepseek-v4-pro" if outcome == "vision_unsupported" else "deepseek-flash")
                player = BrainPlayer("red", profile="fast", operational=operational)
                baseline = await BrainPlayer("red").choose(d, "")
                commit = await play_window(e, d, player)
                self.assertEqual(signature(commit.command), signature(baseline.command))
                self.assertFalse(commit.commentary)
                self.assertEqual(player.windows[0]["fallbacks"], 0)
                self.assertEqual(summarize((player,))["l2_degradations"], {outcome: 1})
                sent = len(calls)
                self.assertEqual(sent, 0 if outcome in {"usd_limit", "vision_unsupported"} else 2)
                reaction = choose_actions(e)
                self.assertEqual(reaction.state.decision_kind, "reaction")
                await operational.advise(reaction, route_window(reaction))
                self.assertEqual(len(calls), sent)

    async def test_forced_and_opponent_windows_do_not_start_l2(self):
        state = forecast_fixture()
        adviser = OperationalPlanner(DeepSeekClient(transport=lambda *_: self.fail("unexpected L2")), BrainBudget())
        for snapshot in (state.model_copy(update={"units": (state.units[0],)}),
                         state.model_copy(update={"opponent_window": True})):
            decision = choose_actions(engine(snapshot))
            self.assertIsNone(await adviser.advise(decision, route_window(decision)))
        self.assertEqual(adviser.trace, [])


def mock_transport(request, _):
    data = json.loads(request.data)
    message = data["messages"][-1]["content"]
    current = json.loads(message if isinstance(message, str) else message[0]["text"])
    options = current["options"]
    order = list(dict.fromkeys((*reversed(current["movable"]), *(actor for _, actor, _ in options if actor))))
    eligible = {row["id"] for row in current["units"] if row["side"] == current["side"] and not row["faction_terrain"]}
    order = tuple(actor for actor in order if actor in eligible and actor not in current["acted"])
    enemies = tuple(row["id"] for row in current["units"] if row["side"] != current["side"] and not row["faction_terrain"])
    focus = tuple(dict.fromkeys(target for _, _, targets in options for target in targets if target in enemies))
    if not focus:
        focus = enemies[:2]
    objective = next(iter(current["objectives"]), None)
    intents = tuple(UnitIntent(unit_id=actor, role="前锋", goal="hold_objective",
                               target_objective_id=objective["id"]) for actor in order[:2]) if objective else ()
    return packet(PhasePlan(phase=current["phase"], activation_order=order, unit_intents=intents,
                            focus_fire_order=focus, commentary_theme_zh="稳住阵线，压制敌军。"))


class MatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_v13_five_round_match_writes_trace_and_restores(self):
        illegal = []

        class AuditedEngine(Engine):
            def submit(self, command, **kwargs):
                try:
                    return super().submit(command, **kwargs)
                except ValueError as error:
                    illegal.append(str(error))
                    raise RuntimeError("live submission failed") from error

        parser = argparse.ArgumentParser()
        match_cli.configure(parser)
        defaults = parser.parse_args([])
        self.assertEqual((defaults.rules, defaults.red, defaults.blue, defaults.brain_profile, defaults.thinking),
                         (9, "script", "script", "pure-search", "auto"))
        designated = os.getenv("BRAIN_B3A_OUTPUT")
        folder = nullcontext(designated) if designated else TemporaryDirectory()
        with folder as location:
            output = Path(location)
            args = parser.parse_args([
                "--rules", "13", "--blue", "brain", "--brain-profile", "competitive", "--brain-vision",
                "--battlepack", "aqshy-2026-27", "--battleplan-id", "into_the_fire", "--seed", "12",
                "--red-roster", str(FIXTURES / "stormcast-380.json"), "--blue-roster", str(FIXTURES / "skaven-380.json"),
                "--output", str(output),
            ])
            requests = []

            def transport(request, timeout):
                data = json.loads(request.data)
                image_url = data["messages"][-1]["content"][1]["image_url"]["url"]
                requests.append((data["thinking"]["type"], image_url[:len("data:image/png;base64,")],
                                 b64decode(image_url.split(",", 1)[1], validate=True)[:8]))
                return mock_transport(request, timeout)

            with (patch("arena.live.Engine", AuditedEngine),
                  patch("arena.match_cli.read_api_key", side_effect=AssertionError("mock match read an API key")),
                  patch("arena.brain.llm.http_transport", side_effect=AssertionError("unexpected real HTTP")),
                  patch("socket.create_connection", side_effect=AssertionError("unexpected socket"))):
                final = await match_cli.match(args, brain_transport=transport)
            self.assertEqual((final.phase, final.battle_round, final.turn), ("complete", 5, 10))
            self.assertEqual(restore(output / "replay.jsonl"), final)
            self.assertEqual(illegal, [])
            metrics = json.loads((output / "metrics.json").read_text())["brain_metrics"]
            self.assertEqual((metrics["fallbacks"], metrics["illegal_submissions"]), (0, 0))
            self.assertEqual(metrics["l2_calls"], len(requests))
            self.assertGreater(metrics["l2_calls"], 0)
            self.assertTrue(all(prefix == "data:image/png;base64," and signature == PNG_SIGNATURE
                                for _, prefix, signature in requests))
            self.assertEqual({thinking for thinking, _, _ in requests}, {"enabled", "disabled"})
            text = (output / "brain_trace.jsonl").read_text()
            self.assertNotIn("PRIVATE_REASONS", text)
            trace = [json.loads(line) for line in text.splitlines()]
            applied = [row for row in trace if row["kind"] == "decision" and row["plan_applied"]]
            self.assertTrue(any(row["commentary"] and "战术意图" in row["commentary"] for row in applied))
            self.assertTrue(any(row["action"] == "declare_attack" and "集中火力" in row["commentary"] for row in applied))
            phases = []
            for row in trace:
                if row["kind"] == "plan" and row["scope"][2] == "move":
                    phases.append((row["scope"], row["plan"]["activation_order"], []))
                if (phases and row["kind"] == "decision" and row["plan_applied"] and row["scope"] == phases[-1][0]
                        and row["action"] in ("move", "begin_maneuver")):
                    phases[-1][2].append(row["actor"])
            self.assertTrue(any(len(order) >= 2 and actual[:2] == order[:2] for _, order, actual in phases), phases)
