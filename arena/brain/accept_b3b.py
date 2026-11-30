"""Explicitly authorized, paid Flash acceptance. Unit tests never enter main()."""
import argparse
import asyncio
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import partial
import json
from pathlib import Path
from random import Random
from statistics import median
from tempfile import mkdtemp
from time import monotonic
from urllib.request import build_opener
from unittest.mock import patch

from .. import match_cli
from ..agent import DEFAULT_MODEL, read_api_key
from ..engine import Engine
from ..live import choose_actions
from ..render import render_png
from ..replay import restore
from ..tool_agent import BudgetExhausted, ToolAgentPlayer
from .accept_b2a import FIXTURES, MAPS
from .llm import BrainBudget, CallAudit, DeepSeekClient, LLMError, Usage, _NoRedirect, build_request
from .operational import (OperationalPlanner, _dynamic, _system, actor_of, retry_output_budget, retry_phase_contract,
                          targets_of)
from .player import BrainPlayer
from .probe import OFFICIAL, ROOT, move_window, recorded_action, rosters


LADDER = (
    ("text", False, "low", False, 600),
    ("thinking-low", True, "low", False, 2048),
    ("thinking-high", True, "high", False, 2048),
    ("thinking-png", True, "low", True, 2048),
)


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


class MeasuredHTTP:
    def __init__(self):
        self.first_byte_ms = None

    def __call__(self, request, timeout):
        start = monotonic()
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            first = response.read(1)
            self.first_byte_ms = (monotonic() - start) * 1_000 if first else None
            return json.loads(first + response.read())


def fixed_windows():
    shooting, _ = recorded_action(OFFICIAL, lambda row: row["command"]["window_id"].split(":")[-2] == "shooting"
                                  and row["command"]["kind"] in {"begin_attack", "declare_attack"})
    return tuple(choose_actions(Engine(state, Random(12), lambda _: None))
                 for state in (move_window(OFFICIAL), shooting))


def actionable_ids(decision, plan):
    if plan is None:
        return 0
    actors = set(decision.movable) | {actor_of(row.command, decision.state) for row in decision.actions}
    targets = {key for row in decision.actions for key in targets_of(row.command)}
    return len(actors & set(plan["activation_order"])) + len(targets & set(plan["focus_fire_order"]))


def probe_call(key, budget, decision, system, config, timeout, *, repair=False):
    label, thinking, effort, vision, max_tokens = config
    state = decision.state
    data = build_request(system, _dynamic(decision), model=DEFAULT_MODEL, thinking=thinking,
                         reasoning_effort=effort, png=render_png(state) if vision else None, max_tokens=max_tokens)
    if repair:
        data = retry_phase_contract(data)
    transport = MeasuredHTTP()
    client = DeepSeekClient(api_key=key, transport=transport, timeout=timeout)
    audit = CallAudit()
    start = monotonic()
    error = None
    plan = None
    try:
        plan = client.phase_plan(data, state, decision.side, budget, audit=audit)
    except LLMError as exc:
        error = exc
    recorded = audit.data
    reason = error.reason if error else None
    serialized = plan.model_dump(mode="json") if plan else None
    return {
        "configuration": label, "thinking": thinking, "effort": effort if thinking else None, "vision": vision,
        "max_tokens": max_tokens, "window": state.window_id, "phase": state.phase, "side": decision.side,
        "first_byte_ms": transport.first_byte_ms, "llm_ms": (monotonic() - start) * 1_000,
        "reason": reason, "http_status": error.status if error else None, "sent": audit.sent,
        "json_valid": reason in (None, "schema_error", "invalid_plan", "missing_usage"),
        "schema_valid": reason in (None, "invalid_plan", "missing_usage"),
        "state_ids_valid": reason in (None, "missing_usage"), "actionable_ids": actionable_ids(decision, serialized),
        "plan": serialized,
        "unconfirmed_reserved_usd": recorded.get("reserved_peak_usd", 0.) if recorded.get("confirmed_peak_usd") is None else 0.,
        **recorded,
    }


def ladder_run(key, output, timeout, *, configs=LADDER, previous=()):
    output.mkdir(parents=True, exist_ok=True)
    budget = BrainBudget(total_usd=None)
    decisions = fixed_windows()
    system = _system(decisions[0].state, rosters())
    rows = list(previous)
    for config in configs:
        for decision in decisions:
            row = probe_call(key, budget, decision, system, config, timeout)
            rows.append(row)
            write_json(output / "ladder.json", rows)
            print(f"{config[0]} {decision.state.phase}: {row['reason'] or 'valid'} "
                  f"({row['llm_ms'] / 1000:.2f}s)", flush=True)
    return rows


def retry_ladder(key, output, timeout, rows):
    budget = BrainBudget(total_usd=None)
    decisions = {decision.state.phase: decision for decision in fixed_windows()}
    system = _system(decisions["move"].state, rosters())
    for row in tuple(rows):
        if row.get("retry") or row["reason"] not in {"truncated", "schema_error", "invalid_plan"}:
            continue
        if any(old.get("retry") and (old["configuration"], old["phase"]) == (row["configuration"], row["phase"])
               for old in rows):
            continue
        config = next(config for config in LADDER if config[0] == row["configuration"])
        if row["reason"] == "truncated":
            config = (*config[:4], retry_output_budget({"max_tokens": config[4]})["max_tokens"])
        result = probe_call(key, budget, decisions[row["phase"]], system, config, timeout,
                            repair=row["reason"] == "schema_error")
        result["retry"] = True
        rows.append(result)
        write_json(output / "ladder.json", rows)
        print(f"retry {config[0]} {row['phase']}: {result['reason'] or 'valid'}", flush=True)
    return rows


def repair_ladder(key, output, timeout, rows):
    """One corrected rerun of still-failing cases, preserving all earlier billable evidence."""
    budget = BrainBudget(total_usd=None)
    decisions = {decision.state.phase: decision for decision in fixed_windows()}
    system = _system(decisions["move"].state, rosters())
    latest = {(row["configuration"], row["phase"]): row for row in rows}
    for (name, phase), row in latest.items():
        if row.get("repair") or row["reason"] not in {"schema_error", "truncated"}:
            continue
        config = next(config for config in LADDER if config[0] == name)
        maximum = row["max_tokens"]
        if row["reason"] == "truncated":
            maximum = retry_output_budget({"max_tokens": maximum})["max_tokens"]
        result = probe_call(key, budget, decisions[phase], system, (*config[:4], maximum), timeout, repair=True)
        rows.append({**result, "retry": True, "repair": True})
        write_json(output / "ladder.json", rows)
        print(f"repair {name} {phase}: {result['reason'] or 'valid'}", flush=True)
    return rows


def select_configuration(rows):
    stable = []
    for config in LADDER:
        candidates = [row for row in rows if row["configuration"] == config[0] and row["max_tokens"] == config[4]]
        valid = [row for row in candidates if row["reason"] is None]
        if {row["phase"] for row in valid} == {"move", "shooting"} and len(valid) == len(candidates):
            stable.append((sum(row["actionable_ids"] for row in valid) / len(valid),
                           -median(row["llm_ms"] for row in valid), config))
    if not stable:
        raise ValueError("no Flash configuration returned valid plans for both official windows")
    return max(stable, key=lambda row: row[:2])[2]


def ladder_summary(rows):
    result = {}
    for name in dict.fromkeys(row["configuration"] for row in rows):
        group = [row for row in rows if row["configuration"] == name]
        cached = [row for row in group if row.get("cached_tokens") is not None]
        tokens = sum(row["prompt_tokens"] for row in cached)
        result[name] = {
            "calls": len(group), "response_count": sum(bool(row.get("request_id")) for row in group),
            "models": sorted({row["response_model"] for row in group if row.get("response_model")}),
            "llm_ms_median": median(row["llm_ms"] for row in group),
            "cache_hit_rate": sum(row["cached_tokens"] for row in cached) / tokens if tokens else None,
            **{field: sum(bool(row[field]) for row in group) / len(group)
               for field in ("json_valid", "schema_valid", "state_ids_valid")},
            **{field: sum(row.get(field) or 0 for row in group)
               for field in ("reasoning_tokens", "confirmed_peak_usd", "unconfirmed_reserved_usd")},
        }
    return result


class ToolLedger:
    """Account for the legacy player's existing request path without editing its policy."""
    def __init__(self, side, budget):
        self.budget, self.side = budget, side
        self.stopped = False

    def reserve(self, request):
        if self.stopped:
            raise BudgetExhausted("provider stopped")
        try:
            return self.budget.reserve(self.side, request)
        except LLMError as error:
            raise BudgetExhausted(error.reason) from None

    def settle(self, ticket, result, model):
        self.budget.settle(ticket, Usage.read(result.get("usage") if isinstance(result, dict) else None))

    def stop(self):
        self.stopped = True


ACTIVATIONS = {"move", "begin_maneuver", "begin_charge", "begin_fight", "begin_attack", "declare_attack", "rally"}


def coordination(journal, trace, side):
    with journal.open(encoding="utf-8") as stream:
        next(stream)
        commits = [json.loads(line) for line in stream]
    by_window = {row["command"]["window_id"]: row for row in commits}
    active = {}
    evidence = []
    matched = activation_windows = focus_windows = 0
    for row in trace:
        key = tuple(row["scope"])
        if row["kind"] == "plan":
            active[key] = (row, [], defaultdict(list))
        if row["kind"] == "degrade":
            active.pop(key, None)
        if row["kind"] != "decision" or not row["plan_applied"] or key not in active:
            continue
        commit = by_window.get(row["window_id"])
        if (not commit or row["commentary"] != commit.get("commentary", "") or
                commit["command"]["side"] != side or row["action"] != commit["command"]["kind"]):
            continue
        plan, activations, focus = active[key]
        excerpt = {field: row[field] for field in ("window_id", "actor", "action", "targets", "commentary")}
        order = plan["plan"]["activation_order"]
        if row["action"] in ACTIVATIONS and row["actor"] and row["actor"] not in {entry["actor"] for entry in activations}:
            activation_windows += bool(order)
            if order and len(activations) < len(order):
                matched += row["actor"] == order[len(activations)]
            activations.append(excerpt)
            if (len(activations) == 2 and [entry["actor"] for entry in activations] == order[:2]
                    and any(entry["commentary"] for entry in activations)):
                evidence.append({"type": "activation_order", "plan_window": plan["window_id"],
                                 "scope": key, "planned_order": order, "commits": activations[:2]})
        if row["action"] == "declare_attack":
            for target in set(row["targets"]) & set(plan["plan"]["focus_fire_order"]):
                focus_windows += 1
                if row["actor"] not in {entry["actor"] for entry in focus[target]}:
                    focus[target].append(excerpt)
                    if len(focus[target]) == 2:
                        evidence.append({"type": "focus_fire", "plan_window": plan["window_id"],
                                         "scope": key, "target": target, "commits": focus[target][:2]})

    repeated = Counter()
    attacks = Counter()
    for row in commits:
        command = row["command"]
        if command["kind"] == "declare_attack":
            turn = command["window_id"].split(":")[1]
            for target in {command.get("target_id"), *(a["target_id"] for a in command.get("allocations", []))} - {None}:
                attacks[(command["side"], turn, target, command["attacker_id"])] += 1
    for attack_side, turn, target, _ in attacks:
        repeated[attack_side, turn, target] += 1
    return {"activation_windows": activation_windows, "matched_activation_order": matched,
            "focus_order_declarations": focus_windows,
            "multi_unit_shared_targets": {
                color: sum(n > 1 for (attack_side, _, _), n in repeated.items() if attack_side == color)
                for color in ("red", "blue")},
            "evidence": evidence}


def play_game(task):
    opponent, map_id, brain_side, output, config, timeout = task
    other = "blue" if brain_side == "red" else "red"
    _, thinking, effort, vision, max_tokens = config
    errors, illegal = [], []
    budget = BrainBudget(total_usd=None, max_calls=480, max_calls_per_side=240)
    tool_ledger = ToolLedger(other, budget)
    row = {"opponent": opponent, "map": map_id, "brain_side": brain_side, "seed": 12,
           "output": str(output), "illegal": illegal, "choice_errors": errors}

    class AuditedEngine(Engine):
        def submit(self, command, **kwargs):
            try:
                return super().submit(command, **kwargs)
            except ValueError as error:
                illegal.append({"side": command.side, "window": self.state.window_id, "reason": str(error)})
                raise

    class PairedBrain(BrainPlayer):
        def __init__(self, side, **kwargs):
            if side != brain_side:
                kwargs.update(profile="pure-search", operational=None)
            super().__init__(side, **kwargs)

        async def choose(self, decision, feedback):
            try:
                return await super().choose(decision, feedback)
            except Exception as error:
                errors.append({"player": "brain" if self.side == brain_side else "b2b",
                               "window": decision.state.window_id, "type": type(error).__name__, "reason": str(error)})
                raise

    class AuditedTool(ToolAgentPlayer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, budget=tool_ledger, **kwargs)

        async def choose(self, decision, feedback):
            try:
                return await super().choose(decision, feedback)
            except Exception as error:
                errors.append({"player": "tool-ai", "window": decision.state.window_id,
                               "type": type(error).__name__, "reason": str(error)})
                raise

    parser = argparse.ArgumentParser()
    match_cli.configure(parser)
    args = parser.parse_args([
        "--rules", "13", "--battlepack", "aqshy-2026-27", "--battleplan-id", map_id,
        "--red-roster", str(FIXTURES / "stormcast-380.json"), "--blue-roster", str(FIXTURES / "skaven-380.json"),
        f"--{brain_side}", "brain", f"--{other}", opponent if opponent == "tool-ai" else "brain",
        "--brain-profile", "fast", "--thinking", "on" if thinking else "off", "--model", DEFAULT_MODEL,
        "--seed", "12", "--timeout", str(timeout), "--output", str(output), *(["--brain-vision"] if vision else []),
    ])
    journal = output / "replay.jsonl"
    try:
        with (patch("arena.live.Engine", AuditedEngine), patch("arena.match_cli.BrainPlayer", PairedBrain),
              patch("arena.match_cli.ToolAgentPlayer", AuditedTool),
              patch("arena.match_cli.OperationalPlanner",
                    partial(OperationalPlanner, reasoning_effort=effort, max_tokens=max_tokens))):
            final = asyncio.run(match_cli.match(args, brain_budget=budget))
        row.update(complete=final.phase == "complete" and final.battle_round == 5 and final.turn == 10,
                   rounds=final.battle_round, turns=final.turn, restored_exactly=restore(journal) == final,
                   red_vp=final.vp.red, blue_vp=final.vp.blue, winner=final.glorious_victory.winner,
                   net_vp=final.vp.for_side(brain_side) - final.vp.for_side(other), version=final.version)
    except Exception as error:
        row.update(complete=False, error={"type": type(error).__name__, "reason": str(error)})
        if journal.exists():
            snapshot = restore(journal)
            row["last_replay_window"] = snapshot.window_id
    row["ledger"] = budget.snapshot()
    path = output / "metrics.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        brain = data["brain_metrics"]
        row["brain"] = {key: value for key, value in brain.items() if key != "windows"}
        row["tool"] = {**data["summary"], "statuses": dict(Counter(entry["status"] for entry in data["calls"]))}
        row["wall_seconds"] = data["summary"]["wall_seconds"]
        trace = [json.loads(line) for line in (output / "brain_trace.jsonl").read_text().splitlines()]
        row["coordination"] = coordination(journal, trace, brain_side) if journal.exists() else None
    write_json(output / "game-report.json", row)
    return row


def fees(ladder, games):
    confirmed = sum(row.get("confirmed_peak_usd") or 0 for row in ladder)
    held = sum(row["unconfirmed_reserved_usd"] for row in ladder)
    confirmed += sum(row["ledger"]["confirmed_peak_usd"] for row in games)
    held += sum(row["ledger"]["unconfirmed_reserved_usd"] for row in games)
    return {"confirmed_peak_usd": confirmed, "confirmed_off_peak_usd": confirmed / 2,
            "unconfirmed_reserved_usd": held,
            "calls": sum(row["sent"] for row in ladder) + sum(row["ledger"]["calls"] for row in games)}


def finalize(report, ladder):
    """Refresh results from durable, already paid data. This path performs no HTTP."""
    rows = report["games"]
    report["ladder"] = ladder
    report["ladder_summary"] = ladder_summary(ladder)
    report["fees"] = fees(ladder, rows)
    completed = [row for row in rows if row["complete"]]
    report["comparisons"] = {}
    for opponent in ("tool-ai", "b2b"):
        attempts = [row for row in rows if row["opponent"] == opponent]
        games = [row for row in completed if row["opponent"] == opponent]
        net = [row["net_vp"] for row in games]
        report["comparisons"][opponent] = {
            "attempted": len(attempts), "completed": len(games),
            "wins": sum(row["winner"] == row["brain_side"] for row in games),
            "draws": sum(row["winner"] is None for row in games),
            "net_vp_mean": sum(net) / len(net) if net else None,
            "confirmed_peak_usd": sum(row["ledger"]["confirmed_peak_usd"] for row in attempts),
            "unconfirmed_reserved_usd": sum(row["ledger"]["unconfirmed_reserved_usd"] for row in attempts),
        }
    report["coordination_evidence_count"] = sum(
        len(row["coordination"]["evidence"]) for row in completed if row.get("coordination"))
    tool = report["comparisons"]["tool-ai"]
    b2b = report["comparisons"]["b2b"]
    report["passed"] = (
        all(any(r["configuration"] == name and r.get("request_id") for r in ladder) for name, *_ in LADDER)
        and tool["attempted"] == 6
        and b2b["completed"] >= (6 if tool["completed"] < 6 else 2)
        and all(row["restored_exactly"] for row in completed)
        and all(row.get("brain", {}).get("fallbacks", 0) == 0
                and row.get("brain", {}).get("illegal_submissions", 0) == 0
                and not any(item["side"] == row["brain_side"] for item in row["illegal"])
                and not any(item["player"] == "brain" for item in row["choice_errors"]) for row in rows)
        and (tool["completed"] == 6 or all(row["opponent"] != "tool-ai" or row["complete"]
             or any(item["player"] == "tool-ai" for item in row["choice_errors"]) for row in rows))
        and report["coordination_evidence_count"] >= 2
    )
    return report


def run_games(output, ladder, jobs, timeout):
    config = select_configuration(ladder)
    run = Path(mkdtemp(prefix="matches-", dir=output))
    result_path = output / "report.json"
    report = {"model": DEFAULT_MODEL, "ladder": ladder, "ladder_summary": ladder_summary(ladder),
              "selected_configuration": config, "games": [], "passed": False,
              "selection": "Full legality on both fixed windows, then actionable IDs per call, then median latency"}

    def flush():
        report["fees"] = fees(report["ladder"], report["games"])
        write_json(result_path, report)

    def play(pool, opponent, maps):
        futures = [pool.submit(play_game, (opponent, map_id, side, run / opponent / map_id / side, config, timeout))
                   for map_id in maps for side in ("red", "blue")]
        for result in as_completed(futures):
            row = result.result()
            report["games"].append(row)
            flush()
            print(f"{opponent} {row['map']} {row['brain_side']}: "
                  f"{row.get('net_vp', row.get('error'))}", flush=True)

    flush()
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        play(pool, "tool-ai", MAPS)
        failure = any(not row["complete"] for row in report["games"])
        play(pool, "b2b", MAPS if failure else MAPS[:1])

    finalize(report, json.loads((output / "ladder.json").read_text(encoding="utf-8")))
    flush()
    return report["passed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "output/brain_b3b")
    parser.add_argument("--timeout", type=float, default=60.)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ladder-only", action="store_true")
    mode.add_argument("--matches-only", action="store_true", help="reuse an already recorded ladder")
    mode.add_argument("--retry-ladder", action="store_true", help="retry failed ladder cases once")
    mode.add_argument("--repair-ladder", action="store_true", help="verify a corrected prompt on remaining failures")
    mode.add_argument("--summarize-only", action="store_true", help="rebuild the report from saved results, offline")
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=6)
    args = parser.parse_args()
    path = args.root / "ladder.json"
    if args.matches_only or args.retry_ladder or args.repair_ladder or args.summarize_only:
        ladder = json.loads(path.read_text())
        if any("actionable_ids" not in row for row in ladder):
            decisions = {item.state.phase: item for item in fixed_windows()}
            for row in ladder:
                row.setdefault("actionable_ids", actionable_ids(decisions[row["phase"]], row["plan"]))
        if args.retry_ladder:
            retry_ladder(read_api_key(), args.root, args.timeout, ladder)
            return 0
        if args.repair_ladder:
            repair_ladder(read_api_key(), args.root, args.timeout, ladder)
            return 0
        if args.summarize_only:
            report_path = args.root / "report.json"
            report = finalize(json.loads(report_path.read_text(encoding="utf-8")), ladder)
            write_json(report_path, report)
            return 0 if report["passed"] else 1
    else:
        if path.exists():
            parser.error("ladder already exists; use --matches-only or a fresh --root")
        ladder = ladder_run(read_api_key(), args.root, args.timeout)
    if args.ladder_only:
        return 0
    if (args.root / "report.json").exists():
        parser.error("match report already exists; use a fresh --root for another paid run")
    return 0 if run_games(args.root, ladder, args.jobs, args.timeout) else 1


if __name__ == "__main__":
    raise SystemExit(main())
