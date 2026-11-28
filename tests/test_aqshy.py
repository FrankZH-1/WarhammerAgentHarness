from unittest import TestCase

from arena import aqshy, season_v10
from arena.battle import control_picker, decision_side
from arena.engine import apply_event
from arena.live import choose_actions
from arena.model import (
    ActivatePlaceOfPower, AttackPool, AttackSlot, Banish, ChoosePlaceOfPower,
    ChoosePriority, CloseAbilityWindow, Counters, DamageComponent, DamageGroup, DamagePlan, DamagePlanOpened,
    DamagePoolV12, DamageSource, EndPhase, EruptionOfFury, FightThroughPain, InitializeObjectives,
    InvokeAbility, ObjectiveRemoved, PlaceOfPower, React, RecordedEvent,
    ReserveSpec, SelectDamagePool, TurnStarted, Unbind,
)
from arena.phase5a import unit
from arena.phase5e2b1 import fixture
from arena.replay import MatchplayBattleHeader, append_record
from arena.rules_v13 import check_legacy_payload
from test_primitives_v12 import reviewed, WITHER
from test_warscroll_v11 import DiceEngine, submit


def fold(state, event):
    return apply_event(state, RecordedEvent(seq=state.version + 1, effect=event))


def update(state, **kwargs):
    return state.model_copy(update=kwargs)


def ready(*units, **kwargs):
    return update(fixture(), units=units, fury_level=Counters(red=4, blue=4), rage_dice=Counters(red=4, blue=4),
                  **kwargs)


def select(engine):
    plan = engine.state.damage_plan
    return submit(engine, SelectDamagePool, pool_id=plan.groups[0].pools[0].pool_id)


def with_pool(state, target, amount, *, kind="mortal", direct=False, ward_allowed=True):
    payload = AttackPool(target_id=target.id, amount=amount, direct_allocation=direct, components=(
        DamageComponent(amount=amount, kind=kind, source=DamageSource(), ward_allowed=ward_allowed),))
    row = DamagePoolV12(pool_id="P", owner=target.side, source="test", pool=payload)
    return fold(state, DamagePlanOpened(plan=DamagePlan(groups=(DamageGroup(pools=(row,)),), continuation="resume")))


def use_power(e, hero, terrain_id="T1"):
    return submit(e, ActivatePlaceOfPower, hero=PlaceOfPower(unit_id=hero.id, terrain_id=terrain_id))


class PackAndControlTests(TestCase):
    def test_existing_v13_header_serializes_with_identical_json(self):
        for name in ("matchplay-v13-base.jsonl", "matchplay-v13-random-split.jsonl"):
            with (Path("tests/fixtures") / name).open() as stream:
                expected = stream.readline()
            output = StringIO()
            append_record(output, MatchplayBattleHeader.model_validate_json(expected))
            self.assertEqual(json.loads(output.getvalue()), json.loads(expected))

    def test_hash_embeds_board_and_rules_and_old_state_gates_new_payload(self):
        state = fixture()
        header = MatchplayBattleHeader(initial=state, config_sha256=season_v10.config_digest(state))
        self.assertEqual(MatchplayBattleHeader.model_validate_json(header.model_dump_json()).initial, state)
        pack = state.battleplan.battlepack
        tampered = update(pack, attacker="blue")
        with self.assertRaisesRegex(ValueError, "content hash mismatch"):
            aqshy.validate_pack(tampered)
        with self.assertRaisesRegex(ValueError, "requires? v13"):
            check_legacy_payload(state.battleplan)
        for rev in (12, 13):
            legacy = update(state, rules_revision=rev, battleplan=season_v10.preset()[0])
            with self.assertRaisesRegex(ValueError, "requires?"):
                fold(legacy, ObjectiveRemoved(objective_id="O1"))

    def test_strict_terrain_distances_and_nearest_limit(self):
        state = fixture()
        spec = state.battleplan.battlepack.plan
        aqshy.compile_pack(spec, "red")
        first, second, *rest = spec.terrain
        rectangle = season_v10.rectangle
        for label, vertices, error in (
            ("edge", rectangle(3., 8., 3., 2.), "table edge"),
            ("objective", rectangle(33. + 40/50.8, 4., 2., 2.), "objective marker"),
            ("terrain", rectangle(9.5, 9., 3., 2.), "6 inches apart"),
            ("size", rectangle(4., 8., 8., 2.), "size category"),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, error):
                aqshy.compile_pack(update(spec, terrain=(update(first, vertices=vertices), second, *rest)), "red")
        with self.assertRaisesRegex(ValueError, "nearest"):
            aqshy.compile_pack(update(spec, max_nearest_terrain_inches=7), "red")
        aqshy.compile_pack(update(spec, max_nearest_terrain_inches=18), "red")

    def test_terrain_control_not_sticky_and_objective_removal_keeps_map_and_history(self):
        a = unit("holder", "red", (7., 12.))
        e = DiceEngine(ready(a, phase="score", turn=1))
        original_board = e.state.board
        submit(e, EndPhase)
        self.assertEqual(e.state.terrain_control[0].owner, "red")
        starting = e.state.turn_ledger
        original_map = season_v10.config_digest(e.state)
        for objective in original_board.objectives[:-1]:
            e.state = fold(e.state, ObjectiveRemoved(objective_id=objective.id))
        self.assertEqual(len(season_v10.contests(e.state)), 1)
        e.state = fold(e.state, ObjectiveRemoved(objective_id=original_board.objectives[-1].id))
        self.assertEqual(season_v10.contests(e.state), ())
        self.assertEqual(e.state.objectives, ())
        self.assertEqual(e.state.turn_ledger, starting)
        self.assertEqual(e.state.board, original_board)
        self.assertEqual(season_v10.config_digest(e.state), original_map)
        e.state = update(e.state, phase="move", active_side="red", aqshy_turn=None, opponent_window=False)
        from arena.model import Move
        submit(e, Move, unit_id=a.id, destination=(10.5, 15.))
        self.assertIsNone(e.state.terrain_control[0].owner)
        e.state = update(e.state, phase="score")
        submit(e, EndPhase)
        self.assertEqual(e.state.objectives, ())

    def test_one_objective_and_one_terrain_with_active_side_first(self):
        # The test units intentionally make multiple physical claims across a broad frontage.
        a = unit("red", "red", (7., 12.), extra=((20., 12.), (30., 20.), (15., 20.)))
        b = unit("blue", "blue", (7., 32.), extra=((20., 32.), (30., 23.), (15., 23.)))
        e = DiceEngine(ready(a, b, phase="score", turn=1))
        self.assertEqual(control_picker(e.state)[0:2], ("objective", a))
        e.submit(choose_actions(e).actions[0].command)
        self.assertEqual(control_picker(e.state)[0:2], ("terrain", a))
        e.submit(choose_actions(e).actions[0].command)
        self.assertEqual(decision_side(e.state), "blue")
        self.assertEqual(len(e.state.assignments), 1)
        self.assertEqual(len(e.state.terrain_assignments), 1)
        for _ in range(2):
            e.submit(choose_actions(e).actions[0].command)
        self.assertIsNone(control_picker(e.state))
        self.assertEqual(sum(row.control.red > 0 for row in aqshy.terrain_contests(e.state)), 1)
        self.assertEqual(sum(row.control.red > 0 for row in season_v10.contests(e.state)), 1)


class TurnAndMagicTests(TestCase):
    def test_resource_order_free_initial_and_round_reset(self):
        e = DiceEngine(fixture())
        submit(e, InitializeObjectives)
        self.assertEqual(e.state.fury_level, Counters(red=1, blue=2))
        self.assertEqual(e.state.rage_dice, Counters())
        events = submit(e, ChoosePriority, first_side="red")
        self.assertEqual([row.kind for row in events], ["priority_decided", "underdog_determined", "cp_changed",
                        "cp_changed", "simmering_rage", "turn_started"])
        self.assertEqual(e.state.rage_dice, Counters(red=1, blue=2))
        self.assertEqual(e.state.vp, Counters())
        e.state = update(e.state, turn=2, aqshy_turn=None, phase="score")
        events = submit(e, EndPhase)
        self.assertIn("rage_expired", [row.kind for row in events])
        self.assertEqual(e.state.rage_dice, Counters())
        self.assertEqual(e.state.fury_level, Counters(red=1, blue=2))

    def test_seize_threshold_override_and_forced_double(self):
        base = update(fixture(), battle_round=2, turn=2, priority_winner="blue")
        for margin, reason in ((10, "voluntary_seize"), (11, "none")):
            state = update(base, vp=Counters(red=margin))
            command = ChoosePriority(id="test", state_version=state.version, window_id=state.window_id,
                                     side="blue", first_side="blue")
            decision, underdog = season_v10.priority(state, command)
            self.assertEqual(decision.reason, reason)
            self.assertEqual(underdog.side, "red" if margin < 11 else "blue")
        state = update(base, underdog_override="blue", round_first="blue", priority_winner="red")
        reverse = ChoosePriority(id="test", state_version=state.version, window_id=state.window_id,
                                 side="red", first_side="red")
        self.assertEqual(season_v10.priority(state, reverse)[1].override_side, "blue")
        forced = update(reverse, side="blue")
        self.assertEqual(season_v10.priority(state, forced)[0].reason, "forced")
        chosen, _ = season_v10.priority(state, reverse)
        self.assertFalse(aqshy.tactics_allowed(update(state, turn=3, priority_decision=chosen)))
        self.assertTrue(aqshy.tactics_allowed(update(state, turn=4, priority_decision=chosen)))

    def test_two_sides_use_place_before_hero_with_restrictions_and_caps(self):
        a = unit("red", "red", (7., 12.), keywords=("HERO", "WIZARD (1)"))
        b = unit("blue", "blue", (7., 32.), keywords=("HERO",))
        e = DiceEngine(ready(a, b), (2, 2))
        e.state = fold(e.state, TurnStarted(side="red"))
        self.assertEqual(e.state.phase, "start_turn")
        self.assertEqual(e.state.decision_kind, "start_of_turn")
        use_power(e, a)
        with self.assertRaisesRegex(ValueError, "available Place"):
            submit(e, ChoosePlaceOfPower, choice="dizzying_rage")
        submit(e, ChoosePlaceOfPower, choice="channel_wrath")
        self.assertEqual(decision_side(e.state), "blue")
        self.assertEqual(aqshy.magic_bonus(e.state, a), 1)
        use_power(e, b, "T5")
        submit(e, ChoosePlaceOfPower, choice="dizzying_rage")
        self.assertIsNone(e.state.aqshy_turn)
        self.assertEqual(e.state.phase, "hero")
        self.assertEqual(aqshy.dizzy(e.state, b), 1)
        next_turn = fold(e.state, TurnStarted(side="blue"))
        self.assertFalse(next_turn.dizzy_heroes or next_turn.channelled_heroes)
        e.state = update(next_turn, fury_level=Counters(red=5, blue=6))
        e.dice = iter((5,))
        use_power(e, b, "T5")
        submit(e, ChoosePlaceOfPower, choice="ignite_fury")
        self.assertEqual((e.state.fury_level.blue, e.state.rage_dice.blue), (7, 6))

    def test_place_roll_one_uses_ward_then_pain_and_resumes(self):
        a = unit("red", "red", (7., 12.), ward=5, keywords=("HERO",))
        b = unit("blue", "blue", (7., 32.), keywords=("HERO",))
        e = DiceEngine(fold(ready(a, b), TurnStarted(side="red")), (1, 3, 5, 2, 1, 4))
        use_power(e, a)
        select(e)
        self.assertEqual(e.state.pain_window.remaining, 2)
        submit(e, FightThroughPain, spend=1)
        self.assertEqual(e.state.get_unit(a.id).health, 4)
        self.assertEqual((e.state.decision_kind, decision_side(e.state)), ("start_of_turn", "blue"))

    def test_channelled_cast_and_dizzy_counter_without_casting(self):
        from arena.model import AbilityPack
        from arena.magic import spec_for, validate_actor
        a = unit("caster", "red", (12., 18.), keywords=("HERO", "SKAVEN", "WIZARD (1)"))
        b = unit("dizzy", "blue", (12., 25.), keywords=("HERO", "SKAVEN"))
        pack = AbilityPack(version="fixture", source="test", entries=(), reviewed_rules=(reviewed(WITHER),
                         reviewed(WITHER, side="blue")))
        state = ready(a, b, phase="hero", active_side="red", channelled_heroes=(a.id,), dizzy_heroes=(b.id,), ability_pack=pack)
        e = DiceEngine(state, (2, 3, 4, 4))
        events = submit(e, InvokeAbility, ability_id=WITHER, caster_id=a.id, target_id=b.id)
        self.assertEqual(events[0].total, 6)
        self.assertEqual(decision_side(e.state), "blue")
        events = submit(e, Unbind, wizard_id=b.id)
        self.assertTrue(any(row.kind == "magic_resolved" and not row.applied for row in events))
        state = update(state, active_side="blue")
        with self.assertRaisesRegex(ValueError, "no casting uses"):
            validate_actor(state, b, spec_for(state, b, WITHER))

    def test_dizzying_rage_can_banish(self):
        from arena.model import AbilityPack, BaseSize
        revealer = unit("hero", "red", (20., 20.), keywords=("HERO",))
        reserve = ReserveSpec(id="thing", side="blue", name="Test manifestation", max_health=3, save=6,
                              base=BaseSize(length_mm=25.4, width_mm=25.4), banish_value=6)
        enemy = unit("target", "blue", (25., 20.), summons=reserve.id)
        pack = AbilityPack(version="fixture", source="test", entries=(), reserves=(reserve,))
        e = DiceEngine(ready(revealer, enemy, phase="hero", dizzy_heroes=(revealer.id,), ability_pack=pack), (4, 4))
        events = submit(e, Banish, caster_id=revealer.id, target_id=enemy.id)
        self.assertTrue(any(row.kind == "manifestation_removed" for row in events))

    def test_last_place_of_power_damage_closes_start_turn_only_after_allocation(self):
        a = unit("hero", "red", (7., 12.), keywords=("HERO",))
        e = DiceEngine(fold(ready(a), TurnStarted(side="red")), (1, 2))
        use_power(e, a)
        self.assertEqual(e.state.phase, "start_turn")
        select(e)
        self.assertEqual(e.state.phase, "start_turn")
        submit(e, FightThroughPain, spend=0)
        self.assertEqual(e.state.phase, "hero")
        self.assertIsNone(e.state.aqshy_turn)

    def test_channel_wrath_adds_to_chant_but_does_not_override_natural_one(self):
        from arena.model import MagicUse, PendingMagic
        from arena.warscroll_v11 import start_chant

        a = unit("priest", "red", (7., 12.), keywords=("HERO", "PRIEST (1)"))
        state = ready(a, phase="hero", channelled_heroes=(a.id,))
        use = MagicUse(unit_id=a.id, action="chant", ability_id="fixture")
        ticket = PendingMagic(caster_id=a.id, ability_id="fixture", target_id=a.id, total=0, step="chant")
        rolled, = start_chant(DiceEngine(state, (4,)), state, a, ticket, use, False)
        self.assertEqual(rolled.pending.total, 5)
        failed, = start_chant(DiceEngine(state, (1, 2)), state, a, ticket, use, False)
        self.assertEqual(failed.outcome, "ritual_lost")

    def test_terminal_and_tool_agent_can_choose_rules_from_the_same_menu(self):
        import asyncio
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from arena.live import TerminalPlayer
        from arena.tool_agent import ToolAgentPlayer

        a = unit("hero", "red", (7., 12.), keywords=("HERO",))
        e = DiceEngine(fold(ready(a), TurnStarted(side="red")), (2,))
        with redirect_stdout(StringIO()):
            option = asyncio.run(TerminalPlayer(lambda _: "1").choose(choose_actions(e), ""))
        e.submit(option.command)
        player = ToolAgentPlayer("local-test")
        response = {"choices": [{"message": {"content": json.dumps(
            {"action": "commit", "option": 2, "commentary": "", "taunt": "", "turn_plan": ""})}}]}
        with patch.object(player, "_request", return_value=response):
            option = asyncio.run(player.choose(choose_actions(e), ""))
        e.submit(option.command)
        self.assertEqual(e.state.dizzy_heroes, (a.id,))


class DamageAndEruptionTests(TestCase):
    def test_fully_warded_pool_does_not_offer_rage(self):
        a = unit("red", "red", (25., 22.), health=3, ward=4)
        e = DiceEngine(with_pool(ready(a, phase="hero"), a, 3), (4, 5, 6))
        select(e)
        self.assertIsNone(e.state.pain_window)
        self.assertEqual(e.state.get_unit(a.id).health, 3)
        self.assertEqual(e.state.rage_dice.red, 4)

    def test_golden_overkill_after_ward_and_rage_remains_lethal(self):
        a = unit("red", "red", (25., 22.), health=3)
        e = DiceEngine(with_pool(ready(a, phase="hero"), a, 8), (3, 4, 5, 6))
        select(e)
        self.assertEqual(e.state.pain_window.remaining, 8)
        with self.assertRaisesRegex(ValueError, "continuing damage allocation"):
            select(e)
        with self.assertRaisesRegex(ValueError, "available Rage"):
            submit(e, FightThroughPain, spend=5)
        effects = submit(e, FightThroughPain, spend=4)
        self.assertEqual(e.state.get_unit(a.id).health, 0)
        self.assertEqual(e.state.fury_level.red, 0)
        self.assertEqual(e.state.rage_dice.red, 0)
        self.assertEqual(next(row for row in effects if row.kind == "ability_damage").amount, 3)
        self.assertIsNone(e.state.pain_window)

    def test_zero_pool_direct_manifestation_and_faction_terrain_do_not_open_pain(self):
        cases = ((0, False, {}), (2, True, {"ward": 2}), (2, False, {"summons": "manifest"}),
                 (2, False, {"faction_terrain": True}))
        for amount, direct, extra in cases:
            with self.subTest(amount=amount, direct=direct, extra=extra):
                a = unit("target", "red", (25., 22.), health=10, **extra)
                e = DiceEngine(with_pool(ready(a, phase="end_turn"), a, amount, direct=direct, ward_allowed=not direct))
                select(e)
                self.assertIsNone(e.state.pain_window)
                self.assertEqual(e.state.rage_dice.red, 4)

    def test_eruption_keeps_end_turn_and_resolves_self_after_all_enemies(self):
        blade = fixture().get_unit("red-blade").models[0].weapons[0]
        attacker = unit("actor", "red", (26., 22.), weapons=(blade,), ward=2, health=20)
        enemies = (unit("target", "blue", (27.5, 22.), health=20),
                   unit("other", "blue", (26., 24.), health=20),
                   unit("static", "blue", (24., 22.), health=20, summons="static").model_copy(update={"move": 0}))
        e = DiceEngine(ready(attacker, *enemies, phase="end_turn", turn=1), (6, 1, 5, 1, 2, 3, 2))
        slot = AttackSlot(model_id="actor/1", weapon_slot_id=0)
        with self.assertRaisesRegex(ValueError, "eligible"):
            submit(e, EruptionOfFury, weapon=slot, target_id="static", spend=2)
        submit(e, EruptionOfFury, weapon=slot, target_id="target", spend=2)
        self.assertEqual(e.state.pending.attack_mode, "melee")
        self.assertEqual(e.state.eruption.enemy_ids, ("target", "other"))
        submit(e, React, choice="pass")
        effects = submit(e, React, choice="pass")
        self.assertEqual([row.kind for row in effects], ["reaction_chosen", "eruption_rolled", "damage_plan_opened"])
        self.assertEqual(e.state.fury_level.blue, 5)
        first = e.state.damage_plan.groups[0].pools[0].pool
        self.assertEqual(first.amount, 1)
        self.assertEqual(first.weapon_rolls[0].hits, (6, 1))
        self.assertIsNone(first.weapon_rolls[0].selected_crit)
        for _ in range(3):
            select(e)
            self.assertIsNotNone(e.state.pain_window)
            effects = submit(e, FightThroughPain, spend=0)
            self.assertTrue(all(row.kind != "fight_finished" for row in effects))
            self.assertEqual(e.state.get_unit(attacker.id).health, 20)
        self.assertTrue(e.state.damage_plan.groups[0].pools[0].pool.direct_allocation)
        effects = select(e)
        damage = next(row for row in effects if row.kind == "ability_damage")
        self.assertEqual(damage.amount, 2)
        self.assertEqual(damage.ward_rolls, ())
        self.assertIsNone(e.state.pain_window or e.state.eruption or e.state.damage_plan)
        self.assertEqual(e.state.phase, "end_turn")
        self.assertEqual(decision_side(e.state), "red")
        with self.assertRaisesRegex(ValueError, "eligible"):
            submit(e, EruptionOfFury, weapon=slot, target_id="target", spend=1)
        submit(e, CloseAbilityWindow)
        self.assertEqual(decision_side(e.state), "blue")
import json
from io import StringIO
from pathlib import Path

