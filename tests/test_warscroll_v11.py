import asyncio
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from arena import attack_math, combat_v8, warscroll_v11 as v11
from arena.battle import decision_side
from arena.engine import Engine, apply_event
from arena.judge import compile_exports
from arena.live import choose_actions
from arena.magic import eligible_targets, spec_for
from arena.model import (
    AbilityPack, AbilitySpec, ActivateShards, AllocateDamage, BeginCharge, Board,
    ChargeDiceReduced, CounterCharge, Counters, DamageEffect,
    DiscardCastDie, EndPhase, FinishCharge, InvokeAbility, ModelPosition, ModelWeapon, Modifier,
    Move, Objective, Obstacle, PhaseChanged, PlaceRelocated, RecordedEvent, RelocationProtected,
    ReserveArrival, ResolveBacklash, ResolveChant, ResolveChargeReroll, Ritual, RoundStarted, StrikeApplied, TerrainRegion,
    TurnLedger, TurnStarted, Unbind, UnitDestroyed, UnitHealed, UnitRelocated, WarscrollAbility, Weapon,
)
from arena.move_preview import validate as validate_move
from arena.phase5a import unit
from arena.phase5b import ROSTERS
from arena.prompt import dynamic_context
from arena.replay import restore
from arena.squadplay import update_models
from arena.tactics import Tactics, charge_probability
from arena.tts.loopback import loopback
from arena.tts.playback import TTSPresenter, cues
from test_season_v10 import fixture as season_fixture


IDS = (v11.SKITTERLEAP, v11.TRANSLOCATION, v11.HEALING_STORM, v11.SHARDS, v11.VENGEANCE, v11.STARFALL)
SIDE = {v11.SKITTERLEAP: "blue", v11.SHARDS: "blue"}
OWNERS = {v11.SHARDS: "seer", v11.VENGEANCE: "palladors"}
PACK = AbilityPack(version="v11-tests", source="fixture", entries=(), warscroll_abilities=tuple(
    WarscrollAbility(id=ability, owner_id=OWNERS.get(ability), side=SIDE.get(ability, "red"), source_hash=v11.SOURCES[ability])
    for ability in IDS))


class DiceEngine(Engine):
    def __init__(self, state, dice=()):
        super().__init__(state, Random(17), lambda _: None)
        self.dice = iter(dice)

    def roll_die(self, sides):
        result = next(self.dice)
        if not 1 <= result <= sides:
            raise AssertionError((result, sides))
        return result

    def roll_d6(self, count):
        return tuple(self.roll_die(6) for _ in range(count))


def fixture(*units, **changes):
    state = season_fixture(units=units)
    return state.model_copy(update=dict(rules_revision=11, phase="hero", active_side="red", turn=1,
                                        turn_ledger=TurnLedger(), cp=Counters(red=4, blue=4),
                                        ability_pack=PACK) | changes)


def submit(engine, kind, side=None, **fields):
    state = engine.state
    cmd = kind(id=uuid4().hex, side=side or decision_side(state), state_version=state.version, window_id=state.window_id, **fields)
    return tuple(event.effect for event in engine.submit(cmd).events)


def invoke(engine, ability, caster, target, **fields):
    return submit(engine, InvokeAbility, ability_id=ability, caster_id=caster.id, target_id=target.id, **fields)


def fold(state, effect):
    return apply_event(state, RecordedEvent(seq=state.version + 1, effect=effect))


def damaged(actor, *damage):
    return update_models(actor, tuple(model.model_copy(update={"damage_taken": amount})
                                      for model, amount in zip(actor.models, damage, strict=True)))


def priest():
    return unit("priest", "red", (10., 10.), name="雷铸祭司", keywords=("STORMCAST ETERNALS", "PRIEST (2)", "HERO"))


def seer(**fields):
    return unit("seer", "blue", (44., 31.), name="Grey Seer", keywords=("SKAVEN", "HERO", "WIZARD (2)"), **fields)


def wizard():
    return unit("wizard", "red", (32., 31.), keywords=("STORMCAST ETERNALS", "WIZARD (1)"))


def pose(actor, x, y, index=0):
    return ModelPosition(model_id=actor.models[index].model_id, position=(x, y))


class RelocationTests(unittest.TestCase):
    def test_wholly_within_checks_far_edge_and_visibility_and_keyword(self):
        shaman = seer()
        near = unit("near", "blue", (54., 31.), keywords=("SKAVEN", "HERO"))
        too_far = unit("far", "blue", (55., 32.), extra=((56., 32.), (57., 32.)), keywords=near.keywords)
        blocked = unit("blocked", "blue", (44., 38.), keywords=near.keywords)
        not_hero = unit("infantry", "blue", (50., 30.), keywords=("SKAVEN",))
        state = fixture(shaman, near, too_far, blocked, not_hero, active_side="blue")
        wall = Obstacle(name="wall", vertices=((42., 33.), (46., 33.), (46., 34.), (42., 34.)))
        state = state.model_copy(update={"board": state.board.model_copy(update={"obstacles": (wall,)})})
        spell = spec_for(state, shaman, v11.SKITTERLEAP)
        self.assertEqual({row.id for row in eligible_targets(state, spell, shaman)}, {"seer", "near"})

    def test_clearance_strict_at_9_and_garrison_stationary_exceptions(self):
        actor = unit("r", "red", (10., 10.))
        enemy = unit("enemy", "blue", (30., 20.))
        state = fixture(actor, enemy)
        with self.assertRaisesRegex(ValueError, "9 inches"):
            v11.setup_positions(state, actor, (pose(actor, 20., 20.),), gap=9.)
        self.assertEqual(v11.setup_positions(state, actor, (pose(actor, 19.99, 20.),), gap=9.)[0].position, (19.99, 20.))
        for flags in (dict(summons="static", move=0.), dict(faction_terrain=True, move=0.)):
            target = enemy.model_copy(update=flags)
            tested = state.model_copy(update={"units": (actor, target)})
            v11.setup_positions(tested, actor, (pose(actor, 20., 20.),), gap=9.)
            moving = tested.model_copy(update={"units": (actor, target.model_copy(update={"move": 3.}))})
            with self.assertRaisesRegex(ValueError, "9 inches"):
                v11.setup_positions(moving, actor, (pose(actor, 20., 20.),), gap=9.)
        region = TerrainRegion(id="garrison", kind="area", vertices=((28., 19.), (30., 19.), (30., 21.), (28., 21.)))
        occupying = enemy.model_copy(update={"position": (39., 20.), "garrison_terrain_id": region.id})
        state = state.model_copy(update={"units": (actor, occupying), "board": state.board.model_copy(update={"terrain": (region,)})})
        with self.assertRaisesRegex(ValueError, "9 inches"):
            v11.setup_positions(state, actor, (pose(actor, 20., 20.),), gap=9.)

    def test_spell_counter_succeeds_before_any_relocation_window(self):
        caster, enemy = seer(), wizard()
        engine = DiceEngine(fixture(caster, enemy, active_side="blue"), (3, 3, 4, 4))
        with self.assertRaisesRegex(ValueError, "location"):
            invoke(engine, v11.SKITTERLEAP, caster, caster, destination=(20., 20.))
        invoke(engine, v11.SKITTERLEAP, caster, caster)
        self.assertEqual(engine.state.magic.step, "counter")
        submit(engine, Unbind, wizard_id=enemy.id)
        self.assertIsNone(engine.state.magic)
        self.assertEqual(engine.state.get_unit(caster.id).position, caster.position)

    def test_atomic_relocation_preserves_health_and_locks_only_movement(self):
        p = priest()
        gun = ModelWeapon(name="gun", mode="ranged", weapon=Weapon(range=24, attacks=1, hit=2, wound=2, damage=1))
        fitted = unit("target", "red", (12., 10.), extra=((13.2, 10.), (14.4, 10.)), health=4,
                      weapons=(gun,), keywords=("STORMCAST ETERNALS",))
        target = damaged(fitted, 2, 0, 4)
        enemy = unit("enemy", "blue", (44., 20.))
        state = fixture(p, target, enemy, rituals=(Ritual(unit_id=p.id, points=4),))
        state = state.model_copy(update={"board": state.board.model_copy(update={"terrain": (), "obstacles": ()})})
        engine = DiceEngine(state, (4,))
        invoke(engine, v11.TRANSLOCATION, p, target)
        submit(engine, ResolveChant, spend=True)
        self.assertEqual(engine.state.magic.step, "relocate")
        with self.assertRaisesRegex(ValueError, "no proof"):
            submit(engine, PlaceRelocated)
        with self.assertRaisesRegex(ValueError, "every living model"):
            submit(engine, PlaceRelocated, positions=(pose(target, 30., 20.),))
        poses = (pose(target, 30., 20.), pose(target, 31.2, 20., 1))
        events = submit(engine, PlaceRelocated, positions=poses)
        self.assertIsInstance(events[0], UnitRelocated)
        self.assertIsInstance(events[1], RelocationProtected)
        moved = engine.state.get_unit(target.id)
        self.assertEqual(tuple(m.model_id for m in moved.models), tuple(m.model_id for m in target.models))
        self.assertEqual(tuple(m.health for m in moved.models), (2, 4, 0))
        self.assertEqual(engine.state.turn_ledger.setup_units, (target.id,))
        post = fold(engine.state, PhaseChanged(phase="move"))
        eng = DiceEngine(post)
        self.assertNotIn(target.id, choose_actions(eng).movable)
        with self.assertRaisesRegex(ValueError, "set up"):
            submit(eng, Move, unit_id=target.id, destination=(30., 18.))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            validate_move(post, moved, Move(id="test", side="red", state_version=post.version, window_id=post.window_id,
                                            unit_id=target.id, destination=(30., 18.)))
        self.assertFalse(combat_v8.maneuver_allowed(post.model_copy(update={"active_side": "blue", "opponent_window": True}), moved, "redeploy"))
        shooting = fold(post, PhaseChanged(phase="shooting"))
        self.assertTrue(any(a.command.kind == "declare_attack" and a.command.attacker_id == moved.id
                            for a in choose_actions(DiceEngine(shooting)).actions))
        charging = fold(post, PhaseChanged(phase="charge"))
        self.assertTrue(any(a.command.kind == "begin_charge" and a.command.unit_id == moved.id
                            for a in choose_actions(DiceEngine(charging)).actions))
        # Original model footprints may be reused as a valid relocation landing.
        self.assertEqual(v11.setup_positions(post, moved, poses, gap=9.), poses)

    def test_certainly_impossible_relocation_has_no_partial_effect(self):
        p = priest()
        p = update_models(p, (p.models[0].model_copy(update={"position": (1., 1.)}),))
        enemy = unit("blocker", "blue", (4., 4.))
        board = Board(width=8., height=8., objectives=(Objective(id="o", center=(4., 4.), marker_diameter_mm=40., contest_range_inches=3.),))
        state = fixture(p, enemy, board=board, rituals=(Ritual(unit_id=p.id, points=4),))
        eng = DiceEngine(state, (4,))
        invoke(eng, v11.TRANSLOCATION, p, p)
        submit(eng, ResolveChant, spend=True)
        event, = submit(eng, PlaceRelocated)
        self.assertFalse(event.applied)
        self.assertEqual(eng.state.get_unit(p.id), p)
        self.assertFalse(eng.state.set_up_this_turn or eng.state.turn_ledger.setup_units or eng.state.incoming_hit_penalties)

    def test_incoming_penalty_combines_with_cover_and_caps_and_expires(self):
        gun = ModelWeapon(name="gun", mode="ranged", weapon=Weapon(range=30, attacks=1, hit=2, wound=2, damage=1))
        attacker = unit("b", "blue", (12., 10.), weapons=(gun,))
        target = unit("r", "red", (20., 10.))
        state = fixture(attacker, target, phase="shooting")
        state = fold(state, RelocationProtected(unit_id=target.id, battle_round=1))
        slot = attacker.models[0].weapons[0]
        profiles = ((attacker.models[0].model_id, slot, -1),)
        self.assertEqual(next(attack_math.batches(state, attacker, target, profiles=profiles)).hit, -1)
        mod = Modifier(target_id=attacker.id, stat="hit", delta=3, source="test", expires_after_turn=4)
        state = state.model_copy(update={"modifiers": (mod,)})
        self.assertEqual(next(attack_math.batches(state, attacker, target, profiles=profiles)).hit, 1)
        state = fold(state, RoundStarted(number=2))
        self.assertFalse(state.incoming_hit_penalties)


class PrayerAndShardsTests(unittest.TestCase):
    def test_banking_is_a_post_roll_choice_and_natural_one_loses_points(self):
        p = priest()
        eng = DiceEngine(fixture(p, rituals=(Ritual(unit_id=p.id, points=2),)), (3, 1, 2))
        invoke(eng, v11.HEALING_STORM, p, p)
        self.assertEqual((eng.state.magic.total, eng.state.rituals[0].points), (5, 2))
        self.assertEqual(dynamic_context(choose_actions(eng))["magic"]["dice"], [3])
        submit(eng, ResolveChant, spend=False)
        self.assertEqual(eng.state.rituals[0].points, 5)
        with self.assertRaisesRegex(ValueError, "already used"):
            invoke(eng, v11.HEALING_STORM, p, p)
        invoke(eng, v11.TRANSLOCATION, p, p)
        self.assertIsNone(eng.state.magic)
        self.assertEqual(eng.state.rituals[0].points, 3)

    def test_healing_normal_and_enhanced_roll_each_unit_and_no_resurrection(self):
        p = damaged(priest(), 2)
        ally = damaged(unit("a", "red", (12., 11.), extra=((13.2, 11.),), keywords=("STORMCAST ETERNALS",)), 1, 5)
        for points, dice, expected in ((1, (3, 3), {"a": (3, 1)}),
                                       (4, (4, 1, 3), {"priest": (1, 1), "a": (3, 1)})):
            eng = DiceEngine(fixture(p, ally, rituals=(Ritual(unit_id=p.id, points=points),)), dice)
            invoke(eng, v11.HEALING_STORM, p, ally)
            events = submit(eng, ResolveChant, spend=True)
            self.assertEqual({e.unit_id: (e.die, e.amount) for e in events if e.kind == "unit_healed"}, expected)
            self.assertEqual(tuple(model.health for model in eng.state.get_unit("a").models), (5, 0))

    def test_raw_double_one_before_discard_and_no_second_activation(self):
        caster = seer(ward=5)
        eng = DiceEngine(fixture(caster, active_side="blue"), (1, 4, 1, 2, 6, 2))
        submit(eng, ActivateShards, unit_id=caster.id)
        with self.assertRaises(ValueError):
            submit(eng, ActivateShards, unit_id=caster.id)
        events = invoke(eng, v11.SKITTERLEAP, caster, caster)
        self.assertEqual((events[0].outcome, events[0].dice), ("miscast", (1, 4, 1)))
        self.assertEqual(eng.state.miscast_units, (caster.id,))
        self.assertIsNone(eng.state.magic)
        self.assertFalse(eng.state.shards_armed)
        self.assertEqual(eng.state.get_unit(caster.id).health, caster.health - 1)

    def test_discard_by_index_and_normal_counter(self):
        caster, enemy = seer(), wizard()
        for index, outcome in ((0, "cast_ready"), (2, "cast_failed")):
            eng = DiceEngine(fixture(caster, enemy, active_side="blue"), (1, 2, 6))
            submit(eng, ActivateShards, unit_id=caster.id)
            invoke(eng, v11.SKITTERLEAP, caster, caster)
            self.assertEqual(eng.state.magic.dice, (1, 2, 6))
            event, = submit(eng, DiscardCastDie, index=index)
            self.assertEqual((event.discard_index, event.outcome), (index, outcome))
            self.assertEqual(eng.state.magic.step if eng.state.magic else None, "counter" if index == 0 else None)

    def test_perfect_cast_relocates_before_backlash_applies_wards(self):
        caster, enemy = seer(ward=5), wizard()
        eng = DiceEngine(fixture(caster, enemy, active_side="blue"), (6, 5, 2, 2, 5, 1))
        submit(eng, ActivateShards, unit_id=caster.id)
        events = invoke(eng, v11.SKITTERLEAP, caster, caster)
        self.assertEqual(events[0].outcome, "shards_perfect")
        self.assertEqual(eng.state.magic.step, "relocate")
        self.assertNotIn("unbind", [a.command.kind for a in choose_actions(eng).actions])
        submit(eng, PlaceRelocated, positions=(pose(caster, 46., 24.),))
        self.assertEqual(eng.state.get_unit(caster.id).health, caster.health)
        effects = submit(eng, ResolveBacklash)
        self.assertEqual((effects[0].kind, effects[-1].ward_rolls), ("backlash_released", (5, 1)))
        self.assertEqual(eng.state.get_unit(caster.id).health, caster.health - 1)

    def test_perfect_cast_target_manual_casualty_finishes_before_backlash_roll(self):
        caster = seer(ward=5)
        victim = unit("victim", "red", (37., 31.), health=1, extra=((38.2, 31.), (39.4, 31.)))
        spell = AbilitySpec(id="damage", side="blue", name="damage", kind="spell", threshold=6, target="enemy",
                            range=18, effect=DamageEffect(amount=1), source_hash="test")
        pack = PACK.model_copy(update={"entries": (spell,)})
        eng = DiceEngine(fixture(caster, victim, active_side="blue", choose_casualties=True, ability_pack=pack), (6, 5, 2, 2, 6, 1))
        submit(eng, ActivateShards, unit_id=caster.id)
        invoke(eng, "damage", caster, victim)
        self.assertEqual(decision_side(eng.state), "red")
        self.assertEqual(eng.state.damage_window.damage.target_id, victim.id)
        with self.assertRaises(ValueError):
            submit(eng, ResolveBacklash)
        submit(eng, AllocateDamage, model_ids=(victim.models[0].model_id,))
        self.assertEqual(eng.state.get_unit(victim.id).health, 2)
        self.assertEqual(eng.state.get_unit(caster.id).health, 5)
        self.assertEqual(submit(eng, ResolveBacklash)[-1].ward_rolls, (6, 1))


class ChargeAndCompatibilityTests(unittest.TestCase):
    def test_starfall_and_vengeance_on_both_charge_paths_and_expiry(self):
        palladors = unit("palladors", "red", (16., 15.), keywords=("CAVALRY",))
        enemy = unit("enemy", "blue", (22., 15.))
        death = UnitDestroyed(unit_id="ally", side="red", keywords=("WARRIOR CHAMBER",), cause="attack", source_seq=1)
        for counter in (False, True):
            state = fixture(palladors, enemy, phase="charge", active_side="blue" if counter else "red",
                            opponent_window=counter, destruction_history=(death,))  # Both paths use the same roller.
            state = fold(state, ChargeDiceReduced(unit_id=palladors.id, expires_on_side="blue"))
            state = fold(state, ChargeDiceReduced(unit_id=palladors.id, expires_on_side="blue"))
            eng = DiceEngine(state, (2, 6))
            submit(eng, CounterCharge if counter else BeginCharge, unit_id=palladors.id)
            self.assertEqual((eng.state.charge.rolls, eng.state.charge.reroll_pending), ((2,), True))
            self.assertEqual(combat_v8.order_of(eng.state, palladors), "normal")
            submit(eng, ResolveChargeReroll, reroll=True)
            self.assertEqual(eng.state.charge.rolls, (6,))
            with self.assertRaises(ValueError):
                submit(eng, ResolveChargeReroll, reroll=True)
            submit(eng, FinishCharge, destination=(20.65, 15.))
            self.assertEqual(combat_v8.order_of(eng.state, palladors), "first")
            canceled = fold(eng.state, StrikeApplied(unit_id=palladors.id, order="last", source="test"))
            self.assertEqual(combat_v8.order_of(canceled, palladors), "normal")
            self.assertEqual(v11.charge_dice(fold(canceled, TurnStarted(side="red")), palladors), 1)
            self.assertEqual(v11.charge_dice(fold(canceled, TurnStarted(side="blue")), palladors), 2)

    def test_starfall_target_keywords_and_v11_probability_has_no_rng(self):
        caster = wizard()
        target = unit("palladors", "blue", (48., 31.), keywords=("CAVALRY",))
        monster = unit("monster", "blue", (40., 32.), keywords=("MONSTER",))
        eng = DiceEngine(fixture(caster, target, monster), (5, 3))
        with self.assertRaisesRegex(ValueError, "target"):
            invoke(eng, v11.STARFALL, caster, monster)
        invoke(eng, v11.STARFALL, caster, target)
        self.assertEqual(v11.charge_dice(eng.state, target), 1)
        rng = eng._rng.getstate()
        before = eng.state
        result = Tactics(choose_actions(eng)).evaluate_charge_and_rally(target.id)
        self.assertEqual(result["roll_probabilities"][6], 1/6)
        self.assertEqual(charge_probability(6, 1, True), 11/36)
        self.assertEqual((eng._rng.getstate(), eng.state), (rng, before))

    def test_non_wipe_and_in_reserve_do_not_trigger_but_actual_expiry_does(self):
        palladors = unit("palladors", "red", (12., 12.), keywords=("CAVALRY",))
        ally = damaged(unit("ally", "red", (14., 12.), health=1, extra=((15.2, 12.),), keywords=("WARRIOR CHAMBER",)), 0, 1)
        waiting = unit("waiting", "red", (0., 0.), keywords=("WARRIOR CHAMBER",),
                       location="reserve", reserve_arrival=ReserveArrival())
        state = fixture(palladors, ally, waiting, phase="score", battle_round=3, turn=6)
        self.assertFalse(v11.vengeance(state, palladors))
        eng = DiceEngine(state)
        events = submit(eng, EndPhase)
        dead = next(row for row in events if isinstance(row, UnitDestroyed))
        self.assertEqual((dead.unit_id, dead.cause), (waiting.id, "reserve_expired"))
        self.assertTrue(v11.vengeance(eng.state, palladors))

    def test_compiler_hash_whitelist_and_v10_hashes(self):
        pack = asyncio.run(compile_exports(*ROSTERS, "test", rules_revision=11))
        self.assertEqual({row.id for row in pack.warscroll_abilities}, set(IDS))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "red.json"
            edited = ROSTERS[0].read_text().replace("marches into", "moves into")
            doc = json.loads(edited)
            def mutate(node):
                if isinstance(node, dict):
                    if node.get("id") == v11.HEALING_STORM and "characteristics" in node:
                        node["characteristics"][0]["$text"] += " changed"
                    for value in node.values():
                        mutate(value)
                elif isinstance(node, list):
                    for value in node:
                        mutate(value)
            mutate(doc)
            path.write_text(json.dumps(doc))
            changed = asyncio.run(compile_exports(path, ROSTERS[1], "test", rules_revision=11))
            self.assertNotIn(v11.HEALING_STORM, {row.id for row in changed.warscroll_abilities})
            self.assertTrue(any("Healing Storm" in row for row in changed.unresolved))
        paths = sorted(Path("output/phase5b/acceptance").glob("*/replay.jsonl"))
        self.assertEqual(len(paths), 3)
        self.assertTrue(all(restore(path).rules_revision == 10 for path in paths))

    def test_tcp_same_actor_after_reconnecting_at_pending_relocation(self):
        async def check():
            caster = damaged(seer(), 2)
            eng = DiceEngine(fixture(caster, active_side="blue"), (4, 4))
            effect = invoke(eng, v11.SKITTERLEAP, caster, caster)[-1]
            pending = eng.state
            self.assertIn("鼠跃术", cues(RecordedEvent(seq=pending.version, effect=effect), pending)["caption"])
            async with loopback() as (peer, bridge):
                presenter = TTSPresenter(bridge, 0)
                await presenter.start(pending)
                key = "model/" + caster.models[0].model_id
                initial = peer.objects[key].copy()
                await presenter.close()
            async with loopback(peer) as (_, bridge):
                presenter.bridge = bridge
                await presenter.recover(pending, "重设落位 · 重连")
                self.assertTrue((await presenter.duplicate())["duplicate"])
                events = submit(eng, PlaceRelocated, positions=(pose(caster, 38., 25.),))
                state = pending
                for effect in events:
                    event = RecordedEvent(seq=state.version + 1, effect=effect)
                    state = apply_event(state, event)
                    ack = await presenter.advance(event, state)
                    if isinstance(effect, UnitRelocated):
                        self.assertIn("重设落位", ack["caption"])
                        self.assertNotEqual(peer.objects[key]["x"], initial["x"])
                self.assertEqual(peer.objects[key]["guid"], initial["guid"])
                self.assertEqual(state, eng.state)
                coords = tuple(peer.objects[key][axis] for axis in ("x", "y", "z"))
                healing = RecordedEvent(seq=state.version + 1, effect=UnitHealed(unit_id=caster.id, die=3, amount=2))
                healed_state = apply_event(state, healing)
                ack = await presenter.advance(healing, healed_state)
                self.assertIn("恢复 2 点血量", ack["caption"])
                self.assertIn("5/5", peer.objects[key]["description"])
                self.assertEqual(tuple(peer.objects[key][axis] for axis in ("x", "y", "z")), coords)
                await presenter.close()
        asyncio.run(check())
