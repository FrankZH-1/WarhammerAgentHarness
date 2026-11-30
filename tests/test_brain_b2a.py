"""B2a window coverage, adapter compatibility, and engine-side boundaries."""
import argparse
from dataclasses import replace
import json
from random import Random
import unittest
from unittest.mock import patch

from arena import match_cli, primitives_v12, terrain_v12
from arena.brain.accept_b2a import multimodel_report
from arena.brain.compiler import REFEREE_WINDOWS, WINDOW_ACTIONS, RouteKey, route_window, signature
from arena.brain.player import BrainPlayer, summarize
from arena.brain.probe import OFFICIAL, ORIGINAL, ROOT, SPLIT, forecast_fixture
from arena.engine import Engine
from arena.live import Action, Decision, choose_actions, play_window
from arena.model import (ArmyTraitGrant, BeginManeuver, ChoosePriority, Counters, EndPhase, FinishManeuver, InvokeAbility,
                         PendingMagic, PendingRuling, PowerThrough, RallyRolled, React)
from arena.phase5a import unit
from arena.replay import presentation_timeline
from test_advanced_v9 import opening as v9_opening
from test_aqshy_official import battle as official_battle, green
from test_matchplay_v13 import MORTAL, conditional, declare, gun, shooting
from test_prayers_loreseekers_v13 import approved, priest, spellbook
from test_primitives_v12 import select
from test_terrain_v12 import hole, mover, profile as terrain_profile, table as terrain_table
from test_warscroll_v11 import DiceEngine, submit


def engine(state):
    return Engine(state, Random(12), lambda _: None)


def replay_states(path, kinds):
    selected = {}
    with path.open() as stream:
        next(stream)
        for line in stream:
            command = json.loads(line)["command"]
            kind = command["window_id"].split(":")[-2]
            if kind in kinds:
                selected.setdefault(kind, command["state_version"])
    remaining = {version: kind for kind, version in selected.items()}
    for _, state, _ in presentation_timeline(path):
        if state.version in remaining:
            kind = remaining.pop(state.version)
            assert kind == state.decision_kind
            yield kind, state
        if not remaining:
            return


def extra_states():
    yield "aqshy_twist", official_battle(unit("contender", "red", (15., 10.)), plan="avalanche_of_ash",
                                        phase="priority", initial_control_resolved=True, battle_round=2,
                                        round_underdog="red", twist_first="blue")
    attacker = unit("manifest", "red", (7., 8.), weapons=(gun(MORTAL, damage="D3"),), keywords=("Manifestation",))
    victim = unit("target", "blue", (14., 8.), health=1, extra=((14., 9.),), ward=5)
    e = DiceEngine(shooting(attacker, victim, choose_casualties=True, rule_modifiers=(conditional(victim),)),
                   (4, 6, 5, 1, 2, 3, 4, 5, 4, 5, 2))
    declare(e, attacker, victim)
    submit(e, React, choice="pass")
    submit(e, React, choice="pass")
    select(e)
    yield "allocate_damage", e.state

    v9 = v9_opening("end_turn", charged_units=("r-bruiser",))
    bruiser = unit("r-bruiser", "red", (43.65, 12.), 8)
    e = engine(v9.model_copy(update={"units": tuple(bruiser if u.id == bruiser.id else u for u in v9.units)}))
    submit(e, PowerThrough, unit_id=bruiser.id, target_id="b-low")
    yield "power_through_place", e.state

    terrain = terrain_profile("blue")
    trait = ArmyTraitGrant(side="blue", reviewed_rule_key=terrain_v12.SPLINTERS)
    state = terrain_table(unit("red", "red", (42., 8.)), unit("blue", "blue", (48., 38.), keywords=("SKAVEN",)), profiles=(terrain,),
                          phase="priority", turn=0, army_traits=(trait,), initial_control_resolved=True)
    e = engine(state)
    submit(e, ChoosePriority, first_side="blue")
    yield "start_of_round", e.state

    caster = priest("priest", "red", infantry=True)
    ability = primitives_v12.BLESS_WEAPONS
    e = DiceEngine(spellbook(caster, reviews=(approved(ability, "red"),)), (6,))
    submit(e, InvokeAbility, ability_id=ability, caster_id=caster.id, target_id=caster.id)
    yield "magic_chant", e.state


class WindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_38_player_windows_run_through_the_engine(self):
        states = dict(extra_states())
        for path in (OFFICIAL, SPLIT, ORIGINAL, ROOT / "tests/fixtures/matchplay-v13-aqshy-smoke.jsonl"):
            states.update(replay_states(path, WINDOW_ACTIONS.keys() - states.keys()))
        self.assertEqual(len(WINDOW_ACTIONS), 38)
        self.assertEqual(states.keys(), WINDOW_ACTIONS.keys())
        for kind, state in states.items():
            with self.subTest(kind=kind):
                e = engine(state)
                decision = choose_actions(e)
                self.assertEqual(decision.state.decision_kind, kind)
                player = BrainPlayer(decision.side)
                commit = await play_window(e, decision, player)
                self.assertEqual(commit.command.side, decision.side)
                row, = player.windows
                self.assertEqual((row["decision_kind"], row["status"], row["fallbacks"], row["illegal_submissions"]),
                                 (kind, "accepted", 0, 0))
                self.assertIn(row["policy"], {"forced", "strategy"})

    async def test_referee_windows_reject_player_entry(self):
        state = forecast_fixture()
        ruling = PendingRuling(unit_id="gun", ability_id="fixture")
        magic = PendingMagic(caster_id="gun", target_id="target", ability_id="fixture", total=8, step="judge")
        self.assertEqual(REFEREE_WINDOWS, {"ruling", "magic_judge"})
        for event, kind in (({"ruling": ruling}, "ruling"), ({"magic": magic}, "magic_judge")):
            snapshot = state.model_copy(update=event)
            player = BrainPlayer("red")
            with self.assertRaisesRegex(ValueError, "requires a referee"):
                await player.choose(Decision(snapshot, "red", ()), "")
            row, = player.windows
            self.assertEqual((row["decision_kind"], row["policy"], row["status"]), (kind, "referee", "blocked"))
            player.record_referee(snapshot)
            self.assertEqual(player.windows[0]["status"], "delegated")

    async def test_empty_menu_and_two_attempts_are_bounded(self):
        state = forecast_fixture()
        player = BrainPlayer("red")
        e = engine(state)
        empty = Decision(state, "red", ())
        with self.assertRaises(ValueError):
            await play_window(e, empty, player)
        with self.assertRaisesRegex(ValueError, "empty"):
            await player.choose(empty, "")
        self.assertEqual(player.windows[0]["policy"], "unsupported")

        decision = choose_actions(e)
        player = BrainPlayer("red")
        with patch.object(e, "submit", side_effect=ValueError("test rejection")) as rejected:
            with self.assertRaisesRegex(ValueError, "exhausted retries"):
                await play_window(e, decision, player)
        self.assertEqual(rejected.call_count, 2)
        row, = player.windows
        self.assertEqual((row["attempts"], row["retries"], row["fallbacks"], row["illegal_submissions"]), (2, 1, 1, 2))
        self.assertGreaterEqual(row["conservative_degradations"], 1)
        self.assertEqual(e.state, state)

    async def test_unfamiliar_action_uses_checked_pass(self):
        state = forecast_fixture()
        decision = choose_actions(engine(state))
        unknown = ChoosePriority(id="unrelated", side="red", window_id=state.window_id,
                                 state_version=state.version, first_side="red")
        decision = replace(decision, actions=(*decision.actions, Action("unrelated", unknown)))
        player = BrainPlayer("red")
        proposal = await player.choose(decision, "")
        self.assertIsInstance(proposal.command, EndPhase)
        self.assertEqual(summarize([player])["by_policy"]["conservative"], 1)

    async def test_deterministic_semantic_choice_and_composite_key(self):
        state = forecast_fixture()
        first = choose_actions(engine(state))
        second = choose_actions(engine(state))
        a = await BrainPlayer(first.side).choose(first, "")
        b = await BrainPlayer(second.side).choose(second, "")
        self.assertEqual(signature(a.command), signature(b.command))
        key = RouteKey.read(first)
        self.assertEqual(key.rules_revision, 13)
        self.assertEqual(key.available_action_types, {"declare_attack", "end_phase"})
        self.assertEqual(key.decision_kind, "shooting")
        self.assertNotEqual(key, RouteKey.read(replace(first, side="blue")))
        self.assertEqual(route_window(replace(first, side="blue")).policy, "unsupported")

    async def test_priority_dispatches_initialization_roll_and_choice(self):
        initial = next(state for _, state, _ in presentation_timeline(OFFICIAL))
        e = engine(initial)
        seen = {}
        while e.state.decision_kind in {"priority", "aqshy_setup"}:
            decision = choose_actions(e)
            policy = route_window(decision).policy
            command = (await BrainPlayer(decision.side).choose(decision, "")).command
            seen[command.kind] = policy
            e.submit(command)
        self.assertEqual(seen["initialize_objectives"], "forced")
        self.assertEqual(seen["choose_priority"], "strategy")
        v9 = v9_opening("priority")
        self.assertEqual(route_window(choose_actions(engine(v9))).policy, "forced")

    async def test_covering_fire_random_count_uses_reaction_stream(self):
        snapshot = forecast_fixture(attacks="D3")
        state = snapshot.model_copy(update={"active_side": "blue", "opponent_window": True,
                                            "cp": Counters(red=3, blue=3)})
        e = engine(state)
        decision = choose_actions(e)
        self.assertEqual((decision.state.decision_kind, decision.side), ("shooting_opponent", "red"))
        commit = await play_window(e, decision, BrainPlayer("red"))
        self.assertEqual(commit.command.kind, "covering_fire")
        self.assertIn("attack_counts_rolled", {row.effect.kind for row in commit.events})
        self.assertIsNone(e.state.attack_counts)

    async def test_same_target_pools_keep_independent_ids_and_continuation(self):
        feature = hole()
        retreating = mover((8., 8.), health=8)
        enemy = unit("foe", "blue", (6., 8.))
        e = DiceEngine(terrain_table(retreating, feature, enemy, profiles=(feature.terrain_profile,), phase="move"),
                       (2, 3))
        submit(e, BeginManeuver, unit_id=retreating.id, maneuver="retreat")
        submit(e, FinishManeuver, destination=(14., 8.))
        player = BrainPlayer("red")
        expected = [group.pools[0].pool_id for group in e.state.damage_plan.groups]
        self.assertEqual(len(set(expected)), 2)
        self.assertEqual(e.state.damage_plan.continuation, "resume")
        actual = []
        for _ in expected:
            decision = choose_actions(e)
            self.assertEqual(decision.state.decision_kind, "select_damage_pool")
            self.assertEqual(decision.side, "red")
            commit = await play_window(e, decision, player)
            actual.append(commit.command.pool_id)
        self.assertEqual(actual, expected)
        self.assertIsNone(e.state.damage_plan)
        self.assertEqual(e.state.get_unit(retreating.id).damage_taken, 5)
        self.assertEqual(e.state.decision_kind, "move")

    async def test_both_end_turn_sides_share_the_same_route(self):
        state = v9_opening("end_turn")
        e = engine(state)
        for expected in ("red", "blue"):
            decision = choose_actions(e)
            self.assertEqual((decision.state.decision_kind, RouteKey.read(decision).side), ("end_turn", expected))
            commit = await play_window(e, decision, BrainPlayer(expected))
            self.assertEqual(commit.command.side, expected)
        self.assertEqual(e.state.phase, "score")

    async def test_emberstone_action_can_share_the_live_rally_menu(self):
        holder = unit("holder", "red", (30., 16.5))
        state = official_battle(holder, plan="bloodstained_coasts", phase="hero",
                                battle_round=2, objectives=green("O1"), rally=RallyRolled(unit_id=holder.id, rolls=(4,)))
        e = engine(state)
        decision = choose_actions(e)
        route = route_window(decision)
        self.assertEqual(route.key.decision_kind, "rally_spend")
        self.assertEqual(route.key.available_action_types, {"cache_emberstone", "spend_rally"})
        self.assertEqual(route.policy, "strategy")
        player = BrainPlayer("red")
        progress = await play_window(e, decision, player)
        self.assertEqual(progress.command.kind, "cache_emberstone")
        self.assertEqual(e.state.decision_kind, "rally_spend")
        await play_window(e, choose_actions(e), player)
        self.assertIsNone(e.state.rally)

    async def test_short_brain_rejected_before_key_lookup(self):
        parser = argparse.ArgumentParser()
        match_cli.configure(parser)
        defaults = parser.parse_args([])
        self.assertEqual((defaults.rules, defaults.red, defaults.blue, defaults.brain_profile), (9, "script", "script", "pure-search"))
        with patch.object(match_cli, "read_api_key", side_effect=AssertionError("API access")):
            with self.assertRaisesRegex(ValueError, "brain requires a five-round battle"):
                await match_cli.match(parser.parse_args(["--short", "--red", "brain"]))


class GeometryAcceptanceTests(unittest.TestCase):
    def test_real_multimodel_moves_record_actual_centroid(self):
        report = multimodel_report()
        self.assertEqual([row["models"] for row in report], [5, 3, 20])
        self.assertGreater(report[1]["oval_models"], 0)
        for row in report:
            with self.subTest(unit=row["unit"]):
                self.assertEqual(row["accepted"], row["emitted"])
                self.assertGreater(row["accepted"], 0)
                self.assertEqual(sum(row["counts"].values()), row["sample_count"])
                self.assertIsNotNone(row["actual_offset_mean_inches"])
