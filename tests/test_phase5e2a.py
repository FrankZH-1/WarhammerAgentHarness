import asyncio
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import TestCase

from arena import advanced_v9, attack_math, dice, season_v10
from arena.battle import decision_side
from arena.engine import Engine
from arena.live import ScriptPlayer, TerminalPlayer, choose_actions
from arena.model import AttackAllocation, AttackSlot, BeginAttack, BeginFight, CoveringFire, DeclareAttack, EndPhase, PileIn, Weapon
from arena.new_recruit import UnsupportedExport, import_roster
from arena.phase5a import unit
from arena.phase5b import ROSTERS
from arena.prompt import dynamic_context
from arena.replay import HEADERS, MatchplayBattleHeader, append_record, restore
from arena.rules_v13 import check_legacy_payload
from arena.tactics import forecast
from test_matchplay_v13 import gun, shooting
from test_warscroll_v11 import DiceEngine, fold, submit

FIXTURES = Path("tests/fixtures")
DEPLOYMENT = FIXTURES / "phase5e2a"
RANDOM_GOLD = FIXTURES / "matchplay-v13-random-split.jsonl"
BASE_GOLD = FIXTURES / "matchplay-v13-base.jsonl"


def header(path):
    return HEADERS[13].model_validate_json(path.read_text().splitlines()[0])


def command(state, cls, id, **arguments):
    return cls(id=id, side=decision_side(state), state_version=state.version, window_id=state.window_id, **arguments)


class RandomAttackTests(TestCase):
    def test_bounded_dice_keep_old_wire_and_exact_integer_masses(self):
        for form in ("D3", "D6", "10D6+20", "1D3+0", "3D6+12"):
            weapon = gun(attacks=form, damage=form).weapon
            self.assertEqual(Weapon.model_validate_json(weapon.model_dump_json()).attacks, form)
        for form in ("0D6", "11D6", "D4", "D3+21", "2d6", "D6-1", "D6+01", "2D6 D3", "7"):
            with self.subTest(form=form), self.assertRaises(ValueError):
                gun(attacks=form)
        self.assertEqual([round(weight*36) for value, weight in dice.parse("2D6+3").pmf],
                         [1, 2, 3, 4, 5, 6, 5, 4, 3, 2, 1])
        pmf = dict(dice.parse("3D6").pmf)
        self.assertAlmostEqual(pmf[3], 1/216)
        self.assertAlmostEqual(pmf[10], 27/216)
        self.assertAlmostEqual(sum(pmf.values()), 1)
        for old in (gun(damage=3), gun(damage="D3"), gun(damage="D6")):
            check_legacy_payload(old)
        for new in (gun(damage="2D6"), gun(damage="D6+1"), gun(attacks="D3")):
            with self.assertRaisesRegex(ValueError, "requires v13"):
                check_legacy_payload(new)

    def test_random_attack_pmf_is_exact_weighted_mixture_and_forecast_uses_lock(self):
        from dataclasses import replace

        a = unit("gunner", "red", (4., 8.), weapons=(gun(attacks="2D3", damage="2D6+2"),))
        b = unit("target", "blue", (10., 8.), health=40)
        state = shooting(a, b)
        batch, = attack_math.batches(state, a, b)
        actual = attack_math.attack_distribution(state, a, b)
        expected = [0.] * len(actual)
        for count, weight in dice.parse("2D3").pmf:
            for loss, chance in enumerate(attack_math.attack_distribution(state, a, b, (replace(batch, attacks=count),))):
                expected[loss] += chance * weight
        for first, second in zip(actual, expected, strict=True):
            self.assertAlmostEqual(first, second, places=13)
        e = DiceEngine(state, (1, 1))
        submit(e, BeginAttack, attacker_id=a.id)
        locked = attack_math.attack_distribution(e.state, a, b, (replace(batch, attacks=2),))
        self.assertAlmostEqual(forecast(e.state, a, b)["expected_damage"], sum(i*p for i, p in enumerate(locked)))

    def test_compound_damage_records_independent_dice_for_each_damage_instance(self):
        state = header(RANDOM_GOLD).initial
        e = DiceEngine(state, (1, 6, 2, 3))
        weapon = state.units[0].models[0].weapons[0].weapon
        self.assertEqual(e._roll_damage(weapon, 2), (14, (1, 6, 2, 3)))

    def test_lock_retry_reconnect_and_duplicate_do_not_reroll(self):
        original = header(RANDOM_GOLD)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.jsonl"
            with path.open("w") as stream:
                append_record(stream, original)
                e = Engine(original.initial, Random(361), partial(append_record, stream, revision=13))
                begin = command(e.state, BeginAttack, "begin", attacker_id="red-gunner")
                commit = e.submit(begin)
                before = e._rng.getstate()
                self.assertIs(e.submit(begin), commit)
                self.assertEqual(e._rng.getstate(), before)
                lock = e.state.attack_counts
                self.assertEqual(lock.counts[0].attacks, 13)
                self.assertEqual(restore(path), e.state)
                reopened = Engine(restore(path), Random(999), lambda _: None)
                for candidate in (command(e.state, EndPhase, "end"), command(e.state, BeginAttack, "roll-again", attacker_id="red-gunner"),
                                  command(e.state, DeclareAttack, "wrong", attacker_id="red-gunner", attack_id="forged", target_id="blue-left"),
                                  command(e.state, DeclareAttack, "short", attacker_id="red-gunner", attack_id=lock.attack_id,
                                          allocations=(AttackAllocation(model_id="red-gunner/1", weapon_slot_id=0,
                                                                        target_id="blue-left", attack_count=12),))):
                    with self.assertRaises(ValueError):
                        e.submit(candidate)
                    self.assertEqual(e._rng.getstate(), before)
                    self.assertEqual(e.state.attack_counts, lock)
                decision = choose_actions(reopened)
                self.assertTrue(all(isinstance(option.command, DeclareAttack) for option in decision.actions))
                self.assertTrue(any(option.command.allocations for option in decision.actions))
                self.assertEqual(dynamic_context(decision)["attack_counts"]["counts"][0]["attacks"], 13)
                player = TerminalPlayer(lambda _: 'attack {"attacker_id":"red-gunner","target_id":"blue-right"}')
                with redirect_stdout(StringIO()):
                    proposal = asyncio.run(player.choose(decision, ""))
                resume_rng = reopened._rng.getstate()
                reopened.submit(proposal.command)
                self.assertEqual(reopened._rng.getstate(), resume_rng)
                self.assertEqual(reopened.state.pending.allocations[0].attack_count, 13)
                self.assertIsNone(reopened.state.attack_counts)

    def test_fixed_attacks_stay_single_step_and_weapon_group_is_exclusive(self):
        fixed = gun(attacks=2).model_copy(update={"choice_group": "main"})
        variable = gun(attacks="D3").model_copy(update={"choice_group": "main"})
        a = unit("gunner", "red", (4., 8.), weapons=(fixed, variable))
        b = unit("target", "blue", (10., 8.))
        state = shooting(a, b)
        e = DiceEngine(state, (3,))
        decision = choose_actions(e)
        self.assertIsInstance(asyncio.run(ScriptPlayer().choose(decision, "")).command, DeclareAttack)
        self.assertTrue(any(isinstance(row.command, BeginAttack) for row in decision.actions))
        with self.assertRaisesRegex(ValueError, "exactly one"):
            submit(e, BeginAttack, attacker_id=a.id)
        slot = AttackSlot(model_id=a.models[0].model_id, weapon_slot_id=1)
        submit(e, BeginAttack, attacker_id=a.id, weapon_choices=(slot,))
        self.assertEqual([(row.key, row.attacks) for row in e.state.attack_counts.counts], [((slot.model_id, 1), 3)])

    def test_pile_in_precedes_melee_attack_counts_and_counts_apply_champion(self):
        club = gun(attacks="2D6").model_copy(update={"mode": "melee"})
        a = unit("fighter", "red", (7., 8.), weapons=(club,))
        a = a.model_copy(update={"models": (a.models[0].model_copy(update={"roles": ("Champion",)}),)})
        b = unit("target", "blue", (9., 8.))
        e = DiceEngine(shooting(a, b, phase="combat", fight_tier="open"), (1, 2))
        submit(e, BeginFight, unit_id=a.id)
        with self.assertRaisesRegex(ValueError, "positioned"):
            submit(e, BeginAttack, attacker_id=a.id)
        submit(e, PileIn)
        submit(e, BeginAttack, attacker_id=a.id)
        lock = e.state.attack_counts
        self.assertEqual((lock.attack_mode, lock.ability_source), ("melee", "fight"))
        self.assertEqual((lock.counts[0].rolls, lock.counts[0].modifier, lock.counts[0].attacks), ((1, 2), 1, 4))

    def test_covering_fire_random_is_atomic_and_uses_closest_target(self):
        a = unit("gunner", "blue", (4., 8.), weapons=(gun(attacks="2D6"),))
        b = unit("near", "red", (10., 8.))
        c = unit("far", "red", (13., 8.))
        e = DiceEngine(shooting(a, b, c, opponent_window=True), (1, 5))
        with self.assertRaisesRegex(ValueError, "closest"):
            submit(e, CoveringFire, unit_id=a.id, target_id=c.id)
        effects = submit(e, CoveringFire, unit_id=a.id, target_id=b.id)
        self.assertEqual([x.kind for x in effects], ["attack_counts_rolled", "command_spent", "attack_declared"])
        self.assertEqual(effects[0].counts[0].rolls, (1, 5))
        self.assertEqual(e.state.cp.blue, 3)
        self.assertIsNone(e.state.attack_counts)
        self.assertEqual(e.state.pending.ability_source, "covering_fire")
        self.assertEqual(e.state.pending.allocations[0].attack_count, 6)

    def test_tool_agent_can_commit_begin_and_split_from_local_menu(self):
        from unittest.mock import patch
        from arena.live import play_window
        from arena.tool_agent import ToolAgentPlayer

        e = Engine(header(RANDOM_GOLD).initial, Random(361), lambda _: None)
        player = ToolAgentPlayer("offline-test")
        def choose_last(payload):
            decision = choose_actions(e)
            index = next((i for i, row in enumerate(decision.actions, 1)
                          if isinstance(row.command, DeclareAttack) and row.command.allocations), 1)
            return {"choices": [{"message": {"content": json.dumps(
                {"action": "commit", "option": index, "commentary": "", "taunt": "", "turn_plan": ""})}}]}
        with patch.object(player, "_request", side_effect=choose_last) as request:
            first = asyncio.run(play_window(e, choose_actions(e), player))
            second = asyncio.run(play_window(e, choose_actions(e), player))
        self.assertIsInstance(first.command, BeginAttack)
        self.assertEqual(len(second.command.allocations), 2)
        self.assertEqual(request.call_count, 2)

    def test_old_revision_cannot_begin_or_fold_lock_and_new_defaults_omitted(self):
        h = header(RANDOM_GOLD)
        e = Engine(h.initial, Random(361), lambda _: None)
        old = header(BASE_GOLD).initial.model_copy(update={"rules_revision": 12, "phase": "shooting"})
        with self.assertRaisesRegex(ValueError, "requires v13"):
            Engine(old, Random(361), lambda _: None).submit(command(old, BeginAttack, "begin", attacker_id="none"))
        lock, = submit(e, BeginAttack, attacker_id="red-gunner")
        with self.assertRaisesRegex(ValueError, "requires v13"):
            fold(old, lock)
        old_legacy = HEADERS[12].model_validate_json(Path("output/phase5d/acceptance/replay.jsonl").read_text().splitlines()[0])
        out = StringIO()
        append_record(out, old_legacy)
        for name in ("attack_counts", "choice_group", "components"):
            self.assertNotIn(f'"{name}":', out.getvalue())

    def test_golden_v13_headers_and_finish_states(self):
        for path, digest, version in (
            (BASE_GOLD, "bcc34c8008604a37876154edea876fa8a43351e203fd45f57f2f1d216e7289f7", 521),
            (RANDOM_GOLD, "b2c66520dc94efa3ec083fd13064c95633390a216ac486fc398c8a5e0b023fd7", 11),
        ):
            self.assertEqual(season_v10.config_digest(header(path).initial), digest)
            self.assertEqual(restore(path).version, version)
        self.assertEqual(restore(BASE_GOLD).vp.red, 31)
        self.assertLess(restore(RANDOM_GOLD).get_unit("blue-right").health, 35)

    def test_end_turn_attack_queries_can_name_melee_explicitly(self):
        club = gun(attacks="2D6").model_copy(update={"mode": "melee"})
        a = unit("fighter", "red", (7., 8.), weapons=(club,))
        b = unit("target", "blue", (9., 8.))
        state = shooting(a, b, phase="end_turn")
        self.assertFalse(advanced_v9.attack_options(state, a))
        explicit = advanced_v9.attack_options(state, a, attack_mode="melee", ability_source="fixture")
        self.assertIn(b.id, explicit)
        self.assertGreater(1 - attack_math.attack_distribution(state, a, b, attack_mode="melee",
                                                               ability_source="fixture")[0], 0)


def raw_roster(path, transform):
    value = json.loads(path.read_bytes())
    transform(value["roster"], value["roster"]["forces"][0])
    return json.dumps(value).encode()


def characteristics(profile, **values):
    for item in profile["characteristics"]:
        if item["name"] in values:
            item["$text"] = values.pop(item["name"])
    profile["characteristics"].extend({"name": key, "$text": value} for key, value in values.items())


class ArmyImportTests(TestCase):
    def test_original_real_exports_match_380_and_no_unsupported_weapon_traits(self):
        for side, path, count in zip(("red", "blue"), ROSTERS, (9, 24), strict=True):
            imported = import_roster(path.read_bytes(), side, include_faction_terrain=True, rules_revision=13)
            self.assertEqual((imported.prepared.export.points, len(imported.prepared.models)), (380, count))
            self.assertFalse(any(" / " in detail for detail in imported.prepared.export.deferred))
        self.assertEqual(imported.faction_terrain[0].kind, "gnawhole")

    def test_ward_compound_dice_and_longstrike_mixed_base_are_imported(self):
        def modify(roster, force):
            node = force["forces"][0]["selections"][1]
            node["name"] = "Vanguard-Raptors with Longstrike Crossbows"
            node["costs"][0]["value"] = 200
            roster["costs"][0]["value"] = 490
            node["categories"].append({"name": "Ward (5+)"})
            node["categories"].append({"name": "Ward (4+) against mortal damage"})
            node["selections"] = node["selections"][:2]
            for index, group in enumerate(node["selections"]):
                group["name"] = "Raptor Champion" if not index else "Vanguard-Raptor"
                for weapon in group["selections"]:
                    weapon["number"] = group["number"] = 1 + index
                    for profile in weapon.get("profiles", ()):
                        characteristics(profile, Atk="3D6", Dmg="2D6+3")

        imported = import_roster(raw_roster(ROSTERS[0], modify), "red", rules_revision=13)
        champion, *others = [model for model in imported.prepared.models if model.unit_name.startswith("Vanguard-Raptors")]
        self.assertEqual((champion.base_variant, champion.base.length_mm, champion.base.width_mm), ("champion", 40, 40))
        self.assertEqual([(row.base.length_mm, row.base.width_mm) for row in others], [(60, 35), (60, 35)])
        profile = imported.profiles[champion.unit_id]
        self.assertEqual(profile.ward, 5)
        slots = profile.group_weapons[champion.group_id]
        self.assertEqual((slots[0].weapon.attacks, slots[0].weapon.damage), ("3D6", "2D6+3"))

    def test_plaguepack_has_five_fighters_and_three_base_variants(self):
        from copy import deepcopy

        def modify(roster, force):
            node = force["forces"][0]["selections"][1]
            node["name"] = "Plaguepack"
            node["costs"][0]["value"] = 130
            roster["costs"][0]["value"] = 360
            donor = node["selections"][-1]
            node["selections"] = []
            for index, (name, count) in enumerate((
                ("Plague Deacon", 1), ("Plague Censer Bearer", 1), ("Plague Monk", 3), ("Skritter", 1)
            )):
                group = deepcopy(donor)
                group.update(id=f"plague{index}", name=name, number=count)
                for weapon in group["selections"]:
                    weapon["number"] = count
                node["selections"].append(group)

        imported = import_roster(raw_roster(ROSTERS[1], modify), "blue", rules_revision=13)
        models = tuple(model for model in imported.prepared.models if model.unit_name == "Plaguepack")
        self.assertEqual([m.base.length_mm for m in models], [32., 28.5, 25., 25., 25.])

    def test_points_count_terrain_enhancement_and_auxiliaries_once(self):
        def modify(roster, force):
            regiment = force["forces"][0]
            regiment["name"] = "Auxiliary Units"
            node = regiment["selections"][0]
            node["selections"].append({"id": "upgrade", "name": "Test paid enhancement", "type": "upgrade",
                                       "costs": [{"typeId": "points", "value": 20}]})
            node["costs"][0]["value"] += 20
            roster["costs"][0]["value"] = 420
            force["selections"].append({"id": "portal", "name": "Stormreach Portal", "number": 1, "type": "unit",
                "categories": [{"name": name} for name in ("FACTION TERRAIN", "ORDER", "STORMCAST ETERNALS")],
                "costs": [{"typeId": "points", "value": 20}],
                "profiles": [{"typeName": "Unit", "characteristics": [
                    {"name": key, "$text": value} for key, value in
                    (("Move", "-"), ("Health", "8"), ("Save", "4+"), ("Control", "-"))]}]})

        imported = import_roster(raw_roster(ROSTERS[0], modify), "red", rules_revision=13, include_faction_terrain=True)
        self.assertEqual(imported.prepared.export.points, 480)
        self.assertEqual([x["points"] for x in imported.point_breakdown["auxiliaries"]], [0, 20, 40])
        self.assertEqual(imported.point_breakdown["enhancements"][0]["points"], 20)
        feature, = imported.faction_terrain
        self.assertEqual((feature.kind, feature.max_health), ("stormreach_portal", 8))
        with self.assertRaisesRegex(ValueError, "requires v13"):
            check_legacy_payload(feature)

    def test_warp_lightning_cannon_is_an_explicit_rules_blocker(self):
        def replace_unit(roster, force):
            node = force["forces"][0]["selections"][0]
            node["name"] = "Warp Lightning Cannon"

        with self.assertRaisesRegex(UnsupportedExport, "direct mortal damage and overload"):
            import_roster(raw_roster(ROSTERS[1], replace_unit), "blue", rules_revision=13)


class OfflineDeploymentTests(TestCase):
    def run_preflight(self, red, blue, board, **kwargs):
        from argparse import Namespace
        from arena.preflight import preflight

        board_path = DEPLOYMENT / f"{board}-board.json"
        layout = DEPLOYMENT / f"{board}-layout.json"
        return preflight(Namespace(red_roster=red, blue_roster=blue, battlepack="aqshy-2026-27",
                                   board=board_path, layout=layout, battleplan_id=board, deployment_first="red",
                                   **({"deployment": None, "write_deployment": None, "budget_seconds": 8.,
                                       "points_limit": 2000, "faction_terrain": None} | kwargs)))

    def test_real_dossier_161_combat_models_and_manual_verification(self):
        red, blue = (DEPLOYMENT / name for name in ("sce-1.json", "skv-1.json"))
        with TemporaryDirectory() as directory:
            placements = Path(directory) / "plan.json"
            auto = self.run_preflight(red, blue, "into_the_fire", write_deployment=placements)
            self.assertFalse(auto["ok"])
            self.assertEqual({row["status"] for row in auto["issues"]}, {"unsupported"})
            self.assertEqual([(row["models"], row["points"]) for row in auto["armies"].values()], [(49, 2000), (112, 2000)])
            self.assertEqual(auto["deployment"]["status"], "ok")
            self.assertEqual(len(auto["deployment"]["terrain_setup"]["placements"]), 2)
            self.assertEqual([row["side"] for row in auto["deployment"]["submission_order"]], ["red", "blue"] * 4)
            manual = self.run_preflight(red, blue, "into_the_fire", deployment=placements)
            self.assertEqual(manual["deployment"]["status"], "ok")
            poses = json.loads(placements.read_text())
            self.assertEqual(len(poses["placements"]), 161)
            poses["placements"][0]["position"] = [60., 44.]
            placements.write_text(json.dumps(poses))
            manual = self.run_preflight(red, blue, "into_the_fire", deployment=placements)
            self.assertIn("base leaves its deployment zone", manual["issues"][-1]["detail"])

    def test_split_zone_and_large_bases_and_timeout_distinction(self):
        blue = DEPLOYMENT / "skv-1.json"
        for name, map_id in (("sce-3.json", "into_the_fire"), ("sce-4.json", "whats_yours_is_ours")):
            with self.subTest(name=name, map=map_id):
                report = self.run_preflight(DEPLOYMENT / name, blue, map_id)
                self.assertEqual(report["deployment"]["status"], "ok")
        report = self.run_preflight(DEPLOYMENT / "sce-4.json", blue, "whats_yours_is_ours", budget_seconds=0)
        self.assertEqual(report["deployment"]["status"], "timeout")
        self.assertIn("timeout", {issue["status"] for issue in report["issues"]})

    def test_world_zones_use_separate_components_when_necessary(self):
        from shapely.geometry import MultiPolygon, box
        from arena.deployment_v13 import plan_armies, validate_armies
        from arena.model import Board
        from arena.roster import PreparedRoster, Roster, base_catalog, prepare_roster

        red = Roster.model_validate_json(json.dumps({
            "side": "red", "faction": "Stormcast Eternals", "source": "deployment geometry fixture",
            "units": [{"id": key, "name": name, "model_count": 1,
                       "groups": [{"id": "model", "count": 1, "weapons": []}]}
                      for key, name in (("k", "Krondys, Son of Dracothion"), ("z", "Karazai the Scarred"))]}))
        army: PreparedRoster = prepare_roster(red, base_catalog())
        board = Board.model_validate_json((DEPLOYMENT / "whats_yours_is_ours-board.json").read_bytes())
        area = MultiPolygon((box(0, 0, 7, 7), box(51, 0, 58, 7)))
        result = plan_armies(board, (army,), {"red": area})
        self.assertEqual(result.status, "ok")
        self.assertLess(result.deployment.placements[0].position[0], 7)
        self.assertGreater(result.deployment.placements[1].position[0], 51)
        self.assertEqual(len(validate_armies(board, (army,), {"red": area}, result.deployment)), 2)

    def test_match_loader_preserves_optional_initial_terrain_and_checks_manual_deployment(self):
        from arena.demo import load_battle
        from arena.formation import Deployment, Placement
        from arena.model import TerrainPlacement, TerrainSetup

        plan, board = season_v10.preset()
        tactics = season_v10.select_cards(plan.season, ("midline", "wings"), ("charge-and-claim", "defence"))
        setup = TerrainSetup(placements=(TerrainPlacement(profile_id="blue:5fo6mop", position=(4., 32.)),))
        kwargs = dict(red_roster=ROSTERS[0], blue_roster=ROSTERS[1], rules_revision=13, season_board=board, tactics=tactics)
        default = load_battle(plan, **kwargs)
        self.assertFalse(any(unit.terrain_profile for unit in default.units))
        automatic = load_battle(plan, terrain_setup=setup, **kwargs)
        self.assertEqual(sum(bool(unit.terrain_profile) for unit in automatic.units), 1)
        deployment = Deployment(placements=tuple(Placement(model_id=m.model_id, position=m.position,
                             angle_degrees=m.angle_degrees) for unit in automatic.units for m in unit.models))
        self.assertEqual(automatic, load_battle(plan, terrain_setup=setup, deployment=deployment, **kwargs))
