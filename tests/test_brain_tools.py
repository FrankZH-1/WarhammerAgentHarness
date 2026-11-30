"""H2 offline tactical, proposal and championship counterexamples."""
import json
from math import ceil
from pathlib import Path
import platform
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import unittest
from unittest.mock import patch

from arena import season_v10
from arena.brain import probe, session, tools
from arena.engine import Engine
from arena.live import choose_actions
from arena.model import (Counters, DeploymentZone, ModelWeapon, Territory, Weapon)
from arena.phase5a import unit as training_unit
from arena.replay import MatchplayBattleHeader, restore
from arena.rules_v13 import CHARGE_DAMAGE
from test_brain_session import response, subprocess_response


SWORD = ModelWeapon(name="Lance", mode="melee", traits=(CHARGE_DAMAGE,),
                    weapon=Weapon(range=3., attacks=4, hit=2, wound=2, damage=1))
HAMMER = ModelWeapon(name="Hammer", mode="melee", weapon=Weapon(range=3., attacks=5, hit=2, wound=2, damage=3))
GUN = ModelWeapon(name="Gun", mode="ranged", weapon=Weapon(range=10., attacks=5, hit=2, wound=2, damage=2))


def unit(key, side, position, health=12, *, weapons=(), extra=(), **fields):
    return training_unit(key, side, position, health, weapons=weapons, extra=extra, melee=None, **fields)


def championship(*, crowded=False):
    plan, _ = season_v10.preset()
    board = probe._board()
    rectangle = season_v10.rectangle
    red = rectangle(0., 0., 20., 44.)
    blue = rectangle(20.15, 0., 39.85, 44.)
    season = plan.season.model_copy(update={
        "territories": (Territory(side="red", vertices=red), Territory(side="blue", vertices=blue)),
        "deployment_zones": (DeploymentZone(side="red", vertices=red), DeploymentZone(side="blue", vertices=blue)),
    })
    plan = plan.model_copy(update={"season": season})
    cards = season_v10.select_cards(season, ("midline", "charge-and-claim"), ("wings", "defence"))
    units = (
        unit("r-lance", "red", (14., 24.), weapons=(SWORD,)),
        unit("r-main", "red", (14. if crowded else 12., 10.), health=24),
        unit("r-screen", "red", (16., 15.), health=1),
        unit("r-other", "red", (17., 5.), health=2),
        unit("b-archers", "blue", (22., 24.), health=24, weapons=(GUN,)),
        unit("b-hammer", "blue", (22., 10.), health=24, weapons=(HAMMER,)),
    )
    return probe._state(*units, battleplan=plan, board=board, tactics=cards, cp=Counters(red=2, blue=2))


def snapshot(state, *, rosters=None, proposals=None):
    engine = Engine(state, Random(1), lambda event: None)
    return session.SessionSnapshot("h2-test", state, choose_actions(engine), proposals or {}, rosters or {})


def local(state, name, *, proposals=None, **args):
    return session.TOOLS[name](snapshot(state, proposals=proposals), args)


def store_fixture(root, state, replay_bytes=None):
    with session.session_lock(root, initializing=True):
        if replay_bytes is None:
            header = MatchplayBattleHeader(initial=state, config_sha256=season_v10.config_digest(state))
            replay_bytes = session._record(header)
        data = replay_bytes
        rng = Random(12)
        (root / session.JOURNAL).write_bytes(data)
        last_record = data.splitlines(keepends=True)[-1]
        session._write(root / session.CURSOR, session._checkpoint(rng, session._digest(data), len(data),
                                                                 state.version, last_record))
        for side, name in session.ROSTERS.items():
            (root / name).write_bytes(probe.rosters()[side])
        session._write(root / session.METADATA, dict(
            session_id="h2-test", rules_revision=13, battlepack=None, battleplan_id=state.battleplan.id,
            seat="red", opponent_kind="manual", auto_advance_default=False, auto_micro=False,
            choose_casualties=False, roster_paths=session.ROSTERS, ability_pack_path=None,
            window_id=state.window_id, state_version=state.version, status="awaiting_action"))
        session._write(root / session.PROPOSALS, {"requests": {}})
        session._publish(session._load(root))


SCREEN = {"screen_unit_id": "r-screen", "block_enemy_id": "b-hammer", "protect_unit_id": "r-main"}
HARD_LIMITS_MS = {"intel_brief": 50, "evaluate_strike": 120, "design_screen": 350,
                  "design_hold_or_stage": 350, "simulate_double_turn_risk": 180, "evaluate_micro_and_cp": 180}


class ChampionshipTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.state = championship()

    def cli(self, name, args, *, subprocess=False):
        status, result = (subprocess_response if subprocess else response)(
            "tool", self.root, name, "--args", json.dumps(args))
        self.assertEqual(status, 0, result)
        for secret in ('"seed"', '"rng_state"', session.CURSOR, session.WAL, str(self.root), '"rolls"'):
            self.assertNotIn(secret, json.dumps(result))
        return result

    def test_seven_inch_charge_activation_and_ranged_exposure(self):
        result = local(self.state, "evaluate_strike", unit_id="r-lance", target_id="b-archers",
                       mode="melee", after_move=False).public
        self.assertEqual(7, result["minimum_roll"], result)
        self.assertEqual(7, result["witnessed_minimum_roll"], result)
        self.assertAlmostEqual(21 / 36, result["probability_upper_bound"])
        self.assertAlmostEqual(1 - (15 / 36) ** 2, result["with_reroll_probability_upper_bound"])
        self.assertAlmostEqual(21 / 36, result["witnessed_route_probability"])
        self.assertGreater(result["failed_charge_exposure"]["shooting_next_enemy_turn"], 4.)
        self.assertEqual(0., result["succeeded_charge_exposure"]["shooting_next_enemy_turn"])
        self.assertGreater(result["succeeded_charge_damage"], result["same_landing_damage_without_charge_traits"])
        self.assertEqual(0., result["failed_charge_damage"])
        self.assertAlmostEqual(result["succeeded_charge_damage"] * 21 / 36, result["expected_damage"])

    def test_strike_after_move_uses_the_committed_scope_once(self):
        store_fixture(self.root, self.state)
        snap = session.read_snapshot(self.root)
        command = snap.decision.move("r-lance", 15., 24.)
        key = session.save_proposal(self.root, snap, command)
        raw = {"unit_id": "r-lance", "target_id": "b-archers", "mode": "melee"}
        envelope = self.cli("evaluate_strike", raw)["result"]
        witnessed = self.cli("evaluate_strike", {**raw, "move_proposal_id": key})["result"]
        self.assertTrue(envelope["estimated_after_move"])
        self.assertLess(envelope["minimum_roll"], witnessed["minimum_roll"])
        self.assertTrue(witnessed["move_witnessed"])
        self.assertEqual(witnessed["assumed_ordinary_move_inches"], 0.)
        self.assertEqual(witnessed["witnessed_route_source"], "move_proposal")
        self.assertEqual(witnessed["witnessed_minimum_roll"], 6)

    def test_screen_blocks_damage_and_lands_by_real_cli(self):
        store_fixture(self.root, self.state)
        before = (self.root / session.JOURNAL).read_bytes(), (self.root / session.CURSOR).read_bytes()
        made = self.cli("design_screen", SCREEN, subprocess=True)
        screen = made["result"]
        key = screen["proposal_id"]
        self.assertEqual(made["proposal_ids"], [key])
        self.assertTrue(screen["feasible"], screen)
        self.assertGreater(screen["achieved_enemy_gap"], 3.)
        self.assertGreaterEqual(screen["achieved_back_gap"], 4.)
        self.assertTrue(screen["anti_pile_in_safe"])
        comparison = self.cli("simulate_double_turn_risk", {"draft_proposal_ids": [key], "cp_reserve": 1})["result"]
        self.assertTrue(comparison["true_double_turn"])
        self.assertTrue(comparison["comparison_complete"], comparison)
        self.assertEqual([], comparison["conflicts"])
        self.assertLess(comparison["draft"]["expected_damage"], comparison["baseline"]["expected_damage"], comparison)
        self.assertGreater(comparison["baseline"]["all_out_defence"]["expected_damage_prevented"], 0)
        self.assertEqual(before, ((self.root / session.JOURNAL).read_bytes(), (self.root / session.CURSOR).read_bytes()))
        status, result = subprocess_response("commit", self.root, "--window-id", made["window_id"],
                                             "--proposal-id", key, "--no-auto-advance")
        self.assertEqual(status, 0, result)
        final = restore(self.root / session.JOURNAL)
        self.assertEqual(tuple(screen["landing"]), final.get_unit("r-screen").position)
        self.assertEqual(final.version, result["state_version"])
        _, stale = response("tool", self.root, "simulate_double_turn_risk", "--args",
                            json.dumps({"draft_proposal_ids": [key]}))
        self.assertEqual("invalid_proposal", stale["reason"])

    def test_individually_legal_landing_collision_returns_no_risk_score(self):
        store_fixture(self.root, self.state)
        snap = session.read_snapshot(self.root)
        point = (17., 10.)
        commands = tuple(snap.decision.move(key, *point) for key in ("r-screen", "r-other"))
        ids = session.save_proposals(self.root, snap, commands)
        result = self.cli("simulate_double_turn_risk", {"draft_proposal_ids": ids})["result"]
        self.assertNotIn("draft", result)
        self.assertNotIn("baseline", result)
        self.assertEqual(len(result["conflicts"]), 1)
        conflict = result["conflicts"][0]
        self.assertEqual(ids, tuple(conflict["proposal_ids"]))
        self.assertEqual(["r-screen", "r-other"], conflict["unit_ids"])
        self.assertEqual(["r-screen/1", "r-other/1"], conflict["model_ids"])
        self.assertEqual(conflict["min_planar_gap_inches"], 0.)
        self.assertGreater(conflict["overlap_area"], .7)

    def test_crowded_corridor_returns_legal_degradation(self):
        state = championship(crowded=True)
        made = local(state, "design_screen", **SCREEN)
        self.assertFalse(made.public["feasible"], made.public)
        self.assertEqual("corridor_infeasible", made.public["reason"])
        self.assertTrue(made.proposals)
        tools.movement(state, made.proposals[0])

    def test_intel_hold_and_argument_validation_through_cli(self):
        store_fixture(self.root, self.state)
        intel = self.cli("intel_brief", {"side": "blue"})["result"]
        self.assertEqual({"red", "blue"}, {row["side"] for row in intel["units"]})
        self.assertEqual("blue", intel["units"][0]["side"])
        self.assertEqual(40., intel["objectives"][0]["marker_diameter_mm"])
        made = self.cli("design_hold_or_stage", {"unit_id": "r-screen", "objective_id": "center", "deny_9_inch": True})
        rows = made["result"]["landings"]
        self.assertTrue(rows)
        self.assertLessEqual(len(rows), 3)
        self.assertEqual([row["proposal_id"] for row in rows], made["proposal_ids"])
        self.assertGreater(rows[0]["deny_9_inch"]["planar_area_sq_inches"], 0)
        self.assertIn("center", rows[0]["objective_oc_delta"])
        for args, reason in (
            ({"unit_id": "r-screen", "objective_id": "center", "behind_ally_id": "r-main"}, "invalid_tool_arguments"),
            ({"unit_id": "r-screen", "objective_id": "missing"}, "invalid_objective"),
            ({"unit_id": "b-hammer", "objective_id": "center"}, "invalid_unit"),
        ):
            _, rejected = response("tool", self.root, "design_hold_or_stage", "--args", json.dumps(args))
            self.assertEqual(reason, rejected["reason"])

    def test_twist_removed_objective_is_absent_from_intel_and_hold(self):
        state = self.state.model_copy(update={"removed_objective_ids": ("center",)})
        self.assertEqual([], local(state, "intel_brief").public["objectives"])
        with self.assertRaisesRegex(session.SessionError, "invalid_objective"):
            local(state, "design_hold_or_stage", unit_id="r-screen", objective_id="center")

    def test_staging_respects_back_gap_and_required_cover(self):
        screen = unit("r-screen", "red", (8., 14.), health=1)
        state = self.state.model_copy(update={"units": (*self.state.units[:2], screen, *self.state.units[3:])})
        args = {"unit_id": screen.id, "behind_ally_id": "r-main", "min_gap": 3.5}
        choices = local(state, "design_hold_or_stage", **args).public["landings"]
        self.assertTrue(choices)
        for row in choices:
            self.assertTrue(row["behind_ally"])
            self.assertGreaterEqual(row["staging_gap"], 3.5 - 1e-9)
        self.assertFalse(local(state, "design_hold_or_stage", **args, require_obscuring=True).proposals)

    def test_no_future_round_does_not_claim_double_turn_or_loss(self):
        state = self.state.model_copy(update={"battle_round": self.state.battleplan.rounds})
        risk = local(state, "simulate_double_turn_risk", draft_proposal_ids=[]).public
        self.assertFalse(risk["next_round_exists"])
        self.assertFalse(risk["true_double_turn"])
        self.assertIsNone(risk["lost_objectives_delta"])

    def test_shoot_in_combat_and_counter_charge_command_cost(self):
        charged_gun = GUN.model_copy(update={"traits": ("Shoot in Combat",)})
        shooter = unit("b-archers", "blue", (22., 24.), health=24, weapons=(charged_gun,))
        counter = unit("b-counter", "blue", (24., 28.), health=24, weapons=(HAMMER,))
        state = self.state.model_copy(update={"units": (*self.state.units[:4], shooter, self.state.units[5], counter)})
        raw = {"unit_id": "r-lance", "target_id": shooter.id, "mode": "melee", "after_move": False}
        affordable = local(state, "evaluate_strike", **raw).public["succeeded_charge_exposure"]
        self.assertGreater(affordable["shooting_next_enemy_turn"], 4.)
        self.assertEqual(counter.id, affordable["counter_charge_unit_id"])
        self.assertGreater(affordable["counter_charge_expected_damage"], 0.)
        cheap = state.model_copy(update={"cp": Counters(red=2, blue=1)})
        unaffordable = local(cheap, "evaluate_strike", **raw).public["succeeded_charge_exposure"]
        self.assertIsNone(unaffordable["counter_charge_unit_id"])
        self.assertEqual(0., unaffordable["counter_charge_expected_damage"])

    def test_expired_or_wrong_unit_evidence_is_rejected(self):
        store_fixture(self.root, self.state)
        snap = session.read_snapshot(self.root)
        keys = session.save_proposals(self.root, snap, (snap.decision.move("r-lance", 15., 24.),
                                                        snap.decision.move("r-lance", 16., 24.)))
        for name, args, reason in (
            ("simulate_double_turn_risk", {"draft_proposal_ids": keys}, "duplicate_proposal_unit"),
            ("simulate_double_turn_risk", {"draft_proposal_ids": ["secret-path"]}, "invalid_proposal"),
            ("simulate_double_turn_risk", {"draft_proposal_ids": ["a", "b", "c", "d", "e"]}, "invalid_tool_arguments"),
            ("evaluate_strike", {"unit_id": "r-screen", "target_id": "b-hammer",
                                 "move_proposal_id": keys[0]}, "proposal_unit_mismatch"),
        ):
            code, result = response("tool", self.root, name, "--args", json.dumps(args))
            self.assertEqual((1, {"status": "error", "reason": reason}), (code, result))

    def test_screen_budget_exhaustion_retains_only_verified_fallback(self):
        fallback = self.state.get_unit("r-screen").position
        method = tools.candidates.propose_moves

        def stop_after_fallback(decision, unit_id, samples, **kwargs):
            if samples[0].anchor != fallback:
                return (tools.candidates.MoveAttempt(samples[0], "timeout"),)
            return method(decision, unit_id, samples, **kwargs)

        with patch.object(tools.candidates, "propose_moves", stop_after_fallback):
            offer = local(self.state, "design_screen", **SCREEN)
        self.assertFalse(offer.public["feasible"])
        self.assertEqual("search_budget_exhausted", offer.public["reason"])
        self.assertEqual(1, len(offer.proposals))
        effect = tools.movement(self.state, offer.proposals[0])
        self.assertEqual(fallback, effect.destination)


class MicroTests(unittest.TestCase):
    def verify(self, state, result):
        self.assertTrue(result.proposals, result.public)
        for command in result.proposals:
            Engine(state, Random(29), lambda event: None).submit(command)

    def test_rally_expected_healing_and_legal_command(self):
        state = championship()
        state, _ = tools.tactics.outcome(state, state.get_unit("r-main"), 4)
        state = state.model_copy(update={"phase": "hero"})
        offer = local(state, "evaluate_micro_and_cp", kind="rally", unit_id="r-main")
        self.verify(state, offer)
        self.assertGreater(offer.public["expected_healing"], 2.)
        self.assertLess(offer.public["expected_healing"], 4.)
        self.assertEqual(1, offer.public["choices"][0]["cp_cost"])

    def test_retreat_and_melee_activation_alternation(self):
        main = unit("r-main", "red", (17., 10.), health=24, weapons=(SWORD,))
        other = unit("r-other", "red", (17., 12.), health=2, weapons=(SWORD,))
        enemy = unit("b-hammer", "blue", (19.3, 10.), health=24, weapons=(HAMMER,))
        state = probe._state(main, other, enemy, cp=Counters(red=2, blue=2))
        retreat = local(state, "evaluate_micro_and_cp", kind="retreat", unit_id=main.id)
        self.verify(state, retreat)
        self.assertEqual(0., retreat.public["hold_utility"])
        self.assertIn("retreat_utility", retreat.public)
        combat = state.model_copy(update={"phase": "combat", "fight_tier": "open", "combat_side": "red"})
        offer = local(combat, "evaluate_micro_and_cp", kind="combat_order")
        self.verify(combat, offer)
        self.assertEqual({main.id, other.id}, {row["unit_id"] for row in offer.public["choices"]})
        for row in offer.public["choices"]:
            self.assertEqual("blue", row["next_side_if_no_damage"])
            self.assertIn(enemy.id, row["eligible_follow_ups_if_no_damage"])

    def test_reaction_defence_and_attack_report_net_expected_wounds(self):
        gun = GUN.model_copy(update={"weapon": GUN.weapon.model_copy(update={"hit": 3})})
        gunner = unit("r-gun", "red", (14., 15.), health=12, weapons=(gun,))
        target = unit("b-target", "blue", (22., 15.), health=24)
        state = probe._state(gunner, target, phase="shooting", cp=Counters(red=2, blue=2))
        engine = Engine(state, Random(3), lambda event: None)
        declare = next(action.command for action in choose_actions(engine).actions
                       if action.command.kind == "declare_attack")
        engine.submit(declare)
        for order in ("all_out_attack", "all_out_defence"):
            current = engine.state
            offer = local(current, "evaluate_micro_and_cp", kind="reaction")
            self.verify(current, offer)
            row = next(choice for choice in offer.public["choices"] if choice["command"] == order)
            self.assertGreater(row["net_damage_gain"], 0)
            engine.submit(next(command for command in offer.proposals if command.choice == "pass"))

    def test_v9_and_v13_locked_split_attacks(self):
        red = unit("r-gun", "red", (14., 15.), weapons=(GUN,))
        left = unit("b-left", "blue", (22., 15.))
        right = unit("b-right", "blue", (22., 17.))
        v9 = probe._state(red, left, right, phase="shooting", rules_revision=9)
        v13, _ = probe.recorded_action(probe.SPLIT, lambda row: row["command"]["kind"] == "declare_attack")
        for state, unit_id in ((v9, red.id), (v13, v13.attack_counts.attacker_id)):
            with self.subTest(revision=state.rules_revision):
                offer = local(state, "evaluate_micro_and_cp", kind="split_attack", unit_id=unit_id)
                self.verify(state, offer)
                splits = [row for row in offer.public["choices"]
                          if len({part["target_id"] for part in row["allocations"]}) > 1]
                self.assertTrue(splits, offer.public)
                if state is v13:
                    self.assertTrue(splits[0]["locked_attack"])
                    for command in offer.proposals:
                        self.assertEqual(state.attack_counts.attack_id, command.attack_id)
                        self.assertFalse(command.weapon_choices)


def replay_prefix(path, state):
    with path.open("rb") as stream:
        content = [next(stream)]
        for line in stream:
            if json.loads(line)["command"]["state_version"] >= state.version:
                break
            content.append(line)
    return b"".join(content)


def benchmark(path, repeats=20, cli_repeats=5):
    """Opt-in timings over authentic v13 replay prefixes with fixed decision scopes."""
    move = probe.move_window(path, "red")
    attack, record = probe.recorded_action(path, lambda row: row["command"]["kind"] == "declare_attack")
    with TemporaryDirectory() as move_dir, TemporaryDirectory() as attack_dir:
        move_root, attack_root = Path(move_dir), Path(attack_dir)
        store_fixture(move_root, move, replay_prefix(path, move))
        store_fixture(attack_root, attack, replay_prefix(path, attack))
        move_snap = session.read_tool_snapshot(move_root, include_rosters=True)
        own = [move.get_unit(key) for key in move_snap.decision.movable]
        other = [unit for unit in move.units if unit.side != move_snap.decision.side and unit.on_field
                 and not unit.faction_terrain]
        main = next((unit for unit in own if len(unit.living_models) == 5), own[0])
        guard = next(unit for unit in own if unit.id != main.id)
        stay = move_snap.decision.move(main.id, *main.position)
        proposal = session.save_proposal(move_root, move_snap, stay)
        cases = {
            "intel_brief": (move_root, {}),
            "evaluate_strike": (move_root, {"unit_id": main.id, "target_id": other[0].id}),
            "design_screen": (move_root, {"screen_unit_id": main.id, "block_enemy_id": other[0].id,
                                           "protect_unit_id": guard.id}),
            "design_hold_or_stage": (move_root, {"unit_id": main.id, "deny_9_inch": True,
                                                  "objective_id": season_v10.live_objectives(move)[0].id}),
            "simulate_double_turn_risk": (move_root, {"draft_proposal_ids": [proposal], "cp_reserve": 1}),
            "evaluate_micro_and_cp": (attack_root, {"kind": "split_attack", "unit_id": record.command.attacker_id}),
        }

        def p95(operation, count):
            times = []
            for _ in range(count):
                start = perf_counter_ns()
                operation()
                times.append((perf_counter_ns() - start) / 1e6)
            return round(sorted(times)[ceil(len(times) * .95) - 1], 2)

        def checked_cli(root, name, args):
            status, result = subprocess_response("tool", root, name, "--args", json.dumps(args))
            if status != 0:
                raise AssertionError((name, result))

        def startup():
            subprocess.run([sys.executable, "-B", "-m", "arena", "session", "--help"],
                           capture_output=True, timeout=30, check=True)

        measurements = {"models": sum(len(unit.living_models) or 1 for unit in move.units if unit.on_field
                                     and not unit.faction_terrain),
                        "startup_ms": p95(startup, cli_repeats),
                        "move_restore_ms": p95(lambda: restore(move_root / session.JOURNAL), repeats),
                        "attack_restore_ms": p95(lambda: restore(attack_root / session.JOURNAL), repeats),
                        "windows": [move.decision_kind, attack.decision_kind], "tools": {}}
        for name, (root, args) in cases.items():
            keys = tools.referenced_proposals(name, args)
            snap = session.read_tool_snapshot(root, proposal_ids=keys, include_rosters=name == "intel_brief")
            call = session.TOOLS[name]

            def calculate():
                result = call(snap, args)
                for command in result.proposals:
                    tools.checked_trial(snap.state, command)
                session._json(result.public)

            measurements["tools"][name] = {
                "compute_ms": p95(calculate, repeats),
                "cli_ms": p95(lambda: checked_cli(root, name, args), cli_repeats),
            }
        return measurements


if __name__ == "__main__":
    if sys.argv[1:] == ["--benchmark"]:
        print(platform.platform(), platform.machine(), sys.version.split()[0], flush=True)
        breaches = []
        for replay in (probe.OFFICIAL, probe.DIAGNOSTICS[105]):
            print(replay.relative_to(probe.ROOT), flush=True)
            result = benchmark(replay)
            print(json.dumps(result, indent=2), flush=True)
            if replay == probe.OFFICIAL:
                if result["models"] != 33:
                    raise SystemExit("wrong fixture size for the hard performance gate")
                breaches = [name for name, metrics in result["tools"].items()
                            if metrics["compute_ms"] > HARD_LIMITS_MS[name]]
        if breaches:
            raise SystemExit("33-model P95 above limit: " + ", ".join(breaches))
    else:
        unittest.main()
