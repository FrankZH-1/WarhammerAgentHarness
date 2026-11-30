"""Offline BrainAgent plugin for arena.live.Player."""
from collections import Counter, defaultdict
from math import ceil
from time import perf_counter_ns

from ..live import Decision, Proposal
from ..model import Side
from .compiler import Work, compile_command, route_window, signature
from .evaluator import Evaluator
from .knowledge import ValuationTable

POLICIES = ("forced", "strategy", "conservative", "referee", "unsupported")
TIMINGS = ("route_ms", "candidate_ms", "evaluation_ms", "validation_ms", "choose_ms")


class BrainPlayer:
    max_attempts = 2

    def __init__(self, side: Side, *, profile="pure-search", roster_bytes=None):
        if profile != "pure-search":
            raise ValueError("unsupported BrainAgent profile")
        self.profile = profile
        self.side = side
        self.rosters = roster_bytes
        self.evaluator = None
        self._windows = {}
        self._excluded = defaultdict(set)

    def _row(self, decision, route):
        if decision.state.window_id not in self._windows:
            key = route.key
            self._windows[decision.state.window_id] = {
                "window_id": decision.state.window_id, "rules_revision": key.rules_revision,
                "decision_kind": key.decision_kind, "action_types": sorted(key.available_action_types),
                "side": key.side, "policy": route.policy, "initial_policy": route.policy,
                "status": "open", "attempts": 0, "retries": 0, "illegal_submissions": 0,
                "fallbacks": 0, "conservative_degradations": 0, "trials": 0, "rejected_trials": 0,
                "timings_ms": dict.fromkeys(TIMINGS, 0.),
            }
        return self._windows[decision.state.window_id]

    def _feedback(self, decision, row, feedback):
        if feedback:
            row["last_error"] = feedback
            if row["status"] == "proposed":
                row["illegal_submissions"] += 1
                self._excluded[decision.state.window_id].add(row["command_signature"])
                row["status"] = "rejected"

    def record_referee(self, state):
        decision = Decision(state, self.side, ())
        route = route_window(decision)
        row = self._row(decision, route)
        row.update(status="delegated", reason=route.reason)

    async def choose(self, decision: Decision, feedback: str) -> Proposal:
        start = perf_counter_ns()
        route = route_window(decision)
        row = self._row(decision, route)
        row["timings_ms"]["route_ms"] += (perf_counter_ns() - start) / 1e6
        if row["attempts"]:
            row["retries"] += 1
        row["attempts"] += 1
        self._feedback(decision, row, feedback)
        work = Work()
        try:
            if decision.side != self.side:
                row.update(policy="unsupported", status="blocked")
                raise ValueError("BrainPlayer received a decision for the wrong side")
            if not route.commands:
                row.update(status="blocked", reason=route.reason)
                raise ValueError(route.reason)
            excluded = self._excluded[decision.state.window_id]
            if route.policy == "conservative" or excluded:
                row["policy"] = "conservative"
                row["conservative_degradations"] += 1
            if self.evaluator is None:
                self.evaluator = Evaluator(ValuationTable.build(decision.state, self.rosters))
            command = compile_command(decision, route, self.evaluator, work, excluded)
            if command is None:
                row.update(policy="unsupported", status="blocked")
                raise ValueError(f"no verified {route.key.decision_kind} action")
            row.update(status="proposed", command_kind=command.kind, command_signature=signature(command))
            return Proposal(command)
        finally:
            row["trials"] += work.trials
            row["rejected_trials"] += work.rejected_trials
            if work.reasons:
                row["trial_reasons"] = sorted(set(work.reasons))
            for name in ("candidate_ms", "evaluation_ms", "validation_ms"):
                row["timings_ms"][name] += getattr(work, name)
            row["timings_ms"]["choose_ms"] += (perf_counter_ns() - start) / 1e6

    def record_accepted(self, decision):
        self._windows[decision.state.window_id]["status"] = "accepted"

    def record_fallback(self, decision, feedback):
        route = route_window(decision)
        row = self._row(decision, route)
        self._feedback(decision, row, feedback)
        row["fallbacks"] += 1
        # live.play_window would submit actions[-1] with no further retry.
        # Stop explicitly rather than commit an option the compiler refused.
        row["status"] = "blocked"
        raise ValueError(route.reason or f"BrainPlayer exhausted retries in {route.key.decision_kind}: {feedback}")

    @property
    def windows(self):
        return tuple({key: value for key, value in row.items() if key != "command_signature"}
                     for row in self._windows.values())


def summarize(players):
    windows = [row for player in players for row in player.windows]
    totals = Counter(row["policy"] for row in windows)
    kinds = defaultdict(Counter)
    for row in windows:
        kinds[row["decision_kind"]][row["policy"]] += 1
    timing = {}
    for name in TIMINGS:
        values = sorted(row["timings_ms"][name] for row in windows if row["attempts"])
        timing[name] = {"total": sum(values), "p95": values[ceil(.95 * len(values))-1] if values else None}
    return {"profile": "pure-search", "model_calls": 0, "total_windows": len(windows),
            "by_policy": {policy: totals[policy] for policy in POLICIES},
            "by_decision_kind": {kind: dict(count) for kind, count in sorted(kinds.items())},
            **{name: sum(row[name] for row in windows) for name in (
                "retries", "illegal_submissions", "fallbacks", "conservative_degradations", "trials", "rejected_trials")},
            "timings_ms": {"menu_ms": None, "search_ms": {"total": 0., "p95": None},
                           "llm_ms": {"total": 0., "p95": None}, **timing},
            "windows": windows}
