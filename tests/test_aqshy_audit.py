from unittest import TestCase

from arena import advanced_v9, attack_math, attack_v8, magic, primitives_v12 as rules, season_v10
from arena.aqshy_cards import Tactics as CardTactics, within_visible
from arena.live import Decision
from arena.model import (
    AbilityPack, AttackAllocation, Banish, DeclareAttack, InvokeAbility, MagicUse, Obstacle, ResolveChant,
    TerrainRegion, Unit, WeaponDelta, WeaponFilter,
)
from arena.obscuring import obscured
from arena.squadplay import effective_weapon_range, in_range_weapons, update_models
from arena.tactics import Tactics
from test_aqshy import ready, update
from test_aqshy_official import battle, green, u
from test_matchplay_v13 import gun
from test_prayers_loreseekers_v13 import approved, reserve
from test_warscroll_v11 import DiceEngine, submit


FOREST = TerrainRegion(id="forest", vertices=season_v10.rectangle(20., 20., 4., 4.),
                       kind="area", cover=True, obscuring=True)


def wooded(*units, **changes):
    state = battle(*units, **({"phase": "shooting"} | changes))
    return update(state, board=update(state.board, terrain=(FOREST,), obstacles=()))


class ObscuringAuditTests(TestCase):
    def test_every_living_base_within_one_inch_of_the_same_terrain(self):
        whole = u("whole", 25.5, 22., extra=((25.5, 23.25),))
        partial = u("partial", 25.5, 22., extra=((25.51, 23.25),))
        second = update(FOREST, id="second", vertices=season_v10.rectangle(27., 20., 4., 4.))
        split = u("split", 25.25, 22., extra=((25.75, 23.25),))
        state = wooded(whole, partial, split)
        self.assertTrue(obscured(state, whole))
        self.assertFalse(obscured(state, partial))
        self.assertFalse(obscured(update(state, board=update(state.board, terrain=(FOREST, second))), split))
        live, dead = partial.models
        after = update_models(partial, (live, update(dead, damage_taken=dead.max_health)))
        self.assertTrue(obscured(state, after))
        self.assertFalse(obscured(state, update(whole, location="reserve")))

    def test_visibility_is_directional_and_nearby_foes_and_friends_can_see(self):
        far = u("far", 40., 22., weapons=(gun(),))
        near = u("near", 28., 22.)
        boundary = u("boundary", 29.5, 22.)
        friend = u("friend", 39., 25., "blue")
        hidden = u("hidden", 25.5, 22., "blue")
        state = wooded(far, near, boundary, friend, hidden)
        geometry = attack_v8.AttackGeometry(state)
        self.assertFalse(geometry.sees(far, hidden))
        self.assertTrue(geometry.sees(hidden, far))
        self.assertTrue(geometry.sees(near, hidden))
        self.assertFalse(geometry.sees(boundary, hidden))
        self.assertTrue(geometry.sees(friend, hidden))
        for observer, expected in ((far, False), (near, True), (friend, True)):
            self.assertEqual(within_visible(state, observer, hidden, 30), expected)
        wall = Obstacle(name="wall", vertices=season_v10.rectangle(26.6, 20., .5, 4.))
        blocked = update(state, board=update(state.board, obstacles=(wall,)))
        self.assertFalse(attack_v8.AttackGeometry(blocked).sees(near, hidden))
        self.assertFalse(within_visible(blocked, near, hidden, 30))

    def test_old_obscuring_stays_legacy_and_cover_keeps_its_own_exceptions(self):
        observer = u("observer", 36., 22., weapons=(gun(),))
        target = u("target", 22., 22., "blue")
        state = wooded(observer, target)
        for tag, covered in (("MONSTER", True), ("WAR MACHINE", True), ("FLY", False)):
            with self.subTest(tag=tag):
                model = update(target, keywords=(tag,))
                self.assertFalse(obscured(state, model))
                profile = attack_v8.attack_profiles(state, observer, model)
                self.assertEqual(profile[0][2], -int(covered))
                self.assertEqual(attack_v8.attack_profiles(
                    update(state, charged_units=(target.id,)), observer, model)[0][2], 0)
        for options in ({"summons": "spirit"}, {"keywords": ("MANIFESTATION",)}, {"faction_terrain": True}):
            self.assertFalse(obscured(state, update(target, **options)))
        behind = u("behind", 18., 22., "blue")
        self.assertTrue(attack_v8.attack_profiles(state, observer, behind))
        legacy = update(state, battleplan=season_v10.preset()[0])
        self.assertFalse(attack_v8.attack_profiles(legacy, observer, behind))
        self.assertTrue(attack_v8.AttackGeometry(legacy).sees(observer, target))
        smoke = update(ready(observer, target, phase="shooting"), board=state.board)
        self.assertFalse(obscured(smoke, target))

    def test_half_range_before_snipers_consistent_with_menu_engine_and_forecast(self):
        for base, expected in ((10, 5), (12, 6), (15, 7), (18, 9)):
            with self.subTest(base=base):
                slot = gun()
                slot = update(slot, name="Warplock Jezzails", weapon=update(slot.weapon, range=base))
                shooter = u("shooter", 25.5, 22., weapons=(slot,))
                distant = u("distant", 26.8 + expected, 22., "blue")
                state = wooded(shooter, distant)
                geometry = attack_v8.AttackGeometry(state)
                self.assertEqual(effective_weapon_range(state, shooter, slot), expected)
                self.assertEqual(geometry.reach[shooter.id]["ranged"], expected)
                self.assertFalse(geometry.can_reach(shooter, distant, False, 3))
                self.assertFalse(in_range_weapons(state, shooter, distant, 3))
                self.assertFalse(tuple(attack_math.batches(state, shooter, distant)))
                self.assertNotIn(distant.id, advanced_v9.attack_options(state, shooter))
                tactics = Tactics(Decision(state, "red", ()))
                item, = tactics.assess_threat_map((shooter.id,))["units"][shooter.id]["enemies"]
                self.assertFalse(item["can_shoot_now"])
                self.assertFalse(tactics.simulate_combat(shooter.id, distant.id)["legal_target"])
                with self.assertRaisesRegex(ValueError, "range"):
                    submit(DiceEngine(state), DeclareAttack, attacker_id=shooter.id, target_id=distant.id)

        buff = rules.modifier(shooter.id, rules.SNIPERS, "red", "turn", WeaponDelta(
            stat="range", delta=6, weapons=WeaponFilter(names=("WARPLOCK JEZZAILS",), mode="ranged")))
        distant = u("distant", 41., 22., "blue")
        state = update(state, units=(shooter, distant), rule_modifiers=(buff,))
        geometry = attack_v8.AttackGeometry(state)
        self.assertEqual(effective_weapon_range(state, shooter, slot), 15)
        self.assertEqual(geometry.reach[shooter.id]["ranged"], 15)
        self.assertTrue(geometry.can_reach(shooter, distant, False, 3))
        self.assertTrue(tuple(attack_math.batches(state, shooter, distant)))
        self.assertTrue(Tactics(Decision(state, "red", ())).simulate_combat(shooter.id, distant.id)["legal_target"])
        self.assertEqual(submit(DiceEngine(state), DeclareAttack, attacker_id=shooter.id,
                                target_id=distant.id)[0].target_id, distant.id)

    def test_legacy_unit_reach_and_split_fire_respect_official_obscuring(self):
        other = u("visible", 41., 22., "blue")
        hidden = u("hidden", 24.5, 22., "blue")
        slot = gun()
        shooter = Unit(id="legacy", side="red", position=(34., 22.), radius=.5, move=5,
                       max_health=5, control=1, save=4, weapon=slot.weapon)
        state = wooded(shooter, hidden, other)
        self.assertFalse(tuple(attack_math.batches(state, shooter, hidden)))
        self.assertEqual(set(advanced_v9.attack_options(state, shooter)), {other.id})
        with self.assertRaisesRegex(ValueError, "allocation"):
            submit(DiceEngine(state), DeclareAttack, attacker_id=shooter.id, allocations=(
                AttackAllocation(model_id=shooter.id, weapon_slot_id=0, target_id=hidden.id, attack_count=1),
                AttackAllocation(model_id=shooter.id, weapon_slot_id=0, target_id=other.id, attack_count=1),
            ))
        hidden_shooter = update(shooter, position=(25.5, 22.))
        state = update(state, units=(hidden_shooter, other))
        self.assertEqual(attack_v8.AttackGeometry(state).reach[shooter.id]["ranged"], 10)
        self.assertFalse(tuple(attack_math.batches(state, hidden_shooter, other)))

    def test_reviewed_spells_prayers_and_command_from_the_front(self):
        caster = u("caster", 35., 22., keywords=("SKAVEN", "HERO", "PRIEST (1)", "WIZARD (1)"))
        second = u("second", 35., 24., keywords=("HERO",))
        hidden = u("hidden", 25.5, 22., "blue")
        nearby = u("nearby", 28., 22., "blue")
        state = wooded(caster, second, hidden, nearby, phase="hero", ability_pack=AbilityPack(
            version="fixture", source="audit", entries=(), reviewed_rules=tuple(approved(rule, "red")
                for rule in (rules.WITHER, rules.BILE_TORRENT))))
        for rule in (rules.WITHER, rules.BILE_TORRENT):
            spec = magic.spec_for(state, caster, rule)
            self.assertEqual(magic.eligible_targets(state, spec, caster), (nearby,))
            with self.assertRaisesRegex(ValueError, "target"):
                submit(DiceEngine(state), InvokeAbility, ability_id=rule, caster_id=caster.id, target_id=hidden.id)
            fallback = update(spec, id="fixture", visible=True)
            self.assertEqual(magic.eligible_targets(state, fallback, caster), (nearby,))
            self.assertIn(hidden, magic.eligible_targets(state, update(fallback, visible=False), caster))
            self.assertIn(hidden, magic.eligible_targets(update(state, battleplan=season_v10.preset()[0]), spec, caster))
        self.assertFalse(CardTactics(update(state, units=(caster, second, hidden)), "red", (), ())
                         .complete("legend_of_the_parch", 1))
        self.assertTrue(CardTactics(state, "red", (), ()).complete("legend_of_the_parch", 1))


class MagicBudgetAuditTests(TestCase):
    def prepared(self, roles, *, dizzy=False, revision=13):
        caster = u("caster", 10., 10., keywords=("SKAVEN", "HERO", *roles))
        enemy = u("enemy", 20., 10., "blue")
        reserves = tuple(reserve("blue", id=f"spirit{i}", banish_value=12) for i in range(3))
        spirits = tuple(u(row.id, 19., 11. + i * 2, "blue", summons=row.id) for i, row in enumerate(reserves))
        pack = AbilityPack(version="fixture", source="audit", entries=(), reserves=reserves,
                           reviewed_rules=(approved(rules.WITHER, "red"), approved(rules.BILE_TORRENT, "red")))
        state = ready(caster, enemy, *spirits, phase="hero", active_side="red", ability_pack=pack)
        return update(state, rules_revision=revision, dizzy_heroes=(caster.id,) if dizzy else ()), caster, enemy, spirits

    def perform(self, engine, caster, enemy, spirit, action):
        if action == "banish":
            engine.dice = iter((2, 2))
            submit(engine, Banish, caster_id=caster.id, target_id=spirit.id)
        else:
            ability = rules.WITHER if action == "cast" else rules.BILE_TORRENT
            engine.dice = iter((2, 2))
            submit(engine, InvokeAbility, caster_id=caster.id, target_id=enemy.id, ability_id=ability)
            if action == "chant":
                submit(engine, ResolveChant, spend=False)

    def test_hybrid_two_slots_with_all_action_pairings(self):
        for actions in (("banish", "cast"), ("banish", "chant"), ("cast", "chant"), ("banish", "banish"),
                        ("cast", "banish"), ("chant", "banish")):
            with self.subTest(actions=actions):
                state, caster, enemy, spirits = self.prepared(("WIZARD (1)", "PRIEST (1)"))
                engine = DiceEngine(state)
                for spirit, action in zip(spirits, actions):
                    self.perform(engine, caster, enemy, spirit, action)
                self.assertEqual(tuple(row.action for row in engine.state.magic_uses), actions)
                self.assertEqual(magic.remaining_magic_uses(engine.state, caster), 0)
                for action in ("cast", "chant", "banish"):
                    with self.assertRaises(ValueError):
                        self.perform(engine, caster, enemy, spirits[-1], action)

    def test_dedicated_roles_miscast_and_pre_v13_budget(self):
        for roles, allowed, dizzy in ((("WIZARD (1)",), "cast", False), (("PRIEST (1)",), "chant", False),
                                     ((), None, True)):
            with self.subTest(roles=roles, dizzy=dizzy):
                state, caster, enemy, spirits = self.prepared(roles, dizzy=dizzy)
                for action in ("cast", "chant"):
                    if action == allowed:
                        self.perform(DiceEngine(state), caster, enemy, spirits[0], action)
                    else:
                        with self.assertRaises(ValueError):
                            self.perform(DiceEngine(state), caster, enemy, spirits[0], action)
                engine = DiceEngine(state)
                self.perform(engine, caster, enemy, spirits[0], "banish")
                for action in ("cast", "chant", "banish"):
                    with self.assertRaises(ValueError):
                        self.perform(engine, caster, enemy, spirits[1], action)
        state, caster, enemy, spirits = self.prepared(("WIZARD (1)", "PRIEST (1)"))
        with self.assertRaisesRegex(ValueError, "casting"):
            self.perform(DiceEngine(update(state, miscast_units=(caster.id,))), caster, enemy, spirits[0], "cast")
        old = update(state, rules_revision=12, magic_uses=(MagicUse(unit_id=caster.id, action="banish",
                     ability_id=spirits[0].summons, target_id=spirits[0].id),))
        for rule in (rules.WITHER, rules.BILE_TORRENT):
            with self.assertRaises(ValueError):
                magic.validate_actor(old, caster, magic.spec_for(state, caster, rule))
        with self.assertRaises(ValueError):
            magic.validate_banish(old, caster, spirits[1])


class CollapseAuditTests(TestCase):
    def test_execute_the_plan_requires_at_least_one_live_away_objective(self):
        state = battle(u("friend", 15., 10.), plan="avalanche_of_ash")
        away = CardTactics(state, "red", (), ()).away_points
        self.assertTrue(away)
        self.assertTrue(CardTactics(state, "red", green(*away), ()).complete("smokescreen", 2))
        self.assertFalse(CardTactics(state, "red", green(*sorted(away)[1:]), ()).complete("smokescreen", 2))
        collapsed = update(state, removed_objective_ids=tuple(sorted(away)))
        self.assertFalse(CardTactics(collapsed, "red", (), ()).complete("smokescreen", 2))
