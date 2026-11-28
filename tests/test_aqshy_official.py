from pathlib import Path
from unittest import TestCase

from arena import aqshy, aqshy_official as rules, aqshy_registry as registry, season_v10
from arena.aqshy_cards import Tactics, glorious_victory
from arena.live import choose_actions
from arena.model import (
    AbilityDamage, AugmentEmberstone, BattleMark, BattleState,
    CacheEmberstone, Contest, Counters, DamagePhase, Emberstone, EndPhase, FightThroughPain,
    InitializeObjectives, ChoosePriority, PriorityDecided, ResolveAqshyTwist,
    ModelDamage, ReserveArrival, SelectDamagePool, TerrainContest, TurnDeath, TurnLedger, TurnStarted,
)
from arena.phase5a import unit
from arena.replay import restore
from arena.rules_v13 import check_legacy_payload
from test_aqshy import fold, update
from test_matchplay_v13 import gun
from test_warscroll_v11 import DiceEngine, submit


def game(*units, plan="warped_ruins", **data):
    pack = registry.load(plan, "red")
    return BattleState(board=aqshy.board_for(pack.plan), battleplan=aqshy.settings(pack), units=units,
                       rules_revision=13, **data)


def battle(*units, plan="warped_ruins", **changes):
    return update(game(*units, plan=plan), **(dict(
        turn=1, phase="score", active_side="red", fury_level=Counters(red=4, blue=4),
        rage_dice=Counters(red=4, blue=4), turn_ledger=TurnLedger()) | changes))


def green(*keys):
    return tuple(Contest(objective_id=key, control=Counters(red=3), owner="red") for key in keys)


def ground(*keys):
    return tuple(TerrainContest(terrain_id=key, control=Counters(red=3), owner="red") for key in keys)


def u(key, x, y, side="red", **args):
    return unit(key, side, (float(x), float(y)), **args)


class MapTests(TestCase):
    def test_strict_preflight_accepts_the_original_rosters_on_all_five_maps(self):
        import argparse
        from arena import preflight

        parser = argparse.ArgumentParser()
        preflight.configure(parser)
        common = ["--red-roster", "arena/fixtures/new_recruit/stormcast-380.json",
                  "--blue-roster", "arena/fixtures/new_recruit/skaven-380.json",
                  "--battlepack", registry.PACK_ID]
        for name in registry.MAP_IDS:
            with self.subTest(name=name):
                result = preflight.preflight(parser.parse_args([*common, "--battleplan-id", name]))
                self.assertTrue(result["ok"], result["issues"])
                self.assertEqual(result["deployment"]["status"], "ok")
                self.assertEqual((result["armies"]["red"]["points"], result["armies"]["blue"]["points"]), (380, 380))

    def test_all_official_maps_validate_and_attacker_swaps_territories(self):
        for name, markers in zip(registry.MAP_IDS, (5, 6, 6, 5, 6), strict=True):
            with self.subTest(name=name):
                red, blue = registry.load(name, "red"), registry.load(name, "blue")
                self.assertNotEqual(red.content_sha256, blue.content_sha256)
                self.assertEqual(len(aqshy.validate_pack(red).objectives), markers)
                self.assertEqual(len(aqshy.validate_pack(blue).terrain), 8)
                self.assertEqual(red.plan.territories[0].vertices, blue.plan.territories[0].vertices)
                self.assertEqual(blue.plan.territories[0].side, "blue")
        self.assertEqual(registry.load("warped_ruins", "red").plan.max_nearest_terrain_inches, 12.)
        self.assertTrue(registry.load("whats_yours_is_ours", "red").plan.territories[0].components)

    def test_exact_nine_inch_deployment_boundary(self):
        cards = registry.select_cards(("smokescreen", "siege_of_ashes"), ("smokescreen", "siege_of_ashes"))
        # Warped Ruins shares a y=22 frontier. These 1" bases end at y=13 or y<13.
        for y, valid in ((12.5, False), (12.4999, True)):
            state = game(u("r", 28, y), u("b", 30, 37, "blue"), tactics=cards)
            if valid:
                season_v10.validate_initial(state)
            else:
                with self.assertRaisesRegex(ValueError, "more than 9"):
                    season_v10.validate_initial(state)

    def test_into_the_fire_gateway_and_underdog_scores(self):
        from arena.primitives_v12 import effective_traits
        a = u("a", 15, 21)
        arm = update(gun(), mode="melee")
        state = battle(a, plan="into_the_fire", phase="combat", objectives=green("O2"), terrain_control=ground("T6"))
        self.assertIn("Anti-charge (+1 Rend)", effective_traits(state, a, arm))
        self.assertNotIn("Anti-charge (+1 Rend)", effective_traits(state, a, update(arm, mode="ranged")))
        self.assertFalse(rules.gateway(update(state, terrain_control=ground("T5")), a, arm))
        holder = u("holder", 8, 25)
        state = update(state, phase="score", units=(holder,), round_underdog="red")
        self.assertEqual(rules.defenders_bonus(state, holder), 3)
        self.assertEqual(next(row.control.red for row in aqshy.terrain_contests(state) if row.terrain_id == "T6"), 4)
        self.assertEqual(rules.primary(state, green("O2", "O3"), ()).vp, 10)
        self.assertEqual(rules.defenders_bonus(update(state, phase="combat"), holder), 0)

    def test_bloodstained_coasts_cache_round_and_augment_clearance(self):
        a = u("a", 30, 16.5)
        brother = u("brother", 45, 11)
        enemy = u("enemy", 25, 28, "blue")
        state = battle(a, brother, enemy, plan="bloodstained_coasts", phase="hero", objectives=green("O1"))
        self.assertFalse(rules.sliver_targets(state, "red"))
        e = DiceEngine(update(state, battle_round=2))
        submit(e, CacheEmberstone, unit_id=a.id)
        self.assertEqual(e.state.emberstone[0].count, 1)
        with self.assertRaises(ValueError):
            submit(e, CacheEmberstone, unit_id=a.id)
        emberstone = (*e.state.emberstone, Emberstone(unit_id=brother.id, count=2),
                     Emberstone(unit_id=enemy.id, count=1))
        for underdog, remaining in (("red", (brother.id, enemy.id)), ("blue", (enemy.id,))):
            e.state = update(e.state, phase="combat", fight_tier="pre", charged_units=(a.id,),
                             emberstone=emberstone, round_underdog=underdog)
            submit(e, AugmentEmberstone, unit_id=a.id, stat="wound")
            self.assertEqual(tuple(row.unit_id for row in e.state.emberstone), remaining)
            self.assertEqual(e.state.rule_modifiers[-1].effect.weapons.mode, "melee")
        opening = (Contest(objective_id="O2", control=Counters(blue=2), owner="blue"),)
        self.assertEqual(rules.primary(e.state, green("O1", "O2"), ()).vp, 6)
        self.assertEqual(rules.primary(update(e.state, turn_ledger=TurnLedger(starting_objectives=opening)),
                                       green("O1", "O2"), ()).vp, 10)

    def test_avalanche_focus_modifier_and_zero_one_objective_scoring(self):
        state = battle(u("contender", 15, 10), plan="avalanche_of_ash", phase="priority", initial_control_resolved=True,
                       battle_round=2, round_underdog="red", twist_first="blue")
        e = DiceEngine(state, (5, 1, 1, 1, 1, 1))
        rows = submit(e, ResolveAqshyTwist, target_id="O1", focus_modifier=3)
        self.assertEqual([row.objective_id for row in rows if row.kind == "objective_removed"], ["O1"])
        self.assertEqual(rows[0].collapse_rolls[0].contenders, 1)
        self.assertEqual(e.state.active_side, "blue")
        e = DiceEngine(state, (6, 1, 1, 1, 1, 1))
        rows = submit(e, ResolveAqshyTwist, target_id="O1", focus_modifier=-3)
        self.assertFalse(any(row.kind == "objective_removed" for row in rows))
        keys = tuple(p.id for p in state.board.objectives)
        one = update(state, removed_objective_ids=keys[:-1])
        none = update(state, removed_objective_ids=keys)
        self.assertEqual(rules.primary(one, (), ground("T8")).vp, 3)
        self.assertEqual(rules.primary(none, (), ground("T8")).vp, 10)
        self.assertEqual(rules.primary(none, (), ground("T1")).vp, 7)

    def test_coveted_pair_parity_and_override(self):
        state = battle(plan="whats_yours_is_ours", battle_round=2)
        self.assertEqual(rules.primary(state, green("O1", "O5"), ()).vp, 10)
        self.assertEqual(rules.primary(state, green("O2", "O4"), ()).vp, 7)
        self.assertEqual(rules.coveted(update(state, battle_round=3)), "golden_lions")
        e = DiceEngine(update(state, phase="priority", round_underdog="red", twist_first="blue"))
        submit(e, ResolveAqshyTwist, target_id="golden_lions")
        self.assertEqual(rules.primary(update(e.state, active_side="red"), green("O2", "O4"), ()).vp, 10)
        self.assertEqual(e.state.active_side, "blue")

    def test_warpfire_reaches_both_sides_once_with_two_fires_and_resumes(self):
        state = battle(u("two-fires", 9, 16, ward=5), u("blue", 7, 26, "blue"),
                       phase="priority", initial_control_resolved=True, battle_round=2, round_underdog="blue",
                       flaming_terrain=("T1",), twist_first="red")
        e = DiceEngine(state, (3, 2, 6, 1, 1))
        self.assertIn("T4", rules.twist_targets(state))
        self.assertNotIn("T8", rules.twist_targets(state))
        with self.assertRaises(ValueError):
            submit(e, EndPhase)
        submit(e, ResolveAqshyTwist, target_id="T4")
        pools = e.state.damage_plan.groups[0].pools
        self.assertEqual([(row.pool.target_id, row.pool.amount) for row in pools], [("two-fires", 3), ("blue", 2)])
        for row in pools:
            submit(e, SelectDamagePool, pool_id=row.pool_id)
            self.assertIsNotNone(e.state.pain_window)
            submit(e, FightThroughPain, spend=0)
        self.assertEqual(e.state.flaming_terrain, ("T1", "T4"))
        self.assertEqual(e.state.active_side, "red")
        self.assertEqual(e.state.phase, "hero")
        self.assertIsNone(e.state.twist_resume)
        self.assertEqual(rules.primary(e.state, green("O1", "O6"), ()).vp, 10)
        self.assertEqual(rules.primary(e.state, green("O1", "O2"), ()).vp, 7)


class CardTests(TestCase):
    def check(self, card, tier, yes, no, objectives=(), terrain=()):
        self.assertTrue(Tactics(yes, "red", objectives, terrain).complete(card, tier), (card, tier, "positive"))
        self.assertFalse(Tactics(no, "red", objectives, terrain).complete(card, tier), (card, tier, "negative"))

    def test_blazing_onslaught_all_stages(self):
        victim = u("victim", 20, 26, "blue")
        mark = BattleMark(side="blue", kind="hideout", target_id="T2")
        wounds = tuple(DamagePhase(unit_id=victim.id, phase=phase) for phase in ("move", "hero", "combat"))
        deaths = tuple(TurnDeath(unit_id=key, side="blue", hero=False, charged_melee=False, started_engaged=False)
                       for key in ("victim", "other"))
        state = battle(victim, battle_marks=(mark,), turn_ledger=TurnLedger(damage_phases=wounds, deaths=deaths))
        self.check("blazing_onslaught", 0, state, update(state, turn_ledger=TurnLedger(damage_phases=wounds[:2])))
        self.check("blazing_onslaught", 1, state, update(state, battle_marks=()), terrain=ground("T2"))
        self.check("blazing_onslaught", 2, state, update(state, turn_ledger=TurnLedger(deaths=deaths[:1])),
                   terrain=ground("T2"))

    def test_burning_for_vengeance_all_stages(self):
        card = "burning_for_vengeance"
        quarters = tuple(u(f"q{i}", x, y) for i, (x, y) in enumerate(((5, 5), (55, 5), (5, 38), (55, 38))))
        self.check(card, 0, battle(*quarters, turn_ledger=TurnLedger(setup_units=("q0",))),
                   battle(*quarters, turn_ledger=TurnLedger(setup_units=("q0", "q1"))))
        fugitive = u("f", 22.5, 33, "blue", keywords=("HERO",))
        mark = BattleMark(side="red", kind="fugitive", target_id="f")
        chasing = (u("a", 20, 26), u("b", 24, 26), u("c", 22, 40))
        surrounding = (u("a", 22, 30), u("b", 25, 33), u("c", 20, 33))
        self.check(card, 1, battle(*chasing, fugitive, battle_marks=(mark,)),
                   battle(*chasing[:2], fugitive, battle_marks=(mark,)))
        self.check(card, 2, battle(*surrounding, fugitive, battle_marks=(mark,)),
                   battle(*surrounding[:2], fugitive, battle_marks=(mark,)))

    def test_flanking_firestorm_all_stages_and_errata_uses_terrain(self):
        card = "flanking_firestorm"
        # T2 is the northern obstacle. Neither claimant is within 6" of red's territory.
        a, b = u("a", 22.5, 33), u("b", 10.227, 36.4)
        self.check(card, 0, battle(a, b), battle(a, b, turn_ledger=TurnLedger(setup_units=(b.id,))),
                   objectives=green("O5"), terrain=ground("T2"))
        a, b = u("a", 4, 42), u("b", 56, 42)
        self.check(card, 1, battle(a, b), battle(a, update(b, position=(4., 41.),
            models=(update(b.models[0], position=(4., 41.)),))))
        commander = u("hero", 10, 36, keywords=("HERO",))
        enemy = u("enemy", 52, 36, "blue")
        self.check(card, 2, battle(commander, a, enemy), battle(commander, enemy))

    def test_legend_of_the_parch_all_stages_with_reserves_faq(self):
        card = "legend_of_the_parch"
        death = TurnDeath(unit_id="enemy", side="blue", hero=False, charged_melee=True, started_engaged=True)
        self.check(card, 0, battle(turn_ledger=TurnLedger(deaths=(death,))),
                   battle(turn_ledger=TurnLedger(deaths=(update(death, started_engaged=False),))))
        heroes = (u("h1", 21, 31, keywords=("HERO",)), u("h2", 24, 31, keywords=("HERO",)))
        enemy = u("enemy", 22.5, 35, "blue")
        reserve = u("reserve", 0, 0, keywords=("HERO",), location="reserve", reserve_arrival=ReserveArrival())
        self.check(card, 1, battle(*heroes, enemy), battle(*heroes, enemy, reserve))
        self.check(card, 2, battle(*heroes), battle(*heroes, turn_ledger=TurnLedger(starting_objectives=green("O5"))),
                   objectives=green("O5"))

    def test_siege_of_ashes_all_stages(self):
        card = "siege_of_ashes"
        a, b = u("a", 30, 25), u("b", 33, 25)
        self.check(card, 0, battle(a, b), battle(a, u("far", 39, 25)))
        a, b = u("a", 22.5, 33), u("b", 23, 34)
        ledger = TurnLedger(move_units=("b",), charged_units=("b",))
        self.check(card, 1, battle(a, b, turn_ledger=ledger),
                   battle(b, turn_ledger=ledger), objectives=green("O5"))
        friends = (u("a", 28, 22), u("b", 32, 22), u("c", 30, 24))
        self.check(card, 2, battle(*friends), battle(*friends, u("enemy", 30, 26, "blue")))

    def test_smokescreen_all_stages(self):
        card = "smokescreen"
        enemy = u("enemy", 22.5, 33, "blue")
        self.check(card, 0, battle(enemy), battle(), objectives=green("O5"))
        died = TurnDeath(unit_id="red", side="red", hero=False, charged_melee=False, started_engaged=False)
        self.check(card, 1, battle(turn_ledger=TurnLedger(deaths=(died,))), battle())
        # O3/O4 are on the frontier, so their marker discs are within blue territory too.
        self.assertTrue(Tactics(battle(), "red", green("O3", "O4", "O5", "O6"), ()).complete(card, 2))
        self.assertFalse(Tactics(battle(), "red", green("O3", "O4", "O5"), ()).complete(card, 2))

    def test_marks_precede_priority_and_reserve_fugitive_is_selectable(self):
        cards = registry.select_cards(("blazing_onslaught", "burning_for_vengeance"), ("smokescreen", "siege_of_ashes"))
        red = u("r", 24, 5, keywords=("HERO",))
        blue = u("reserve", 0, 0, "blue", keywords=("HERO",), location="reserve", reserve_arrival=ReserveArrival())
        e = DiceEngine(game(red, blue, tactics=cards))
        submit(e, InitializeObjectives)
        self.assertEqual(e.state.decision_kind, "aqshy_setup")
        with self.assertRaisesRegex(ValueError, "must choose"):
            submit(e, ChoosePriority, first_side="red")
        e.submit(choose_actions(e).actions[0].command)
        e.submit(choose_actions(e).actions[0].command)
        self.assertEqual([(m.kind, m.side, m.target_id) for m in e.state.battle_marks],
                         [("fugitive", "red", "reserve"), ("hideout", "blue", "T2")])
        self.assertEqual(e.state.decision_kind, "priority")

    def test_seize_prevents_tactics_and_glorious_victory_tiebreaks(self):
        from arena.aqshy_cards import scored
        cards = registry.select_cards(("smokescreen", "siege_of_ashes"), ("smokescreen", "siege_of_ashes"))
        enemy = u("enemy", 22.5, 33, "blue")
        state = battle(enemy, tactics=cards, turn_ledger=TurnLedger(starting_cards=cards), turn=3)
        self.assertEqual(len(scored(state, green("O5"), ())), 1)
        seized = PriorityDecided(first_side="red", choosing_side="red", double_turn=True, reason="voluntary_seize")
        self.assertFalse(scored(update(state, priority_decision=seized), green("O5"), ()))
        for score, result, winner in ((Counters(red=5), "major", "red"), (Counters(blue=4), "minor", "blue"),
                                      (Counters(), "draw", None)):
            outcome = glorious_victory(update(state, vp=score))
            self.assertEqual((outcome.result, outcome.winner), (result, winner))
        achieved = (update(cards[0], completed=1), *cards[1:])
        self.assertEqual(glorious_victory(update(state, tactics=achieved)).winner, "red")
        with self.assertRaisesRegex(ValueError, "require v13"):
            check_legacy_payload(cards[0])

    def test_ledger_counts_allocated_damage_once_per_phase_and_reinitializes(self):
        attacker, victim = u("a", 28, 24), u("v", 30, 24, "blue", health=10)
        state = fold(game(attacker, victim), TurnStarted(side="red"))
        self.assertIn(victim.id, state.turn_ledger.starting_engaged)
        for phase, total in (("hero", 1), ("hero", 2), ("shooting", 3), ("combat", 4)):
            state = update(state, phase=phase)
            state = fold(state, AbilityDamage(target_id=victim.id, amount=1,
                         model_damage=(ModelDamage(model_id=victim.models[0].model_id, damage_taken=total),)))
        self.assertEqual([row.phase for row in state.turn_ledger.damage_phases], ["hero", "shooting", "combat"])
        state = fold(state, TurnStarted(side="blue"))
        self.assertFalse(state.turn_ledger.damage_phases)
