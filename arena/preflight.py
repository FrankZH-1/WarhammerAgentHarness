"""Offline roster and deployment diagnostics for formal match preparation."""
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic

from . import aqshy, aqshy_registry
from .deployment_v13 import DeploymentLayout, SearchLimit, deployment_order, in_submission_order, plan_armies
from .deployment_v13 import terrain_reservations, validate_armies
from .formation import Deployment
from .judge import compile_exports, source_rules
from .model import BattleState, Board, FactionTerrainProfile, TerrainSetup
from .new_recruit import SPECIAL_WEAPONS, UnsupportedExport, handled_trait, import_roster
from .roster import Roster, base_catalog, prepare_roster
from .season_v10 import MAP_IDS, preset


def configure(parser):
    for side in ("red", "blue"):
        parser.add_argument(f"--{side}-roster", required=True, type=Path)
    parser.add_argument("--battlepack", default="arena", help="arena, aqshy-2026-27, or an Aqshy snapshot JSON")
    parser.add_argument("--attacker", choices=("red", "blue"))
    parser.add_argument("--red-tactics", nargs=2, choices=aqshy_registry.CARD_IDS)
    parser.add_argument("--blue-tactics", nargs=2, choices=aqshy_registry.CARD_IDS)
    parser.add_argument("--battleplan-id", default=None)
    parser.add_argument("--battlepack-config", type=Path)
    parser.add_argument("--board", type=Path)
    parser.add_argument("--layout", type=Path)
    parser.add_argument("--faction-terrain", type=Path)
    parser.add_argument("--deployment-first", choices=("red", "blue"), default="red")
    parser.add_argument("--deployment", type=Path)
    parser.add_argument("--write-deployment", type=Path)
    parser.add_argument("--budget-seconds", type=float, default=10.)
    parser.add_argument("--points-limit", type=int, default=2000)


def preflight(args):
    issues = []
    armies, profiles, raw_inputs, descriptions, drops, has_heroes = [], [], [], {}, {}, {}
    def issue(status, path, detail):
        issues.append({"status": status, "path": path, "detail": detail})

    if args.points_limit <= 0:
        issue("invalid", "points_limit", "points limit must be positive")

    for side in ("red", "blue"):
        path = getattr(args, f"{side}_roster")
        try:
            data = path.read_bytes()
            document = json.loads(data)
            if "deployment_roster" in document:
                roster = Roster.model_validate_json(json.dumps(document["deployment_roster"]))
                if roster.side != side:
                    raise ValueError("deployment roster has the wrong side")
                prepared = prepare_roster(roster, base_catalog())
                profiles.extend(FactionTerrainProfile.model_validate_json(json.dumps(feature))
                                for feature in document.get("faction_terrain", ()))
                issue("unsupported", f"{side}.roster", "deployment manifest has no reviewed warscrolls or raw export")
                for model in {m.unit_id: m for m in prepared.models}.values():
                    if special := SPECIAL_WEAPONS.get(model.unit_name.casefold()):
                        issue("unsupported", f"{side}.{model.unit_id}.weapons", special)
                points = document.get("points")
                if type(points) is not int or not 0 < points <= args.points_limit:
                    issue("invalid", f"{side}.points", f"invalid declared deployment manifest points {points}")
                description = {"points": points, "input": "deployment_manifest", "source": roster.source}
                drops[side] = document.get("deployment_drops", [
                    {"name": "Deploy Unit", "unit_ids": [unit.id]} for unit in roster.units])
            else:
                raw_inputs.append((side, path))
                loaded = import_roster(data, side, include_faction_terrain=True, rules_revision=13)
                profiles.extend(loaded.faction_terrain)
                prepared = loaded.prepared
                from .rules_v13 import keyword
                has_heroes[side] = any("HERO" in {keyword(tag) for tag in profile.keywords}
                                       for profile in loaded.profiles.values())
                points = prepared.export.points
                description = {"points": points, "input": "new_recruit", "point_breakdown": loaded.point_breakdown}
                drops[side] = loaded.point_breakdown["deployment_drops"]
                if points > args.points_limit:
                    issue("invalid", f"{side}.points", f"{points} exceeds {args.points_limit}")
                abilities = {rule.name for rule in source_rules(document["roster"], side, include_faction_terrain=True)}
                for option in prepared.export.deferred:
                    if " / " not in option and option.rsplit(": ", 1)[-1] not in abilities:
                        issue("unsupported", f"{side}.roster", option)
                for unit, profile in loaded.profiles.items():
                    for group, weapons in profile.group_weapons.items():
                        for slot, weapon in enumerate(weapons):
                            for trait in weapon.traits:
                                if not handled_trait(trait):
                                    issue("unsupported", f"{side}.{unit}.{group}.weapon[{slot}]",
                                          f"{weapon.name}: {trait}")
                for feature in loaded.faction_terrain:
                    if feature.kind == "stormreach_portal":
                        issue("unsupported", f"{side}.{feature.id}", "official Stormreach Portal warscroll abilities require review")
            armies.append(prepared)
            claimed = [key for drop in drops[side] for key in drop["unit_ids"]]
            if len(set(claimed)) != len(claimed) or set(claimed) != {model.unit_id for model in prepared.models}:
                issue("invalid", f"{side}.deployment", "deployment groups must contain every unit exactly once")
            descriptions[side] = {**description, "models": len(prepared.models),
                                  "units": len({model.unit_id for model in prepared.models})}
        except UnsupportedExport as exc:
            issue("unsupported", f"{side}.roster", str(exc))
        except (OSError, TypeError, KeyError, ValueError) as exc:
            issue("invalid", f"{side}.roster", str(exc))

    if len(raw_inputs) == 2:
        try:
            pack = asyncio.run(compile_exports(raw_inputs[0][1], raw_inputs[1][1], "preflight", rules_revision=13))
            for ability in pack.unresolved:
                issue("unsupported", "abilities", ability)
        except (OSError, TypeError, KeyError, ValueError) as exc:
            issue("invalid", "abilities", str(exc))

    report = {"rules_revision": 13, "battlepack": args.battlepack, "battleplan_id": args.battleplan_id,
              "armies": descriptions, "deployment": None, "issues": issues}
    try:
        battleplan, default_board = preset(args.battleplan_id if args.battlepack == "arena" and args.battleplan_id
                                           else MAP_IDS[0])
        from .model import BattlepackConfig
        pack_path = getattr(args, "battlepack_config", None)
        attacker = getattr(args, "attacker", None)
        selected = (getattr(args, "red_tactics", None), getattr(args, "blue_tactics", None))
        tactics = ()
        pack = None
        if pack_path or args.battlepack not in {"arena", aqshy_registry.PACK_ID}:
            if args.board or args.layout or attacker or args.battleplan_id:
                raise ValueError("snapshot already fixes the board, battleplan and attacker")
            if pack_path and args.battlepack != aqshy_registry.PACK_ID:
                raise ValueError("select Aqshy when passing --battlepack-config")
            pack = BattlepackConfig.model_validate_json(Path(pack_path or args.battlepack).read_bytes())
        elif args.battlepack == aqshy_registry.PACK_ID:
            if args.board or args.layout:
                if not args.board or not args.layout:
                    raise ValueError("external geometry verification needs both --board and --layout")
                issue("unsupported", "battlepack", "external geometry has no validated official battleplan snapshot")
            else:
                pack = aqshy_registry.load(args.battleplan_id or aqshy_registry.MAP_IDS[0], attacker or args.deployment_first)
        if pack:
            default_board = aqshy.validate_pack(pack)
            battleplan = aqshy.settings(pack)
            report.update(battlepack=pack.battlepack_id, battleplan_id=pack.plan.id,
                          battlepack_content_sha256=pack.content_sha256)
            if pack.config_version == 2:
                tactics = aqshy_registry.select_cards(*selected)
                report["tactics"] = {side: [row.card_id for row in tactics if row.side == side] for side in ("red", "blue")}
                from .season_v10 import other
                for row in tactics:
                    if row.card_id == "burning_for_vengeance" and has_heroes.get(other(row.side)) is False:
                        issue("invalid", f"{row.side}.tactics", "Burning for Vengeance needs an enemy Hero as its fugitive")
            else:
                issue("unsupported", "battlepack", "core-only Aqshy snapshot has no official battleplan or cards")
        if any(selected) and not tactics:
            raise ValueError("card selection requires an official Aqshy battleplan")
        board = Board.model_validate_json(args.board.read_bytes()) if args.board else default_board
        if args.board and not args.layout and board != default_board:
            issue("unsupported", "board", "external board has no linked deployment and scoring configuration")
        if args.layout:
            layout = DeploymentLayout.model_validate_json(args.layout.read_bytes())
            if args.battlepack == "arena":
                issue("unsupported", "layout", "external battleplan geometry has no linked scoring configuration")
        else:
            layout = DeploymentLayout(territories=battleplan.season.territories,
                                      deployment_zones=battleplan.season.deployment_zones)
        land, zones = layout.areas(board)
        exact = land if pack and pack.config_version == 2 else None
        first = pack.attacker if pack else args.deployment_first
        setup = TerrainSetup.model_validate_json(args.faction_terrain.read_bytes()) if args.faction_terrain else layout.terrain_setup
        if len(armies) == 2:
            config = battleplan.season.model_copy(update={"territories": layout.territories,
                                                         "deployment_zones": layout.deployment_zones})
            state = BattleState(board=board, units=(), rules_revision=13,
                                battleplan=battleplan.model_copy(update={"season": config}))
            setup, reserved = terrain_reservations(state, profiles, setup, first=first)
            steps = deployment_order(drops, setup, first)
            started = monotonic()
            if args.deployment:
                deployment = Deployment.model_validate_json(args.deployment.read_bytes())
                validate_armies(board, armies, zones, deployment, reserved, enemy_territories=exact)
                deployment = in_submission_order(deployment, armies, steps)
                report["deployment"] = {"status": "ok", "mode": "manual", "elapsed_ms": (monotonic() - started) * 1000}
            else:
                result = plan_armies(board, armies, zones, reserved, max_seconds=args.budget_seconds)
                deployment = result.deployment
                report["deployment"] = {key: value for key, value in asdict(result).items() if key != "deployment"}
                report["deployment"]["mode"] = "automatic"
                if result.status != "ok":
                    issue(result.status, "deployment", result.detail)
                else:
                    deployment = in_submission_order(deployment, armies, steps)
                    validate_armies(board, armies, zones, deployment, reserved, enemy_territories=exact)
                    report["deployment"]["elapsed_ms"] = (monotonic() - started) * 1000
            report["deployment"]["terrain_setup"] = setup.model_dump(mode="json")
            report["deployment"]["submission_order"] = steps
            if deployment and args.write_deployment:
                with args.write_deployment.open("x", encoding="utf-8") as stream:
                    stream.write(deployment.model_dump_json(indent=2) + "\n")
    except SearchLimit as exc:
        issue("timeout", "deployment.terrain", str(exc))
        report["deployment"] = {"status": "timeout", "detail": str(exc)}
    except (OSError, TypeError, KeyError, ValueError) as exc:
        issue("invalid", "deployment", str(exc))
        report["deployment"] = {"status": "invalid", "detail": str(exc)}
    report["ok"] = not issues
    return report
