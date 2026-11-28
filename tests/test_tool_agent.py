from itertools import product
import json
from random import Random
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from arena.attack_math import attack_distribution
from arena.battle import movement
from arena.benchmark_phase4 import opening, synthetic_decision
from arena.engine import Engine
from arena.live import choose_actions, play_window
from arena.model import BaseSize, BattleState, Counters, ManeuverStarted, PendingCharge, TerrainRegion, Weapon
from arena.move_preview import preview
from arena.phase4_puzzles import positions
from arena.squadplay import update_models
from arena.tactics import Tactics, charge_probability, forecast
from arena.tool_agent import ApiBudget, BudgetExhausted, ToolAgentPlayer
from test_aos_movement import OVAL, wall
from test_formation_play import BOARD, opponent, squad


def state_for(unit, *enemies, board=BOARD, **updates):
    return BattleState(board=board, units=(unit, *enemies), rules_revision=8, turn=1,
                       **({"phase": "move", "active_side": unit.side} | updates))


def actor():
    unit = squad(((5, 8),))
    return unit.model_copy(update={"move": 5.})


class TacticalToolTests(TestCase):
    def test_json_arrays_validate_then_submit_same_path_without_consuming_rng(self):
        unit = actor()
        state = state_for(unit)
        rng = Random(7)
        before = rng.getstate()
        journals = []
        engine = Engine(state, rng, journals.append)
        decision = synthetic_decision(state, unit.id)
        tools = Tactics(decision)
        result = tools.execute("validate_and_repair_move", {
            "unit_id": unit.id, "destination": [8, 9], "waypoints": [[6, 9]], "formation": "keep"})
        self.assertEqual(result["status"], "legal")
        self.assertEqual(result["model_paths"][0]["waypoints"], [[6., 9.]])
        self.assertIs(engine.state, state)
        self.assertEqual(journals, [])
        self.assertEqual(rng.getstate(), before)
        proposed = tools.proposal(result["proposal_id"])
        committed = engine.submit(proposed.command)
        self.assertEqual(committed.events[0].effect.model_paths, proposed.moved.model_paths)
        self.assertEqual(engine.state.get_unit(unit.id), proposed.landing.get_unit(unit.id))
        with self.assertRaisesRegex(ValueError, "stale"):
            Tactics(synthetic_decision(engine.state, unit.id)).proposal(result["proposal_id"])

    def test_overrange_truncates_and_marks_full_offset(self):
        unit = actor()
        result, _ = preview(synthetic_decision(state_for(unit), unit.id),
                            unit_id=unit.id, destination=(13, 8), formation="keep")
        self.assertEqual(result["status"], "repaired")
        self.assertTrue(result["clamped_to_budget"])
        self.assertAlmostEqual(result["offset_inches"], 3.)
        self.assertEqual(result["destination"], (10., 8.))

    def test_board_edge_repair_only_within_limit(self):
        unit = actor()
        decision = synthetic_decision(state_for(unit), unit.id)
        result, _ = preview(decision, unit_id=unit.id, destination=(.25, 8), formation="keep")
        self.assertEqual(result["status"], "repaired")
        self.assertLessEqual(result["offset_inches"], 1.5)
        self.assertEqual(result["formation"], "keep")

    def test_no_stop_repair_finds_nearby_edge(self):
        unit = actor()
        terrain = TerrainRegion(id="slope", kind="area", no_stop=True,
                                vertices=((8, 8),(10, 8),(10, 11),(8, 11)))
        state = state_for(unit, board=BOARD.model_copy(update={"terrain": (terrain,)}))
        result, _ = preview(synthetic_decision(state, unit.id), unit_id=unit.id,
                            destination=(8.1, 8), formation="keep")
        self.assertEqual(result["status"], "repaired")
        self.assertIn("no_stop", result["violations"][0])
        self.assertLessEqual(result["offset_inches"], 1.5)

    def test_movement_range_accepts_only_hidden_enemy(self):
        unit = actor()
        enemy = opponent((8.5, 10))
        board = BOARD.model_copy(update={"obstacles": (wall(4, 9, 16, 9.2),)})
        result, _ = preview(synthetic_decision(state_for(unit, enemy, board=board), unit.id),
                            unit_id=unit.id, destination=(8, 8), formation="keep")
        self.assertEqual(result["status"], "legal")
        result, _ = preview(synthetic_decision(state_for(unit, enemy), unit.id),
                            unit_id=unit.id, destination=(8, 8), formation="keep")
        self.assertNotEqual(result["status"], "legal")

    def test_elliptical_pivot_is_rechecked_in_final_command(self):
        unit = squad(((6, 10),))
        unit = update_models(unit, (unit.models[0].model_copy(update={"base": OVAL,"angle_degrees": 90}),))
        board = BOARD.model_copy(update={"obstacles": (wall(10,5,16,9.2), wall(10,10.8,16,15))})
        state = state_for(unit, board=board)
        result, proposal = preview(synthetic_decision(state, unit.id), unit_id=unit.id, destination=(13,10))
        self.assertEqual(result["status"], "legal")
        self.assertEqual(proposal.moved.model_positions[0].angle_degrees % 180, 0)
        Engine(state, Random(0), lambda _: None).submit(proposal.command)

    def test_absolute_search_timeout_returns_no_proposal(self):
        unit = actor()
        result, proposal = preview(synthetic_decision(state_for(unit), unit.id), unit_id=unit.id,
                                   destination=(6, 8), seconds=0.)
        self.assertEqual(result["status"], "search_exhausted")
        self.assertIsNone(proposal)

    def test_charge_needs_half_inch_and_reports_verified_threshold(self):
        unit = actor()
        enemy = opponent((16, 8))
        state = state_for(unit, enemy, phase="charge", charge=PendingCharge(unit_id=unit.id, rolls=(6,6)))
        tools = Tactics(synthetic_decision(state, unit.id))
        result = tools.validate_and_repair_move(unit_id=unit.id, destination=(14.5,8), formation="keep")
        self.assertIn(result["status"], ("legal","repaired"))
        route = tools.evaluate_charge_and_rally(unit.id, result["proposal_id"])["verified_route"]
        self.assertEqual(route["required_roll"], 10)
        self.assertAlmostEqual(route["probability_for_witnessed_route"], 6/36)

    def test_twenty_round_bases_keep_all_valid_positions_and_real_order(self):
        state = opening().model_copy(update={"phase":"move","active_side":"blue"})
        clanrats = next(unit for unit in state.units if unit.name == "Clanrats")
        result, proposal = preview(synthetic_decision(state, clanrats.id), unit_id=clanrats.id,
                                   destination=(clanrats.position[0],clanrats.position[1]+1),formation="keep")
        self.assertEqual(len(result["model_paths"]),20)
        self.assertEqual(result["movement_order"], "sequential")
        Engine(state, Random(0), lambda _: None).submit(proposal.command)

    def test_attack_distribution_matches_enumerated_engine_dice(self):
        unit = opponent((5, 8)).model_copy(update={"id":"red","side":"red",
                 "weapon":Weapon(range=20,attacks=1,hit=4,wound=4,damage=1)})
        target = opponent((11, 8)).model_copy(update={"ward":6,"save":4})
        state = state_for(unit,target,phase="shooting")
        engine = Engine(state, Random(0), lambda _: None)
        losses = 0
        for tape in product(range(1,7),repeat=4):
            dice = iter(tape)
            with patch.object(engine, "roll_d6", side_effect=lambda n: tuple(next(dice) for _ in range(n))):
                losses += engine._roll_model_attack(state,unit,target).damage_allocated
        dist = attack_distribution(state, unit, target)
        self.assertAlmostEqual(dist[1],losses/6**4)
        self.assertAlmostEqual(forecast(state,unit,target)["expected_damage"],dist[1])

    def test_threat_and_cp_deltas_share_engine_profiles(self):
        state = positions()[4].state
        decision = choose_actions(Engine(state,Random(0),lambda _:None))
        tools = Tactics(decision)
        pending = state.pending
        forecasted = tools.simulate_combat(pending.attacker_id,pending.target_id)
        self.assertGreater(forecasted["commands"]["all_out_attack"]["damage_delta"],0)
        self.assertLess(forecasted["commands"]["all_out_defence"]["damage_delta"],0)
        threat = tools.execute("assess_threat_map",{"unit_ids":[pending.attacker_id]})
        row = threat["units"][pending.attacker_id]["enemies"]
        self.assertTrue(any(e["unit_id"] == pending.target_id and e["can_shoot_now"] for e in row))

    def test_rally_binomial_and_five_health_return_cost(self):
        state = positions()[0].state
        unit = state.units[0]
        tactics = Tactics(choose_actions(Engine(state,Random(0),lambda _:None)))
        rally = tactics.evaluate_charge_and_rally(unit.id)["rally"]
        self.assertEqual(rally["healable"],0)
        self.assertAlmostEqual(rally["six"]["return_at_least"][1],7/64)
        self.assertAlmostEqual(charge_probability(7),21/36)
        self.assertAlmostEqual(charge_probability(9),10/36)

    def test_retreat_ward_forecast_and_holds_goal_for_twenty_rats(self):
        state = positions()[1].state
        unit = state.units[1]
        armed = unit.model_copy(update={"ward":5})
        state = state.model_copy(update={"units":(state.units[0],armed)})
        tactics = Tactics(choose_actions(Engine(state,Random(0),lambda _:None)))
        forecasts = tactics.compare_retreat_vs_hold(unit.id)
        self.assertEqual(forecasts["hold"]["objectives"]["goal"]["owner"],"blue")
        self.assertAlmostEqual(forecasts["retreat"]["expected_damage_after_ward"],4/3)
        self.assertIsNone(forecasts["retreat"]["objectives_before_damage"])


class ToolLoopTests(IsolatedAsyncioTestCase):
    def answer(self,payload):
        return {"choices":[{"message":{"content":json.dumps(payload)}}]}

    def test_reservation_limits_and_unknown_usage(self):
        budget = ApiBudget(1,.20)
        request = {"model":"deepseek-flash","max_tokens":20,"messages":[{"content":"small"}]}
        reserved = budget.reserve(request)
        budget.settle(reserved,{},"deepseek-flash")
        self.assertEqual(budget.reserved,reserved)
        with self.assertRaises(BudgetExhausted):
            budget.reserve(request)

    async def test_space_with_only_end_phase_can_call_tool_and_commit(self):
        unit = actor()
        state = state_for(unit)
        decision = synthetic_decision(state, unit.id)
        engine = Engine(state,Random(0),lambda _:None)
        player = ToolAgentPlayer("test",rounds=1)
        messages = []

        def respond(request):
            messages.append(request["messages"])
            if len(messages)==1:
                return self.answer({"action":"call_tool","calls":[{"tool":"validate_and_repair_move","arguments":{
                    "unit_id":unit.id,"destination":[7,8]}}]})
            result = json.loads(messages[-1][-1]["content"])["results"][0]["result"]
            return self.answer({"action":"commit","proposal_id":result["proposal_id"],
                                "commentary":"向目标推进","taunt":"","turn_plan":"守住中场"})
        with patch.object(player,"_request",side_effect=respond), patch("arena.tool_agent.render_png",return_value=b"PNG") as png:
            commit = await play_window(engine,decision,player)
        self.assertEqual(commit.command.kind,"move")
        self.assertEqual(player.turn_plan,"守住中场")
        self.assertEqual(messages[0][1],messages[1][1])
        self.assertEqual(png.call_count,1)
        self.assertFalse(player.calls[1]["retry"])

    async def test_schema_rejects_stale_proposal_and_falls_back(self):
        unit = actor()
        state = state_for(unit)
        engine = Engine(state,Random(0),lambda _:None)
        player = ToolAgentPlayer("test",rounds=1)
        data={"action":"commit","proposal_id":"expired","commentary":"","taunt":"","turn_plan":"未接受"}
        with patch.object(player,"_request",return_value=self.answer(data)):
            result = await play_window(engine,synthetic_decision(state,unit.id),player)
        self.assertEqual(result.command.kind,"end_phase")
        self.assertEqual(player.turn_plan,"")
        self.assertEqual(player.window_rows[0]["status"],"fallback")
        self.assertTrue(player.calls[1]["retry"])


class AuditRegressionTests(IsolatedAsyncioTestCase):
    def test_known_wall_waypoint_and_overlong_route_keep_formation(self):
        case = positions()[6]
        actor = case.state.units[0]
        for waypoints in (((24.9, 22.5),), ((23.15, 19.5), (24.8, 19.5), (26.8, 21.0))):
            with self.subTest(waypoints=waypoints):
                decision = synthetic_decision(case.state, actor.id)
                result, proposal = preview(decision, unit_id=actor.id, destination=(26.8, 22.5),
                                           waypoints=waypoints, formation="keep")
                self.assertEqual(result["status"], "repaired")
                self.assertTrue(result["waypoints_repaired"])
                self.assertEqual(result["offset_inches"], 0.)
                self.assertFalse(result["clamped_to_budget"])
                self.assertEqual(result["formation"], "keep")
                self.assertNotEqual(result["waypoints"], waypoints)
                self.assertEqual(result["waypoints"], proposal.command.model_paths[0].waypoints)
                engine = Engine(case.state, Random(1), lambda _: None)
                self.assertTrue(case.score(engine.submit(proposal.command).command, case.state, engine.state))

    def test_local_waypoint_nudge_preserves_endpoint_within_repair_radius(self):
        from math import dist

        case = positions()[6]
        actor = case.state.units[0]
        anchor = (23.35, 22.18)
        result, proposal = preview(synthetic_decision(case.state, actor.id), unit_id=actor.id,
                                   destination=(26.8, 22.5), waypoints=(anchor,), formation="keep")
        self.assertEqual(result["status"], "repaired")
        self.assertTrue(result["waypoints_repaired"])
        self.assertEqual(result["offset_inches"], 0.)
        self.assertEqual(len(proposal.moved.waypoints), 1)
        self.assertGreater(dist(anchor, result["waypoints"][0]), 0.)
        self.assertLessEqual(dist(anchor, result["waypoints"][0]), 1.5)

    def test_protection_totals_distinguish_reproduced_partial_and_full_cover(self):
        case = positions()[2]
        enemy, unit = case.state.units
        tactics = Tactics(synthetic_decision(case.state, unit.id))
        for x, waypoints, formation, expected in (
            (31., ((33., 22.),), "compact", 4),
            (30., (), "keep", 5),
        ):
            placement = tactics.validate_and_repair_move(unit_id=unit.id, destination=(x, 22.),
                                                         waypoints=waypoints, formation=formation)
            counts = placement["tactics"]["incoming_protection"][enemy.id]
            self.assertEqual(counts, {"total_attackers": 5, "obscuring": expected, "cover": expected,
                                      "guarded_hero": 0, "guarded_range_block": 0,
                                      "all_obscuring": expected == 5, "all_cover": expected == 5})
            threat = tactics.assess_threat_map((unit.id,), placement["proposal_id"])
            self.assertEqual(threat["units"][unit.id]["enemies"][0]["protection_from_enemy_counts"], counts)

    def test_distant_unarmed_pair_skips_profiles_and_terrain_corridor(self):
        case = positions()[2]
        left, right = case.state.units
        from arena.phase4_puzzles import translated
        left = translated(left, 4, 4)
        right = translated(right, 56, 4)
        state = case.state.model_copy(update={"units": (left, right)})
        tactics = Tactics(synthetic_decision(state, right.id))
        with patch("arena.attack_v8.attack_profiles", side_effect=AssertionError("out-of-range profile")):
            with patch("arena.attack_v8.behind", side_effect=AssertionError("irrelevant terrain")):
                row = tactics.assess_threat_map((right.id,))["units"][right.id]["enemies"][0]
        self.assertFalse(row["can_shoot_now"])
        self.assertFalse(row["enemy_can_shoot_now"])
        self.assertEqual(row["protection_from_enemy_counts"]["total_attackers"], 5)
        self.assertFalse(row["protection_from_enemy_counts"]["all_obscuring"])

    async def test_whitespace_proposal_does_not_retry_numbered_command(self):
        case = positions()[4]
        engine = Engine(case.state, Random(0), lambda _: None)
        decision = choose_actions(engine)
        player = ToolAgentPlayer("test")
        response = {"action": "commit", "option": 1, "proposal_id": " \t ",
                    "commentary": "", "taunt": "", "turn_plan": ""}
        answer = {"choices": [{"message": {"content": json.dumps(response)}}]}
        with patch.object(player, "_request", return_value=answer) as request:
            result = await play_window(engine, decision, player)
        self.assertEqual(result.command.choice, "all_out_attack")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(player.calls[0]["status"], "accepted")
