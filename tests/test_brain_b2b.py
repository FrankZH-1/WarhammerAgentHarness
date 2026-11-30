"""Search must preserve the legal root, live RNG, and rule-owned continuations."""
from random import Random
from time import monotonic
import unittest
from unittest.mock import patch

from arena import battle, combat_v8, move_preview, tactics
from arena.brain.accept_b2b import puzzles
from arena.brain.compiler import Work, checked_trial, compile_command, route_window, signature
from arena.brain.evaluator import Evaluator
from arena.brain.knowledge import ValuationTable
from arena.brain.player import BrainPlayer, summarize
from arena.brain.probe import _state, forecast_fixture, training_unit
from arena.brain.search import (Planner, SearchTrace, attack_boundary, charge_branches, combat_after,
                                damage_branches, roll_with_total)
from arena.engine import Engine
from arena.live import choose_actions, play_window
from arena.model import BattleState, Counters, ModelWeapon, PendingCharge, Weapon
from arena.search_budget import SearchBudget, current_budget


def engine(state, persist=None):
    return Engine(state, Random(12), persist or (lambda _: None))


def movement():
    return _state(training_unit("left", "red", (10., 9.)), training_unit("right", "red", (10., 14.)),
                  training_unit("enemy", "blue", (31., 30.)), cp=Counters())


def combat():
    blade = ModelWeapon(name="blade", mode="melee", weapon=Weapon(range=3, attacks=2, hit=3, wound=3, damage=2))
    first = training_unit("first", "red", (10., 9.), keywords=("Strike-first",), weapons=(blade,))
    second = training_unit("second", "red", (10., 13.), weapons=(blade,))
    normal = training_unit("normal", "blue", (12., 9.), weapons=(blade,))
    last = training_unit("last", "blue", (12., 13.), keywords=("Strike-last",), weapons=(blade,))
    return _state(first, second, normal, last, phase="combat", fight_tier="first", first_units=(first.id,),
                  combat_side="red", cp=Counters())


class BranchTests(unittest.TestCase):
    def test_damage_representatives_have_exact_bucket_mass_and_shared_untouched_units(self):
        state = forecast_fixture()
        target = state.units[1]
        self.assertEqual(target.health, 5)
        pmf = (.1, .1, .2, .13, .17, .3)
        branches = tuple(damage_branches(state, target, pmf))
        self.assertEqual(tuple(branch.damage for branch in branches), (0, 2, 4, 5))
        for branch, weight in zip(branches, (.1, .3, .3, .3), strict=True):
            self.assertAlmostEqual(branch.probability, weight)
            self.assertIs(branch.state.units[0], state.units[0])
            self.assertEqual(branch.state.units[1].health, target.health - branch.damage)
        self.assertIs(branches[0].state, state)

    def test_charge_roll_uses_engine_contact_and_exact_success_failure_mass(self):
        state = _state(training_unit("charger", "red", (5., 8.)), training_unit("enemy", "blue", (12., 8.)),
                       phase="charge", cp=Counters())
        unit, target = state.units
        ticket = PendingCharge(unit_id=unit.id, rolls=roll_with_total(6, 2))
        pending = state.model_copy(update={"charge": ticket})
        anchor = next(battle.charge_centres(unit, target, 6, state.battleplan.charge_finish_range))
        moved = battle.charge_move(pending, anchor)
        landed = move_preview.project(state, (moved,))
        success, failure = charge_branches(state, landed, tactics.charge_probability(6))
        self.assertAlmostEqual(success.probability, 26 / 36)
        self.assertAlmostEqual(failure.probability, 10 / 36)
        self.assertTrue(combat_v8.engaged(success.state, landed.units[0]))
        self.assertIs(failure.state, state)
        self.assertEqual(state.units[0].position, (5., 8.))

    def test_engine_tiers_open_normal_then_allow_strike_last_and_stop_at_reactions(self):
        state = combat()
        first, second, normal, last = state.units
        self.assertEqual(tuple(u.id for u in combat_v8.fight_candidates(state)), (first.id,))
        following = combat_after(state, first)
        self.assertEqual(following.fight_tier, "open")
        self.assertEqual(combat_v8.window_side(following), "red")
        self.assertEqual({u.id for u in combat_v8.fight_candidates(following)}, {second.id, normal.id})
        following = combat_after(following, second)
        self.assertEqual(combat_v8.window_side(following), "blue")
        self.assertEqual(tuple(u.id for u in combat_v8.fight_candidates(combat_after(following, normal))), (last.id,))
        self.assertFalse(attack_boundary(state, first, normal))
        funded = state.model_copy(update={"cp": Counters(red=1)})
        self.assertTrue(attack_boundary(funded, first, normal))

    def test_static_minimax_expands_alternating_plies(self):
        state = combat()
        trace = SearchTrace()
        planner = Planner(Evaluator(ValuationTable.build(state)), Work(), SearchBudget(monotonic() + 2), trace)
        value = planner.minimax(state, "red", 3, 1, state.units[0].id)
        self.assertGreater(value, 0.)
        self.assertEqual(trace.max_depth_reached, 3)
        self.assertGreater(trace.diagnostics["minimax_activations"], 1)

    def test_original_v8_puzzles_pass_with_unmodified_scoring(self):
        rows = puzzles()
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row["rules_revision"] == 8 for row in rows))
        self.assertGreaterEqual(sum(row["score"] for row in rows), 7)


class PlayerTests(unittest.IsolatedAsyncioTestCase):
    async def test_zero_budget_submits_verified_root_without_fallback(self):
        e = engine(movement())
        decision = choose_actions(e)
        player = BrainPlayer(decision.side, search_seconds=0.)
        commit = await play_window(e, decision, player)
        self.assertEqual(commit.command.kind, "end_phase")
        metrics = summarize((player,))
        self.assertEqual(metrics["budget_truncations"], 1)
        self.assertEqual(metrics["nodes_expanded"], 0)
        self.assertEqual(metrics["fallbacks"], 0)
        self.assertEqual(metrics["illegal_submissions"], 0)
        self.assertIsNone(current_budget.get())

    async def test_move_beam_shares_one_deadline_and_does_not_mutate_live_engine(self):
        saved = []
        e = engine(movement(), saved.append)
        decision = choose_actions(e)
        state, rng = e.state, e._rng.getstate()
        initial = state.model_dump_json()
        real_copy = BattleState.model_copy
        real_preview = move_preview.preview
        deadlines = []

        def reject_deep_copy(instance, *args, **kwargs):
            self.assertFalse(kwargs.get("deep"))
            return real_copy(instance, *args, **kwargs)

        def preview(*args, **kwargs):
            budget = current_budget.get()
            self.assertIsNotNone(budget)
            self.assertGreater(kwargs["seconds"], 0.)
            self.assertAlmostEqual(monotonic() + kwargs["seconds"], budget.deadline, delta=.01)
            deadlines.append(budget.deadline)
            return real_preview(*args, **kwargs)

        player = BrainPlayer(decision.side, search_seconds=2.)
        with (patch.object(BattleState, "model_copy", reject_deep_copy),
              patch("arena.move_preview.preview", side_effect=preview)):
            proposal = await player.choose(decision, "")
        self.assertEqual(len(set(deadlines)), 1)
        self.assertIs(e.state, state)
        self.assertEqual(state.model_dump_json(), initial)
        self.assertEqual(e._rng.getstate(), rng)
        self.assertEqual(saved, [])
        self.assertEqual(proposal.command.kind, "move")
        self.assertIsNotNone(checked_trial(state, proposal.command))
        self.assertEqual(player.windows[0]["max_depth_reached"], 2)

    async def test_locked_attack_preserves_real_ticket_and_b2a_ablation_uses_compiler(self):
        start = forecast_fixture(attacks="D3")
        start = start.model_copy(update={"units": (*start.units, training_unit("second", "blue", (12., 13.)))})
        e = engine(start)
        begin = next(row.command for row in choose_actions(e).actions if row.command.kind == "begin_attack")
        e.submit(begin)
        decision = choose_actions(e)
        lock = e.state.attack_counts
        self.assertIsNotNone(lock)
        search = BrainPlayer("red")
        baseline = BrainPlayer("red", search=False)
        proposal = await search.choose(decision, "")
        old = await baseline.choose(decision, "")
        expected = compile_command(decision, route_window(decision), baseline.evaluator, Work())
        self.assertEqual(signature(old.command), signature(expected))
        self.assertIsNone(summarize((baseline,))["timings_ms"]["search_ms"]["p95"])
        self.assertEqual(proposal.command.attack_id, lock.attack_id)
        self.assertEqual(proposal.command.weapon_choices, ())
        self.assertIs(e.state.attack_counts, lock)
        self.assertGreater(search.windows[0]["search_diagnostics"]["damage_representatives"], 0)
        e.submit(proposal.command)

    async def test_shooting_beam_reaches_next_unit_when_no_reaction_or_pool_boundary(self):
        start = forecast_fixture()
        target = start.units[1].model_copy(update={"save": 6})
        weapon = start.units[0].models[0].weapons
        ally = training_unit("ally", "red", (7., 14.), weapons=weapon)
        state = start.model_copy(update={"units": (start.units[0], ally, target), "cp": Counters()})
        e = engine(state)
        decision = choose_actions(e)
        player = BrainPlayer(decision.side)
        commit = await play_window(e, decision, player)
        self.assertEqual(commit.command.kind, "declare_attack")
        self.assertEqual(player.windows[0]["max_depth_reached"], 2)

    async def test_charge_and_reroll_expand_two_branches_and_submit_engine_menu(self):
        state = _state(training_unit("charger", "red", (5., 8.)), training_unit("target", "blue", (12., 8.)),
                       phase="charge", cp=Counters())
        e = engine(state)
        player = BrainPlayer("red")
        result = await play_window(e, choose_actions(e), player)
        self.assertEqual(result.command.kind, "begin_charge")
        self.assertGreater(player.windows[0]["search_diagnostics"]["charge_success_failure"], 0)
        for total, expected in ((2, True), (11, False)):
            with self.subTest(total=total):
                ticket = PendingCharge(unit_id="charger", rolls=roll_with_total(total, 2), reroll_pending=True)
                e = engine(state.model_copy(update={"charge": ticket}))
                player = BrainPlayer("red")
                result = await play_window(e, choose_actions(e), player)
                self.assertEqual(result.command.reroll, expected)
                self.assertEqual(result.command.kind, "resolve_charge_reroll")
                self.assertGreater(player.windows[0]["search_diagnostics"]["charge_success_failure"], 0)
