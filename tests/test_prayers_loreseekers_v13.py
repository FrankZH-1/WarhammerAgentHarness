"""Reviewed v13 prayers, enemy spell geometry, and manifestation lifecycle."""
import asyncio
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from arena import attack_math, primitives_v12 as rules, rules_v13, season_v10
from arena.battle import movement
from arena.combat_v8 import fight_candidates
from arena.formation_solver import plan_formation
from arena.judge import compile_exports
from arena.live import ScriptPlayer, choose_actions
from arena.magic import eligible_targets, spec_for, summoned_unit
from arena.model import (
    AbilityDamage, Banish, BaseSize, DeclareAttack, DiscardCastDie, InvokeAbility,
    ManifestationPlaced, ManifestationRemoved, ModelMove, Modifier, Obstacle, PileIn, React, ReserveSpec, ResolveChant,
    ReviewedRule, Ritual, StrikeApplied, SummonEffect, TerrainRegion, TurnStarted, Unbind, WeaponTraitGrant,
)
from arena.new_recruit import handled_trait, import_roster
from arena.phase5a import unit
from arena.phase5b import ROSTERS
from arena.replay import HEADERS, MatchplayBattleHeader, append_record, restore
from arena.squadplay import update_models
from arena.tactics import forecast
from arena.warscroll_v11 import STARFALL
from test_matchplay_v13 import AUTO, MORTAL, REPLAY12, gun
from test_primitives_v12 import fixture, flag, select
from test_terrain_v12 import hole, table
from test_warscroll_v11 import DiceEngine, damaged, fold, submit


STORM = "STORMCAST ETERNALS"
SKAVEN = "SKAVEN"


def approved(rule, side, owner=None):
    spec = rules.reviewed_catalog(13)[rule]
    return ReviewedRule(id=rule, side=side, owner_id=owner, source_hash=spec.digest, selection=spec.selection)


def knight(key="knight", position=(10., 8.)):
    return unit(key, "red", position, keywords=(STORM, "HERO", "WIZARD (1)"))


def priest(key, side, position=(10., 8.), *, infantry=False):
    keywords = (STORM if side == "red" else SKAVEN, "PRIEST (2)") + (("INFANTRY",) if infantry else ())
    return unit(key, side, position, keywords=keywords, weapons=(melee(),))


def melee(*traits, **profile):
    return flag(gun(*traits, **profile), mode="melee")


def reserve(side="red", **overrides):
    return ReserveSpec(**(dict(id=f"{side}-reserve", side=side, name="Test manifestation",
                              max_health=5, save=6, base=BaseSize(length_mm=25.4, width_mm=25.4)) | overrides))


def spellbook(*units, reviews=(), reserves=(), **updates):
    state = fixture(*units, rules=reviews, **({"rules_revision": 13} | updates))
    return flag(state, ability_pack=flag(state.ability_pack, reserves=reserves))


def chant(engine, caster, ability, target):
    submit(engine, InvokeAbility, caster_id=caster.id, ability_id=ability, target_id=target.id)
    return submit(engine, ResolveChant, spend=True)


class ReserveCompatibilityTests(TestCase):
    def test_transmission_static_and_airborne(self):
        owner = knight()
        moving = reserve(move=12, keywords=("FLY", "MANIFESTATION"), min_enemy_gap=0)
        for spec, expected in ((reserve(), (0, False, True)), (moving, (12, True, False))):
            state = spellbook(owner, reserves=(spec,))
            summoned = summoned_unit(state, owner, spec.id, (13., 8.))
            self.assertEqual((summoned.move, summoned.flies, summoned.static_manifestation), expected)
            self.assertEqual(summoned.keywords, spec.keywords)

    def test_v12_hash_save_projection_and_reject_nondefault_fields(self):
        with REPLAY12.open() as stream:
            header = HEADERS[12].model_validate_json(stream.readline())
        original = header.initial
        state = flag(original, ability_pack=flag(original.ability_pack, reserves=(reserve(),)))
        digest = season_v10.config_digest(state)
        h = HEADERS[12](initial=state, config_sha256=digest)
        out = io.StringIO()
        append_record(out, h)
        row, = json.loads(out.getvalue())["initial"]["ability_pack"]["reserves"]
        self.assertNotIn("move", row)
        self.assertNotIn("keywords", row)
        HEADERS[12].model_validate_json(out.getvalue())
        for changed in (reserve(move=6), reserve(keywords=("FLY",))):
            extended = flag(state, ability_pack=flag(state.ability_pack, reserves=(changed,)))
            self.assertEqual(season_v10.config_digest(extended), digest)
            raw = flag(h, initial=extended).model_dump_json()
            with self.assertRaisesRegex(ValueError, "require v13"):
                HEADERS[12].model_validate_json(raw)

    def test_reused_manifestation_id_loses_temporary_statuses(self):
        owner, profile = knight(), reserve()
        state = spellbook(owner, reserves=(profile,))
        spawned = summoned_unit(state, owner, profile.id, (13., 8.))
        state = fold(state, ManifestationPlaced(unit=spawned))
        stat = rules.modifier(spawned.id, rules.THUNDERSHOCK, "blue", "next_turn", rules.FILTH_WOUND)
        independent = flag(stat, unit_id=owner.id)
        state = flag(state, rule_modifiers=(stat, independent),
                     modifiers=(Modifier(target_id=spawned.id, stat="hit", delta=-1,
                                         source="temporary", expires_after_turn=1),),
                     strike_effects=(StrikeApplied(unit_id=spawned.id, order="last", source=rules.WARPGALE),))
        event = ManifestationRemoved(unit_id=spawned.id, reserve_id=profile.id, cause="banished")
        self.assertTrue(fold(flag(state, rules_revision=12), event).strike_effects)
        state = fold(state, event)
        self.assertEqual((state.rule_modifiers, state.modifiers, state.strike_effects), ((independent,), (), ()))
        state = fold(state, TurnStarted(side="red"))
        respawned = summoned_unit(state, owner, profile.id, (13., 8.))
        self.assertEqual(respawned.id, spawned.id)
        self.assertFalse(any(row.unit_id == respawned.id for row in state.rule_modifiers))


class MovementAuraTests(TestCase):
    def actors(self, *positions, airborne=True):
        owners = tuple(knight(f"knight-{i}", point) for i, point in enumerate(positions))
        mover = unit("spirit", "blue", (7., 8.), summons="enemy", keywords=("FLY",) if airborne else ())
        state = spellbook(*owners, mover, phase="move",
                          reviews=tuple(approved(rules.LORESEEKERS, "red", owner.id) for owner in owners))
        return state, mover, owners

    def test_ground_and_fly_sweep_rejected_for_all_seven_movement_kinds(self):
        for airborne in (True, False):
            state, mover, _ = self.actors((13., 9.), airborne=airborne)
            for kind in ("normal", "run", "retreat", "redeploy", "charge", "pile_in", "power_through"):
                with self.subTest(airborne=airborne, kind=kind), self.assertRaisesRegex(ValueError, "crosses"):
                    movement(state, mover, (20., 8.), ((12., 8.),), 20., movement_kind=kind, formation="keep")

    def test_endpoint_boundary_legacy_base_and_large_rotation(self):
        state, mover, _ = self.actors((13., 8.))
        for actor in (mover, flag(mover, models=())):
            with self.subTest(legacy=not actor.models), self.assertRaisesRegex(ValueError, "ends within"):
                movement(state, actor, (9., 8.), (), 10., formation="keep")
        # The centre need not move. The oval swings its major axis into the zone.
        state, mover, _ = self.actors((11.2, 8.))
        model = flag(mover.models[0], base=BaseSize(length_mm=76.2, width_mm=25.4), angle_degrees=90.)
        mover = update_models(mover, (model,))
        route = ModelMove(model_id=model.model_id, destination=mover.position, angle_degrees=0.)
        with self.assertRaisesRegex(ValueError, "ends within"):
            movement(state, mover, mover.position, (), 10., model_paths=(route,))
        full_pivot = flag(route, angle_degrees=270.)
        with self.assertRaisesRegex(ValueError, "crosses"):
            movement(state, mover, mover.position, (), 10., model_paths=(full_pivot,))

    def test_detours_initial_owner_exemption_and_dead_owner(self):
        state, mover, _ = self.actors((13., 8.))
        plan = plan_formation(state, mover, (20., 8.), (), 24., 0, "keep")
        self.assertTrue(plan.routes[0].waypoints)
        movement(state, mover, (20., 8.), (), 24., model_paths=plan.routes)
        state, mover, (first, second) = self.actors((9., 8.), (15., 9.))
        movement(state, mover, (4., 8.), (), 24., formation="keep")
        with self.assertRaisesRegex(ValueError, "knight-1"):
            movement(state, mover, (20., 8.), ((15., 8.),), 24., formation="keep")
        dead = damaged(second, second.max_health)
        permitted = flag(state, units=(first, dead, mover))
        movement(permitted, mover, (20., 8.), ((15., 8.),), 24., formation="keep")


class LoreseekersCastingTests(TestCase):
    def test_summon_modifier_intervention_miscast_and_discard(self):
        a = knight()
        activation = "synthetic-summon"
        profile = reserve(move=6, keywords=("FLY",))
        synthetic = rules.Review("synthetic", STORM, "army", magic=dict(
            name="Synthetic summon", kind="spell", threshold=6, effect=SummonEffect(reserve_id=profile.id)))
        catalog = dict(rules.V13_REVIEWED) | {activation: synthetic}
        with patch.object(rules, "V13_REVIEWED", catalog):
            state = spellbook(a, reviews=(approved(rules.LORESEEKERS, "red", a.id),
                                          approved(activation, "red")), reserves=(profile,))
            choices = (
                (state, (2, 3), False, "cast_ready", 6),
                (flag(state, active_side="blue", opponent_window=True), (2, 3), True, "cast_failed", 5),
                (state, (1, 1, 2), False, "miscast", 2),
                (flag(state, shards_armed=(a.id,)), (2, 3, 4), False, "shards_rolled", 9),
            )
            for start, dice, intervention, outcome, total in choices:
                with self.subTest(outcome=outcome):
                    engine = DiceEngine(start, dice)
                    events = submit(engine, InvokeAbility, side="red", caster_id=a.id, ability_id=activation,
                                    target_id=a.id, destination=(13., 8.), intervention=intervention)
                    rolled = next(row for row in events if row.kind == "magic_rolled")
                    self.assertEqual((rolled.outcome, rolled.total, rolled.dice), (outcome, total, dice[:len(rolled.dice)]))
                    if outcome == "cast_ready":
                        created = next(row.unit for row in events if isinstance(row, ManifestationPlaced))
                        self.assertTrue(created.flies and created.move == 6)
                    else:
                        self.assertFalse(any(isinstance(row, ManifestationPlaced) for row in events))
                    if outcome == "shards_rolled":
                        cast, = submit(engine, DiscardCastDie, index=2)
                        self.assertEqual((cast.outcome, cast.total, cast.dice), ("cast_failed", 5, (2, 3)))

    def test_banish_stacks_and_owner_has_no_normal_spell_or_unbind_bonus(self):
        a = knight()
        blue = unit("skaven-wizard", "blue", (19., 8.), keywords=(SKAVEN, "WIZARD (1)"))
        target = unit("spirit", "blue", (17., 8.), summons="blue-reserve")
        extra = unit("extra", "blue", (21., 8.), summons="extra")
        absent = unit("absent", "blue", (24., 8.), summons="absent", location="reserve")
        base = spellbook(a, blue, target, extra, absent, reserves=(reserve(side="blue"),),
                         reviews=(approved(rules.LORESEEKERS, "red", a.id),
                                  approved(rules.THUNDERSHOCK, "red"), approved(rules.WITHER, "blue")))
        e = DiceEngine(base, (2, 3))
        roll, removal = submit(e, Banish, caster_id=a.id, target_id=target.id)
        self.assertEqual((roll.dice, roll.total, removal.kind), ((2, 3), 7, "manifestation_removed"))
        e = DiceEngine(base, (2, 3))
        roll, = submit(e, InvokeAbility, caster_id=a.id, ability_id=rules.THUNDERSHOCK, target_id=target.id)
        self.assertEqual((roll.total, roll.outcome), (5, "cast_failed"))

        e = DiceEngine(flag(base, active_side="blue"), (3, 3, 3, 3, 1))
        submit(e, InvokeAbility, caster_id=blue.id, ability_id=rules.WITHER, target_id=a.id)
        roll, *_ = submit(e, Unbind, wizard_id=a.id)
        self.assertEqual((roll.total, roll.outcome), (6, "counter_failed"))

    def test_ward_origin_strongest_and_forecast_match_sampled_combat(self):
        a = knight()
        attacker = unit("spirit", "blue", (16., 8.), summons="test", weapons=(gun(MORTAL, attacks=1, hit=6),))
        state = spellbook(a, attacker, active_side="blue", phase="shooting",
                          reviews=(approved(rules.LORESEEKERS, "red", a.id),))
        for kind, manifestation, native_ward, expected in (
            ("mortal", True, None, 4), ("normal", True, None, None), ("mortal", False, None, None),
            ("mortal", True, 3, 3), ("mortal", True, 6, 4),
        ):
            self.assertEqual(rules_v13.effective_ward_threshold(state, flag(a, ward=native_ward),
                kind=kind, source_is_manifestation=manifestation), expected)
        self.assertAlmostEqual(attack_math.attack_distribution(state, attacker, a)[1], 1/12)
        self.assertAlmostEqual(forecast(state, attacker, a)["expected_damage"], 1/12)
        e = DiceEngine(state, (6, 4))
        submit(e, DeclareAttack, attacker_id=attacker.id, target_id=a.id)
        submit(e, React, choice="pass")
        submit(e, React, choice="pass")
        damage = next(row.effect for row in select(e).events if row.effect.kind == "attack_resolved")
        ward, = damage.ward_resolutions
        self.assertEqual((ward.ward_threshold, ward.blocked, ward.ward_rolls), (4, 1, (4,)))


class PrayerTests(TestCase):
    def test_bless_weapons_self_and_group_replace_without_duplicates(self):
        a = priest("priest", "red", infantry=True)
        b = unit("cavalry", "red", (13., 8.), keywords=(STORM, "CAVALRY"),
                 weapons=(melee(), melee("Companion")))
        summon = unit("spirit", "red", (16., 8.), keywords=(STORM, "MANIFESTATION"))
        building = flag(unit("terrain", "red", (19., 8.), keywords=(STORM,)), faction_terrain=True)
        foe = unit("enemy", "blue", (14.2, 8.))
        state = spellbook(a, b, summon, building, foe, reviews=(approved(rules.BLESS_WEAPONS, "red"),))
        for points, targets in ((0, (a.id,)), (6, (a.id, b.id))):
            e = DiceEngine(flag(state, rituals=(Ritual(unit_id=a.id, points=points),)), (6,))
            result = chant(e, a, rules.BLESS_WEAPONS, a)
            self.assertEqual(next(row for row in result if row.kind == "magic_resolved").target_id, a.id)
            self.assertEqual(tuple(row.unit_id for row in e.state.rule_modifiers), targets)
            close = flag(e.state, phase="combat")
            rows = tuple(attack_math.batches(close, b, foe))
            self.assertEqual(tuple(row.attacks for row in rows), (2 + bool(points), 2))
            after_opponent = fold(e.state, TurnStarted(side="blue"))
            self.assertTrue(after_opponent.rule_modifiers)
            self.assertFalse(fold(after_opponent, TurnStarted(side="red")).rule_modifiers)

    def test_filth_unlimited_and_script_uses_legal_crit_choices(self):
        a = priest("p1", "blue", (10., 34.))
        b = priest("p2", "blue", (8., 34.))
        rats = unit("rats", "blue", (16., 34.), keywords=(SKAVEN, "INFANTRY"),
                    weapons=(melee(AUTO, attacks=1), melee("Companion", attacks=1)))
        enemy = unit("enemy", "red", (17.2, 34.))
        state = spellbook(a, b, rats, enemy, active_side="blue", reviews=(approved(rules.FILTH_CRUST, "blue"),),
                          rituals=(Ritual(unit_id=a.id, points=4),))
        e = DiceEngine(state, (4, 4))
        chant(e, a, rules.FILTH_CRUST, rats)
        with self.assertRaisesRegex(ValueError, "already used"):
            submit(e, InvokeAbility, caster_id=a.id, target_id=rats.id, ability_id=rules.FILTH_CRUST)
        chant(e, b, rules.FILTH_CRUST, rats)
        self.assertEqual(sum(isinstance(row.effect, WeaponTraitGrant) for row in e.state.rule_modifiers), 1)
        from arena.model import BeginFight

        e = DiceEngine(flag(e.state, phase="combat", combat_side="blue", fight_tier="open"), (6, 1, 1))
        submit(e, BeginFight, unit_id=rats.id)
        submit(e, PileIn)
        decision = choose_actions(e)
        choices = [action.command for action in decision.actions if isinstance(action.command, DeclareAttack)]
        self.assertEqual({row.crit_choices.default for row in choices}, {AUTO, MORTAL})
        command = asyncio.run(ScriptPlayer().choose(decision, "")).command
        self.assertIsInstance(command, DeclareAttack)
        e.submit(command)
        submit(e, React, choice="pass")
        submit(e, React, choice="pass")
        pool = e.state.damage_plan.groups[0].pools[0].pool
        self.assertEqual([row.wound_modifier for row in pool.weapon_rolls], [1, 0])
        self.assertEqual([row.selected_crit for row in pool.weapon_rolls], [command.crit_choices.default, None])

    def test_rabid_wound_melee_ranged_companion_and_save_cap(self):
        a = priest("priest", "blue", (10., 34.))
        rats = unit("rats", "blue", (13., 34.), keywords=(SKAVEN, "INFANTRY"))
        enemy = unit("enemy", "red", (14.2, 34.), weapons=(
            gun("Companion", "Shoot in Combat", rend=2), melee("Companion")))
        state = spellbook(a, rats, enemy, active_side="blue", reviews=(approved(rules.RABID_TOUGH, "blue"),))
        defence = Modifier(target_id=rats.id, stat="save", delta=1, source="all_out_defence", expires_after_turn=1)
        for points, expected in ((1, [(-1, -1), (-1, 1)]), (4, [(-1, 0), (-1, 1)])):
            with self.subTest(points=points):
                e = DiceEngine(flag(state, rituals=(Ritual(unit_id=a.id, points=points),)), (4,))
                chant(e, a, rules.RABID_TOUGH, rats)
                results = []
                for phase in ("shooting", "combat"):
                    row, = attack_math.batches(flag(e.state, phase=phase, modifiers=(defence,)), enemy, rats)
                    results.append((row.wound, row.save))
                self.assertEqual(results, expected)

    def test_bile_thresholds_living_dice_and_zero_without_pool(self):
        a = priest("priest", "blue", (10., 34.))
        victims = unit("victims", "red", (23.6, 34.), extra=((24.7, 34.), (25.8, 34.)), health=2)
        victims = damaged(victims, 0, 0, 2)
        state = spellbook(a, victims, active_side="blue", reviews=(approved(rules.BILE_TORRENT, "blue"),))
        for points, dice, expected in ((0, (4, 5), 1), (4, (4, 5), 2), (0, (2, 4), 0)):
            with self.subTest(points=points, dice=dice):
                e = DiceEngine(flag(state, rituals=(Ritual(unit_id=a.id, points=points),)), (4, *dice))
                result = chant(e, a, rules.BILE_TORRENT, victims)
                if expected:
                    group, = e.state.damage_plan.groups
                    pool, = group.pools
                    component, = pool.pool.components
                    self.assertEqual((component.amount, component.source.unit_id, component.source.ability_id),
                                     (expected, a.id, rules.BILE_TORRENT))
                    result = tuple(row.effect for row in select(e).events)
                else:
                    self.assertIsNone(e.state.damage_plan)
                damage = next(row for row in result if isinstance(row, AbilityDamage))
                self.assertEqual((damage.rolls, damage.amount), (dice, expected))
                self.assertEqual(damage.ward_resolutions[0].amount, expected)

    def test_bile_targets_single_gnawhole_and_manifestation(self):
        a = priest("test-skaven-priest", "red", (10., 8.))
        a = flag(a, keywords=(SKAVEN, "PRIEST (2)"))
        terrain = hole((14., 8.))
        spirit = unit("spirit", "blue", (16., 8.), summons="enemy")
        state = table(a, terrain, spirit, rules_revision=13, profiles=(terrain.terrain_profile,),
                      extra_rules=(approved(rules.BILE_TORRENT, "red"),))
        for victim in (terrain, spirit):
            e = DiceEngine(state, (4, 6))
            chant(e, a, rules.BILE_TORRENT, victim)
            damage = next(row.effect for row in select(e).events if isinstance(row.effect, AbilityDamage))
            self.assertEqual((damage.target_id, damage.amount, damage.rolls), (victim.id, 1, (6,)))


class TargetAndExportTests(TestCase):
    def test_v13_enemy_magic_true_footprint_nearest_skips_and_v12_compatibility(self):
        a = knight(position=(10., 8.))
        spirit = unit("spirit", "blue", (14., 8.), summons="enemy")
        terrain = hole((16., 8.), width=2.5)
        cavalry = unit("cavalry", "blue", (19., 8.), keywords=("CAVALRY",))
        ids = (rules.LIGHTNING_BLAST, rules.THUNDERSHOCK, rules.WITHER, rules.WARPGALE, STARFALL)
        state = spellbook(a, spirit, terrain, cavalry, reviews=tuple(approved(ability, "red") for ability in ids))
        for ability in (rules.THUNDERSHOCK, rules.WITHER, rules.WARPGALE):
            spec = spec_for(state, a, ability)
            self.assertEqual(set(eligible_targets(state, spec, a)), {spirit, terrain, cavalry})
            self.assertNotIn(spirit, eligible_targets(flag(state, rules_revision=12), spec, a))
        spec = spec_for(state, a, STARFALL)
        self.assertEqual(eligible_targets(state, spec, a), (cavalry,))
        spec = spec_for(state, a, rules.LIGHTNING_BLAST)
        self.assertEqual(set(eligible_targets(state, spec, a)), {spirit, terrain})
        from arena.model import MagicUse

        used = (MagicUse(unit_id=a.id, action="cast", ability_id=spec.id, target_id=spirit.id),)
        self.assertEqual(eligible_targets(flag(state, magic_uses=used), spec, a), (terrain,))
        late = flag(state, phase="combat", charged_units=(terrain.id,),
                    strike_effects=(StrikeApplied(unit_id=terrain.id, order="last", source=rules.WARPGALE),))
        self.assertNotIn(terrain, fight_candidates(late))

    def test_v13_garrison_uses_terrain_footprint_and_skill_visibility(self):
        a = knight(position=(10., 8.))
        b = unit("garrison", "blue", (30., 8.), garrison_terrain_id="tower")
        state = spellbook(a, b, reviews=(approved(rules.THUNDERSHOCK, "red"),))
        tower = TerrainRegion(id="tower", kind="area", vertices=((18., 7.), (20., 7.), (20., 9.), (18., 9.)))
        board = flag(state.board, terrain=(tower,))
        state = flag(state, board=board)
        spell = spec_for(state, a, rules.THUNDERSHOCK)
        self.assertEqual(eligible_targets(state, spell, a), (b,))
        self.assertEqual(eligible_targets(flag(state, rules_revision=12), spell, a), ())
        wall = Obstacle(name="screen", vertices=((14., 7.), (15., 7.), (15., 9.), (14., 9.)))
        self.assertEqual(eligible_targets(flag(state, board=flag(board, obstacles=(wall,))), spell, a), ())

    def test_prayer_replay_serializes_resolved_modifiers(self):
        a = priest("priest", "red", infantry=True)
        b = unit("cavalry", "red", (13., 8.), keywords=(STORM, "CAVALRY"))
        row = approved(rules.BLESS_WEAPONS, "red")
        state = spellbook(a, b, reviews=(row,), rituals=(Ritual(unit_id=a.id, points=6),))
        pack = flag(state.ability_pack, entries=(rules.magic_spec(row, 13),))
        state = flag(state, ability_pack=pack)
        header = MatchplayBattleHeader(initial=state, config_sha256=season_v10.config_digest(state))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "prayer.jsonl"
            engine = DiceEngine(state, (6,))
            with path.open("w") as stream:
                append_record(stream, header)
                engine._persist = lambda commit: append_record(stream, commit, revision=13)
                chant(engine, a, rules.BLESS_WEAPONS, a)
            self.assertEqual(restore(path), engine.state)

    def test_changing_exported_prayer_text_invalidates_the_review(self):
        with TemporaryDirectory() as tmp:
            red = Path(tmp) / "altered.json"
            raw = ROSTERS[0].read_bytes()
            source = b"melee weapons of the target: Attacks characteristic +1"
            self.assertIn(source, raw)
            red.write_bytes(raw.replace(source, source[:-1] + b"2", 1))
            pack = asyncio.run(compile_exports(red, ROSTERS[1], "drift", rules_revision=13))
        self.assertEqual(len(pack.reviewed_rules), 22)
        self.assertEqual(len(pack.unresolved), 1)
        self.assertIn(rules.BLESS_WEAPONS, pack.unresolved[0])

    def test_both_original_rosters_and_versioned_catalog(self):
        for revision, count, pending in ((12, 18, 5), (13, 23, 0)):
            pack = asyncio.run(compile_exports(*ROSTERS, "test", rules_revision=revision))
            self.assertEqual((len(pack.reviewed_rules), len(pack.unresolved)), (count, pending))
        self.assertNotIn(rules.LORESEEKERS, rules.V12_REVIEWED)
        for side, path in zip(("red", "blue"), ROSTERS, strict=True):
            roster = import_roster(path.read_bytes(), side, include_faction_terrain=True, rules_revision=13)
            self.assertTrue(all(handled_trait(trait)
                for p in roster.profiles.values() for weapons in p.group_weapons.values()
                for slot in weapons for trait in slot.traits))
