from random import Random
from unittest import TestCase
from unittest.mock import patch

from arena.attack_v8 import attack_profiles
from arena.battle import battle_changes
from arena.combat_v8 import command_available, fight_candidates, order_of
from arena.engine import Engine
from arena.live import choose_actions
from arena.magic import return_slots
from arena.model import (
    AbilityDamage, BattleState, BeginCharge, BeginFight, BeginManeuver, ChargeFinished,
    Counters, DeclareAttack, EndPhase, FinishFight, FinishManeuver, ModelWeapon, Move,
    PileIn, Rally, React, RollPriority, SpendRally, StrikeApplied, TerrainRegion, TurnStarted, Weapon,
)
from arena.squadplay import update_models
from arena.tts.playback import cues
from test_formation_play import BOARD, command, opponent, squad


def piece(key, side, x, y, **changes):
    return opponent((x, y)).model_copy(update={"id": key, "side": side, "radius": .5, **changes})


def start(units, phase, **fields):
    return Engine(BattleState(board=fields.pop("board", BOARD), units=units, phase=phase, rules_revision=8,
                              **{"turn": 1, **fields}), Random(0), lambda _: None)


def advance(game, kind, **fields):
    return game.submit(command(game, kind, choose_side(game), **fields))


def choose_side(game):
    from arena.battle import decision_side
    return decision_side(game.state)


def close_reactions(game):
    advance(game, React, choice="pass")
    return advance(game, React, choice="pass")


class MovementTests(TestCase):
    def test_run_limits_roll_path_core_shoot_and_charge(self):
        red = piece("runner", "red", 5, 5, move=4)
        blue = piece("enemy", "blue", 20, 5)
        game = start((red, blue), "move")
        with patch.object(game, "roll_d6", return_value=(3,)) as dice:
            advance(game, BeginManeuver, unit_id=red.id, maneuver="run")
            dice.assert_called_once_with(1)
        for target in ((12.01, 5),):
            with self.assertRaisesRegex(ValueError, "allowance"):
                advance(game, FinishManeuver, destination=target)
        advance(game, FinishManeuver, destination=(12, 5))
        with self.assertRaisesRegex(ValueError, "already acted"):
            advance(game, Move, unit_id=red.id, destination=(13, 5))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            advance(game, BeginManeuver, unit_id=red.id, maneuver="run")
        for _ in range(2):
            advance(game, EndPhase)
        self.assertEqual(game.state.phase, "shooting")
        with self.assertRaisesRegex(ValueError, "no model"):
            advance(game, DeclareAttack, attacker_id=red.id, target_id=blue.id)
        advance(game, EndPhase)
        with self.assertRaisesRegex(ValueError, "ran or retreated"):
            advance(game, BeginCharge, unit_id=red.id)

    def test_run_cannot_cross_visible_combat_range(self):
        red = piece("runner", "red", 5, 5, move=18)
        blue = piece("enemy", "blue", 10, 7)
        game = start((red, blue), "move")
        advance(game, BeginManeuver, unit_id=red.id, maneuver="run")
        with self.assertRaisesRegex(ValueError, "combat range"):
            advance(game, FinishManeuver, destination=(15, 5))

    def test_retreat_exact_three_mortal_damage_and_ward(self):
        red = piece("runner", "red", 5, 5, move=3, ward=5)
        blue = piece("enemy", "blue", 6, 5)
        game = start((red, blue), "move")
        with patch.object(game, "roll_die", return_value=2):
            advance(game, BeginManeuver, unit_id=red.id, maneuver="retreat")
        self.assertEqual(game.state.get_unit(red.id).health, red.health)
        with self.assertRaisesRegex(ValueError, "invalid retreat"):
            advance(game, FinishManeuver, destination=(2.01, 5))
        with patch.object(game, "roll_d6", return_value=(5, 3)):
            result = advance(game, FinishManeuver, destination=(2, 5))
        self.assertEqual([event.effect.kind for event in result.events], ["moved", "maneuver_finished", "ability_damage"])
        damage = result.events[-1].effect
        self.assertEqual((damage.rolls, damage.ward_rolls, damage.amount), ((2,), (5, 3), 1))
        self.assertEqual(game.state.ran_or_retreated, (red.id,))

    def test_retreat_casualty_window_reads_postmove_models(self):
        red = squad(((5, 5), (5, 6.1)))
        blue = piece("enemy", "blue", 6.1, 5)
        game = start((red, blue), "move", choose_casualties=True)
        with patch.object(game, "roll_die", return_value=2):
            advance(game, BeginManeuver, unit_id=red.id, maneuver="retreat")
        advance(game, FinishManeuver, destination=(1.7, 5.55))
        self.assertIsInstance(game.state.damage_window.damage, AbilityDamage)
        self.assertAlmostEqual(game.state.get_unit(red.id).position[0], 1.7)
        from arena.model import AllocateDamage
        advance(game, AllocateDamage, model_ids=(red.models[0].model_id,))
        self.assertEqual(len(game.state.get_unit(red.id).living_models), 1)

    def test_redeploy_far_enemy_and_phase_budget(self):
        red = piece("r", "red", 5, 5)
        blue = piece("b", "blue", 20, 5)
        spare = piece("b2", "blue", 24, 5)
        game = start((red, blue, spare), "move", cp=Counters(blue=2))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            advance(game, BeginManeuver, unit_id=blue.id, maneuver="redeploy")
        advance(game, EndPhase)
        self.assertEqual((game.state.phase, choose_side(game)), ("move", "blue"))
        with patch.object(game, "roll_d6", return_value=(2,)), patch.object(game, "roll_die", side_effect=AssertionError):
            advance(game, BeginManeuver, unit_id=blue.id, maneuver="redeploy")
        with self.assertRaisesRegex(ValueError, "allowance"):
            advance(game, FinishManeuver, destination=(17, 5))
        advance(game, FinishManeuver, destination=(18, 5))
        self.assertIn(blue.id, game.state.ran_or_retreated)
        self.assertEqual(game.state.cp.blue, 1)
        self.assertFalse(command_available(game.state, spare, "redeploy"))
        advance(game, EndPhase)
        self.assertEqual(game.state.phase_commands, ())

    def test_redeploy_cannot_cross_combat_range_behind_wall(self):
        from test_aos_movement import wall
        red = piece("r", "red", 10, 10)
        blue = piece("b", "blue", 6, 8)
        board = BOARD.model_copy(update={"obstacles": (wall(4, 9, 16, 9.2),)})
        game = start((red, blue), "move", board=board, opponent_window=True, cp=Counters(blue=1))
        with patch.object(game, "roll_d6", return_value=(6,)):
            advance(game, BeginManeuver, unit_id=blue.id, maneuver="redeploy")
        with self.assertRaisesRegex(ValueError, "combat range"):
            advance(game, FinishManeuver, destination=(12, 8))


class FightTests(TestCase):
    def test_pile_in_may_pick_nonclosest_but_keep_all_original_contacts(self):
        red = piece("red", "red", 10, 10)
        near = piece("near", "blue", 10, 12.3)
        far = piece("far", "blue", 13.2, 10)
        game = start((red, near, far), "combat", fight_tier="open")
        advance(game, BeginFight, unit_id=red.id)
        with self.assertRaisesRegex(ValueError, "invalid pile"):
            advance(game, PileIn, target_id=far.id, destination=(9.8, 10))
        with self.assertRaisesRegex(ValueError, "invalid pile"):
            advance(game, PileIn, target_id=far.id, destination=(10.4, 8.3))
        with self.assertRaisesRegex(ValueError, "before selecting"):
            advance(game, DeclareAttack, attacker_id=red.id, target_id=near.id)
        advance(game, PileIn, target_id=far.id, destination=(10.2, 10))
        advance(game, DeclareAttack, attacker_id=red.id, target_id=near.id)
        self.assertEqual(game.state.pending.next_side, "red")

    def test_pile_in_forces_every_model_not_to_move_farther(self):
        red = squad(((10, 10), (10, 11.1)))
        enemy = piece("enemy", "blue", 13, 10)
        game = start((red, enemy), "combat", fight_tier="open")
        advance(game, BeginFight, unit_id=red.id)
        from arena.model import ModelMove
        paths = (ModelMove(model_id=red.models[0].model_id, destination=(10.2, 10)),
                 ModelMove(model_id=red.models[1].model_id, destination=(9.8, 11.1)))
        with self.assertRaises(ValueError):
            advance(game, PileIn, target_id=enemy.id, destination=(10, 10.55), model_paths=paths)

    def test_successful_charger_can_pile_in_after_disengagement(self):
        red = piece("red", "red", 5, 5)
        enemy = piece("enemy", "blue", 10, 5)
        game = start((red, enemy), "combat", fight_tier="open")
        self.assertEqual(fight_candidates(game.state), ())
        game.state = game.state.model_copy(update=battle_changes(game.state, ChargeFinished(unit_id=red.id, succeeded=True)))
        game.state = game.state.model_copy(update={"acted_units": ()})
        advance(game, BeginFight, unit_id=red.id)
        advance(game, PileIn, destination=(7, 5))
        self.assertTrue(game.target_available(game.state.get_unit(red.id), enemy))

    def test_first_resets_to_active_normal_and_last_keeps_alternation(self):
        units = (piece("rf", "red", 5, 5, keywords=("STRIKE-FIRST",)),
                 piece("bf", "blue", 8, 5, keywords=("STRIKE-FIRST",)),
                 piece("rn", "red", 5, 12, keywords=("STRIKE-FIRST", "Strike Last")),
                 piece("bl", "blue", 8, 12, keywords=("STRIKE-LAST",)),
                 piece("rl", "red", 5, 14.4, keywords=("STRIKE-LAST",)))
        game = start(units, "combat")
        self.assertEqual(order_of(game.state, units[2]), "normal")
        advance(game, EndPhase)
        self.assertEqual(choose_side(game), "blue")
        advance(game, EndPhase)
        self.assertEqual([unit.id for unit in fight_candidates(game.state)], ["rf", "bf"])
        with self.assertRaisesRegex(ValueError, "priority window"):
            advance(game, BeginFight, unit_id="rn")

        def fight(key, target):
            advance(game, BeginFight, unit_id=key)
            advance(game, PileIn)
            advance(game, DeclareAttack, attacker_id=key, target_id=target)
            with patch.object(game, "roll_d6", side_effect=lambda n: (1,) * n):
                close_reactions(game)
        fight("rf", "bf")
        fight("bf", "rf")
        advance(game, EndPhase)
        self.assertEqual(choose_side(game), "red")
        self.assertEqual([unit.id for unit in fight_candidates(game.state)], ["rn"])
        with self.assertRaisesRegex(ValueError, "must Fight"):
            advance(game, EndPhase)
        fight("rn", "bl")
        self.assertEqual(choose_side(game), "blue")
        self.assertEqual([unit.id for unit in fight_candidates(game.state)], ["bl", "rl"])


class OrdersTests(TestCase):
    def test_official_cp_grant_strict_underdog_and_round_reset(self):
        red = piece("r", "red", 5, 5)
        blue = piece("b", "blue", 20, 5)
        for points, expected in ((Counters(), Counters(red=4, blue=4)),
                                 (Counters(red=1, blue=3), Counters(red=5, blue=4))):
            game = start((red, blue), "priority", vp=points)
            advance(game, RollPriority)
            self.assertEqual(game.state.cp, expected)
            game.state = game.state.model_copy(update={"phase": "score", "turn": 2})
            advance(game, EndPhase)
            self.assertEqual(game.state.cp, Counters())

    def test_attack_and_defence_durations_and_two_limits(self):
        gun = Weapon(range=30, attacks=1, hit=4, wound=4, damage=1)
        red = squad(((5, 5),))
        red = update_models(red, (red.models[0].model_copy(update={
            "weapons": (ModelWeapon(name="Companion gun", mode="ranged", weapon=gun, traits=("Companion",)),),
        }),))
        second = piece("r2", "red", 5, 8, weapon=gun)
        blue = piece("b", "blue", 12, 5, save=4)
        spare = piece("b2", "blue", 15, 8)
        game = start((red, second, blue, spare), "shooting", cp=Counters(red=3, blue=3))
        advance(game, DeclareAttack, attacker_id=red.id, target_id=blue.id)
        self.assertEqual(choose_side(game), "red")
        paid = advance(game, React, choice="all_out_attack")
        self.assertIn("全力进攻", cues(paid.events[1], game.state)["caption"])
        self.assertFalse(command_available(game.state, red, "rally"))
        self.assertFalse(command_available(game.state, second, "all_out_attack"))
        advance(game, React, choice="all_out_defence")
        self.assertFalse(command_available(game.state, spare, "all_out_defence"))
        with patch.object(game, "roll_d6", side_effect=lambda n: (4,) * n):
            result = close_reactions(game)
        outcome = result.events[-1].effect
        self.assertEqual(outcome.weapon_rolls[0].hit_modifier, 1)
        self.assertEqual(outcome.weapon_rolls[0].save_modifier, 1)
        self.assertEqual(game.stat_delta(red.id, "hit"), 0)
        advance(game, DeclareAttack, attacker_id=second.id, target_id=blue.id)
        self.assertFalse(game.attack_order_available("red", "all_out_attack"))
        with patch.object(game, "roll_d6", side_effect=lambda n: (4,) * n):
            result = close_reactions(game)
        self.assertEqual(result.events[-1].effect.weapon_rolls[0].save_modifier, 1)
        self.assertEqual(game.state.cp, Counters(red=2, blue=2))
        advance(game, EndPhase)
        self.assertEqual(game.stat_delta(blue.id, "save"), 0)

    def test_rally_musician_choice_and_mixed_allocation(self):
        unit = squad(((5, 5), (5, 6.2), (6.2, 5)))
        models = (unit.models[0].model_copy(update={"damage_taken": 1, "roles": ("Musician",)}),
                  unit.models[1].model_copy(update={"damage_taken": 2}), unit.models[2])
        red = update_models(unit, models)
        blue = piece("b", "blue", 20, 5)
        for musician, expected in ((True, 7), (False, 6)):
            game = start((red, blue), "hero", cp=Counters(red=2))
            with patch.object(game, "roll_d6", return_value=(6,) * expected) as dice:
                advance(game, Rally, unit_id=red.id, musician=musician)
                dice.assert_called_once_with(expected)
            with self.assertRaisesRegex(ValueError, "distinct slain"):
                advance(game, SpendRally, heal=1, model_ids=(models[1].model_id,) * 2)
            result = advance(game, SpendRally, heal=1, model_ids=(models[1].model_id,))
            self.assertEqual([item.effect.kind for item in result.events], ["rally_spent", "models_returned"])
            self.assertEqual(game.state.get_unit(red.id).health, 6)
            self.assertEqual(game.state.cp.red, 1)
        no_musician = update_models(unit, (models[0].model_copy(update={"damage_taken": 2}), *models[1:]))
        game = start((no_musician, blue), "hero", cp=Counters(red=1))
        with patch.object(game, "roll_d6", return_value=(1,) * 6) as dice:
            advance(game, Rally, unit_id=unit.id)
            dice.assert_called_once_with(6)

    def test_enemy_hero_phase_rally_and_return_cannot_enter_new_combat(self):
        unit = squad(((5, 5), (6.4, 5)))
        blue = update_models(unit, (unit.models[0], unit.models[1].model_copy(update={"damage_taken": 2})))
        blue = blue.model_copy(update={"side": "blue"})
        enemy = piece("r", "red", 9.4, 5)
        game = start((enemy, blue), "hero", cp=Counters(blue=1))
        advance(game, EndPhase)
        self.assertEqual(choose_side(game), "blue")
        with patch.object(game, "roll_d6", return_value=(6,) * 6):
            advance(game, Rally, unit_id=blue.id)
        self.assertNotEqual(return_slots(game.state, blue, 1)[0].position, (6.4, 5))
        advance(game, SpendRally, model_ids=(blue.models[1].model_id,))
        self.assertEqual(game.state.cp.blue, 0)


class TargetTests(TestCase):
    def test_guarded_hero_filters_each_shooter_and_excludes_monsters(self):
        gun = Weapon(range=25, attacks=1, hit=4, wound=4, damage=1)
        red = squad(((4, 5), (5.2, 5)))
        red = update_models(red, tuple(model.model_copy(update={"weapons": (ModelWeapon(name="gun", mode="ranged", weapon=gun),)})
                                      for model in red.models))
        hero = piece("h", "blue", 17.9, 5, keywords=("HERO", "INFANTRY"))
        escort = piece("escort", "blue", 18, 7)
        game = start((red, hero, escort), "shooting")
        profiles = attack_profiles(game.state, red, hero)
        self.assertEqual([(key, penalty) for key, _, penalty in profiles], [(red.models[1].model_id, -1)])
        monster = hero.model_copy(update={"keywords": ("HERO", "MONSTER")})
        self.assertEqual([penalty for _, _, penalty in attack_profiles(game.state, red, monster)], [0, 0])
        cavalry = hero.model_copy(update={"keywords": ("HERO", "CAVALRY")})
        self.assertEqual([penalty for _, _, penalty in attack_profiles(game.state, red, cavalry)], [-1, -1])

    def test_cover_does_not_stack_and_melee_charge_and_fly_exemptions(self):
        red = piece("r", "red", 5, 5)
        blue = piece("b", "blue", 7.8, 5)
        terrain = tuple(TerrainRegion(id=f"cover-{i}", kind="area", cover=True,
                        vertices=((7.1, 4), (9, 4), (9, 6), (7.1, 6))) for i in range(2))
        board = BOARD.model_copy(update={"terrain": terrain})
        game = start((red, blue), "combat", board=board)
        self.assertEqual(attack_profiles(game.state, red, blue)[0][2], -1)
        self.assertEqual(attack_profiles(game.state, red, blue.model_copy(update={"keywords": ("FLY",)}))[0][2], 0)
        self.assertEqual(attack_profiles(game.state.model_copy(update={"charged_units": (blue.id,)}), red, blue)[0][2], 0)

    def test_obscuring_clipping_and_fly_not_charge_exception(self):
        gun = Weapon(range=25, attacks=1, hit=4, wound=4, damage=1)
        red = piece("r", "red", 5, 5, weapon=gun)
        blue = piece("b", "blue", 12, 5)
        def area(x):
            return TerrainRegion(id="screen", kind="area", obscuring=True,
                                 vertices=((x, 3), (x + .2, 3), (x + .2, 7), (x, 7)))
        game = start((red, blue), "shooting", board=BOARD.model_copy(update={"terrain": (area(9),)}),
                     charged_units=(blue.id,))
        self.assertEqual(attack_profiles(game.state, red, blue), ())
        self.assertTrue(attack_profiles(game.state, red, blue.model_copy(update={"keywords": ("FLY",)})))
        near = game.state.model_copy(update={"board": BOARD.model_copy(update={"terrain": (area(7),)})})
        self.assertTrue(attack_profiles(near, red, blue))

    def test_obscuring_allows_in_range_shoot_in_combat(self):
        red, blue = squad(((5, 5),)), piece("b", "blue", 7.8, 5)
        gun = Weapon(range=25, attacks=1, hit=4, wound=4, damage=1)
        red = update_models(red, (red.models[0].model_copy(update={"weapons": (
            ModelWeapon(name="pistol", mode="ranged", weapon=gun, traits=("Shoot in Combat",)),
        )}),))
        area = TerrainRegion(id="screen", kind="area", obscuring=True,
                             vertices=((7, 4), (9, 4), (9, 6), (7, 6)))
        board = BOARD.model_copy(update={"terrain": (area,)})
        game = start((red, blue), "shooting", board=board)
        self.assertTrue(attack_profiles(game.state, red, blue))
        farther = blue.model_copy(update={"position": (9.5, 5)})
        area = area.model_copy(update={"vertices": ((9, 4), (10, 4), (10, 6), (9, 6))})
        board = board.model_copy(update={"terrain": (area,)})
        state = game.state.model_copy(update={"board": board, "units": (red, farther)})
        self.assertEqual(attack_profiles(state, red, farther), ())

    def test_partial_terrain_has_open_sightline_away_from_centre_and_tangents(self):
        from shapely.geometry import Point, box
        from arena.attack_v8 import behind

        source = ("r", (5, 5), 0, Point(5, 5).buffer(.5))
        target = ("b", (13, 5), 0, Point(13, 5).buffer(.5))
        cutout = box(9, 4, 9.2, 5.12).union(box(9, 5.29, 9.2, 6))
        self.assertFalse(behind(source, (target,), cutout, 3))
        self.assertTrue(behind(source, (target,), box(9, 4, 9.2, 6), 3))

    def test_shooting_filters_model_by_weapon_range_and_wall(self):
        from test_aos_movement import wall

        gun = Weapon(range=12, attacks=1, hit=4, wound=4, damage=1)
        red = squad(((5, 5), (6.15, 5), (5, 6.15), (3.85, 5)))
        red = update_models(red, tuple(model.model_copy(update={"weapons": (ModelWeapon(name="gun", mode="ranged", weapon=gun),)})
                                      for model in red.models))
        enemy = piece("b", "blue", 17.92, 5)
        board = BOARD.model_copy(update={"obstacles": (wall(8, 5.45, 8.4, 6.9),)})
        game = start((red, enemy), "shooting", board=board)
        self.assertEqual([key for key, _, _ in attack_profiles(game.state, red, enemy)],
                         [red.models[0].model_id, red.models[1].model_id])

    def test_scoped_stat_survives_other_turn_then_expires_on_caster_start(self):
        from arena.model import Modifier, ModifiersExpired
        red = piece("r", "red", 5, 5)
        blue = piece("b", "blue", 12, 5)
        mod = Modifier(target_id="b", stat="wound", delta=-1, source="Thundershock", expires_after_turn=1,
                       scope="next_turn", expires_on_side="red")
        game = start((red, blue), "hero", modifiers=(mod,), strike_effects=(StrikeApplied(unit_id="b", order="last", source="Warpgale"),))
        self.assertEqual(order_of(game.state, blue), "last")
        for effect in (ModifiersExpired(turn=1), TurnStarted(side="blue")):
            game.state = game.state.model_copy(update=battle_changes(game.state, effect))
        self.assertEqual(order_of(game.state, blue), "normal")
        self.assertEqual(game.stat_delta("b", "wound"), -1)
        game.state = game.state.model_copy(update=battle_changes(game.state, TurnStarted(side="red")))
        self.assertEqual(game.stat_delta("b", "wound"), 0)


class CompatibilityTests(TestCase):
    def test_v7_replays_defender_first_guard_and_legacy_cp(self):
        import json
        from pathlib import Path
        from arena.replay import presentation_timeline

        path = Path(__file__).with_name("fixtures") / "legacy-v7.jsonl"
        with path.open(encoding="utf-8") as stream:
            self.assertEqual(json.loads(stream.readline())["format_version"], 7)
        with patch.object(Engine, "roll_d6", side_effect=AssertionError("replay rolled")):
            rows = list(presentation_timeline(path))
        attacks = [state for event, state, _ in rows if event and event.effect.kind == "attack_declared"]
        self.assertTrue(attacks)
        for state in attacks:
            self.assertEqual(state.pending.next_side, state.get_unit(state.pending.target_id).side)
        guards = [event for event, _, _ in rows if event and event.effect.kind == "reaction_chosen"
                  and event.effect.choice == "guard"]
        self.assertTrue(guards)
        self.assertEqual(rows[-1][1].phase, "complete")
        self.assertEqual(rows[-1][1].rules_revision, 7)
