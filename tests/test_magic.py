from functools import partial
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from arena.demo import load_battle
from arena.engine import Engine
from arena.judge import DeepSeekJudge, compile_exports
from arena.live import choose_actions
from arena.model import (
    AbilityDamage, AbilityPack, AbilitySpec, Banish, BaseSize, Battleplan, DamageEffect, InvokeAbility, MagicResolved,
    ManifestationPlaced, ManifestationRemoved, ReserveSpec, ResolveMagicJudge, Ritual, StatEffect, SummonEffect, Unbind,
)
from arena.replay import AbilityHeader, append_record, restore


def magic_spec(**updates):
    return AbilitySpec(**{"id": "training", "name": "Training effect", "side": "red", "kind": "spell",
                          "threshold": 5, "target": "enemy", "range": 40, "source_hash": "local-test",
                          "effect": DamageEffect(amount=2), **updates})


def commands(engine, command, side, **fields):
    state = engine.state
    return command(id=f"test-{state.version}", state_version=state.version, window_id=state.window_id,
                   side=side, **fields)


def use(engine, target="B1", **fields):
    return commands(engine, InvokeAbility, "red", caster_id="R1", target_id=target, ability_id="training", **fields)


def initial(spec, *, wizard_gap=30, reserves=(), priest=False):
    state = load_battle(Battleplan())
    red_position = (10.0, 22.0)
    roles = ("PRIEST (3)",) if priest else ("WIZARD (2)",)
    return state.model_copy(update={"turn": 1, "phase": "hero", "units": (
        state.units[0].model_copy(update={"position": red_position, "keywords": roles}),
        state.units[2].model_copy(update={"position": (11.3 + wizard_gap, 22.0), "keywords": ("WIZARD (1)",), "ward": None}),
    ), "ability_pack": AbilityPack(version="training", source="synthetic", entries=(spec,), reserves=reserves)})


class MagicTests(TestCase):
    def test_unbind_at_boundary_and_dice_owned_by_engine(self):
        for distance in (30, 30.01):
            with self.subTest(distance=distance):
                engine = Engine(initial(magic_spec(), wizard_gap=distance), Random(0), lambda _: None)
                with patch.object(engine, "roll_d6", return_value=(3, 3)):
                    commit = engine.submit(use(engine))
                if distance == 30:
                    self.assertEqual(choose_actions(engine).side, "blue")
                    self.assertEqual(engine.state.get_unit("B1").health, 5)
                    with patch.object(engine, "roll_d6", return_value=(4, 4)):
                        counter = engine.submit(commands(engine, Unbind, "blue", wizard_id="B1"))
                    self.assertEqual(counter.events[0].effect.outcome, "unbound")
                    self.assertFalse(counter.events[-1].effect.applied)
                    self.assertEqual(engine.state.get_unit("B1").health, 5)
                else:
                    self.assertIsNone(engine.state.magic)
                    self.assertIsInstance(commit.events[-1].effect, AbilityDamage)
                    self.assertEqual(engine.state.get_unit("B1").health, 3)

    def test_failed_cast_and_miscast_open_no_counter_window(self):
        for rolls, outcome in (((2, 2), "cast_failed"), ((1, 1), "miscast")):
            engine = Engine(initial(magic_spec()), Random(0), lambda _: None)
            with patch.object(engine, "roll_d6", return_value=rolls), patch.object(engine, "roll_die", return_value=3):
                commit = engine.submit(use(engine))
            self.assertEqual(commit.events[0].effect.outcome, outcome)
            self.assertIsNone(engine.state.magic)
            self.assertEqual(engine.state.get_unit("R1").health, 1 if outcome == "miscast" else 4)

    def test_prayer_bank_loss_and_enhanced_spend(self):
        spec = magic_spec(kind="prayer", target="self", threshold=5, once_per_turn=False,
                          effect=StatEffect(stat="save", delta=1), enhanced_at=8,
                          enhanced_effect=StatEffect(stat="hit", delta=1))
        engine = Engine(initial(spec, priest=True), Random(0), lambda _: None)
        with patch.object(engine, "roll_d6", side_effect=[(6,), (1,), (4,)]), patch.object(engine, "roll_die", return_value=2):
            engine.submit(use(engine, target="R1", spend=False))
            self.assertEqual(engine.state.rituals, (Ritual(unit_id="R1", points=6),))
            loss = engine.submit(use(engine, target="R1")).events[0].effect
            self.assertEqual((loss.dice, loss.outcome), ((1, 2), "ritual_lost"))
            resolved = engine.submit(use(engine, target="R1"))
        self.assertEqual(engine.state.rituals[0].points, 0)
        self.assertEqual(resolved.events[-1].effect.modifier.stat, "hit")

    def test_summon_banish_and_v5_replay(self):
        spec = magic_spec(target="self", effect=SummonEffect(reserve_id="training-orb"))
        reserve = ReserveSpec(id="training-orb", name="Training orb", side="red", max_health=3, save=5,
                              base=BaseSize(length_mm=32, width_mm=32))
        state = initial(spec, wizard_gap=20, reserves=(reserve,))
        # The two hero windows are separated by real phase and turn commits.
        with TemporaryDirectory() as directory:
            path = Path(directory) / "replay.jsonl"
            with path.open("w") as stream:
                write = partial(append_record, stream)
                write(AbilityHeader(initial=state))
                engine = Engine(state, Random(0), write)
                with patch.object(engine, "roll_d6", return_value=(4, 4)):
                    engine.submit(use(engine, target="R1", destination=(14.0, 22.0)))
                conjuring = engine.submit(commands(engine, Unbind, "blue"))
                self.assertIsInstance(conjuring.events[-1].effect, ManifestationPlaced)
                summoned = engine.state.get_unit("reserve:training-orb")
                self.assertEqual(summoned.control, 0)
                while engine.state.active_side == "red":
                    engine.submit(choose_actions(engine).actions[-1].command)
                with patch.object(engine, "roll_d6", return_value=(5, 5)):
                    removed = engine.submit(commands(engine, Banish, "blue", caster_id="B1", target_id=summoned.id))
                self.assertIsInstance(removed.events[-1].effect, ManifestationRemoved)
                self.assertIn("training-orb", engine.state.exhausted_reserves)
                with self.assertRaisesRegex(ValueError, "unknown unit"):
                    engine.state.get_unit(summoned.id)
            self.assertEqual(restore(path), engine.state)

    def test_only_referee_can_approve_immutable_runtime_options(self):
        spec = magic_spec(judge_choices=(DamageEffect(amount=2),))
        engine = Engine(initial(spec, wizard_gap=30.01), Random(0), lambda _: None)
        with patch.object(engine, "roll_d6", return_value=(4, 4)):
            engine.submit(use(engine))
        cmd = commands(engine, ResolveMagicJudge, "red", option=2, reason="test out of bounds")
        with self.assertRaisesRegex(ValueError, "only the local referee"):
            engine.submit(cmd)
        with self.assertRaisesRegex(ValueError, "outside the reviewed list"):
            engine.submit(cmd, referee=True)
        result = engine.submit(cmd.model_copy(update={"option": 1, "reason": "reviewed amount", "judge_model": "mock"}), referee=True)
        result = next(event.effect for event in result.events if isinstance(event.effect, MagicResolved))
        self.assertEqual((result.option, result.reason, result.judge_model), (1, "reviewed amount", "mock"))


class CompilerTests(IsolatedAsyncioTestCase):
    async def test_real_exports_and_remote_mismatch_fail_closed(self):
        root = Path(__file__).resolve().parents[1] / "arena" / "fixtures" / "new_recruit"
        red, blue = root / "stormcast-380.json", root / "skaven-380.json"
        local = await compile_exports(red, blue, "test")
        self.assertEqual({entry.name for entry in local.entries}, {"Lightning Blast", "Wither", "Seething Swarm", "Thundershock", "Warpgale"})
        self.assertTrue(any("Warpstone Shards" in issue for issue in local.unresolved))
        judge = DeepSeekJudge("test-key")
        reply = {"choices": [{"message": {"content": '{"answer":"supported","effect":{"kind":"damage","amount":6},"reason":"wrong amount"}'}}]}
        with patch("arena.judge.request_completion", return_value=reply):
            rejected = await compile_exports(red, blue, "rejected", judge)
        self.assertEqual(len(rejected.entries), 0)
        self.assertEqual([row.status for row in judge.calls], ["rejected"] * 5)

    async def test_judge_accepts_reviewed_spells_and_engine_resolves_both(self):
        import json

        from arena.combat_v8 import order_of
        from arena.model import BattleState
        from test_combat_v8 import piece
        from test_formation_play import BOARD

        root = Path(__file__).resolve().parents[1] / "arena" / "fixtures" / "new_recruit"
        red, blue = root / "stormcast-380.json", root / "skaven-380.json"
        local = await compile_exports(red, blue, "local")
        effects = {spec.name: spec.effect.model_dump(mode="json") for spec in local.entries}
        judge = DeepSeekJudge("test-key")
        def respond(_key, _timeout, payload):
            name = json.loads(payload["messages"][1]["content"])["data"]["rule"]
            choice = {"answer": "supported", "effect": effects[name], "reason": "matches locally reviewed effect"}
            return {"choices": [{"message": {"content": json.dumps(choice)}}]}
        with patch("arena.judge.request_completion", side_effect=respond):
            reviewed = await compile_exports(red, blue, "reviewed", judge)
        self.assertEqual(reviewed.entries, local.entries)
        self.assertTrue(all(call.status == "accepted" for call in judge.calls))
        self.assertFalse(any("Guarded Hero" in name or "Musician" in name for name in reviewed.unresolved))

        for name, faction, side, reach in (("Thundershock", "STORMCAST ETERNALS", "red", 12),
                                           ("Warpgale", "SKAVEN", "blue", 18)):
            spec = next(spec for spec in reviewed.entries if spec.name == name)
            caster = piece("wizard", side, 5, 5, keywords=(faction, "WIZARD (1)"))
            enemy = piece("target", "blue" if side == "red" else "red", 6 + reach, 5)
            state = BattleState(board=BOARD, units=(caster, enemy), phase="hero", turn=1,
                                rules_revision=8, active_side=side, ability_pack=reviewed)
            game = Engine(state, Random(0), lambda _: None)
            with patch.object(game, "roll_d6", return_value=(3, 3)):
                game.submit(commands(game, InvokeAbility, side, caster_id=caster.id, target_id=enemy.id, ability_id=spec.id))
            if name == "Thundershock":
                modifier = game.state.modifiers[0]
                self.assertEqual((modifier.stat, modifier.delta, modifier.scope, modifier.expires_on_side),
                                 ("wound", -1, "next_turn", side))
            else:
                self.assertEqual(order_of(game.state, enemy), "last")
