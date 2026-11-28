"""Run the 3C3 acceptance fixtures, loopback benchmark and optional paid text test."""
import argparse
import asyncio
from decimal import Decimal
import json
from math import ceil
from pathlib import Path
from random import Random
from shutil import copyfile
from time import monotonic
import os

from .agent import DEFAULT_MODEL, DeepSeekPlayer, ModelChoice, read_api_key, request_completion, usage_metrics
from .engine import Engine
from .match_cli import summarize
from .prompt import MatchPrompt
from .render import render
from .replay import presentation_timeline
from .scale_3c3 import build_replay, decisions
from .tts.loopback import loopback, ScenePeer
from .tts.playback import TTSPresenter
from .tts.scene import delta
from .tts.table import write_save
from .tts.transport import BridgeError, MAX_CALLBACK
from .visuals import action_cue

OUTPUT = Path("output/phase3c3")
V8_REFERENCE = Path("output/batch2-v8/acceptance/replay.jsonl")
BUDGET = Decimal(".15")
CALLS = 32
PEAK_INPUT = Decimal(".30") / 1_000_000
PEAK_OUTPUT = Decimal("1.20") / 1_000_000
PEAK_HIT = Decimal(".006") / 1_000_000


def percentile(values):
    return round(sorted(values)[ceil(.95 * len(values)) - 1], 3)


async def measure_transport(entries, *, full: bool, repetitions: int):
    first, _, _ = entries[0]
    assert first is None
    initial = entries[0][1]
    async with loopback() as (peer, bridge):
        presenter = TTSPresenter(bridge, full=full)
        for _ in range(repetitions):
            await presenter.start(initial)
            start_scans = peer.full_scans
            for event, state, text in entries[1:]:
                await presenter.advance(event, state, text)
            assert peer.full_scans - start_scans == (len(entries) - 1 if full else 0)
        metrics = bridge.measurements
        snapshots = [row for row in metrics if row["operation"] == "snapshot"]
        advances = [row for row in metrics if row["operation"] == "advance"]
        peak = max(row["callback_bytes"] for row in snapshots)
        return {"events": len(advances),
                "request_mean_bytes": round(sum(row["request_bytes"] for row in advances) / len(advances)),
                "request_total_bytes": sum(row["request_bytes"] for row in advances),
                "callback_mean_bytes": round(sum(row["callback_bytes"] for row in advances) / len(advances)),
                "callback_total_bytes": sum(row["callback_bytes"] for row in advances),
                "rtt_p95_ms": percentile([row["rtt_ms"] for row in advances]),
                "snapshot_request_max_bytes": max(row["request_bytes"] for row in snapshots),
                "snapshot_callback_max_bytes": peak, "snapshot_callback_headroom_bytes": MAX_CALLBACK - peak}


async def check_recovery(entries):
    initial = entries[0][1]
    first_event, first_state, first_text = entries[1]
    peer = ScenePeer()
    async with loopback(peer) as (_, bridge):
        presenter = TTSPresenter(bridge)
        await presenter.start(initial)
        peer.stall_animation = True
        ack = await presenter.advance(first_event, first_state, first_text)
        assert ack["animation_fallback"] and len(ack["objects"]) > 1
        paths = peer.animation_runs
        duplicate = await presenter.duplicate()
        assert duplicate["duplicate"] and peer.animation_runs == paths
        bad = delta(presenter._scene, presenter._scene, presenter.session)
        bad["version"] += 2
        try:
            await bridge.request("advance", **bad)
        except BridgeError as exc:
            assert "Event gap" in str(exc)
        else:
            raise AssertionError("gap was accepted")
        peer.version = 0
        event, state, narration = entries[2]
        recovered = await presenter.advance(event, state, narration)
        assert recovered["snapshot_recovery"] and recovered["version"] == state.version
        peer.corrupt_ack = True
        event, state, narration = entries[4]
        await presenter.start(entries[3][1])
        assert (await presenter.advance(event, state, narration))["snapshot_recovery"]
    async with loopback(peer) as (_, bridge):
        presenter.bridge = bridge
        inspect = await bridge.request("inspect")
        assert inspect["version"] == entries[4][1].version and len(inspect["objects"]) > 33
        final = entries[-1][1]
        recovered = await presenter.recover(final)
        assert recovered["version"] == final.version and (await presenter.duplicate())["duplicate"]
    return {"duplicate": True, "gap_rejected": True, "gap_snapshot": True, "mismatched_ack_snapshot": True,
            "bridge_reconnect_snapshot": True, "animation_timeout_snap": True}


def prompt_cells():
    cells = {}
    for count in (60, 120):
        windows = decisions(count)
        shared = MatchPrompt.build(windows[0].state, ModelChoice.model_json_schema())
        player = DeepSeekPlayer("", match_prompt=shared)
        for variant in ("legacy", "stable"):
            requests = [(window, player.build_request(window, legacy=variant == "legacy"))
                        for window in windows]
            # Compare rendered message-text bytes offline, without calling these bytes provider tokens.
            streams = [tuple(m["content"].encode("utf-8") for m in req["messages"]) for _, req in requests]
            flattened = [b"\0".join(pair) for pair in streams]
            prefix = len(os.path.commonprefix(flattened))
            total = sum(map(len, flattened))
            cells[f"{count}-{variant}"] = (requests, {
                "mean_input_text_utf8_bytes": round(total / len(flattened)),
                "shared_prefix_utf8_bytes": prefix, "shared_prefix_ratio": prefix * len(flattened) / total})
    return cells


def paid_test(cells, enabled, output: Path, resume: Path | None = None):
    results = {key: {"offline": row, "calls": []} for key, (_, row) in cells.items()}
    spent = Decimal(0)
    attempts = 0
    error = None
    previous_error = None
    if resume:
        previous = json.loads(resume.read_text(encoding="utf-8"))
        for cell in results:
            results[cell]["calls"] = previous["cells"][cell]["calls"]
        attempts = sum(len(value["calls"]) for value in results.values())
        spent = Decimal(str(previous["peak_cost_or_reserve_usd"]))
        previous_error = previous.get("error")
        if attempts != previous["requests"] or attempts > CALLS or not 0 <= spent <= BUDGET:
            raise ValueError("invalid paid benchmark resume ledger")
    if enabled:
        try:
            key = read_api_key()
            # Alternate the arms and scales per matched snapshot. Warmups use
            # different snapshots so later hits are not exact-request repeats.
            for n in range(8):
                for cell, (requests, _) in cells.items():
                    if any(row["snapshot"] == n for row in results[cell]["calls"]):
                        continue
                    window, payload = requests[n]
                    prompt_upper = sum(len(msg["content"].encode("utf-8")) for msg in payload["messages"]) + 512
                    reserve = prompt_upper * PEAK_INPUT + payload["max_tokens"] * PEAK_OUTPUT
                    if attempts >= CALLS or spent + reserve > BUDGET:
                        raise ValueError("stopped before a request that could exceed the approved budget")
                    attempts += 1
                    spent += reserve
                    row = {"snapshot": n, "warmup": n < 2, "side": window.side, "model": DEFAULT_MODEL,
                           "window": window.state.window_id, "status": "rejected"}
                    results[cell]["calls"].append(row)
                    start = monotonic()
                    try:
                        response = request_completion(key, 25, payload)
                    except (ValueError, OSError, RuntimeError) as exc:
                        row["error"] = str(exc).splitlines()[0]
                        raise
                    finally:
                        row["latency_ms"] = round((monotonic() - start) * 1000)
                    row.update(usage_metrics(response.get("usage") or {}))
                    hit, miss, completion = (row.get(name) for name in
                                             ("cached_tokens", "uncached_input_tokens", "completion_tokens"))
                    if all(type(value) is int for value in (hit, miss, completion)):
                        actual_peak = hit * PEAK_HIT + miss * PEAK_INPUT + completion * PEAK_OUTPUT
                        spent += actual_peak - reserve
                        if spent > BUDGET:
                            raise ValueError("provider billing tokens exceeded the reserved budget")
                    try:
                        result = ModelChoice.model_validate_json(response["choices"][0]["message"]["content"])
                        cmd = window.select(result.option)
                        Engine(window.state, Random(11), lambda _: None).submit(cmd)
                    except (ValueError, TypeError, KeyError, IndexError):
                        continue
                    row["status"] = "accepted"
        except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
            error = str(exc).splitlines()[0] or type(exc).__name__
    for entry in results.values():
        entry["sample"] = summarize([row for row in entry["calls"] if not row["warmup"]], None)
        entry["all"] = summarize(entry["calls"], None)
    data = {"enabled": enabled, "status": ("complete" if enabled and attempts == CALLS and error is None else
                                           "interrupted" if enabled else "offline"),
            "requests": attempts, "cap": CALLS, "budget_usd": float(BUDGET), "peak_cost_or_reserve_usd": float(spent),
            "error": error, "previous_error": previous_error, "cells": results}
    (output / ("deepseek.json" if enabled else "prompt-offline.json")).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def assets(output):
    output.mkdir(parents=True, exist_ok=True)
    paths = {}
    copied = output / "replay-33.jsonl"
    if not copied.exists():
        copyfile(V8_REFERENCE, copied)
    paths[33] = copied
    for count in (60, 120):
        path = output / f"replay-{count}.jsonl"
        if not path.exists():
            build_replay(path, count)
        paths[count] = path
    save = output / "TS_Save_3C3.json"
    if not save.exists():
        write_save(save)
    for count, path in paths.items():
        rows = iter(presentation_timeline(path))
        _, initial, _ = next(rows)
        for event, current, _ in rows:
            if event.effect.kind == "moved":
                cue = action_cue(event.effect, initial, current)
                render(current, output / f"tactical-{count}.png", focus_unit_id=cue.unit_id, action_cue=cue)
                break
            initial = current
    return paths


async def transport_report(paths, repetitions):
    tables = {}
    for count in (60, 120):
        rows = tuple(presentation_timeline(paths[count]))
        tables[str(count)] = {"full": await measure_transport(rows, full=True, repetitions=repetitions),
                              "delta": await measure_transport(rows, full=False, repetitions=repetitions),
                              "checks": await check_recovery(rows)}
    # Drive every v8 33-model event through the real Bridge as a separate smoke test.
    rows = tuple(presentation_timeline(paths[33]))
    async with loopback() as (peer, bridge):
        presenter = TTSPresenter(bridge)
        await presenter.start(rows[0][1])
        for event, state, text in rows[1:]:
            await presenter.advance(event, state, text)
        assert peer.version == rows[-1][1].version
        smoke = {"events": peer.version, "animations": peer.animation_runs}
    return {"max_callback_bytes": MAX_CALLBACK, "peer": "scene_protocol_2 TCP reference peer",
            "gui_launched": False, "tables": tables, "v8_33_smoke": smoke}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--repetitions", type=int, default=10)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--deepseek", action="store_true", help="run the paid text comparison after local tests")
    mode.add_argument("--deepseek-only", action="store_true", help="run the paid text comparison only")
    parser.add_argument("--resume-paid", type=Path, help="resume a prior paid ledger without retrying its requests")
    opts = parser.parse_args()
    if opts.resume_paid and not (opts.deepseek or opts.deepseek_only):
        parser.error("--resume-paid requires --deepseek or --deepseek-only")
    if opts.repetitions < 1:
        parser.error("--repetitions must be positive")
    opts.output.mkdir(parents=True, exist_ok=True)
    if not opts.deepseek_only:
        paths = assets(opts.output)
        report = asyncio.run(transport_report(paths, opts.repetitions))
        (opts.output / "transport.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    result = paid_test(prompt_cells(), opts.deepseek or opts.deepseek_only, opts.output, opts.resume_paid)
    print(f"3C3 report: {opts.output} | DeepSeek {result['status']} ({result['requests']} calls)")


if __name__ == "__main__":
    main()
