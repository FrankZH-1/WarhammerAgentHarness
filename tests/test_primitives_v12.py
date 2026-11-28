import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from arena import advanced_v9, attack_math, attack_v8, combat_v8, primitives_v12 as v12, season_v10, warscroll_v11 as v11
from arena.battle import decision_side, validate_charge
from arena.damage_v12 import PendingDamage
from arena.demo import load_battle
from arena.judge import compile_exports
from arena.live import choose_actions
from arena.magic import eligible_targets, spec_for
from arena.model import (
    AbilityPack, ActivateAbility, ActivateShards, AllocateDamage, AttackPool, BaseSize,
    BeginFight, BeginManeuver, BeginCharge, CounterCharge, DeclareAttack, EndPhase, FinishCharge,
    FinishManeuver, FinishPowerThrough, ModelWeapon, Move, PileIn, PlaceRelocated, PowerThrough,
    React, ResolveBacklash, ResolveChargeReroll, ResolveChant, ReviewedRule, Ritual, RoundStarted,
    StrikeApplied, TurnLedger, TurnStarted, UnitDestroyed, Weapon,
)
from arena.phase5a import unit
from arena.phase5b import ROSTERS
from arena.replay import HEADERS, PrimitivesBattleHeader
from arena.squadplay import effective_weapon_range, update_models
from arena.tactics import Tactics
from test_warscroll_v11 import DiceEngine, damaged, fixture as v11_fixture, fold, invoke, pose, priest, seer, submit, wizard


WITHER = "eb4e-6a9d-87cb-b436"


def reviewed(rule, side="red", owner=None):
    record = v12.REVIEWED[rule]
    return ReviewedRule(id=rule, side=side, owner_id=owner, selection=record.selection, source_hash=record.digest)


def fixture(*units, rules=(), entries=(), **changes):
    return v11_fixture(*units, **(dict(rules_revision=12, ability_pack=AbilityPack(
        version="tests", source="synthetic fixtures", entries=entries, reviewed_rules=rules)) | changes))


def flag(unit, **changes):
    return unit.model_copy(update=changes)


def attack_rows(state, attacker, target):
    profiles = tuple((model.model_id, slot, 0) for model in attacker.living_models for slot in model.weapons)
    return tuple(attack_math.batches(state, attacker, target, profiles=profiles))


def select(engine, index=0):
    return engine.submit(choose_actions(engine).actions[index].command)


class CatalogTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = asyncio.run(compile_exports(*ROSTERS, "test", rules_revision=12))

    def test_real_exports_are_reviewed_under_the_correct_formations(self):
        rules = {row.id: (row.side, row.selection) for row in self.pack.reviewed_rules}
        self.assertEqual(len(rules), 18)
        self.assertEqual(rules[v12.CLAW], ("blue", "Claw-horde"))
        self.assertEqual(rules[v12.SYNC], ("red", "Thunderhead Host"))
        self.assertFalse(self.pack.season_abilities or self.pack.warscroll_abilities)

    def test_formation_or_text_drift_does_not_activate(self):
        for old, new in (("Thunderhead Host", "Different Formation"), ("12\\\"", "13\\\"")):
            with self.subTest(old=old), TemporaryDirectory() as tmp:
                p = Path(tmp) / "stormcast.json"
                p.write_text(ROSTERS[0].read_text().replace(old, new))
                altered = asyncio.run(compile_exports(p, ROSTERS[1], "altered", rules_revision=12))
                self.assertNotIn(v12.SYNC, {row.id for row in altered.reviewed_rules})

    def test_real_stormcast_roster_has_no_aura_anchor(self):
        plan, board = season_v10.preset()
        tactics = season_v10.select_cards(plan.season, ("midline", "wings"), ("defence", "wings"))
        state = load_battle(plan, red_roster=ROSTERS[0], blue_roster=ROSTERS[1], rules_revision=12,
                            season_board=board, tactics=tactics).model_copy(update={"ability_pack": self.pack})
        v12.validate_pack(state)
        self.assertTrue(all(not v12.aura_applies(state, u) for u in state.units if u.side == "red"))


class FormationTests(TestCase):
    def test_claw_is_atomic_bounded_and_turn_limited_without_companion(self):
        enemy = unit("enemy", "blue", (13, 10))
        friends = tuple(unit(f"r{i}", "red", (10, 10+i*2), keywords=("VERMINUS", "SKAVEN")) for i in range(5))
        a = friends[0]
        base = a.models[0]
        a = update_models(a, (base.model_copy(update={"weapons": (
            ModelWeapon(name="blade", mode="melee", weapon=Weapon(range=1, attacks=2, hit=4, wound=4, damage=1, rend=2)),
            ModelWeapon(name="mount", mode="melee", weapon=Weapon(range=1, attacks=2, hit=4, wound=4, damage=1, rend=2),
                        traits=("Companion",)),
        )}),))
        state = fixture(a, *friends[1:], enemy, rules=(reviewed(v12.CLAW),), phase="combat",
                        charged_units=tuple(u.id for u in friends))
        eng = DiceEngine(state)
        actions = choose_actions(eng).actions
        self.assertLessEqual(len(actions), 9)
        self.assertEqual(len(actions[0].command.target_ids), 3)
        self.assertIsInstance(actions[-1].command, EndPhase)
        with self.assertRaises(ValueError):
            submit(eng, ActivateAbility, ability_id=v12.CLAW, target_ids=(a.id, a.id))
        self.assertEqual(eng.state, state)
        eng.submit(actions[0].command)
        self.assertEqual([row.save for row in attack_rows(eng.state, a, enemy)], [-3, -2])
        with self.assertRaises(ValueError):
            submit(eng, ActivateAbility, ability_id=v12.CLAW, target_ids=(a.id,))
        self.assertFalse(fold(eng.state, TurnStarted(side="blue")).rule_modifiers)

    def test_single_anchor_oval_and_invalid_anchors(self):
        def model(x, y, keywords=("STORMCAST ETERNALS",)):
            return unit(f"a{x}", "red", (x, y), keywords=keywords)
        a = unit("palladors", "red", (12, 10), extra=((27, 10),), keywords=("WARRIOR CHAMBER", "STORMCAST ETERNALS"))
        first = a.models[0].model_copy(update={"base": BaseSize(length_mm=102, width_mm=30)})
        a = update_models(a, (first, a.models[1]))
        left, right, middle = model(10, 10), model(29, 10), model(21, 10)
        rules = (reviewed(v12.SYNC),)
        self.assertFalse(v12.aura_applies(fixture(a, left, right, rules=rules), a))
        self.assertTrue(v12.aura_applies(fixture(a, left, middle, right, rules=rules), a))
        for anchor in (model(40, 10), flag(middle, location="reserve"), damaged(middle, 5),
                       model(21, 10, ("STORMCAST ETERNALS", "HERO")),
                       model(21, 10, ("STORMCAST ETERNALS", "BEAST"))):
            self.assertFalse(v12.aura_applies(fixture(a, anchor, rules=rules), a))
        near = model(1.6, 10)
        singleton = update_models(flag(a, max_health=first.max_health), (first,))
        self.assertTrue(v12.aura_applies(fixture(singleton, near, rules=rules), singleton))
        far = model(1.3, 10)
        self.assertFalse(v12.aura_applies(fixture(singleton, far, rules=rules), singleton))

    def test_aura_forecast_and_real_rolls_use_same_modifiers(self):
        slot = ModelWeapon(name="rider", mode="melee", weapon=Weapon(range=3, attacks=1, hit=4, wound=4, damage=1))
        rider = unit("palladors", "red", (12, 10), keywords=("WARRIOR CHAMBER", "STORMCAST ETERNALS"))
        rider = update_models(rider, (rider.models[0].model_copy(update={"weapons": (
            slot, slot.model_copy(update={"name":"mount", "traits":("Companion",)}),
            slot.model_copy(update={"name":"bow", "mode":"ranged"}),
        )}),))
        target = unit("target", "blue", (14, 10))
        anchor = unit("synthetic-anchor", "red", (9, 10), keywords=("STORMCAST ETERNALS",))
        state = fixture(rider, target, anchor, phase="combat", fight_tier="open", rules=(reviewed(v12.SYNC),))
        eng = DiceEngine(state, (3, 4, 1, 3))
        forecast = Tactics(choose_actions(eng)).simulate_combat(rider.id, target.id)
        self.assertAlmostEqual(forecast["expected_damage"],
                               (4/6 + 3/6) * 3/6 * (target.save - 1)/6)
        submit(eng, BeginFight, unit_id=rider.id)
        submit(eng, PileIn)
        submit(eng, DeclareAttack, attacker_id=rider.id, target_id=target.id)
        submit(eng, React, choice="pass")
        submit(eng, React, choice="pass")
        rolls = eng.state.damage_plan.groups[0].pools[0].pool.weapon_rolls
        self.assertEqual([row.hit_modifier for row in rolls], [1, 0])
        self.assertEqual(attack_rows(state.model_copy(update={"phase":"shooting"}), rider, target)[2].hit, 0)

    def test_beast_champion_only_native_companion_exception(self):
        bearer = unit("champ", "red", (12, 10), keywords=("BEAST",))
        slot = ModelWeapon(mode="melee", name="fangs", weapon=Weapon(range=3, attacks=2, hit=4, wound=4, damage=1),
                           traits=("Companion",))
        bearer = update_models(bearer, (bearer.models[0].model_copy(update={"roles": ("Champion",), "weapons": (slot,)}),))
        target = unit("target", "blue", (14, 10))
        state = fixture(bearer, target, phase="combat")
        self.assertEqual(advanced_v9.declare_attack(state, bearer, target.id).allocations[0].attack_count, 3)
        self.assertEqual(attack_rows(state.model_copy(update={"rules_revision":11}), bearer, target)[0].attacks, 2)

    def test_snipers_has_matching_ranges_and_real_turn_ledger(self):
        slot = ModelWeapon(name="Warplock Jezzails", mode="ranged", weapon=Weapon(range=18, attacks=1, hit=4, wound=4, damage=1))
        team = unit("team", "blue", (10, 10), keywords=("SKAVEN",))
        team = update_models(team, (team.models[0].model_copy(update={"weapons": (slot,)}),))
        target = unit("far", "red", (33, 10))
        state = fixture(team, target, phase="shooting", active_side="blue", rules=(reviewed(v12.SNIPERS, "blue", team.id),))
        eng = DiceEngine(state)
        self.assertFalse(attack_v8.attack_profiles(state, team, target))
        submit(eng, ActivateAbility, ability_id=v12.SNIPERS, source_id=team.id)
        self.assertEqual(effective_weapon_range(eng.state, team, slot), 24)
        self.assertTrue(attack_v8.attack_profiles(eng.state, team, target, attack_v8.AttackGeometry(eng.state)))
        self.assertFalse(eng.state.sniper_units)
        for ledger in (TurnLedger(move_units=(team.id,)), TurnLedger(setup_units=(team.id,))):
            self.assertFalse(v12.sniper_available(state.model_copy(update={"turn_ledger": ledger}), team))

    def test_stalwart_only_on_friendly_objective(self):
        foe = unit("foe", "blue", (54, 40))
        lib = unit("lib", "red", (30, 10), keywords=("STORMCAST ETERNALS",))
        state = fixture(lib, foe, rules=(reviewed(v12.STALWART, owner=lib.id),))
        points = {row.objective_id: row.control.red for row in season_v10.contests(state)}
        self.assertEqual(points["O1"], lib.control + 3)
        model = lib.models[0].model_copy(update={"position": (30., 22.)})
        at_center = state.model_copy(update={"units":(update_models(lib, (model,)), foe)})
        self.assertEqual({row.objective_id:row.control.red for row in season_v10.contests(at_center)}["O4"], lib.control)

    def test_empty_faction_terrain_is_not_guard_and_unarmed_cannot_fight(self):
        hero = unit("hero", "red", (15, 10), keywords=("HERO", "INFANTRY"))
        other = unit("terrain", "red", (13, 10))
        terrain = flag(update_models(other, (other.models[0].model_copy(update={"weapons": ()}),)),
                       faction_terrain=True, move=0, melee=None, weapon=None)
        enemy = unit("enemy", "blue", (11, 10))
        state = fixture(hero, terrain, enemy, phase="combat", fight_tier="open")
        self.assertFalse(attack_v8.guarded(state, hero))
        self.assertTrue(attack_v8.guarded(state.model_copy(update={"units": (hero, other, enemy)}), hero))
        self.assertNotIn(terrain, combat_v8.fight_candidates(state))
        with self.assertRaises(ValueError):
            validate_charge(state.model_copy(update={"phase":"charge"}), terrain)
        eng = DiceEngine(state.model_copy(update={"units":(terrain, enemy), "acted_units":(enemy.id,)}))
        submit(eng, EndPhase)
        self.assertEqual(eng.state.phase, "end_turn")


def inject(*groups):
    def moved(engine, state, event):
        return tuple(PendingDamage(tuple(AttackPool(target_id=target, amount=amount)
                                         for target, amount in pools), "test-transit") for pools in groups)
    return moved


class DamageTests(TestCase):
    def test_retreat_same_target_pools_are_independent_and_dead_remainder_closes(self):
        for health in (4, 12):
            with self.subTest(health=health):
                mover = unit("mover", "red", (12, 7), health=health)
                enemy = unit("enemy", "blue", (9.5, 7))
                eng = DiceEngine(fixture(mover, enemy, phase="move"), (3,))
                eng.movement_damage = inject(((mover.id, 2),), ((mover.id, 2),))
                submit(eng, BeginManeuver, unit_id=mover.id, maneuver="retreat")
                submit(eng, FinishManeuver, destination=(17, 7))
                ids = [row.pool_id for group in eng.state.damage_plan.groups for row in group.pools]
                self.assertEqual(len(set(ids)), 3)
                select(eng)
                result = select(eng)
                if health == 4:
                    self.assertIn(ids[2], [e.effect.pool_id for e in result.events
                                           if e.effect.kind == "damage_pool_closed" and e.effect.skipped])
                else:
                    select(eng)
                self.assertIsNone(eng.state.damage_plan)
                self.assertEqual(eng.state.get_unit(mover.id).damage_taken, min(7, health))

    def test_pile_in_with_manual_allocation_resumes_or_finishes_exactly_once(self):
        for lethal in (False, True):
            with self.subTest(lethal=lethal):
                mover = unit("mover", "red", (13, 7), extra=((14.2, 7),), health=1, weapons=(ModelWeapon(mode="melee", name="sword", weapon=Weapon(range=3, attacks=1, hit=4, wound=4, damage=1)),))
                enemy = unit("enemy", "blue", (10.5, 7))
                eng = DiceEngine(fixture(mover, enemy, phase="combat", fight_tier="open", choose_casualties=True))
                eng.movement_damage = inject(((mover.id, 2 if lethal else 1),))
                submit(eng, BeginFight, unit_id=mover.id)
                submit(eng, PileIn, target_id=enemy.id, destination=(13.2, 7))
                self.assertIsNotNone(eng.state.fight)
                select(eng)
                self.assertEqual(eng.state.decision_kind, "allocate_damage")
                events = submit(eng, AllocateDamage, model_ids=(mover.models[-1].model_id,))
                if lethal:
                    self.assertEqual([e.kind for e in events].count("fight_finished"), 1)
                    self.assertIsNone(eng.state.fight)
                    self.assertEqual(eng.state.combat_side, "blue")
                else:
                    self.assertEqual(eng.state.decision_kind, "fight_target")
                    self.assertTrue(any(isinstance(a.command, DeclareAttack) for a in choose_actions(eng).actions))

    def test_charge_legal_contact_survives_in_ledger_when_mover_is_killed(self):
        a = unit("a", "red", (12, 9), health=1)
        b = unit("b", "blue", (18, 9))
        eng = DiceEngine(fixture(a, b, phase="charge"), (4, 3))
        eng.movement_damage = inject(((a.id, 2),))
        submit(eng, BeginCharge, unit_id=a.id)
        events = submit(eng, FinishCharge, destination=(16.8, 9))
        self.assertTrue(next(e.succeeded for e in events if e.kind == "charge_finished"))
        select(eng)
        self.assertIsNone(eng.state.charge)
        self.assertEqual(eng.state.turn_ledger.charged_units, (a.id,))
        combat = eng.state.model_copy(update={"phase":"combat", "fight_tier":"open"})
        self.assertNotIn(a.id, [u.id for u in combat_v8.fight_candidates(combat)])

    def test_power_through_body_before_delay_and_active_side_before_other(self):
        mover = unit("mover", "red", (12, 8), health=5)
        target = unit("target", "blue", (10, 8), health=3)
        other = unit("other", "red", (13, 13))
        eng = DiceEngine(fixture(mover, target, other, phase="end_turn", charged_units=(mover.id,)), (1,))
        eng.movement_damage = inject(((target.id, 1), (mover.id, 1), (other.id, 1)))
        submit(eng, PowerThrough, unit_id=mover.id, target_id=target.id)
        submit(eng, FinishPowerThrough, destination=(15, 8))
        self.assertEqual(decision_side(eng.state), "blue")
        self.assertEqual(eng.state.damage_plan.groups[0].pools[0].source, "power_through")
        select(eng)
        self.assertEqual(decision_side(eng.state), "red")
        self.assertEqual(len(choose_actions(eng).actions), 2)
        select(eng, 1)
        self.assertEqual(decision_side(eng.state), "red")
        select(eng)
        self.assertEqual(decision_side(eng.state), "blue")
        select(eng)
        self.assertIsNone(eng.state.damage_plan)

    def test_shards_backlash_waits_for_target_manual_allocation(self):
        caster = seer(ward=5)
        victim = unit("victim", "red", (38, 31), extra=((39.2, 31), (40.4, 31)),health=1)
        pack = asyncio.run(compile_exports(*ROSTERS, "test", rules_revision=12))
        spell = next(row for row in pack.entries if row.id == WITHER)
        eng = DiceEngine(fixture(caster, victim, active_side="blue", choose_casualties=True, entries=(spell,),
                                rules=(reviewed(v11.SHARDS, "blue", caster.id), reviewed(WITHER, "blue"))),
                         (6, 5, 2, 1, 2, 6, 1))
        submit(eng, ActivateShards, unit_id=caster.id)
        invoke(eng, WITHER, caster, victim)
        select(eng)
        self.assertEqual(eng.state.decision_kind, "allocate_damage")
        with self.assertRaises(ValueError):
            submit(eng, ResolveBacklash)
        submit(eng, AllocateDamage)
        self.assertEqual(eng.state.get_unit(caster.id).health, 5)
        self.assertEqual(eng.state.decision_kind, "magic_backlash")
        submit(eng, ResolveBacklash)
        result = select(eng)
        self.assertEqual(next(e.effect.ward_rolls for e in result.events if e.effect.kind == "ability_damage"), (6, 1))
        self.assertEqual(eng.state.get_unit(caster.id).health, 4)

    def test_shards_backlash_waits_for_teleport(self):
        caster = seer()
        eng = DiceEngine(fixture(caster, active_side="blue", rules=(reviewed(v11.SHARDS, "blue", caster.id),
                                reviewed(v11.SKITTERLEAP, "blue"))), (6,5,2,2))
        submit(eng, ActivateShards, unit_id=caster.id)
        invoke(eng, v11.SKITTERLEAP, caster, caster)
        with self.assertRaises(ValueError):
            submit(eng, ResolveBacklash)
        submit(eng, PlaceRelocated, positions=(pose(caster,46.,24.),))
        submit(eng, ResolveBacklash)
        select(eng)
        self.assertEqual(eng.state.get_unit(caster.id).position, (46., 24.))
        self.assertEqual(eng.state.get_unit(caster.id).health, 3)

    def test_zero_and_full_ward_close_and_duplicate_command_is_idempotent(self):
        mover = unit("mover", "red", (12, 8), ward=2)
        eng = DiceEngine(fixture(mover, phase="move"), (6,))
        eng.movement_damage = inject(((mover.id, 0),), ((mover.id, 1),))
        submit(eng, Move, unit_id=mover.id, destination=(13., 8.))
        action = choose_actions(eng).actions[0].command
        first = eng.submit(action)
        self.assertEqual(eng.submit(action), first)
        with self.assertRaisesRegex(ValueError, "stale"):
            eng.submit(action.model_copy(update={"id":"expired"}))
        result = select(eng)
        self.assertEqual(next(e.effect.amount for e in result.events if e.effect.kind == "ability_damage"), 0)
        self.assertIsNone(eng.state.damage_plan)
        self.assertEqual(eng.state.get_unit(mover.id).health, mover.health)


class HashTests(TestCase):
    def test_four_real_historical_hashes_and_nested_default_fields(self):
        from pydantic import create_model
        from arena.model import Board, Objective
        ExtendedObjective = create_model("ExtendedObjective", __base__=Objective, future_setting=(bool, False))
        ExtendedBoard = create_model("ExtendedBoard", __base__=Board, objectives=(tuple[ExtendedObjective,...], ...))
        paths = sorted(Path("output/phase5b/acceptance").glob("*/replay.jsonl"))
        paths.append(Path("output/phase5c/acceptance/replay.jsonl"))
        for path in paths:
            with self.subTest(path=path), path.open() as stream:
                raw = json.loads(stream.readline())
                state = HEADERS[raw["format_version"]].model_validate_json(json.dumps(raw)).initial
                self.assertEqual(season_v10.config_digest(state), raw["config_sha256"])
                new_board = ExtendedBoard.model_validate(state.board.model_dump())
                self.assertIn("future_setting", new_board.model_dump()["objectives"][0])
                self.assertEqual(season_v10.config_digest(state.model_copy(update={"board":new_board})), raw["config_sha256"])
                altered = state.board.model_copy(update={"objectives": (
                    state.board.objectives[0].model_copy(update={"center":(1.,1.)}), *state.board.objectives[1:])})
                self.assertNotEqual(season_v10.config_digest(state.model_copy(update={"board":altered})), raw["config_sha256"])

    def test_legacy_rejects_v12_commands_and_events(self):
        from arena.model import AbilityActivated
        state = v11_fixture(ability_pack=None)
        eng = DiceEngine(state)
        with self.assertRaisesRegex(ValueError,"requires v12"):
            submit(eng, ActivateAbility, ability_id=v12.CLAW)
        with self.assertRaisesRegex(ValueError,"requires v12"):
            fold(state, AbilityActivated(ability_id=v12.CLAW, side="blue", target_ids=()))

    def test_v12_header_requires_exact_version_and_correct_digest(self):
        state = fixture()
        digest = season_v10.config_digest(state)
        header = PrimitivesBattleHeader(initial=state, config_sha256=digest)
        for fields in ({"config_sha256":"invalid"}, {"initial":state.model_copy(update={"rules_revision":11})}):
            with self.assertRaises(ValueError):
                PrimitivesBattleHeader.model_validate(header.model_dump() | fields)


class MagicAndHistoryTests(TestCase):
    def test_v12_thundershock_uses_negative_companion_modifier_and_source_expiry(self):
        caster = wizard()
        target = unit("target", "blue", (36., 31.))
        slot = ModelWeapon(name="companion", mode="melee", traits=("Companion",),
                           weapon=Weapon(range=3, attacks=1, hit=4, wound=4, damage=1))
        target = update_models(target, (target.models[0].model_copy(update={"weapons": (slot,)}),))
        eng = DiceEngine(fixture(caster, target, rules=(reviewed(v12.THUNDERSHOCK),)), (4,4))
        invoke(eng, v12.THUNDERSHOCK, caster, target)
        self.assertEqual(attack_rows(eng.state, target, caster)[0].wound, -1)
        next_side = fold(eng.state, TurnStarted(side="blue"))
        self.assertEqual(attack_rows(next_side, target, caster)[0].wound, -1)
        self.assertFalse(fold(next_side, TurnStarted(side="red")).rule_modifiers)
        self.assertFalse(eng.state.modifiers)

    def test_relocation_enhancement_is_an_incoming_modifier_until_next_round(self):
        p = priest()
        ally = damaged(unit("ally", "red", (13., 9.), keywords=("STORMCAST ETERNALS",)), 2)
        foe = wizard().model_copy(update={"side":"blue"})
        eng = DiceEngine(fixture(p, ally, foe, rules=(reviewed(v11.TRANSLOCATION),),
                                 rituals=(Ritual(unit_id=p.id,points=4),)), (4,))
        with patch.object(v11, "special_target", side_effect=AssertionError("legacy path")):
            invoke(eng, v11.TRANSLOCATION, p, ally)
            submit(eng, ResolveChant, spend=True)
        with self.assertRaises(ValueError):
            submit(eng, PlaceRelocated, positions=(pose(ally, 33., 30.),))
        self.assertFalse(eng.state.rule_modifiers)
        submit(eng, PlaceRelocated, positions=(pose(ally, 13., 14.),))
        self.assertEqual(eng.state.get_unit(ally.id).health, ally.health)
        self.assertIn(ally.id, eng.state.turn_ledger.setup_units)
        self.assertEqual(len(eng.state.rule_modifiers), 1)
        self.assertFalse(eng.state.incoming_hit_penalties)
        next_side = fold(eng.state, TurnStarted(side="blue"))
        self.assertTrue(next_side.rule_modifiers)
        self.assertFalse(fold(next_side, RoundStarted(number=2)).rule_modifiers)

    def test_healing_uses_typed_wholly_within_for_declare_and_enhanced_group(self):
        p = damaged(priest(), 2)
        near = damaged(unit("near", "red", (12,11), extra=((13.2,11),), keywords=("STORMCAST ETERNALS",)), 1,5)
        far = damaged(unit("far", "red", (21.25,10), extra=((22.45,10),), keywords=("STORMCAST ETERNALS",)), 1,0)
        land = unit("land", "red", (12,15), faction_terrain=True, keywords=("STORMCAST ETERNALS",))
        eng = DiceEngine(fixture(p, near, far, land, rules=(reviewed(v11.HEALING_STORM),),
                                 rituals=(Ritual(unit_id=p.id, points=4),)), (4,1,3))
        spec = spec_for(eng.state, p, v11.HEALING_STORM)
        with patch.object(v11, "special_target", side_effect=AssertionError("legacy path")):
            self.assertEqual({u.id for u in eligible_targets(eng.state, spec, p)}, {p.id,near.id})
            invoke(eng, v11.HEALING_STORM, p, near)
            healed = submit(eng, ResolveChant, spend=True)
        self.assertEqual({e.unit_id: (e.die,e.amount) for e in healed if e.kind == "unit_healed"},
                         {p.id: (1,1), near.id: (3,1)})
        self.assertEqual(len(eng.state.get_unit(near.id).living_models), 1)

    def test_starfall_and_vengeance_share_probability_and_charge_window(self):
        tags = ("WARRIOR CHAMBER", "STORMCAST ETERNALS", "CAVALRY")
        rider = unit("palladors", "red", (40,31), keywords=tags)
        ally = damaged(unit("lost", "red", (42,31), keywords=tags), 5)
        terrain = flag(damaged(unit("ruin", "red", (43,31), keywords=tags), 5), faction_terrain=True)
        foe = unit("blue-wizard", "blue", (46,31), keywords=("STORMCAST ETERNALS","WIZARD (1)"))
        death = UnitDestroyed(unit_id=ally.id, side="red", keywords=tags, cause="attack", source_seq=1)
        fake = death.model_copy(update={"unit_id":terrain.id})
        rules = (reviewed(v11.STARFALL,"blue"), reviewed(v11.VENGEANCE,owner=rider.id))
        eng = DiceEngine(fixture(rider, ally, terrain, foe, rules=rules, active_side="blue",
                                 destruction_history=(fake,death)), (5,5,3,6))
        self.assertFalse(v11.charge_reroll_available(eng.state.model_copy(update={"destruction_history":(fake,)}),rider))
        invoke(eng, v11.STARFALL, foe, rider)
        self.assertEqual(v11.charge_dice(eng.state, rider), 1)
        self.assertFalse(eng.state.charge_dice_penalties)
        counter = DiceEngine(eng.state.model_copy(update={"phase": "charge", "opponent_window": True}), (2, 4))
        submit(counter, CounterCharge, unit_id=rider.id)
        self.assertTrue(counter.state.charge.reroll_pending)
        self.assertEqual(counter.state.charge.rolls, (2,))
        submit(counter, ResolveChargeReroll, reroll=True)
        self.assertEqual(counter.state.charge.rolls, (4,))
        eng.state = eng.state.model_copy(update={"phase":"charge","active_side":"red"})
        estimate = Tactics(choose_actions(eng)).evaluate_charge_and_rally(rider.id)
        self.assertTrue(estimate["can_reroll"])
        submit(eng, BeginCharge, unit_id=rider.id)
        self.assertEqual(eng.state.charge.rolls, (3,))
        submit(eng, ResolveChargeReroll, reroll=True)
        self.assertEqual(eng.state.charge.rolls, (6,))
        combat = eng.state.model_copy(update={"phase":"combat","charged_units":(rider.id,)})
        self.assertEqual(combat_v8.order_of(combat, rider),"first")
        self.assertEqual(combat_v8.order_of(fold(combat, StrikeApplied(unit_id=rider.id, order="last", source="test")), rider),"normal")
        self.assertEqual(v11.charge_dice(fold(combat,TurnStarted(side="blue")), rider), 2)

    def test_static_armed_terrain_can_fight_but_cannot_pile_in(self):
        slot = ModelWeapon(name="sword", mode="melee", weapon=Weapon(range=3, attacks=1, hit=4, wound=4, damage=1))
        terrain = flag(unit("statue","red",(12,9),weapons=(slot,)),faction_terrain=True,move=0)
        foe = unit("foe","blue",(14,9))
        eng = DiceEngine(fixture(terrain,foe,phase="combat",fight_tier="open"))
        submit(eng, BeginFight, unit_id=terrain.id)
        self.assertFalse(choose_actions(eng).movable)
        with self.assertRaises(ValueError):
            submit(eng,PileIn,target_id=foe.id,destination=(12.5,9.))
        submit(eng,PileIn)
        self.assertTrue(any(isinstance(a.command, DeclareAttack) for a in choose_actions(eng).actions))
