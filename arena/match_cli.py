import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import datetime
import json
from math import ceil, isfinite
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from . import season_v10
from .agent import DEFAULT_MODEL, DeepSeekPlayer, ModelChoice, estimate_cost_usd, read_api_key
from .battle import decision_side
from .brain.llm import BrainBudget, DeepSeekClient
from .brain.operational import PROFILES, THINKING, OperationalPlanner
from .brain.player import BrainPlayer, summarize as summarize_brain
from .demo import DEFAULT_SEED, load_battle, load_scenario
from .prompt import MatchPrompt
from .formation import Deployment
from .judge import DeepSeekJudge, compile_exports
from . import aqshy_registry
from .live import ScriptPlayer, TerminalPlayer, run_match
from .magic import spec_for
from .model import AbilityPack, Battleplan, BattleState, LiveState, ReserveArrival, ResolveMagicJudge, ResolveRuling, Side
from .render import render
from .tool_agent import ToolAgentPlayer, build_prompt
from .tts.playback import TTSPresenter
from .tts.player import TTSPlayer
from .tts.transport import Bridge


def configure(parser: argparse.ArgumentParser) -> None:
    players = ("script", "terminal", "tts", "ai", "tool-ai", "brain")
    parser.add_argument("--red", choices=players, default="script")
    parser.add_argument("--blue", choices=players, default="script")
    parser.add_argument("--brain-profile", choices=PROFILES, default="pure-search",
                        help="BrainAgent profile (default: pure-search, offline)")
    parser.add_argument("--thinking", choices=THINKING, default="auto", help="BrainAgent L2 thinking mode")
    parser.add_argument("--brain-vision", action="store_true", help="attach an in-memory PNG to BrainAgent L2 prompts")
    parser.add_argument("--brain-budget-usd", type=float, help="combined peak USD cap for both BrainAgent sides")
    parser.add_argument("--tts", action="store_true", help="show the match on the local TTS table")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--vision", action="store_true", help="send the in-memory tactical PNG to the model")
    parser.add_argument("--timeout", type=float, default=35, help="model request timeout in seconds")
    parser.add_argument("--pace", type=float, default=0.25, help="minimum TTS interval between events")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--short", action="store_true", help="use the older two-turn scenario")
    parser.add_argument("--rules", type=int, choices=(8, 9, 10, 11, 12, 13), default=9, help="five-round rules revision")
    parser.add_argument("--battlepack", help="aqshy-2026-27 or an offline Aqshy snapshot JSON")
    parser.add_argument("--attacker", choices=("red", "blue"))
    parser.add_argument("--battleplan-id", choices=(*season_v10.MAP_IDS, *aqshy_registry.MAP_IDS))
    parser.add_argument("--seize-vp-threshold", type=int, help="original v10 double-turn threshold, default 11 VP")
    parser.add_argument("--red-tactics", nargs=2, choices=(*season_v10.CARD_IDS, *aqshy_registry.CARD_IDS))
    parser.add_argument("--blue-tactics", nargs=2, choices=(*season_v10.CARD_IDS, *aqshy_registry.CARD_IDS))
    parser.add_argument("--battleplan", type=Path, help="JSON settings for the five-round situation")
    parser.add_argument("--board", type=Path, help="JSON board with 2.5D terrain regions")
    parser.add_argument("--red-roster", type=Path, help="native or New Recruit JSON roster for red")
    parser.add_argument("--blue-roster", type=Path, help="native or New Recruit JSON roster for blue")
    parser.add_argument("--faction-terrain", type=Path, help="v12 JSON initial terrain placements and army trait grants")
    parser.add_argument("--deployment", type=Path, help="read exact placements for the imported models")
    parser.add_argument("--reserves", type=Path, help="v9 JSON mapping unit IDs to reserve arrival rules")
    parser.add_argument("--referee", choices=("terminal",), help="allow a local human to resolve unauthored abilities")
    parser.add_argument("--call-limit", type=int, help="maximum DeepSeek requests per side per match")
    parser.add_argument("--tool-rounds", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--ability-pack", type=Path, help="select a reviewed ability pack for this match")
    parser.add_argument("--judge-model", help="DeepSeek model for runtime windows with reviewed options")
    parser.add_argument("--choose-casualties", action="store_true", help="ask the defender to choose casualties after dice")
    parser.add_argument("--output", type=Path, help="directory for this match's replay and metrics")


def summarize(rows: list[dict], wall_seconds: float | None, *, tools=(), windows=()) -> dict:
    requests = [row for row in rows if row["status"] not in {"fallback", "budget_blocked"}]
    accepted = sum(row["status"] == "accepted" for row in requests)
    baseline = [row for row in requests if row.get("player") != "tool-ai"]
    retries = len(baseline) - len({(row["side"], row["window"]) for row in baseline})
    retries += sum(bool(row.get("retry")) for row in requests if row.get("player") == "tool-ai")
    commits = sum(row["status"] in {"accepted", "commit_pending"} or
                  (row.get("player") == "tool-ai" and "commit_id" in row) for row in requests)
    attempted_commits = commits + sum(row["status"] == "rejected" for row in baseline)
    repairs = [row["offset_inches"] for row in tools if row.get("status") == "repaired" and not row.get("repeat")]
    def p95(records):
        values = sorted(row["latency_ms"] for row in records)
        return values[ceil(.95 * len(values)) - 1] if values else None
    totals = {}
    for key in ("prompt_tokens", "cached_tokens", "uncached_input_tokens", "completion_tokens", "latency_ms"):
        known = [row[key] for row in requests if type(row.get(key)) in ((int, float) if key == "latency_ms" else (int,))]
        if key == "latency_ms":
            totals["latency_p95_ms"] = sorted(known)[ceil(.95 * len(known)) - 1] if known else None
            totals["latency_ms_reported_calls"] = len(known)
            continue
        totals[key] = sum(known) if known else None
        totals[f"{key}_reported_calls"] = len(known)
    estimates = [estimate for row in requests if (estimate := estimate_cost_usd(row)) is not None]
    cost = None
    if requests and len(estimates) == len(requests):
        cost = {
            "off_peak": round(sum(low for low, _ in estimates), 9),
            "peak": round(sum(high for _, high in estimates), 9),
        }
    paired = [(row["prompt_tokens"], row["cached_tokens"]) for row in requests
              if type(row.get("prompt_tokens")) is int and type(row.get("cached_tokens")) is int
              and 0 <= row["cached_tokens"] <= row["prompt_tokens"]]
    paired_total = sum(prompt for prompt, _ in paired)
    totals["cache_hit_rate"] = sum(hit for _, hit in paired) / paired_total if paired_total else None
    totals["cache_hit_rate_reported_calls"] = len(paired)
    totals["estimated_cost_reported_calls"] = len(estimates)
    return {
        "wall_seconds": round(wall_seconds, 3) if wall_seconds is not None else None,
        "model_calls": len(requests), "model_accepted": accepted,
        "model_legal_rate": accepted / attempted_commits if attempted_commits else None,
        "tool_calls": len(tools), "tool_legal_rate": sum(row["valid"] for row in tools) / len(tools) if tools else None,
        "tool_latency_p95_ms": p95(tools), "window_latency_p95_ms": p95(windows),
        "repaired_proposals": len(repairs), "mean_repair_inches": sum(repairs) / len(repairs) if repairs else None,
        "max_repair_inches": max(repairs, default=None),
        "budget_clamps": sum(bool(row.get("clamped_to_budget")) and row.get("status") == "repaired"
                             and not row.get("repeat") for row in tools),
        "search_timeouts": sum(row.get("status") == "search_exhausted" for row in tools),
        "model_retries": retries,
        "fallback_windows": sum(row["status"] == "fallback" for row in rows),
        "judge_calls": 0, "estimated_cost_usd": cost, **totals,
    }


async def terminal_ruling(state: BattleState) -> ResolveRuling:
    assert state.ruling is not None
    print(f"Referee needed for {state.ruling.unit_id}: {state.ruling.ability_id}", flush=True)
    while True:
        stat = (await asyncio.to_thread(input, "Apply +1 to hit/wound/save, or skip> ")).strip().lower()
        if stat not in {"hit", "wound", "save", "skip"}:
            continue
        reason = (await asyncio.to_thread(input, "Ruling reason> ")).strip()
        if 1 <= len(reason) <= 240:
            return ResolveRuling(id=uuid4().hex, state_version=state.version, window_id=state.window_id,
                                 side=state.active_side, stat=None if stat == "skip" else stat, reason=reason)
        print("Enter a reason of 1 to 240 characters.", flush=True)


async def terminal_magic(state: BattleState) -> ResolveMagicJudge:
    ticket = state.magic
    assert ticket is not None
    caster = state.get_unit(ticket.caster_id)
    spec = spec_for(state, caster, ticket.ability_id)
    print(f"Manual ruling: {spec.name}. 0 skips the effect.", flush=True)
    for index, effect in enumerate(spec.judge_choices, start=1):
        print(f"  {index}. {effect.model_dump_json()}", flush=True)
    while True:
        raw = (await asyncio.to_thread(input, "Reviewed option> ")).strip()
        if not raw.isdigit() or not 0 <= int(raw) <= len(spec.judge_choices):
            continue
        reason = (await asyncio.to_thread(input, "Ruling reason> ")).strip()
        if 1 <= len(reason) <= 240:
            return ResolveMagicJudge(id=uuid4().hex, state_version=state.version, window_id=state.window_id,
                                     side=caster.side, option=int(raw), reason=reason)


async def match(args: argparse.Namespace, *, brain_transport=None, brain_renderer=None, brain_budget=None) -> LiveState:
    if not isfinite(args.pace) or args.pace < 0:
        raise ValueError("pace must be finite and nonnegative")
    if not isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    if args.faction_terrain and (args.short or args.rules < 12):
        raise ValueError("faction terrain setup requires --rules 12 or later")
    brain_enabled = "brain" in (args.red, args.blue)
    brain_profile = getattr(args, "brain_profile", "pure-search")
    l2_enabled = brain_enabled and brain_profile in PROFILES[1:]
    if args.short and brain_enabled:
        raise ValueError("brain requires a five-round battle")
    if args.short and "tool-ai" in (args.red, args.blue):
        raise ValueError("tool-ai requires a five-round battle")
    if args.short and any((args.battleplan, args.board, args.red_roster, args.blue_roster, args.deployment, args.referee, args.ability_pack,
                           args.judge_model, args.choose_casualties, args.reserves)):
        raise ValueError("battleplan, board, rosters and referee are available in the five-round ruleset")
    if (args.battleplan_id or args.red_tactics or args.blue_tactics or args.seize_vp_threshold is not None) and (args.short or args.rules < 10):
        raise ValueError("season battleplans and tactics require --rules 10 or later")
    if args.battlepack and (args.short or args.rules != 13 or args.seize_vp_threshold is not None):
        raise ValueError("Aqshy requires --rules 13 and its own priority rules")
    if not args.battlepack and (args.attacker or args.battleplan_id in aqshy_registry.MAP_IDS):
        raise ValueError("this battleplan or attacker requires --battlepack aqshy-2026-27")
    if not args.short and args.rules >= 10 and (args.board or args.battleplan):
        raise ValueError("v10 maps are selected with --battleplan-id")
    if args.judge_model and not args.short and args.rules >= 12:
        raise ValueError("this rules revision uses the local reviewed ability directory")
    if args.judge_model and not args.ability_pack:
        raise ValueError("runtime Judge requires an ability pack with reviewed options")
    call_limit = args.call_limit if args.call_limit is not None else (24 if args.short else 90)
    if call_limit <= 0:
        raise ValueError("call limit must be positive")
    initial = None
    if not args.short:
        battleplan = Battleplan.model_validate_json(args.battleplan.read_bytes()) if args.battleplan else Battleplan()
        season_board, tactics = None, ()
        if args.battlepack:
            from . import aqshy
            from .model import BattlepackConfig
            if args.battlepack == aqshy_registry.PACK_ID:
                pack = aqshy_registry.load(args.battleplan_id or aqshy_registry.MAP_IDS[0], args.attacker or "red")
            else:
                if args.battleplan_id or args.attacker:
                    raise ValueError("snapshot already fixes the battleplan and attacker")
                pack = BattlepackConfig.model_validate_json(Path(args.battlepack).read_bytes())
            season_board, battleplan = aqshy.validate_pack(pack), aqshy.settings(pack)
            if pack.config_version == 2:
                tactics = aqshy_registry.select_cards(args.red_tactics, args.blue_tactics)
            elif args.red_tactics or args.blue_tactics:
                raise ValueError("official tactics require an official Aqshy snapshot")
        elif args.rules >= 10:
            threshold = 11 if args.seize_vp_threshold is None else args.seize_vp_threshold
            battleplan, season_board = season_v10.preset(args.battleplan_id or season_v10.MAP_IDS[0], threshold=threshold)
            tactics = season_v10.select_cards(battleplan.season, args.red_tactics or ("midline", "charge-and-claim"),
                                             args.blue_tactics or ("wings", "defence"))
        deployment = Deployment.model_validate_json(args.deployment.read_bytes()) if args.deployment else None
        reserves = TypeAdapter(dict[str, ReserveArrival]).validate_json(args.reserves.read_bytes()) if args.reserves else None
        from .model import TerrainSetup
        terrain_setup = TerrainSetup.model_validate_json(args.faction_terrain.read_bytes()) if args.faction_terrain else None
        initial = load_battle(battleplan, args.board, red_roster=args.red_roster, blue_roster=args.blue_roster,
                              deployment=deployment, reserve_rules=reserves, rules_revision=args.rules,
                              season_board=season_board, tactics=tactics, terrain_setup=terrain_setup)
        if args.rules < 9 and any(unit.location != "field" for unit in initial.units):
            raise ValueError("deployment reserves require v9")
        if args.choose_casualties or "terminal" in (args.red, args.blue):
            initial = initial.model_copy(update={"choose_casualties": True})
        if args.ability_pack:
            pack = AbilityPack.model_validate_json(args.ability_pack.read_bytes())
            if pack.source_hashes and pack.source_hashes != tuple(source.source_sha256 for source in initial.roster_sources):
                raise ValueError("ability pack was compiled for different roster files")
            for ability in pack.season_abilities:
                if initial.get_unit(ability.owner_id).side != ability.side:
                    raise ValueError(f"ability {ability.id} belongs to a unit on the wrong side")
            if args.rules >= 11:
                for ability in pack.warscroll_abilities:
                    if ability.owner_id and initial.get_unit(ability.owner_id).side != ability.side:
                        raise ValueError(f"ability {ability.id} belongs to a unit on the wrong side")
            for spec in pack.entries:
                if spec.owner_id and initial.get_unit(spec.owner_id).side != spec.side:
                    raise ValueError(f"ability {spec.id} belongs to a unit on the wrong side")
            initial = initial.model_copy(update={"ability_pack": pack})
            approved = len(pack.entries) + (len(pack.season_abilities) if args.rules >= 10 else 0)
            if args.rules >= 11:
                approved += len(pack.warscroll_abilities)
            if args.rules >= 12:
                approved = len(pack.reviewed_rules)
            print(f"Ability pack {pack.version}: {approved} approved entries, {len(pack.unresolved)} deferred", flush=True)
        elif (battleplan.battlepack and battleplan.battlepack.config_version == 2
              and len(initial.roster_sources) == 2):
            pack = await compile_exports(args.red_roster, args.blue_roster, "aqshy-local-v13", rules_revision=13)
            if pack.unresolved:
                raise ValueError(f"official match has unsupported roster abilities: {', '.join(pack.unresolved)}")
            initial = initial.model_copy(update={"ability_pack": pack})
        for source in initial.roster_sources:
            count = sum(len(unit.models) for unit in initial.units if unit.side == source.side)
            print(f"{source.side.upper()} {source.faction}: {source.points} exported points, {count} models"
                  f" | {len(source.deferred)} deferred rules or options", flush=True)
    shared_prompt = None
    if "ai" in (args.red, args.blue):
        prompt_state = initial or LiveState.model_validate(load_scenario().model_dump())
        shared_prompt = MatchPrompt.build(prompt_state, ModelChoice.model_json_schema())
    tool_prompt = build_prompt(initial) if "tool-ai" in (args.red, args.blue) else None
    uses_legacy_key = {"ai", "tool-ai"} & {args.red, args.blue} or args.judge_model
    api_key = read_api_key() if uses_legacy_key or (l2_enabled and brain_transport is None) else ""
    if l2_enabled:
        cap = getattr(args, "brain_budget_usd", None)
        if brain_budget is not None and cap is not None:
            raise ValueError("provide either --brain-budget-usd or an injected BrainBudget")
        brain_budget = brain_budget if brain_budget is not None else BrainBudget(
            total_usd=cap, max_calls=2 * call_limit, max_calls_per_side=call_limit)
        brain_client = DeepSeekClient(api_key=api_key if brain_transport is None else "",
                                     transport=brain_transport, timeout=args.timeout)
    judge = DeepSeekJudge(api_key, args.judge_model, args.timeout) if args.judge_model else None
    if brain_enabled:
        folder = "brain_b3a" if l2_enabled else "brain_b2a"
    elif not args.short and args.rules >= 10:
        folder = {10: "phase5b", 11: "phase5c", 12: "phase5d", 13: "phase5e"}[args.rules]
    elif tool_prompt:
        folder = "phase4"
    else:
        folder = "phase3" if args.short else "phase3c2" if args.ability_pack else "phase3b"
    output = args.output or Path("output", folder) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True, exist_ok=True)
    async with AsyncExitStack() as stack:
        presenter = None
        if args.tts or "tts" in (args.red, args.blue):
            bridge = await stack.enter_async_context(Bridge())
            presenter = TTSPresenter(bridge, args.pace)
            stack.push_async_callback(presenter.close)
        players = {}
        modes: tuple[tuple[Side, str], ...] = (("red", args.red), ("blue", args.blue))
        roster_bytes = ({side: path.read_bytes() for side, path in (
            ("red", args.red_roster), ("blue", args.blue_roster)) if path is not None} if brain_enabled else None)
        for side, mode in modes:
            match mode:
                case "script":
                    players[side] = ScriptPlayer()
                case "brain":
                    operational = OperationalPlanner(
                        brain_client, brain_budget, profile=brain_profile, model=args.model,
                        thinking=getattr(args, "thinking", "auto"), vision=getattr(args, "brain_vision", False),
                        renderer=brain_renderer, roster_bytes=roster_bytes,
                    ) if l2_enabled else None
                    players[side] = BrainPlayer(side, profile=brain_profile, roster_bytes=roster_bytes,
                                                operational=operational)
                case "terminal":
                    players[side] = TerminalPlayer()
                case "tts":
                    assert presenter is not None
                    players[side] = TTSPlayer(presenter)
                case "tool-ai":
                    players[side] = ToolAgentPlayer(
                        api_key, args.model, timeout=args.timeout, call_limit=call_limit if args.call_limit else 240,
                        presenter=presenter, system=tool_prompt, rounds=args.tool_rounds)
                case "ai":
                    players[side] = DeepSeekPlayer(
                        api_key, args.model, vision=args.vision, timeout=args.timeout, call_limit=call_limit,
                        presenter=presenter, match_prompt=shared_prompt,
                    )
        journal = output / "replay.jsonl"
        if journal.exists() or (output / "metrics.json").exists():
            raise ValueError("the output directory already contains a match")
        wall_seconds = None
        try:
            print(f"Replay: {journal.resolve()}", flush=True)
            referee = terminal_ruling if args.referee == "terminal" else None
            magic_referee = terminal_magic if referee else None
            runtime_judge = judge.runtime if judge else None
            if brain_enabled and (referee or runtime_judge):
                def note_referee(callback):
                    if callback is None:
                        return None

                    async def delegate(snapshot):
                        player = players[decision_side(snapshot)]
                        if isinstance(player, BrainPlayer):
                            player.record_referee(snapshot)
                        return await callback(snapshot)

                    return delegate

                referee = note_referee(referee)
                magic_referee = note_referee(magic_referee)
                runtime_judge = note_referee(runtime_judge)
            state, wall_seconds = await run_match(journal, players, args.seed, presenter,
                                                  initial=initial, referee=referee, runtime_judge=runtime_judge,
                                                  magic_referee=magic_referee)
            render(state, output / "final.png")
        finally:
            rows = [
                row for player in players.values()
                if isinstance(player, DeepSeekPlayer) for row in player.calls
            ]
            tools = [row for player in players.values() if isinstance(player, ToolAgentPlayer) for row in player.tool_rows]
            windows = [row for player in players.values() if isinstance(player, ToolAgentPlayer) for row in player.window_rows]
            summary = summarize(rows, wall_seconds, tools=tools, windows=windows)
            judge_rows = [call.model_dump(mode="json") for call in judge.calls] if judge else []
            summary["judge_calls"] = len(judge_rows)
            metrics = {"summary": summary, "calls": rows, "judge": judge_rows, "tools": tools, "windows": windows}
            if brain_enabled:
                brains = tuple(player for player in players.values() if isinstance(player, BrainPlayer))
                metrics["brain_metrics"] = summarize_brain(brains)
                trace = [row for player in brains if player.operational is not None for row in player.operational.trace]
                trace.sort(key=lambda row: int(row["window_id"].rsplit(":", 1)[1]))
                with (output / "brain_trace.jsonl").open("w", encoding="utf-8") as stream:
                    for row in trace:
                        stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            (output / "metrics.json").write_text(
                json.dumps(metrics, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if rows:
            print(f"Model calls {summary['model_calls']} | accepted {summary['model_accepted']} "
                  f"| fallbacks {summary['fallback_windows']}", flush=True)
            if (cost := summary["estimated_cost_usd"]) is not None:
                print(f"Estimated API cost ${cost['off_peak']:.6f}–${cost['peak']:.6f} USD", flush=True)
        return state
