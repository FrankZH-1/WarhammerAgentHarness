import argparse
import asyncio
import json
from pathlib import Path

from .agent import ModelServiceError, read_api_key
from .demo import DEFAULT_SEED, run_demo
from .formation import Deployment, validate_deployment
from .judge import DeepSeekJudge, compile_exports
from .match_cli import configure, match
from .model import BattleState, Board, State
from .preflight import configure as configure_preflight, preflight
from .render import render
from .replay import restore
from .roster import FIXTURES as ROSTER_FIXTURES, Roster, load_roster
from .tts.playback import play
from .tts.table import write_save
from .tts.transport import Bridge


def print_state(state: State) -> None:
    round_status = f"Round {state.battle_round} | Turn {state.turn} | " if isinstance(state, BattleState) else ""
    print(f"{round_status}Event {state.version} | {state.phase} | VP red {state.vp.red} : {state.vp.blue} blue")
    if isinstance(state, BattleState) and state.glorious_victory:
        result = state.glorious_victory
        print(f"Glorious Victory | {result.winner} {result.result} victory" if result.winner else "Glorious Victory | draw")
    print("Health: " + ", ".join(f"{unit.id} {unit.health}/{unit.max_health}" for unit in state.units))


async def inspect_tts() -> None:
    async with Bridge() as bridge:
        status = await bridge.request("inspect")
    print(json.dumps(status, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run or replay the local tabletop prototype.")
    subcommands = parser.add_subparsers(dest="mode", required=True)
    demo = subcommands.add_parser("demo", help="run the scripted demonstration")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--output", type=Path, default=Path("output/phase1"))
    replay = subcommands.add_parser("replay", help="restore a recorded match")
    replay.add_argument("journal", type=Path)
    replay.add_argument("--image", type=Path)

    roster = subcommands.add_parser("roster", help="prepare and validate the local deployment format")
    roster_commands = roster.add_subparsers(dest="roster_mode", required=True)
    roster_commands.add_parser("schema", help="print the local normalized roster JSON Schema")
    prepare = roster_commands.add_parser("prepare", help="resolve model IDs, equipment and base sizes")
    prepare.add_argument("manifest", type=Path)
    prepare.add_argument("--side", choices=("red", "blue"), help="assign the side of a New Recruit export")
    prepare.add_argument("--base-catalog", type=Path, default=ROSTER_FIXTURES / "base_sizes.json")
    prepare.add_argument("--board", type=Path)
    prepare.add_argument("--deployment", type=Path)

    abilities = subcommands.add_parser("abilities", help="compile a candidate ability pack for review")
    ability_commands = abilities.add_subparsers(dest="ability_mode", required=True)
    compile_pack = ability_commands.add_parser("compile", help="read two New Recruit exports and write an ability pack")
    compile_pack.add_argument("red", type=Path)
    compile_pack.add_argument("blue", type=Path)
    compile_pack.add_argument("--rules", type=int, choices=(10, 11, 12, 13), default=10)
    compile_pack.add_argument("--version", required=True)
    compile_pack.add_argument("--output", type=Path, required=True)
    compile_pack.add_argument("--judge-model", help="use a separate DeepSeek Judge for verified primitives")

    tts = subcommands.add_parser("tts", help="use the local Tabletop Simulator bridge")
    tts_commands = tts.add_subparsers(dest="tts_mode", required=True)
    create = tts_commands.add_parser("make-save", help="write a separate Arena test save")
    create.add_argument("path", type=Path)
    tts_commands.add_parser("inspect", help="read the current Arena table and HUD")
    playback = tts_commands.add_parser("play", help="play a journal on the Arena table")
    playback.add_argument("journal", type=Path)
    playback.add_argument("--pace", type=float, default=0.45)
    playback.add_argument("--paused", action="store_true", help="start paused for step-by-step playback")
    playback.add_argument("--verify-reconnect", action="store_true")
    configure(subcommands.add_parser("match", help="play a five-round or short match"))
    configure_preflight(subcommands.add_parser("preflight", help="audit local roster and deployment inputs"))
    from .brain import session
    session_parser = subcommands.add_parser("session", help="manage a local replay-backed v13 session")
    session_parser.error = session.parser_error
    session.configure(session_parser)
    args, extra = parser.parse_known_args()
    if args.mode == "session":
        if extra:
            session.parser_error("unrecognized arguments")
        raise SystemExit(session.dispatch(args))
    if extra:
        parser.error("unrecognized arguments: " + " ".join(extra))

    try:
        if args.mode == "demo":
            result = run_demo(args.output, args.seed)
            print_state(result.final)
            print(f"Replay verified. Mock spectator reconnected: {result.spectator_reconnected}")
            print(f"Artifacts: {args.output.resolve()}")
        elif args.mode == "replay":
            state = restore(args.journal)
            print_state(state)
            if args.image is not None:
                args.image.parent.mkdir(parents=True, exist_ok=True)
                render(state, args.image)
        elif args.mode == "match":
            print_state(asyncio.run(match(args)))
        elif args.mode == "preflight":
            result = preflight(args)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            if not result["ok"]:
                parser.exit(1)
        elif args.mode == "roster":
            if args.roster_mode == "schema":
                print(json.dumps(Roster.model_json_schema(), indent=2, ensure_ascii=False))
            else:
                if (args.board is None) != (args.deployment is None):
                    raise ValueError("pass --board and --deployment together")
                prepared = load_roster(args.manifest, args.base_catalog, side=args.side)
                result = prepared.model_dump(mode="json")
                if args.deployment is not None:
                    board = Board.model_validate_json(args.board.read_bytes())
                    deployment = Deployment.model_validate_json(args.deployment.read_bytes())
                    landed = validate_deployment(board, prepared, deployment)
                    result["deployment"] = [model.model_dump(mode="json") for model in landed]
                print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.mode == "abilities":
            if args.output.exists():
                raise ValueError("ability pack output already exists")
            if args.rules >= 12 and args.judge_model:
                raise ValueError(f"v{args.rules} ability compilation uses the local reviewed directory")
            judge = DeepSeekJudge(read_api_key(), args.judge_model) if args.judge_model else None
            pack = asyncio.run(compile_exports(args.red, args.blue, args.version, judge, rules_revision=args.rules))
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(pack.model_dump_json(indent=2) + "\n")
            if judge:
                usage = args.output.with_name(args.output.stem + "-judge.json")
                with usage.open("x", encoding="utf-8") as stream:
                    json.dump([call.model_dump(mode="json") for call in judge.calls], stream, indent=2)
            print(f"Candidate {args.output.resolve()} | {(len(pack.reviewed_rules) or len(pack.entries) + len(pack.warscroll_abilities))} supported | {len(pack.unresolved)} deferred")
        elif args.tts_mode == "make-save":
            write_save(args.path)
            print(f"Arena test save: {args.path.resolve()}")
        elif args.tts_mode == "inspect":
            asyncio.run(inspect_tts())
        else:
            print_state(asyncio.run(play(args.journal, args.pace, args.verify_reconnect, paused=args.paused)))
    except (EOFError, ModelServiceError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
