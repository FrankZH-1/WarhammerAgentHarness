import asyncio
from collections import Counter
from io import BytesIO
from math import hypot
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from PIL import Image
from pydantic import ValidationError
from shapely.geometry import Point, Polygon

from arena import attack_v8, season_v10
from arena.battle import movement, score
from arena.demo import load_battle
from arena.engine import Engine, apply_event
from arena.formation import Deployment, Placement
from arena.judge import compile_exports
from arena.live import choose_actions, run_match
from arena.model import (
    ActivateSnipers, AllocateObjective, BaseSize, BattleState, BattleTacticCompleted, BeginFight, Board,
    ChargeFinished, ChargeRolled, ChoosePriority, Contest, Counters, DeclareAttack,
    ManeuverStarted, ModelPosition, ModelWeapon, Objective, ObjectiveAssignment, PendingCharge, PileIn,
    RecordedEvent, ReserveArrival, ReserveSetUp, RollPriority, RoundStarted, TurnLedger, TurnStarted, Unit, Weapon,
)
from arena.phase5a import unit
from arena.phase5b import ROSTERS, verify_tts
from arena.prompt import MatchPrompt, dynamic_context
from arena.render import render_png
from arena.replay import SeasonBattleHeader, presentation_timeline, restore
from arena.squadplay import occupied_models, update_models
from arena.tactics import Tactics, control
from arena.tts.playback import board_payload


def fixture(key="cross-valley", units=(), **changes):
    plan, board = season_v10.preset(key)
    cards = season_v10.select_cards(plan.season, ("midline", "charge-and-claim"), ("wings", "defence"))
    fields = dict(board=board, battleplan=plan, rules_revision=10, tactics=cards, units=units)
    return BattleState(**(fields | changes))


def wide_base(blue_point):
    chariot = unit("chariot", "red", season_v10.rotate((blue_point,))[0])
    model = chariot.models[0].model_copy(update={
        "base": BaseSize(length_mm=120., width_mm=92.), "angle_degrees": 25.})
    return update_models(chariot, (model,))


def send(engine, command, side=None, **options):
    state = engine.state
    side = side or choose_actions(engine).side
    cmd = command(id=uuid4().hex, side=side, state_version=state.version, window_id=state.window_id, **options)
    return tuple(event.effect for event in engine.submit(cmd).events)


def fold(state, effect):
    return apply_event(state, RecordedEvent(seq=state.version + 1, effect=effect))


def engine_for(state, seed=12):
    return Engine(state, Random(seed), lambda _: None)


class PriorityTests(unittest.TestCase):
    def test_deployment_control_before_first_priority_no_dice_no_vp(self):
        actors = (unit("red", "red", (30., 10.)), unit("blue", "blue", (30., 34.)))
        engine = engine_for(fixture(units=actors))
        before = engine._rng.getstate()
        with self.assertRaisesRegex(ValueError, "initial objective"):
            send(engine, RollPriority, side="red")
        initialization = choose_actions(engine).actions[0].command
        result = engine.submit(initialization).events[0].effect
        self.assertTrue(result.initial)
        self.assertEqual([row.owner for row in result.objectives[:2]], ["red", "blue"])
        self.assertEqual(engine.state.vp, Counters())
        self.assertEqual(engine._rng.getstate(), before)
        events = send(engine, ChoosePriority, first_side="blue")
        self.assertEqual([event.kind for event in events],
                         ["priority_decided", "underdog_determined", "cp_changed", "cp_changed", "turn_started"])
        self.assertFalse(events[0].double_turn)
        self.assertIsNone(events[1].side)
        self.assertEqual(engine.state.cp, Counters(red=4, blue=4))
        self.assertEqual(engine.state.turn_ledger.starting_objectives, engine.state.objectives)

    def test_deployment_contest_uses_allocation_window_and_no_double_count(self):
        test = fixture(units=(unit("red", "red", (12., 22.), extra=((13., 22.),)), unit("blue", "blue", (52., 38.))))
        points = (Objective(id="a", center=(12., 22.), marker_diameter_mm=40., contest_range_inches=3.),
                  Objective(id="b", center=(14., 22.), marker_diameter_mm=40., contest_range_inches=3.))
        state = test.model_copy(update={"board": test.board.model_copy(update={"objectives": points})})
        engine = engine_for(state)
        self.assertEqual(len(choose_actions(engine).actions), 2)
        send(engine, AllocateObjective, assignment=ObjectiveAssignment(unit_id="red", objective_id="b"))
        event = engine.submit(choose_actions(engine).actions[0].command).events[0].effect
        self.assertEqual(tuple(row.owner for row in event.objectives), (None, "red"))
        self.assertFalse(engine.state.assignments)

    def test_roll_only_tie_goes_to_previous_first(self):
        class Tied(Random):
            def randint(self, a, b):
                return 3
        state = fixture(battle_round=2, turn=2, round_first="blue", initial_control_resolved=True, vp=Counters(red=13), cp=Counters())
        engine = Engine(state, Tied(1), lambda _: None)
        result = send(engine, RollPriority, side="red")
        self.assertEqual([item.kind for item in result], ["priority_rolled"])
        self.assertEqual(engine.state.priority_winner, "blue")
        self.assertEqual(engine.state.cp, Counters())

    def test_seize_threshold_forced_and_persistent_reversal(self):
        for gap, reason in ((10, "voluntary_seize"), (11, "none")):
            state = fixture(battle_round=2, turn=2, round_first="red", priority_winner="blue",
                            initial_control_resolved=True, vp=Counters(red=gap))
            engine = engine_for(state)
            decision, underdog, *_ = send(engine, ChoosePriority, first_side="blue")
            self.assertTrue(decision.double_turn)
            self.assertEqual(decision.reason, reason)
            self.assertEqual(underdog.side, "red" if gap == 10 else "blue")
            self.assertEqual(engine.state.cp, Counters(red=5, blue=4) if gap == 10 else Counters(red=4, blue=5))

        state = fixture(battle_round=2, turn=2, round_first="red", priority_winner="red",
                        initial_control_resolved=True, vp=Counters(red=8))
        forced = send(engine_for(state), ChoosePriority, first_side="blue")
        self.assertEqual((forced[0].reason, forced[1].side, forced[1].override_side), ("forced", "blue", None))

        engine = engine_for(state.model_copy(update={"priority_winner": "blue"}))
        send(engine, ChoosePriority, first_side="blue")
        next_round = fold(engine.state, RoundStarted(number=3)).model_copy(update={
            "turn": 4, "priority_winner": "blue", "vp": Counters(red=20, blue=14)})
        held = send(engine_for(next_round), ChoosePriority, first_side="blue")[1]
        self.assertEqual((held.side, held.override_side, held.override_triggered), ("red", "red", False))
        swapped = next_round.model_copy(update={"priority_winner": "red", "vp": Counters(red=21, blue=21)})
        result = send(engine_for(swapped), ChoosePriority, first_side="red")
        self.assertEqual((result[0].reason, result[1].side), ("voluntary_seize", "blue"))

    def test_seize_blocks_only_first_turn_tactics(self):
        # A deploy-policy double turn granted by the opponent still permits battle tactics.
        specs = (("voluntary_seize", 3, False), ("forced", 3, True), ("voluntary_seize", 4, True))
        for reason, turn, expected in specs:
            data = ScoringTests.scoring_state().model_copy(update={"turn": turn, "phase": "score"})
            picked, _ = season_v10.priority(data.model_copy(update={
                "round_first": "blue", "battle_round": 2, "vp": Counters()}),
                ChoosePriority(id="p", side="red", state_version=0, window_id="p", first_side="red"))
            data = data.model_copy(update={"priority_decision": picked.model_copy(update={"reason": reason})})
            self.assertEqual(any(isinstance(event, BattleTacticCompleted) for event in season_v10.end_scoring(data)), expected)


class GeometryTests(unittest.TestCase):
    def test_physical_marker_boundary_and_elevation_and_legacy_radius(self):
        point = fixture().board.objectives[0]
        x, y = point.center
        def units(offset):
            return Unit(id="r", side="red", position=(x + offset, y), radius=.5, elevation=8.,
                        move=5, weapon=None, max_health=4, save=4, control=1)
        limit = 3 + 40 / 50.8 + .5
        self.assertTrue(season_v10.objective_reach(fixture(), units(limit)))
        self.assertFalse(season_v10.objective_reach(fixture(), units(limit + .001)))
        legacy = fixture(units=(units(3),)).model_copy(update={"rules_revision": 9, "board": Board(
            width=60., height=44., objectives=(Objective(id="legacy", center=point.center, radius=3.),))})
        self.assertIsNone(score(legacy).objectives[0].owner)
        self.assertAlmostEqual(board_payload(fixture().board)["objectives"][0]["radius"], 3 + 40 / 50.8)

    def test_crossing_oval_is_within_but_not_wholly_within(self):
        knight = unit("knight", "red", (30., 15.4))
        oval = knight.models[0].model_copy(update={"base": BaseSize(length_mm=120., width_mm=92.), "angle_degrees": 75.})
        knight = update_models(knight, (oval,))
        state = fixture()
        zones = season_v10.polygons(state.battleplan.season, state.board)
        self.assertTrue(season_v10.unit_in(knight, zones["red"]))
        self.assertFalse(season_v10.unit_in(knight, zones["red"], wholly=True))
        self.assertFalse(season_v10.unit_in(knight, zones["neutral"], wholly=True))
        self.assertTrue(season_v10.unit_in(knight, zones["neutral"]))

    def test_equal_control_keeps_owner_and_offboard_units_do_not_contest(self):
        state = fixture(units=(unit("r", "red", (29., 10.)), unit("b", "blue", (32., 10.)),
                               unit("reserve", "red", (30., 10.), location="reserve", reserve_arrival=ReserveArrival())),
                        objectives=(Contest(objective_id="O1", owner="blue", control=Counters()),))
        row = season_v10.contests(state)[0]
        self.assertEqual((row.owner, row.control), ("blue", Counters(red=1, blue=1)))

    def test_map_symmetry_marker_clearance_and_imported_20_model_passage(self):
        for key in season_v10.MAP_IDS:
            with self.subTest(key=key):
                plan, board = season_v10.preset(key)
                self.assertEqual(len(board.terrain), 8)
                self.assertEqual(set(point.center for point in board.objectives), set(season_v10.rotate(
                    tuple(point.center for point in board.objectives))))
                for zones in (plan.season.territories, plan.season.deployment_zones, board.terrain, board.obstacles):
                    for left, right in zip(zones[::2], zones[1::2], strict=True):
                        self.assertAlmostEqual(Polygon(season_v10.rotate(left.vertices))
                                               .symmetric_difference(Polygon(right.vertices)).area, 0., places=8)
                for point in board.objectives:
                    self.assertTrue(all(Polygon(region.vertices).distance(Point(point.center)) > 40 / 50.8
                                        for region in (*board.terrain, *board.obstacles)))
                tactics = season_v10.select_cards(plan.season, season_v10.CARD_IDS[:2], season_v10.CARD_IDS[2:])
                state = load_battle(plan, red_roster=ROSTERS[0], blue_roster=ROSTERS[1], rules_revision=10,
                                    season_board=board, tactics=tactics)
                rat = next(row for row in state.units if len(row.models) == 20)
                cavalry = next(row for row in state.units if row.name == "Stormstrike Palladors")
                center = (30., 22.)
                for actor in (rat, cavalry):
                    dx, dy = center[0] - actor.position[0], center[1] - actor.position[1]
                    distance = min(actor.move, 3.)
                    dest = (actor.position[0] + dx * distance / hypot(dx, dy),
                            actor.position[1] + dy * distance / hypot(dx, dy))
                    event = movement(state, actor, dest, (), actor.move, 3.)
                    self.assertEqual(len(event.model_positions), len(actor.models))
                deploy = season_v10.deployment_area(plan.season, "red")
                platform = unit("chariot", "red", (deploy.centroid.x, deploy.centroid.y))
                model = platform.models[0].model_copy(update={"base": BaseSize(length_mm=120., width_mm=92.)})
                platform = update_models(platform, (model,))
                season_v10.validate_initial(fixture(key, (platform,)))
                self.assertTrue(deploy.covers(occupied_models(platform)[0][3]))

    def test_large_formations_can_cross_the_deployment_lines(self):
        lanes = {
            "cross-valley": ((10., 33.5), (10., 28.5)),
            "twin-bastions": ((44., 22.), (39., 22.)),
            "diagonal-breakthrough": ((45., 30.), (40., 30.)),
        }
        for key, (initial, destination) in lanes.items():
            plan, board = season_v10.preset(key)
            tactics = season_v10.select_cards(plan.season, season_v10.CARD_IDS[:2], season_v10.CARD_IDS[2:])
            state = load_battle(plan, red_roster=ROSTERS[0], blue_roster=ROSTERS[1], rules_revision=10,
                                season_board=board, tactics=tactics)
            rats = next(row for row in state.units if len(row.models) == 20)
            dx, dy = initial[0] - rats.position[0], initial[1] - rats.position[1]
            rats = update_models(rats, tuple(model.model_copy(update={
                "position": (model.position[0] + dx, model.position[1] + dy), "elevation": 0.})
                for model in rats.models))
            for actor, dest in ((rats, destination), (wide_base(initial), season_v10.rotate((destination,))[0])):
                with self.subTest(map=key, models=len(actor.models)):
                    isolated = state.model_copy(update={"units": (actor,)})
                    season_v10.validate_initial(isolated)
                    event = movement(isolated, actor, dest, (), actor.move, 3., formation="keep")
                    moved = fold(isolated, event).get_unit(actor.id)
                    deploy = season_v10.deployment_area(plan.season, actor.side)
                    self.assertTrue(any(not deploy.covers(row[3]) for row in occupied_models(moved)))
                    self.assertEqual(len(moved.living_models), len(actor.living_models))

    def test_manual_deployment_uses_whole_base_not_center(self):
        plan, board = season_v10.preset()
        tactics = season_v10.select_cards(plan.season, season_v10.CARD_IDS[:2], season_v10.CARD_IDS[2:])
        args = dict(red_roster=ROSTERS[0], blue_roster=ROSTERS[1], rules_revision=10, season_board=board, tactics=tactics)
        state = load_battle(plan, **args)
        placements = tuple(Placement(model_id=model.model_id, position=model.position, angle_degrees=model.angle_degrees)
                           for unit in state.units for model in unit.models)
        self.assertEqual(load_battle(plan, deployment=Deployment(placements=placements), **args).units, state.units)
        overhang = placements[0].model_copy(update={"position": (55., 12.99)})
        with self.assertRaisesRegex(ValueError, "deployment zone"):
            load_battle(plan, deployment=Deployment(placements=(overhang, *placements[1:])), **args)


class ScoringTests(unittest.TestCase):
    @staticmethod
    def scoring_state():
        actors = tuple(unit(key, "red", point) for key, point in (
            ("home", (30., 10.)), ("away", (30., 34.)), ("left", (12., 21.)), ("right", (48., 23.)),
            ("west", (3., 41.)), ("east", (57., 41.))))
        original = (Contest(objective_id="O1", owner="red", control=Counters()),
                    Contest(objective_id="O2", owner="blue", control=Counters()),
                    Contest(objective_id="O3", owner="red", control=Counters()))
        battle = fixture(units=actors, turn=1, objectives=original)
        return battle.model_copy(update={"turn_ledger": TurnLedger(
            starting_objectives=original, starting_cards=battle.tactics, charged_units=("away",),
            melee_kills=(season_v10.MeleeKill(attacker_id="away", target_id="dead"),))})

    def test_all_12_tiers_each_has_positive_and_negative_evidence(self):
        for key in season_v10.CARD_IDS:
            for tier in range(3):
                with self.subTest(card=key, tier=tier):
                    state = self.scoring_state()
                    ready = season_v10.Evaluation(state, "red", season_v10.contests(state))
                    self.assertTrue(ready.complete(key, tier))
                    reduced = state.model_copy(update={"units": (), "turn_ledger": TurnLedger()})
                    self.assertFalse(season_v10.Evaluation(reduced, "red", season_v10.contests(reduced)).complete(key, tier))

    def test_both_cards_score_once_and_all_three_tiers_fold(self):
        for pair in (("midline", "charge-and-claim"), ("wings", "defence")):
            state = self.scoring_state()
            cards = season_v10.select_cards(state.battleplan.season, pair, pair)
            state = state.model_copy(update={"tactics": cards, "turn_ledger": state.turn_ledger.model_copy(
                update={"starting_cards": cards})})
            for tier in season_v10.STAGES:
                events = season_v10.end_scoring(state)
                self.assertEqual([e.stage for e in events[2:]], [tier, tier])
                for event in events:
                    state = fold(state, event)
                # Simulate a following turn with a fresh ledger and the prescribed opening control.
                state = state.model_copy(update={"turn_ledger": state.turn_ledger.model_copy(update={"starting_cards": state.tactics})})
            self.assertEqual(state.tactic_vp.red, 30)
            self.assertEqual(state.tactic_vp.blue, 0)
            self.assertEqual(season_v10.end_scoring(state)[2:], ())

    def test_upstart_area_setup_denial_and_underdog_new_neutral_credit(self):
        state = self.scoring_state()
        ledger = state.turn_ledger.model_copy(update={"setup_units": ("left", "right", "east")})
        evaluation = season_v10.Evaluation(state.model_copy(update={"turn_ledger": ledger}), "red", season_v10.contests(state))
        self.assertEqual([evaluation.complete("wings", tier) for tier in range(3)], [False] * 3)
        diag = fixture("diagonal-breakthrough", (unit("a", "red", (18., 26.)), unit("b", "red", (17., 12.))),
                       round_underdog="red", turn_ledger=TurnLedger(starting_objectives=(
                           Contest(objective_id="O3", owner="blue", control=Counters()),)))
        primary = season_v10.end_scoring(diag)[1]
        self.assertEqual(primary.vp, 6)
        self.assertIn("underdog_capture_neutral", primary.conditions)

    def test_actual_melee_attack_attribution_through_damage_pool(self):
        sword = ModelWeapon(mode="melee", name="Sword", weapon=Weapon(range=3, attacks=12, hit=2, wound=2, damage=2))
        state = fixture(units=(unit("a", "red", (30., 24.), weapons=(sword,)), unit("b", "blue", (31., 24.), health=1)),
                        turn=1, phase="combat", fight_tier="open", combat_side="red", turn_ledger=TurnLedger())
        engine = engine_for(state)
        send(engine, BeginFight, unit_id="a")
        send(engine, PileIn)
        send(engine, DeclareAttack, attacker_id="a", target_id="b")
        for _ in range(3):
            choice = choose_actions(engine).actions[-1]
            engine.submit(choice.command)
        kills = engine.state.turn_ledger.melee_kills
        self.assertEqual([(row.attacker_id, row.target_id) for row in kills], [("a", "b")])
        self.assertFalse(engine.state.get_unit("b").health)

    def test_ledger_tracks_move_use_even_when_roll_is_declined_and_separates_setup(self):
        reserve = unit("reserve", "blue", (0., 0.), location="reserve", reserve_arrival=ReserveArrival())
        state = fixture(units=(reserve,), turn_ledger=TurnLedger(), turn=1)
        state = fold(state, ManeuverStarted(unit_id="run", maneuver="run", roll=4))
        state = fold(state, ChargeRolled(charge=PendingCharge(unit_id="charge", rolls=(2, 3))))
        state = fold(state, ChargeFinished(unit_id="charge", succeeded=False))
        state = fold(state, ReserveSetUp(unit_id=reserve.id, positions=(ModelPosition(
            model_id=reserve.models[0].model_id, position=(45., 36.)),)))
        self.assertEqual(state.turn_ledger.move_units, ("run", "charge"))
        self.assertEqual(state.turn_ledger.setup_units, ("reserve",))
        self.assertEqual(state.turn_ledger.charged_units, ())
        self.assertEqual(fold(state, TurnStarted(side="blue")).turn_ledger.move_units, ())


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.pack = asyncio.run(compile_exports(*ROSTERS, version="unit-test"))

    def test_compiler_does_not_duplicate_builtin_command_models(self):
        self.assertEqual(len(self.pack.season_abilities), 2)
        self.assertEqual(Counter(line.split(": ")[1].split(" [")[0] for line in self.pack.native_rules),
                         {"Champion": 4, "Standard Bearer": 2})
        self.assertEqual(len(self.pack.entries), 5)
        self.assertEqual(len(self.pack.unresolved), 13)
        self.assertTrue(all("Champion" not in row and "Standard Bearer" not in row for row in self.pack.unresolved))
        stalwart = next(row for row in self.pack.season_abilities if row.id == season_v10.STALWART)
        row = unit(stalwart.owner_id, "red", (30., 10.))
        model = row.models[0].model_copy(update={"roles": ("Standard Bearer",)})
        row = update_models(row, (model,))
        state = fixture(units=(row,), ability_pack=self.pack)
        self.assertEqual(season_v10.contests(state)[0].control.red, 5)
        away = update_models(row, (model.model_copy(update={"position": (30., 22.)}),))
        self.assertEqual(season_v10.contests(state.model_copy(update={"units": (away,)}))[3].control.red, 2)
        dead = update_models(row, (model.model_copy(update={"damage_taken": model.max_health}),))
        self.assertEqual(season_v10.contests(state.model_copy(update={"units": (dead,)}))[0].control.red, 0)

    def test_snipers_range_is_shared_in_attack_menu_and_tool_and_expires(self):
        ability = next(row for row in self.pack.season_abilities if row.id == season_v10.SNIPERS)
        gun = ModelWeapon(name="Warplock Jezzail", mode="ranged",
                          weapon=Weapon(range=12, attacks=2, hit=2, wound=2, damage=1))
        sniper = unit(ability.owner_id, "blue", (35., 34.), weapons=(gun,))
        enemy = unit("red", "red", (51., 34.))
        state = fixture(units=(sniper, enemy), turn=2, active_side="blue", phase="shooting",
                        ability_pack=self.pack, turn_ledger=TurnLedger())
        for field in ("move_units", "setup_units"):
            denied = state.model_copy(update={"turn_ledger": TurnLedger(**{field: (sniper.id,)})})
            self.assertFalse(season_v10.snipers_available(denied, sniper))
        self.assertFalse(attack_v8.attack_profiles(state, sniper, enemy, attack_v8.AttackGeometry(state)))
        engine = engine_for(state)
        send(engine, ActivateSnipers, unit_id=sniper.id)
        menu = choose_actions(engine)
        self.assertTrue(any(row.command.kind == "declare_attack" for row in menu.actions))
        self.assertFalse(any(row.command.kind == "activate_snipers" for row in menu.actions))
        rng = engine._rng.getstate()
        report = Tactics(menu).simulate_combat(sniper.id, enemy.id, mode="ranged")
        self.assertGreater(report["expected_damage"], 0.)
        self.assertEqual(engine._rng.getstate(), rng)
        spent = fold(engine.state, TurnStarted(side="red")).model_copy(update={"phase": "shooting"})
        self.assertFalse(attack_v8.attack_profiles(spent, sniper, enemy, attack_v8.AttackGeometry(spent)))

    def test_render_and_prompt_and_projected_ownership(self):
        state = ScoringTests.scoring_state()
        projected = control(state)
        self.assertEqual((projected["O2"]["confirmed_owner"], projected["O2"]["projected_owner"]), ("blue", "red"))
        phases = state.model_copy(update={"phase": "score", "version": 2})
        decision = choose_actions(engine_for(phases))
        data = dynamic_context(decision)
        self.assertEqual(data["objectives"]["O2"], "blue")
        self.assertEqual(data["season"]["projected_objective_owners"]["O2"], "red")
        self.assertIn("missing", data["season"]["tactics"]["red"][0])
        left = MatchPrompt.build(state, {}).system
        self.assertIn("中线推进", left)
        self.assertEqual(left, MatchPrompt.build(phases, {}).system)
        self.assertEqual(Image.open(BytesIO(render_png(state))).size, (1024, 768))

    def test_v10_header_hash_rejects_tampering(self):
        state = fixture()
        digest = season_v10.config_digest(state)
        header = SeasonBattleHeader(initial=state, config_sha256=digest)
        self.assertEqual(SeasonBattleHeader.model_validate_json(header.model_dump_json()), header)
        with self.assertRaisesRegex(ValidationError, "hash"):
            SeasonBattleHeader(initial=state, config_sha256="invalid")

    def test_tcp_protocol_2_initial_and_final_ownership_and_reconnect(self):
        class Pass:
            async def choose(self, decision, feedback):
                from arena.live import Proposal
                if feedback:
                    raise AssertionError(feedback)
                return Proposal(decision.actions[-1].command)
        initial = fixture(units=(unit("red", "red", (30., 10.)), unit("blue", "blue", (30., 34.))))
        initial = initial.model_copy(update={"battleplan": initial.battleplan.model_copy(update={"rounds": 1})})
        with TemporaryDirectory() as temp:
            path = Path(temp) / "replay.jsonl"
            final, _ = asyncio.run(run_match(path, {"red": Pass(), "blue": Pass()}, 12, initial=initial))
            self.assertEqual(restore(path), final)
            report = asyncio.run(verify_tts(tuple(presentation_timeline(path))))
            self.assertEqual(report["protocol"], 2)
            self.assertTrue(report["reconnected"] and report["duplicate"])
