"""Offline B1 contracts and independently verified fixed cases."""
from math import dist
from random import Random
from unittest import TestCase

from arena import attack_v8, terrain_v12
from arena.brain.candidates import (propose_attack_allocations, propose_moves, propose_special_placements,
                                    sample_objective_slots, sample_screen_line, sample_threat_boundary,
                                    validate_special_placement)
from arena.brain.evaluator import Evaluator, damage_forecast, expected_damage, projected_control
from arena.brain.knowledge import MatchKnowledge, PointValue, ValuationTable, board_topology, topology_overlay
from arena.brain.probe import (OFFICIAL, ORIGINAL, SPLIT, _state, cache_cases, cache_report, damage_gold,
                               forecast_fixture, move_window, movement_cases, movement_report, overlay_cases,
                               recorded_action, rosters, score_gold, training_unit)
from arena.engine import Engine
from arena.model import AttackSlot, ReserveArrival
from arena.squadplay import update_models


class ValuationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = move_window(OFFICIAL)
        cls.raw = rosters()
        cls.table = ValuationTable.build(cls.state, cls.raw)

    def test_two_audited_rosters_and_separate_faction_terrain_cost(self):
        for side, points in (("red", [110, 90, 180]), ("blue", [110, 150, 120])):
            source = next(row for row in self.state.roster_sources if row.side == side)
            units = [unit for unit in self.state.units if unit.side == side]
            self.assertEqual([self.table.points(unit).points for unit in units], points)
            for unit in units:
                self.assertEqual(self.table.key(unit), (13, source.source_sha256, unit.id))
                detail = self.table.points(unit)
                self.assertEqual(detail.provenance, "reviewed_base")
                self.assertEqual(detail.catalogue_revisions, source.catalogue_revisions)
        self.assertEqual([(row.category, row.points) for row in self.table.costs], [("faction_terrain", 0)])
        self.assertNotIn("points", type(self.state.units[0]).model_fields)

    def test_missing_and_mismatched_source_do_not_claim_official_points(self):
        for raw in ({}, {"red": self.raw["red"] + b" "}):
            table = ValuationTable.build(self.state, raw)
            detail = table.points(self.state.units[0])
            self.assertIsNone(detail.points)
            self.assertEqual(detail.provenance, "heuristic_fallback")
            self.assertGreater(detail.estimate, 0)
        sources = self.state.roster_sources[1:]
        with self.assertRaisesRegex(ValueError, "roster sources"):
            Evaluator(self.table).evaluate(self.state.model_copy(update={"roster_sources": sources}), "red")

    def test_replacement_inherits_origin_and_loses_material_with_figures(self):
        original = next(unit for unit in self.state.units if len(unit.models) == 20)
        half = terrain_v12.replacement(original, original.models[:10])
        self.assertEqual(self.table.key(half), self.table.key(original))
        self.assertLess(self.table.value(half, self.state).combat, 100)
        self.assertGreater(self.table.value(half, self.state).combat, 0)
        self.assertEqual(self.table.points(half), self.table.points(original))
        loss = original.models[0].model_copy(update={"damage_taken": original.models[0].max_health})
        wounded = update_models(original, (loss, *original.models[1:]))
        self.assertLess(self.table.value(wounded, self.state).combat, self.table.value(original, self.state).combat)

    def test_reserves_and_manifestation_zero_cost(self):
        unit = self.state.units[0]
        reserve = unit.model_copy(update={"location": "reserve", "reserve_arrival": ReserveArrival()})
        active = self.table.value(unit, self.state)
        self.assertAlmostEqual(self.table.value(reserve, self.state).combat, .65 * active.combat)
        self.assertEqual(self.table.value(reserve, self.state.model_copy(update={"battle_round": 4})).combat, 0)
        gone = reserve.model_copy(update={"location": "lost_reserve"})
        self.assertEqual(self.table.value(gone, self.state).combat, 0)
        manifestation = unit.model_copy(update={"keywords": ("MANIFESTATION",)})
        entry = self.table.points(manifestation)
        self.assertEqual(entry.points, 0)
        self.assertIsNone(entry.ppd(3))
        value = self.table.value(manifestation, self.state)
        self.assertEqual(value.combat, 0)
        self.assertGreater(value.marginal, 0)
        self.assertEqual(PointValue(150, "reviewed_base").ppd(3), 2)

    def test_static_profiles_and_matrix_do_not_change_after_casualty(self):
        knowledge = MatchKnowledge.build(self.state, self.raw)
        attackers = [unit for unit in self.state.units if unit.side == "blue"]
        target = self.state.units[0]
        ranged = [knowledge.matchups.baseline_damage[unit.id, target.id, "ranged"] for unit in attackers]
        self.assertGreater(max(ranged), 0)
        self.assertIn("SNIPER", knowledge.roles[attackers[-1].id])
        self.assertEqual(knowledge.topology, board_topology(self.state))


class CandidateTests(TestCase):
    def test_fixed_movement_denominators_and_ground_truth(self):
        report = movement_report(movement_cases())
        self.assertEqual(report["legality"], 1.)
        self.assertEqual(report["feasible_coverage"], 1.)
        self.assertLessEqual(report["full_mean_inches"], .5)
        self.assertNotIn("boundary_mismatch", report["coverage"])
        self.assertEqual(sum(report["counts"].values()), report["total_attempts"])
        self.assertEqual(report["counts"]["unsolved"], 1)
        self.assertEqual(report["counts"]["timeout"], 1)
        for attempt in report["attempts"]:
            if attempt["status"] == "repaired_legal":
                self.assertAlmostEqual(attempt["offset_inches"], dist(attempt["sample"]["anchor"], attempt["landing"]))

    def test_classifier_preserves_unattempted_samples_after_timeout(self):
        case = movement_cases()[0]
        attempts = propose_moves(case.decision, case.unit_id, case.samples, seconds=0)
        self.assertEqual(len(attempts), len(case.samples))
        self.assertTrue(all(row.status == "timeout" and row.command is None for row in attempts))

    def test_threat_and_screen_are_distinct_generation_hints(self):
        state = forecast_fixture()
        gunner = state.units[0]
        friend = training_unit("friend", "red", (7., 6.))
        state = state.model_copy(update={"units": (*state.units, friend)})
        self.assertEqual({row.kind for row in sample_threat_boundary(state, gunner)}, {"stage_charge", "zone_deny"})
        self.assertTrue(all(row.formation == "spread" for row in sample_screen_line(state, gunner)))
        self.assertTrue(sample_screen_line(state, gunner))

    def test_v9_split_and_v13_locked_attack_are_authoritative(self):
        fixed = forecast_fixture()
        other = training_unit("other", "blue", (12., 11.))
        gunner = fixed.units[0]
        gun = gunner.models[0].weapons[0]
        model = gunner.models[0].model_copy(update={"weapons": (
            gun.model_copy(update={"weapon": gun.weapon.model_copy(update={"attacks": 3})}),)})
        v9 = fixed.model_copy(update={"rules_revision": 9, "units": (update_models(gunner, (model,)), fixed.units[1], other)})
        v9_rows = propose_attack_allocations(v9, gunner.id).candidates
        self.assertTrue(any(len({a.target_id for a in row.command.allocations}) == 2 for row in v9_rows))
        for row in v9_rows:
            Engine(v9, Random(8), lambda _: None).submit(row.command)

        state, _ = recorded_action(SPLIT, lambda row: row["command"]["kind"] == "declare_attack")
        ticket = state.attack_counts
        opts = propose_attack_allocations(state, ticket.attacker_id)
        self.assertTrue(opts.candidates)
        self.assertTrue(any(len({a.target_id for a in row.command.allocations}) == 2 for row in opts.candidates))
        for row in opts.candidates:
            command = row.command
            self.assertEqual(command.attack_id, ticket.attack_id)
            self.assertFalse(command.weapon_choices)
            for slot in ticket.counts:
                self.assertEqual(sum(part.attack_count for part in command.allocations
                                     if (part.model_id, part.weapon_slot_id) == slot.key), slot.attacks)
            with self.assertRaises(ValueError):
                changed = command.model_copy(update={"weapon_choices": (AttackSlot(model_id=ticket.counts[0].model_id,
                                                                                   weapon_slot_id=ticket.counts[0].weapon_slot_id),)})
                Engine(state, Random(8), lambda _: None).submit(changed)
            Engine(state, Random(8), lambda _: None).submit(command)
        self.assertIs(state.attack_counts, ticket)

    def test_v13_weapon_loadout_and_crit_are_validated_per_slot(self):
        snapshot = forecast_fixture()
        unit, target = snapshot.units
        model = unit.models[0]
        primary = model.weapons[0].model_copy(update={"traits": ("Crit (Mortal)", "Crit (2 Hits)"), "choice_group": "weapon"})
        alternate = primary.model_copy(update={"name": "secondary", "traits": ("Crit (Auto-wound)",)})
        model = model.model_copy(update={"weapons": (primary, alternate)})
        state = snapshot.model_copy(update={"units": (update_models(unit, (model,)), target)})
        rows = propose_attack_allocations(state, unit.id).candidates
        self.assertEqual({row.command.weapon_choices[0].weapon_slot_id for row in rows}, {0, 1})
        kinds = {row.command.crit_choices.default for row in rows if row.command.crit_choices}
        self.assertEqual(kinds, {"Crit (Mortal)", "Crit (2 Hits)"})
        self.assertTrue(all(len(row.command.allocations) == 1 for row in rows))

    def test_reserve_proposal_uses_specialized_rules(self):
        unit = training_unit("reinforcement", "red", (5., 5.), location="reserve", reserve_arrival=ReserveArrival())
        state = _state(unit, training_unit("enemy", "blue", (45., 32.)))
        commands = propose_special_placements(state)
        self.assertTrue(commands)
        self.assertEqual(commands[0].kind, "set_up_reserve")
        commit = validate_special_placement(state, commands[0])
        self.assertEqual(commit.events[0].effect.kind, "reserve_set_up")
        self.assertEqual(state.get_unit(unit.id).location, "reserve")


class EvaluationTests(TestCase):
    def test_control_primary_and_card_errors_on_real_score_commits(self):
        for path in (OFFICIAL, ORIGINAL):
            with self.subTest(path=path):
                result = score_gold(path)
                self.assertTrue(result["control_exact"])
                self.assertEqual(result["control_max_abs_error"], 0)
                self.assertEqual(result["primary_vp_abs_error"], 0)
                self.assertEqual(result["card_vp_abs_error"], 0)
                self.assertGreater(sum(result["tactics"]), 0)

    def test_damage_oracle_and_range_change(self):
        for row in damage_gold().values():
            self.assertAlmostEqual(row["absolute_error"], 0.)
            self.assertAlmostEqual(row["mass_error"], 0.)
        initial, states = cache_cases()
        expected = {}
        for key, state in (("base", initial), ("far", states["same_seq_position"]), ("buff", states["same_seq_modifier"])):
            pmf = damage_forecast(state, "gun", "target", attack_mode="ranged", ability_source="shoot")
            expected[key] = expected_damage(pmf)
            self.assertLessEqual(len(pmf) - 1, state.get_unit("target").health)
        self.assertEqual(expected["far"], 0.)
        self.assertGreater(expected["buff"], expected["base"])
        with self.assertRaisesRegex(ValueError, "different battle snapshot"):
            damage_forecast(states["same_seq_position"], "gun", "target", attack_mode="ranged",
                            ability_source="shoot", geometry=attack_v8.AttackGeometry(initial))

    def test_every_cold_warm_negative_and_lru_cap(self):
        report = cache_report()
        self.assertEqual(len(report), 10)
        for name, row in report.items():
            with self.subTest(name=name):
                self.assertTrue(row["isolated_miss"] and row["cold_equals_warm"] and row["repeat_equals"])
                self.assertTrue(row.get("static_reused", True) and row.get("overlay_changed", True))
                self.assertTrue(row.get("exposure_changed", True))
        state = forecast_fixture()
        evaluator = Evaluator(ValuationTable.build(state))
        for version in range(40):
            evaluator.evaluate(state.model_copy(update={"version": version}), "red")
        self.assertEqual(evaluator.cache_info().currsize, 32)

    def test_twist_removed_objective_never_reenters_candidates(self):
        _, initial, state = overlay_cases()[0]
        removed = state.removed_objective_ids[0]
        topology = board_topology(initial)
        self.assertIs(board_topology(state), topology)
        self.assertIn(removed, topology_overlay(state, topology).removed_objective_ids)
        self.assertNotIn(removed, {row.objective_id for row in projected_control(state).objectives})
        anchors = {sample.anchor for sample in sample_objective_slots(state, state.units[0])}
        self.assertNotIn(next(row.center for row in initial.board.objectives if row.id == removed), anchors)

    def test_completed_state_does_not_award_future_points(self):
        state, _ = recorded_action(OFFICIAL, lambda row: any(
            event["effect"]["kind"] == "battle_tactic_completed" for event in row["events"]))
        ended = state.model_copy(update={"phase": "complete"})
        result = Evaluator(ValuationTable.build(state)).evaluate(ended, "red")
        self.assertTrue(result.projection.ended)
        self.assertEqual(result.projected_primary, 0)
        self.assertEqual(result.value, ended.vp.red - ended.vp.blue)
