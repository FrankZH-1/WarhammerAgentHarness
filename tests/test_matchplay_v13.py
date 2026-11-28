"""Batch 5E-1a compatibility and deterministic attack sequence checks."""
import asyncio
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from arena import advanced_v9, attack_math, attack_v8, primitives_v12, rules_v13, season_v10
from arena.judge import compile_exports
from arena.live import TerminalPlayer, choose_actions
from arena.model import (
    AbilityDamage, AllocateDamage, AttackAllocation, AttackDeclared, AttackRollDelta, BaseSize, ConditionalWardRule,
    BeginManeuver, CoveringFire, CritChoices, CritSlotChoice, DamageComponent, DamageSource, DeclareAttack, ModelWeapon,
    FinishManeuver, FinishPowerThrough, InvokeAbility, Modifier, Move, PowerThrough, React, ReserveArrival, ReserveSpec, ResolveBacklash, RuleModifiersApplied, Weapon, WeaponFilter, WeaponTraitGrant,
)
from arena.new_recruit import handled_trait, import_roster
from arena.phase5a import unit
from arena.phase5b import ROSTERS
from arena.replay import HEADERS, RECORD, MatchplayBattleHeader, append_record, restore
from arena.tactics import forecast
from test_primitives_v12 import WITHER, attack_rows, fixture, flag, reviewed, select
from test_terrain_v12 import hole, mover, table
from test_warscroll_v11 import DiceEngine, fold, submit


MORTAL = "Crit (Mortal)"
AUTO = "Crit (Auto-wound)"
TWO = "Crit (2 Hits)"
REPLAY12 = Path("output/phase5d/acceptance/replay.jsonl")
GOLD = {
    REPLAY12: "8ad1084fb0728af1b11e6264382adf1014f96c236a3ce7a8a518340589803fe2",
    Path("output/phase5c/acceptance/replay.jsonl"): "f2c41c0179911337da58b78abb418c3f4b780a25f4a7058f258004d4b7ce64a5",
    Path("output/phase5b/acceptance/cross-valley/replay.jsonl"): "16a56f4ee0dc0cca238126d01156aabcfa57a9c788b9b5533872f722cf840adb",
    Path("output/phase5b/acceptance/diagonal-breakthrough/replay.jsonl"): "0ccf0da565c25cba7412954f52c76c9665caeedbc055fae225c7621588158d3b",
    Path("output/phase5b/acceptance/twin-bastions/replay.jsonl"): "52885c7de721be5b5db3da7e8125292a405376d7626c0075c486027e6778a5e5",
}


def gun(*traits, attacks=2, hit=3, damage=1, rend=0):
    return ModelWeapon(name="Same name", mode="ranged", traits=traits,
                       weapon=Weapon(range=20, attacks=attacks, hit=hit, wound=2, damage=damage, rend=rend))


def shooting(*units, **changes):
    return fixture(*units, **({"rules_revision": 13, "phase": "shooting"} | changes))


def conditional(target, threshold=4):
    return primitives_v12.modifier(target.id, "test-ward", target.side, "round",
        ConditionalWardRule(ward=threshold, damage_kind="mortal", source_is_manifestation=True))


def declare(engine, attacker, target, **fields):
    return submit(engine, DeclareAttack, attacker_id=attacker.id, target_id=target.id, **fields)


class MatchplayCompatibilityTests(TestCase):
    def test_five_real_hashes_and_protected_field_tampering(self):
        for path, expected in GOLD.items():
            with path.open() as stream:
                raw = json.loads(stream.readline())
            with self.subTest(path=path):
                self.assertEqual(raw["config_sha256"], expected)
                header = HEADERS[raw["format_version"]].model_validate_json(json.dumps(raw))
                self.assertEqual(season_v10.config_digest(header.initial), expected)
                raw["initial"]["board"]["width"] += 1
                with self.assertRaisesRegex(ValueError, "configuration hash mismatch"):
                    type(header).model_validate_json(json.dumps(raw))

    def test_v12_nested_defaults_and_old_wire_dice(self):
        class NewReserve(ReserveSpec):
            move: int = 0

        class NewWeapon(Weapon):
            label: str = ""

        terrain = hole()
        armed = flag(unit("red", "red", (6., 8.), weapons=(gun(damage="D3"),)),
                     reserve_arrival=ReserveArrival(), weapon=gun(damage="D6").weapon)
        state = table(terrain, armed, profiles=(terrain.terrain_profile,))
        reserve = ReserveSpec(id="test", name="test", side="red", base=BaseSize(length_mm=30, width_mm=30),
                              max_health=4, save=6, melee=gun(damage="D3").weapon)
        state = flag(state, ability_pack=flag(state.ability_pack, reserves=(reserve,)))
        digest = season_v10.config_digest(state)
        extended = flag(state, ability_pack=flag(state.ability_pack, reserves=(NewReserve(**reserve.model_dump()),)),
                        units=(terrain, flag(armed, weapon=NewWeapon(**armed.weapon.model_dump()))))
        self.assertEqual(season_v10.config_digest(extended), digest)
        projected = season_v10.config_projection(extended)
        self.assertEqual((projected["units"][1]["weapon"]["damage"],
                          projected["units"][1]["models"][0]["weapons"][0]["weapon"]["damage"]), ("D6", "D3"))
        self.assertNotIn("move", projected["ability_pack"]["reserves"][0])
        self.assertNotIn("label", projected["units"][1]["weapon"])
        self.assertNotEqual(season_v10.config_digest(flag(state, units=(terrain, flag(armed, weapon=gun(damage=2).weapon)))), digest)
        self.assertNotEqual(season_v10.config_digest(flag(state, terrain_profiles=(flag(terrain.terrain_profile, save=5),))), digest)

    def test_v13_header_is_exact_and_protects_initial_modifiers(self):
        with REPLAY12.open() as stream:
            header = HEADERS[12].model_validate_json(stream.readline())
        actor = header.initial.units[0]
        initial = flag(header.initial, rules_revision=13, rule_modifiers=(conditional(actor),))
        updated = MatchplayBattleHeader(initial=initial, config_sha256=season_v10.config_digest(initial))
        self.assertEqual(updated.ruleset, "aos4-2026-11-matchplay-foundation")
        with self.assertRaisesRegex(ValueError, "configuration hash mismatch"):
            MatchplayBattleHeader(initial=header.initial, config_sha256=header.config_sha256)
        self.assertNotEqual(season_v10.config_digest(flag(initial, rule_modifiers=())), updated.config_sha256)

    def test_v12_write_omits_v13_fields_recursively_and_loads(self):
        with TemporaryDirectory() as tmp, REPLAY12.open() as original:
            written = Path(tmp) / "v12.jsonl"
            with written.open("w") as stream:
                append_record(stream, HEADERS[12].model_validate_json(original.readline()))
                for line in original:
                    append_record(stream, RECORD.validate_json(line), revision=12)
            for key in ("crit_choices", "ward_resolutions", "components", "selected_crit", "mortal_damage_rolls"):
                self.assertNotIn(f'"{key}":', written.read_text())
            self.assertEqual(restore(written), restore(REPLAY12))

    def test_v12_uses_frozen_catalog_even_if_v13_changes_same_id(self):
        with REPLAY12.open() as stream:
            raw = stream.readline()
        catalog = dict(primitives_v12.reviewed_catalog(13))
        catalog[primitives_v12.VOLATILE] = replace(catalog[primitives_v12.VOLATILE], digest="changed")
        with patch.object(primitives_v12, "V13_REVIEWED", catalog):
            self.assertEqual(HEADERS[12].model_validate_json(raw).config_sha256, GOLD[REPLAY12])
            state = flag(HEADERS[12].model_validate_json(raw).initial, rules_revision=13)
            with self.assertRaisesRegex(ValueError, "invalid reviewed"):
                MatchplayBattleHeader(initial=state, config_sha256=season_v10.config_digest(state))

    def test_old_state_rejects_v13_commands_and_effects(self):
        a = unit("red", "red", (7., 8.), weapons=(gun(MORTAL, AUTO),))
        b = unit("blue", "blue", (11., 8.))
        state = shooting(a, b, rules_revision=12)
        e = DiceEngine(state)
        with self.assertRaisesRegex(ValueError, "require v13"):
            declare(e, a, b, crit_choices=CritChoices(default=MORTAL))
        save = AttackRollDelta(direction="incoming", stat="save", delta=1)
        grant = WeaponTraitGrant(trait=MORTAL, weapons=WeaponFilter())
        for mod in (conditional(b), primitives_v12.modifier(b.id, "test", "blue", "turn", save),
                    primitives_v12.modifier(b.id, "test", "blue", "turn", grant)):
            with self.assertRaisesRegex(ValueError, "requires v13"):
                fold(state, RuleModifiersApplied(modifiers=(mod,)))
        choice = CritSlotChoice(model_id=a.models[0].model_id, weapon_slot_id=0, crit=MORTAL)
        with self.assertRaisesRegex(ValueError, "require v13"):
            fold(state, AttackDeclared(attacker_id=a.id, target_id=b.id, side="red", crit_choices=(choice,)))


class MatchplayDamageTests(TestCase):
    def test_mixed_single_pool_ward_and_manual_casualties(self):
        a = unit("manifest", "red", (7., 8.), weapons=(gun(MORTAL, damage="D3"),),
                 keywords=("Manifestation",))
        b = unit("blue", "blue", (14., 8.), extra=((14., 9.),), health=1, ward=5)
        state = shooting(a, b, choose_casualties=True, rule_modifiers=(conditional(b),))
        # Ordinary hit, critical, wound, save, normal damage, mortal damage, then wards.
        e = DiceEngine(state, (4, 6, 5, 1, 2, 3, 4, 5, 4, 5, 2))
        declare(e, a, b)
        submit(e, React, choice="pass")
        submit(e, React, choice="pass")
        pool, = e.state.damage_plan.groups[0].pools
        self.assertEqual([(x.kind, x.amount) for x in pool.pool.components], [("normal", 2), ("mortal", 3)])
        self.assertTrue(all(row.source.is_manifestation and row.source.unit_id == a.id for row in pool.pool.components))
        self.assertEqual(pool.pool.weapon_rolls[0].damage_rolls, (2,))
        self.assertEqual(pool.pool.weapon_rolls[0].mortal_damage_rolls, (3,))
        select(e)
        damage = e.state.damage_window.damage
        self.assertEqual(damage.ward_rolls, (4, 5, 4, 5, 2))
        self.assertEqual([(row.ward_threshold, row.blocked) for row in damage.ward_resolutions], [(5, 1), (4, 2)])
        effects = submit(e, AllocateDamage, model_ids=tuple(model.model_id for model in b.models))
        attack = next(effect for effect in effects if effect.kind == "attack_resolved")
        self.assertEqual(attack.ward_resolutions, damage.ward_resolutions)
        self.assertIsNone(e.state.damage_plan)
        self.assertIsNone(e.state.damage_window)

    def test_ward_priority_source_snapshot_and_no_second_roll(self):
        b = unit("blue", "blue", (14., 8.), ward=3)
        state = shooting(b, rule_modifiers=(conditional(b),))
        component = DamageComponent(kind="mortal", amount=2, source=DamageSource(unit_id="already-gone", is_manifestation=True))
        self.assertEqual(rules_v13.effective_ward(state, b, component), 3)
        b = flag(b, ward=None)
        e = DiceEngine(state, (3, 4))
        ordinary = flag(component, kind="normal")
        denied = flag(component, ward_allowed=False)
        rows = rules_v13.resolve_wards(e, state, b, (ordinary, denied, component))
        self.assertEqual([(row.ward_threshold, row.ward_rolls, row.blocked) for row in rows],
                         [(None, (), 0), (None, (), 0), (4, (3, 4), 1)])

    def test_transit_has_delayed_mortal_source_and_ward_trace(self):
        terrain = hole()
        actor = flag(mover(), ward=5)
        state = table(actor, terrain, rules_revision=13, profiles=(terrain.terrain_profile,),
                      phase="move", rule_modifiers=(conditional(actor),))
        e = DiceEngine(state, (3, 3, 4, 5))
        submit(e, Move, unit_id=actor.id, destination=(14., 8.))
        events = tuple(event.effect for event in select(e).events)
        damage = next(event for event in events if isinstance(event, AbilityDamage))
        row, = damage.ward_resolutions
        self.assertEqual((row.kind, row.amount, row.source.unit_id), ("mortal", 3, terrain.id))
        self.assertTrue(row.source.is_faction_terrain)
        self.assertFalse(row.source.is_manifestation)
        self.assertEqual((row.ward_threshold, row.ward_rolls, row.blocked, damage.amount), (5, (3, 4, 5), 1, 2))

    def test_retreat_damage_and_terrain_use_separate_sources(self):
        terrain = hole()
        a = mover((9., 8.), health=8)
        foe = unit("foe", "blue", (7.2, 8.))
        e = DiceEngine(table(a, foe, terrain, rules_revision=13, profiles=(terrain.terrain_profile,),
                             phase="move"), (2, 3))
        submit(e, BeginManeuver, unit_id=a.id, maneuver="retreat")
        submit(e, FinishManeuver, destination=(14., 8.))
        sources = []
        for _ in range(2):
            damage = next(event.effect for event in select(e).events if isinstance(event.effect, AbilityDamage))
            sources.append(damage.ward_resolutions[0].source)
        self.assertEqual([(source.unit_id, source.is_faction_terrain) for source in sources],
                         [(a.id, False), (terrain.id, True)])
        self.assertIsNone(e.state.damage_plan)

    def test_spells_and_miscast_freeze_the_actual_source(self):
        a = unit("caster", "red", (7., 8.), keywords=("SKAVEN", "WIZARD (1)"))
        b = unit("target", "blue", (14., 8.))
        state = shooting(a, b, phase="hero", rules=(reviewed(WITHER),))
        for dice, expected_target, ability_id in (((4, 4, 2), b.id, WITHER), ((1, 1, 2), a.id, "miscast")):
            with self.subTest(dice=dice):
                e = DiceEngine(state, dice)
                submit(e, InvokeAbility, caster_id=a.id, ability_id=WITHER, target_id=b.id)
                effects = tuple(event.effect for event in select(e).events)
                damage = next(effect for effect in effects if isinstance(effect, AbilityDamage))
                row, = damage.ward_resolutions
                self.assertEqual((damage.target_id, row.kind, row.amount, row.source.unit_id, row.source.ability_id),
                                 (expected_target, "mortal", 2, a.id, ability_id))

    def test_power_through_and_delayed_backlash_keep_source(self):
        a = mover((9., 8.), health=8)
        b = unit("target", "blue", (7.2, 8.), health=4)
        e = DiceEngine(shooting(a, b, phase="end_turn", charged_units=(a.id,)), (2,))
        submit(e, PowerThrough, unit_id=a.id, target_id=b.id)
        submit(e, FinishPowerThrough)
        damage = next(event.effect for event in select(e).events if isinstance(event.effect, AbilityDamage))
        self.assertEqual(damage.ward_resolutions[0].source, DamageSource(unit_id=a.id, ability_id="power_through"))
        e = DiceEngine(shooting(a, b, phase="hero", backlash=a.id), (2,))
        submit(e, ResolveBacklash)
        damage = next(event.effect for event in select(e).events if isinstance(event.effect, AbilityDamage))
        self.assertEqual(damage.ward_resolutions[0].source.unit_id, a.id)
        self.assertEqual(damage.ward_resolutions[0].amount, 2)

    def test_distribution_and_forecast_use_manifestation_ward_only_for_mortal(self):
        a = unit("manifest", "red", (7., 8.), weapons=(gun(MORTAL, attacks=1, hit=6),), summons="test")
        b = unit("blue", "blue", (14., 8.), ward=5)
        state = shooting(a, b, rule_modifiers=(conditional(b),))
        batch, = attack_rows(state, a, b)
        expected = attack_math.attack_die(batch, b.save, 5, 4)
        self.assertAlmostEqual(expected[1], 1/12)
        self.assertEqual(attack_math.attack_distribution(state, a, b), tuple(expected))
        self.assertAlmostEqual(forecast(state, a, b)["expected_damage"], 1/12)


class MatchplayWeaponTests(TestCase):
    def test_faq_separates_critical_from_hit_success(self):
        b = unit("blue", "blue", (14., 8.))
        for trait, expected in ((MORTAL, "mortal"), (AUTO, "miss"), (TWO, "miss")):
            with self.subTest(trait=trait):
                a = unit("red", "red", (7., 8.), weapons=(gun(trait, hit=6),))
                batch, = attack_rows(shooting(a, b), a, b)
                self.assertEqual(attack_math.hit_kind(6, replace(batch, hit=-1)), expected)
                self.assertEqual(attack_math.hit_kind(6, replace(batch, hit=-1, revision=12)), "miss")

    def test_two_hits_rolls_independent_wounds_and_exact_distribution(self):
        a = unit("red", "red", (7., 8.), weapons=(gun(TWO, attacks=1, hit=6),))
        b = unit("blue", "blue", (14., 8.))
        state = shooting(a, b)
        batch, = attack_rows(state, a, b)
        e = DiceEngine(state, (6, 2, 3, 1, 2))
        normal, mortal, (row,) = e.roll_weapon_batches(b, (batch,), 13)
        self.assertEqual((normal, mortal, row.wounds, row.saves, row.selected_crit), (2, 0, (2, 3), (1, 2), TWO))
        probability = (5/6) ** 2
        actual = attack_math.attack_die(batch, b.save, None)
        for observed, wanted in zip(actual, (5/6 + (1-probability)**2/6,
                                             2*probability*(1-probability)/6, probability**2/6), strict=True):
            self.assertAlmostEqual(observed, wanted)

    def test_crit_choices_split_default_override_and_forecast(self):
        a = unit("red", "red", (7., 8.), extra=((7., 9.),), weapons=(gun(AUTO, MORTAL),))
        b, c = unit("b", "blue", (13., 8.)), unit("c", "blue", (13., 10.))
        state = shooting(a, b, c)
        e = DiceEngine(state, (6, 6, 6, 1, 6, 1))
        model, other = a.models
        over = CritSlotChoice(model_id=other.model_id, weapon_slot_id=0, crit=AUTO)
        options = CritChoices(default=MORTAL, overrides=(over,))
        allocations = tuple(AttackAllocation(model_id=m.model_id, weapon_slot_id=0, target_id=target.id, attack_count=1)
                            for target in (b, c) for m in (model, other))
        submit(e, DeclareAttack, attacker_id=a.id, allocations=allocations, crit_choices=options)
        self.assertEqual([row.crit for row in e.state.pending.crit_choices], [MORTAL, AUTO])
        expected = sum(sum(i*p for i, p in enumerate(attack_math.attack_die(row, b.save, None)))
                       for row in advanced_v9.allocated_batches(e.state, e.state.pending)[b.id])
        self.assertAlmostEqual(forecast(e.state, a, b)["expected_damage"], expected)
        submit(e, React, choice="pass")
        submit(e, React, choice="pass")
        self.assertEqual([[row.selected_crit for row in group.pool.weapon_rolls]
                          for group in e.state.damage_plan.groups[0].pools], [[MORTAL, AUTO], [MORTAL, AUTO]])

    def test_invalid_crit_choices_reject_without_rng_or_state_change(self):
        a = unit("red", "red", (7., 8.), weapons=(gun(AUTO, MORTAL), gun(MORTAL),))
        b = unit("blue", "blue", (14., 8.))
        e = DiceEngine(shooting(a, b))
        valid = CritSlotChoice(model_id=a.models[0].model_id, weapon_slot_id=0, crit=MORTAL)
        start = e.state
        rng = e._rng.getstate()
        for invalid in (None, CritChoices(default=TWO), CritChoices(overrides=(valid, valid)),
                        CritChoices(default=MORTAL, overrides=(flag(valid, model_id="missing"),)),
                        CritChoices(default=MORTAL, overrides=(flag(valid, weapon_slot_id=1),))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                declare(e, a, b, crit_choices=invalid)
            self.assertEqual((e.state, e._rng.getstate()), (start, rng))
        menu = [action.command for action in choose_actions(e).actions if isinstance(action.command, DeclareAttack)]
        self.assertEqual({action.crit_choices.default for action in menu}, {AUTO, MORTAL})
        e.submit(menu[0])

    def test_terminal_accepts_explicit_slot_override(self):
        a = unit("red", "red", (7., 8.), weapons=(gun(AUTO, MORTAL),))
        b = unit("blue", "blue", (14., 8.))
        e = DiceEngine(shooting(a, b))
        fields = {"attacker_id": a.id, "target_id": b.id, "crit_choices": {"overrides": [
            {"model_id": a.models[0].model_id, "weapon_slot_id": 0, "crit": MORTAL}]}}
        player = TerminalPlayer(read=lambda _: "attack " + json.dumps(fields))
        e.submit(asyncio.run(player.choose(choose_actions(e), "")).command)
        self.assertEqual(e.state.pending.crit_choices[0].crit, MORTAL)

    def test_save_cap_and_weapon_trait_grant_companion(self):
        a = unit("red", "red", (7., 8.), weapons=(gun(AUTO, rend=2), gun(AUTO, "Companion")))
        b = unit("blue", "blue", (14., 8.))
        grant = primitives_v12.modifier(a.id, "grant", "red", "turn",
                  WeaponTraitGrant(weapons=WeaponFilter(mode="ranged"), trait=MORTAL))
        save = primitives_v12.modifier(b.id, "prayer", "blue", "turn",
                 AttackRollDelta(direction="incoming", stat="save", delta=1))
        defence = Modifier(source="all_out_defence", target_id=b.id, stat="save", delta=1, expires_after_turn=1)
        state = shooting(a, b, rule_modifiers=(grant, save), modifiers=(defence,))
        regular, companion = attack_rows(state, a, b)
        self.assertEqual((regular.save, companion.save), (0, 1))
        self.assertIn(MORTAL, regular.slot.traits)
        self.assertNotIn(MORTAL, companion.slot.traits)

    def test_anti_targets_and_charge_damage_for_fixed_and_random_dice(self):
        a = unit("red", "red", (7., 8.), weapons=tuple(gun(
            MORTAL, "Anti-Infantry (+1 Rend)", "Anti-INFANTRY (+1 Rend)", "Anti-Manifestation (+2 Rend)",
            "Anti-Charge (+1 Rend)", "Charge (+1 Damage)", damage=damage, attacks=1) for damage in (1, "D3", "D6")))
        b = unit("blue", "blue", (14., 8.), summons="reserve", keywords=("Infantry",))
        state = shooting(a, b, charged_units=(a.id, b.id))
        rows = attack_rows(state, a, b)
        self.assertEqual([(row.save, row.damage_bonus) for row in rows], [(-4, 1)]*3)
        no_charge = attack_rows(flag(state, charged_units=(a.id,)), a, b)
        self.assertEqual([row.save for row in no_charge], [-3]*3)
        e = DiceEngine(state, (6, 6, 3, 6, 6))
        normal, mortal, rolled = e.roll_weapon_batches(b, rows, 13)
        self.assertEqual((normal, mortal), (0, 13))
        self.assertEqual(tuple(row.mortal_damage_rolls for row in rolled), ((), (3,), (6,)))
        self.assertAlmostEqual(attack_math.damage_distribution("D3", None, 1)[1], 0)
        self.assertFalse(handled_trait("Anti-Made-up (+1 Rend)"))

    def test_shooting_in_combat_and_covering_fire_choose_correct_slots(self):
        red = unit("red", "red", (7., 8.))
        near = unit("blue", "blue", (10., 8.), weapons=(gun("Shoot in Combat", AUTO, MORTAL), gun()))
        state = shooting(red, near, opponent_window=True)
        profiles = attack_v8.attack_profiles(state, near, red)
        self.assertEqual([weapon.traits for _, weapon, _ in profiles], [("Shoot in Combat", AUTO, MORTAL)])
        self.assertEqual(advanced_v9.covering_targets(state, near), ())
        far = flag(near, models=tuple(flag(m, position=(15., 8.)) for m in near.models), position=(15., 8.))
        e = DiceEngine(shooting(red, far, opponent_window=True))
        submit(e, CoveringFire, unit_id=far.id, target_id=red.id, crit_choices=CritChoices(default=MORTAL))
        self.assertEqual(e.state.pending.crit_choices[0].crit, MORTAL)

    def test_both_380_exports_have_no_unhandled_weapon_traits(self):
        for side, path in zip(("red", "blue"), ROSTERS, strict=True):
            roster = import_roster(path.read_bytes(), side, include_faction_terrain=True, rules_revision=13)
            self.assertEqual([row for row in roster.prepared.export.deferred if " / " in row], [])
            self.assertTrue(all(handled_trait(trait)
                for profile in roster.profiles.values() for group in profile.group_weapons.values()
                for weapon in group for trait in weapon.traits))
        altered = ROSTERS[0].read_bytes().replace(b"Anti-**^^Infantry^^**", b"Anti-**^^Unknown^^**")
        roster = import_roster(altered, "red", rules_revision=13)
        self.assertTrue(any("Anti-Unknown (+1 Rend)" in row for row in roster.prepared.export.deferred))
        with self.assertRaisesRegex(ValueError, "local reviewed directory"):
            asyncio.run(compile_exports(*ROSTERS, "test", judge=object(), rules_revision=13))
