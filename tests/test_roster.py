import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from arena.formation import (
    BasePose, Deployment, Placement, footprint, terrain_elevation, validate_coherency, validate_model_path,
)
from arena.model import Board, Objective, Obstacle, TerrainRegion
from arena.roster import FIXTURES, BaseCatalog, BaseSize, Roster, prepare_roster


def manifest() -> dict:
    return {
        "side": "red", "faction": "Example Guard", "source": "local-test-manifest",
        "units": [{"id": "first", "name": "Harbor guard", "model_count": 5, "groups": [
            {"id": "leader", "count": 1, "roles": ["leader"], "weapons": ["heavy-tool"],
             "base": {"length_mm": 25, "width_mm": 25}},
            {"id": "rank", "count": 4, "weapons": ["short-tool"],
             "base": {"length_mm": 25, "width_mm": 25}},
        ]}],
    }


class RosterTests(TestCase):
    def setUp(self):
        self.catalog = BaseCatalog.model_validate_json((FIXTURES / "base_sizes.json").read_bytes())

    def test_distinct_roster_models_keep_role_weapon_and_identity(self):
        roster = Roster.model_validate_json(json.dumps(manifest()))
        prepared = prepare_roster(roster, self.catalog)
        self.assertEqual(len(prepared.models), 5)
        leader, *rank = prepared.models
        self.assertEqual((leader.model_id, leader.roles, leader.weapons),
                         ("red/first/leader/1", ("leader",), ("heavy-tool",)))
        self.assertEqual(rank[-1].model_id, "red/first/rank/4")
        reversed_groups = roster.units[0].model_copy(update={"groups": tuple(reversed(roster.units[0].groups))})
        reordered = prepare_roster(roster.model_copy(update={"units": (reversed_groups,)}), self.catalog)
        self.assertEqual({model.model_id: model for model in prepared.models},
                         {model.model_id: model for model in reordered.models})

    def test_official_catalog_disambiguates_and_rejects_conflicts(self):
        data = manifest()
        data["faction"] = " stormcast  ETERNALS "
        data["units"] = [{"id": "cavalry", "name": "Stormstrike Palladors", "model_count": 3,
                          "groups": [{"id": "rank", "count": 3, "weapons": ["loadout"]}]}]
        roster = Roster.model_validate_json(json.dumps(data))
        models = prepare_roster(roster, self.catalog).models
        self.assertEqual(models[0].base, BaseSize(length_mm=90, width_mm=52))
        self.assertTrue(models[0].base_source.endswith("#page=22"))
        data["units"][0]["profile"] = "other-season"
        with self.assertRaisesRegex(ValueError, r"cavalry.*other-season.*missing base"):
            prepare_roster(Roster.model_validate_json(json.dumps(data)), self.catalog)
        data["units"][0]["profile"] = "standard"
        data["units"][0]["groups"][0]["base"] = {"length_mm": 92, "width_mm": 52}
        with self.assertRaisesRegex(ValueError, "base conflicts with catalog"):
            prepare_roster(Roster.model_validate_json(json.dumps(data)), self.catalog)

    def test_roster_cli_validates_placement_and_exact_id_set(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest()))
            deployed = root / "deployment.json"
            ids = ["red/first/leader/1", *(f"red/first/rank/{i}" for i in range(1, 5))]
            deployment = Deployment(placements=tuple(Placement(model_id=model_id, position=(8 + index * 1.3, 8))
                                                      for index, model_id in enumerate(ids)))
            deployed.write_text(deployment.model_dump_json())
            args = [sys.executable, "-m", "arena", "roster", "prepare", str(path), "--deployment", str(deployed),
                    "--board", str(FIXTURES / "battle-table.json")]
            result = subprocess.run(args, check=True, capture_output=True, text=True)
            self.assertEqual([row["elevation"] for row in json.loads(result.stdout)["deployment"]], [0] * 5)
            deployed.write_text(deployment.model_copy(update={"placements": deployment.placements[:-1]}).model_dump_json())
            result = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("missing: red/first/rank/4", result.stderr)


class FormationTests(TestCase):
    def setUp(self):
        self.ellipse = BaseSize(length_mm=90, width_mm=52)
        self.circle = BaseSize(length_mm=25, width_mm=25)
        self.board = Board(width=20, height=20, objectives=(Objective(id="point", center=(10, 10), radius=2),),
                           terrain=(TerrainRegion(id="platform", kind="platform", elevation=1.5,
                                                  vertices=((6, 9.8), (11, 9.8), (11, 12.2), (6, 12.2))),))

    def test_ellipse_platform_depends_on_orientation(self):
        centered = BasePose(position=(8.5, 11))
        self.assertEqual(terrain_elevation(self.board, footprint(self.ellipse, centered)), 1.5)
        turned = centered.model_copy(update={"angle_degrees": 90})
        with self.assertRaisesRegex(ValueError, "one flat level"):
            terrain_elevation(self.board, footprint(self.ellipse, turned))

    def test_swept_rotation_hits_obstacle_even_when_both_poses_are_clear(self):
        wall = Obstacle(name="rotation obstacle", vertices=((5.99, 5.99), (6.11, 5.99), (6.11, 6.11), (5.99, 6.11)))
        board = self.board.model_copy(update={"obstacles": (wall,)})
        start = BasePose(position=(5, 5))
        finish = BasePose(position=(5, 5), angle_degrees=90)
        self.assertEqual(validate_model_path(board, self.ellipse, (start, start), 0, {}), 0)
        self.assertEqual(validate_model_path(board, self.ellipse, (finish, finish), 0, {}), 0)
        with self.assertRaisesRegex(ValueError, "rotation obstacle"):
            validate_model_path(board, self.ellipse, (start, finish), 3, {})

    def test_squad_neighbours_and_whole_group_connectivity(self):
        def shapes(points):
            return {str(i): footprint(self.circle, BasePose(position=point)) for i, point in enumerate(points)}

        validate_coherency(shapes([(index * 1.3, 0) for index in range(5)]), 0.5, 7)
        with self.assertRaisesRegex(ValueError, "needs 2 neighbours"):
            validate_coherency(shapes([(index * 1.3, 0) for index in range(7)]), 0.5, 7)
        validate_coherency(shapes([(column * 1.3, row * 1.3) for column in range(10) for row in range(2)]), 0.5, 7)
        disconnected = [(offset + column * 1.3, row * 1.3)
                        for offset in (0, 6) for column in range(2) for row in range(2)]
        with self.assertRaisesRegex(ValueError, "one connected group"):
            validate_coherency(shapes(disconnected), 0.5, 7)
