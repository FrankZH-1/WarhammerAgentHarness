import json
from pathlib import Path
from random import Random
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from arena.battle import score
from arena.demo import load_battle
from arena.engine import Engine, apply_event
from arena.model import AttackResolved, Battleplan, DeclareAttack, ModelDamage, React, RecordedEvent, Weapon
from arena.new_recruit import import_roster
from arena.squadplay import update_models


EXPORTS = Path(__file__).resolve().parents[1] / "arena" / "fixtures" / "new_recruit"
RED = EXPORTS / "stormcast-380.json"
BLUE = EXPORTS / "skaven-380.json"


def submit(engine, command_type, side, **fields):
    state = engine.state
    return engine.submit(command_type(id=uuid4().hex, state_version=state.version, window_id=state.window_id,
                                      side=side, **fields))


def attack(engine, attacker, target, dice):
    submit(engine, DeclareAttack, attacker.side, attacker_id=attacker.id, target_id=target.id)
    submit(engine, React, target.side, choice="pass")
    with patch.object(engine, "roll_d6", side_effect=dice):
        return submit(engine, React, attacker.side, choice="pass").events[-1].effect


class NewRecruitTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = load_battle(Battleplan(), red_roster=RED, blue_roster=BLUE)

    def test_raw_exports_and_per_model_loadouts(self):
        self.assertEqual([(source.points, source.game_system_revision) for source in self.state.roster_sources],
                         [(380, 106), (380, 106)])
        self.assertIn("Faction terrain: Gnawhole", self.state.roster_sources[1].deferred)
        self.assertEqual([len(unit.models) for unit in self.state.units], [1, 5, 3, 1, 20, 3])
        liberators = self.state.units[1]
        champion = next(model for model in liberators.models if "Champion" in model.roles)
        hammer = next(model for model in liberators.models if any(slot.name == "Grandhammer" for slot in model.weapons))
        self.assertNotEqual(champion.model_id, hammer.model_id)
        self.assertEqual((champion.weapons[0].name, hammer.weapons[0].weapon.damage), ("Warhammer", 2))
        self.assertEqual(self.state.units[5].models[0].base.width_mm, 35)
        self.assertEqual(self.state.units[3].models[0].weapons[0].weapon.rend, 1)

    def test_partial_upgrade_inside_quantity_group_is_reported(self):
        raw = json.loads(BLUE.read_bytes())
        clanrats = raw["roster"]["forces"][0]["forces"][0]["selections"][1]
        clanrats["selections"][-1]["selections"][0]["number"] = 16
        with self.assertRaisesRegex(ValueError, r"Clanrats.*part of model group"):
            import_roster(json.dumps(raw).encode(), "blue")

    def test_removed_heavy_weapon_is_absent_from_next_attack(self):
        original = self.state.units[1]
        models = tuple(model.model_copy(update={"position": (10, 10 + index * 2)})
                       for index, model in enumerate(original.models[:2]))
        squad = update_models(original.model_copy(update={"max_health": 4}), models)
        opponent = self.state.units[3].model_copy(update={"position": (13, 11), "models": (), "max_health": 30,
                                                           "melee": Weapon(range=3, attacks=1, hit=3, wound=3, damage=2)})
        state = self.state.model_copy(update={"units": (squad, opponent), "phase": "combat", "turn": 1,
                                              "combat_side": "red"})
        engine = Engine(state, Random(12), lambda _: None)
        full = attack(engine, squad, opponent, lambda n: (6,) * n)
        self.assertEqual([(group.weapon, len(group.hits)) for group in full.weapon_rolls], [("Warhammer", 3), ("Grandhammer", 2)])
        incoming = attack(engine, opponent, squad, [(5,), (5,), (1,)])
        self.assertEqual(incoming.removed_model_ids, (models[1].model_id,))
        current = engine.state.get_unit(squad.id)
        self.assertEqual([model.model_id for model in current.living_models], [models[0].model_id])
        # Start a fresh combat phase using the actual state after allocation.
        follow = Engine(engine.state.model_copy(update={"acted_units": ()}), Random(12), lambda _: None)
        remaining = attack(follow, current, engine.state.get_unit(opponent.id), lambda n: (6,) * n)
        self.assertEqual([(group.weapon, len(group.hits)) for group in remaining.weapon_rolls], [("Warhammer", 3)])

    def test_last_standard_bearer_loss_changes_objective_control(self):
        clanrats = self.state.units[4]
        flag = next(model for model in clanrats.models if "Standard Bearer" in model.roles)
        rank = next(model for model in clanrats.models if not model.roles)
        unit = update_models(clanrats.model_copy(update={"max_health": 2}), (
            flag.model_copy(update={"position": (37, 22)}), rank.model_copy(update={"position": (39, 22)}),
        ))
        state = self.state.model_copy(update={"units": (unit,), "phase": "score", "active_side": "blue", "turn": 1})
        self.assertEqual(score(state).objectives[1].control.blue, 3)
        loss = AttackResolved(target_id=unit.id, hit_rolls=(4,), wound_rolls=(5,), save_rolls=(1,), ward_rolls=(),
                              damage_pool=1, blocked_damage=0, damage_allocated=1, target_damage_taken=1,
                              model_damage=(ModelDamage(model_id=flag.model_id, damage_taken=1),),
                              removed_model_ids=(flag.model_id,))
        after = apply_event(state, RecordedEvent(seq=1, effect=loss))
        self.assertEqual(score(after).objectives[1].control.blue, 1)
