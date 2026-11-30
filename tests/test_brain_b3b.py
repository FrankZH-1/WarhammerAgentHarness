"""Offline regressions for the paid acceptance runner and truncation recovery."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena.brain.accept_b3b import (LADDER, ToolLedger, coordination, fees, fixed_windows, ladder_summary,
                                   probe_call, select_configuration)
from arena.brain.compiler import route_window
from arena.brain.llm import BrainBudget, DeepSeekClient, build_request
from arena.brain.operational import OperationalPlanner, retry_output_budget, retry_phase_contract
from arena.live import choose_actions
from arena.tool_agent import BudgetExhausted
from test_brain_b3a import engine, packet, two_attackers


class TruncationTests(unittest.IsolatedAsyncioTestCase):
    async def test_increase_cap_before_retry_and_account_for_both_requests(self):
        requests = []

        def fake(request, _):
            requests.append(json.loads(request.data))
            reply = packet()
            if len(requests) == 1:
                reply["choices"][0]["finish_reason"] = "length"
                reply["usage"].update(completion_tokens=2048, completion_tokens_details={"reasoning_tokens": 2048})
            return reply

        budget = BrainBudget(max_retries=1)
        plan = OperationalPlanner(DeepSeekClient(transport=fake), budget, thinking="on")
        decision = choose_actions(engine(two_attackers()))
        result = await plan.advise(decision, route_window(decision))
        self.assertIsNotNone(result)
        self.assertEqual([row["max_tokens"] for row in requests], [2048, 4096])
        self.assertEqual(requests[0]["messages"], requests[1]["messages"])
        self.assertEqual([row["reason"] for row in plan.trace if row["kind"] == "llm"], ["truncated", None])
        self.assertEqual(budget.snapshot()["confirmed_calls"], 2)
        self.assertEqual(budget.snapshot()["unconfirmed_reserved_usd"], 0)
        self.assertIsNone(retry_output_budget({"max_tokens": 8192}))

    async def test_larger_retry_respects_hard_usd_budget(self):
        requests = []

        def fake(request, _):
            requests.append(request)
            reply = packet()
            reply["choices"][0]["finish_reason"] = "length"
            return reply

        budget = BrainBudget(total_usd=.005, max_retries=1)
        plan = OperationalPlanner(DeepSeekClient(transport=fake), budget, thinking="on")
        decision = choose_actions(engine(two_attackers()))
        self.assertIsNone(await plan.advise(decision, route_window(decision)))
        self.assertEqual(len(requests), 1)
        self.assertEqual(plan.trace[-1]["reason"], "usd_limit")


class AcceptanceTests(unittest.TestCase):
    def test_schema_retry_keeps_cached_prefix_and_real_image_part(self):
        from arena.brain.llm import PNG_SIGNATURE
        for image in (None, PNG_SIGNATURE):
            request = build_request("system", "user", png=image)
            repaired = retry_phase_contract(request)
            self.assertEqual(request["messages"][0], repaired["messages"][0])
            before, after = (row["messages"][1]["content"] for row in (request, repaired))
            if image:
                self.assertEqual(after[:2], before)
                after = after[-1]["text"]
            self.assertIn("顶层只允许", after)

    def test_select_stable_before_faster_but_truncated(self):
        rows = [{"configuration": name, "max_tokens": maximum, "phase": phase,
                 "reason": "truncated" if name == "thinking-low" and phase == "move" else None,
                 "actionable_ids": quality, "llm_ms": 5,
                 "json_valid": True, "schema_valid": True, "state_ids_valid": True}
                for (name, _, _, _, maximum), quality in ((LADDER[0], 1), (LADDER[1], 2))
                for phase in ("move", "shooting")]
        self.assertEqual(select_configuration(rows), LADDER[0])
        self.assertEqual(ladder_summary(rows)["text"]["json_valid"], 1.)
        self.assertEqual(fees([], [{"ledger": {"calls": 2, "confirmed_peak_usd": .002,
                                               "unconfirmed_reserved_usd": .003}}]),
                         {"calls": 2, "confirmed_peak_usd": .002, "confirmed_off_peak_usd": .001,
                          "unconfirmed_reserved_usd": .003})

    def test_schema_audit_has_field_types_and_excludes_raw_content(self):
        _, shooting = fixed_windows()
        reply = packet()
        reply["choices"][0]["message"]["content"] = '{"phase":"shooting","activation_order":[],"unit_intents":[],"extra":"secret"}'
        budget = BrainBudget()
        with patch("arena.brain.accept_b3b.MeasuredHTTP") as transport:
            transport.return_value.return_value = reply
            transport.return_value.first_byte_ms = 25.
            row = probe_call("test-token", budget, shooting, "system", LADDER[0], 1.)
        self.assertEqual(row["reason"], "schema_error")
        self.assertEqual(row["first_byte_ms"], 25.)
        self.assertEqual(row["validation_issues"], [{"field": "extra", "type": "extra_forbidden"}])
        self.assertTrue(row["json_valid"])
        self.assertFalse(row["schema_valid"])
        self.assertNotIn("secret", str(row))
        self.assertEqual(budget.snapshot()["confirmed_calls"], 1)

    def test_legacy_tool_requests_use_same_ledger_and_failed_requests_stay_held(self):
        budget = BrainBudget()
        tool = ToolLedger("blue", budget)
        data = build_request("system", "user")
        tool.settle(tool.reserve(data), packet(), "deepseek-flash")
        unresolved = tool.reserve(data)
        tool.stop()
        with self.assertRaises(BudgetExhausted):
            tool.reserve(data)
        self.assertAlmostEqual(budget.snapshot()["unconfirmed_reserved_usd"], float(unresolved.ceiling))
        self.assertEqual(budget.snapshot()["by_side"]["blue"]["confirmed_calls"], 1)

    def test_coordination_evidence_matches_real_replay_and_ignores_stale_plan(self):
        scope = [1, 1, "move", "red"]
        plan = {"kind": "plan", "scope": scope, "window_id": "1:1:move:0",
                "plan": {"activation_order": ["first", "second"], "focus_fire_order": []}}
        decisions = [{"kind": "decision", "scope": scope, "plan_applied": True,
                      "window_id": f"1:1:move:{index}", "actor": actor, "action": "move",
                      "targets": [], "commentary": "据守中央。"}
                     for index, actor in enumerate(("first", "second"))]
        with TemporaryDirectory() as root:
            journal = Path(root) / "replay.jsonl"
            commits = [{"command": {"side": "red", "kind": "move", "window_id": row["window_id"]},
                        "commentary": row["commentary"]} for row in decisions]
            journal.write_text("\n".join(json.dumps(row) for row in ({}, *commits)) + "\n")
            report = coordination(journal, [plan, *decisions], "red")
            self.assertEqual(report["matched_activation_order"], 2)
            self.assertEqual(report["evidence"][0]["commits"][1]["actor"], "second")
            stale = coordination(journal, [plan, decisions[0], {"kind": "degrade", "scope": scope}, decisions[1]], "red")
            self.assertEqual(stale["evidence"], [])
