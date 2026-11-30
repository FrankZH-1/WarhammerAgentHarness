"""Local, replay-backed v13 sessions. Only this module owns the durable dice stream."""
import argparse
import asyncio
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from random import Random
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic
from types import MappingProxyType
from uuid import uuid4

from pydantic import TypeAdapter

from .. import aqshy, aqshy_registry, season_v10, tactics
from ..agent import public_text
from ..battle import decision_side
from ..demo import load_battle
from ..engine import Engine
from ..geometry import validate_setup
from ..judge import compile_exports
from ..live import Action, Decision, ScriptPlayer, choose_actions
from ..model import AbilityPack, BattlepackConfig, BattleState, Command, ResolveMagicJudge, ResolveRuling, Side
from ..obscuring import obscured
from ..attack_v8 import guarded
from ..render import render_png
from ..replay import MatchplayBattleHeader, append_record, restore
from ..search_budget import SearchBudget, SearchExhausted, current_budget
from .compiler import REFEREE_WINDOWS, checked_trial, route_window
from .player import BrainPlayer
from .tools import TACTICAL_TOOLS, referenced_proposals

JOURNAL = "replay.jsonl"
METADATA = "session.json"
PROPOSALS = "proposals.json"
LOCK = ".session.lock"
CURSOR = ".engine_rng.json"
WAL = ".engine_wal.json"
AUTO_STEPS = 48
AUTO_SECONDS = 4.
MICRO = {"allocate_damage": "allocate_damage", "select_damage_pool": "select_damage_pool", "rally_spend": "spend_rally"}
ROSTERS = {"red": "red-roster.json", "blue": "blue-roster.json"}
COMMAND = TypeAdapter(Command)
PUBLIC_METADATA = (
    "session_id", "rules_revision", "battlepack", "battleplan_id", "seat", "opponent_kind",
    "auto_advance_default", "auto_micro", "choose_casualties", "roster_paths", "ability_pack_path",
    "window_id", "state_version", "status",
)


class SessionError(ValueError):
    def __init__(self, code, *, status="error"):
        super().__init__(code)
        self.code, self.status = code, status


def recovery_required(reason="invalid_session_storage"):
    return SessionError(reason, status="recovery_required")


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _digest(data):
    return sha256(data).hexdigest()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        name = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(name, path)
            _sync_dir(path.parent)
        finally:
            name.unlink(missing_ok=True)


def _write(path, value):
    _atomic(path, (_json(value) + "\n").encode())


def _record(value):
    stream = StringIO()
    append_record(stream, value, revision=13)
    return stream.getvalue().encode()


@contextmanager
def session_lock(root, *, initializing=False):
    flags = os.O_RDWR | os.O_NOFOLLOW
    if initializing:
        flags |= os.O_CREAT
    try:
        fd = os.open(root / LOCK, flags, 0o600)
    except FileNotFoundError:
        raise SessionError("session_not_found") from None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _rng(state):
    # Random's JSON representation is [version, 624 uint32 words + index, gaussian].
    if (not isinstance(state, list) or len(state) != 3 or type(state[0]) is not int or state[0] != 3
            or not isinstance(state[1], list) or len(state[1]) != 625 or state[2] is not None
            or any(type(word) is not int or not 0 <= word < 2**32 for word in state[1])
            or state[1][-1] > 624):
        raise recovery_required("invalid_rng_cursor")
    rng = Random(0)
    rng.setstate((state[0], tuple(state[1]), None))
    return rng


def _checkpoint(rng, replay_hash, offset, event_count, record):
    # Normalize tuples before any same-process comparison with decoded WAL.
    version, words, gaussian = rng.getstate()
    return {"version": 1, "rng_state": [version, list(words), gaussian],
            "replay_sha256": replay_hash, "replay_byte_offset": offset, "event_count": event_count,
            "last_commit_sha256": _digest(record)}


def _matches_prefix(data, cursor):
    offset = cursor["replay_byte_offset"]
    return (cursor["version"] == 1 and type(offset) is int and 0 < offset <= len(data)
            and _digest(data[:offset]) == cursor["replay_sha256"]
            and _digest(data[:offset].rsplit(b"\n", 2)[-2] + b"\n") == cursor["last_commit_sha256"])


def _cache(root):
    path = root / PROPOSALS
    return _read(path) if path.exists() else {"requests": {}}


def _save_receipt(root, request):
    cache = {"requests": _cache(root)["requests"]}
    if request is not None:
        key, receipt = request["id"], request["receipt"]
        if key in cache["requests"] and cache["requests"][key] != receipt:
            raise recovery_required("request_receipt_mismatch")
        cache["requests"][key] = receipt
    _write(root / PROPOSALS, cache)


def _finish(root, after, request):
    _write(root / CURSOR, after)
    _save_receipt(root, request)
    (root / WAL).unlink()
    _sync_dir(root)


def _recover(root, data, cursor):
    pending = _read(root / WAL)
    before, after = pending["before"], pending["after"]
    record = pending["record"].encode()
    offset = pending["prev_offset"]
    if (cursor not in (before, after) or offset != before["replay_byte_offset"]
            or not _matches_prefix(data, before) or _digest(record) != pending["record_sha256"]
            or after["last_commit_sha256"] != pending["record_sha256"]
            or after["replay_byte_offset"] != offset + len(record)
            or _digest(data[:offset] + record) != after["replay_sha256"]):
        raise recovery_required("replay_digest_mismatch")
    tail = data[offset:]
    if tail == record:
        # Validate the durable record and event cursor before advancing private metadata.
        if restore(root / JOURNAL).version != after["event_count"]:
            raise recovery_required("event_cursor_mismatch")
        _rng(after["rng_state"])
        _finish(root, after, pending["request"])
        return data, after
    if cursor == before and len(tail) < len(record) and record.startswith(tail):
        with (root / JOURNAL).open("r+b") as stream:
            stream.truncate(offset)
            stream.flush()
            os.fsync(stream.fileno())
        (root / WAL).unlink()
        _sync_dir(root)
        return data[:offset], before
    raise recovery_required("replay_tail_mismatch")


@dataclass(frozen=True)
class SessionSnapshot:
    """Read-only engine inputs for H2. The live dice stream is never attached."""
    session_id: str
    state: BattleState
    decision: Decision
    proposals: Mapping[str, Command] = field(default_factory=lambda: MappingProxyType({}))
    roster_bytes: Mapping[Side, bytes] = field(default_factory=lambda: MappingProxyType({}))

    def trial_engine(self):
        return Engine(self.state, Random(0), lambda _: None)


class _Session:
    def __init__(self, root, metadata, state, rng, replay):
        self.root, self.metadata, self.replay = root, metadata, replay
        self.rng = rng
        self.engine = Engine(state, rng, self.persist)
        self.decision = None
        self.request = None
        self.command_ids = {json.loads(line)["command"]["id"] for line in replay.splitlines()[1:]}

    def scope(self):
        state = self.engine.state
        return {"session_id": self.metadata["session_id"], "side": decision_side(state),
                "window_id": state.window_id, "state_version": state.version}

    def menu(self):
        if self.decision is not None:
            return self.decision
        state = self.engine.state
        cache = _cache(self.root)
        if state.phase == "complete" or state.decision_kind in REFEREE_WINDOWS:
            self.decision = Decision(state, decision_side(state), ())
        elif cache.get("scope") == self.scope():
            self.decision = Decision(state, cache["scope"]["side"], tuple(
                Action(item["label"], COMMAND.validate_json(_json(item["command"]))) for item in cache["menu"]
            ), tuple(cache["movable"]))
        else:
            self.decision = choose_actions(self.engine)
        return self.decision

    def snapshot(self):
        menu = self.menu()
        return SessionSnapshot(self.metadata["session_id"], menu.state, menu)

    def persist(self, commit):
        record = _record(commit)
        previous = _read(self.root / CURSOR)
        data = self.replay + record
        after = _checkpoint(self.rng, _digest(data), len(data), commit.events[-1].seq, record)
        pending = {"before": previous, "after": after, "record": record.decode(),
                   "prev_offset": len(self.replay), "record_sha256": _digest(record), "request": self.request}
        try:
            _write(self.root / WAL, pending)
            _append(self.root / JOURNAL, record)
            _finish(self.root, after, self.request)
        except OSError:
            raise recovery_required("commit_persistence_interrupted") from None
        self.replay = data
        self.decision = None
        self.command_ids.add(commit.command.id)

    def submit(self, command, *, commentary="", taunt="", request=None):
        if command.id in self.command_ids:
            raise SessionError("duplicate_command")
        self.request = request
        try:
            return self.engine.submit(command, commentary=commentary, taunt=taunt)
        finally:
            self.request = None


def _append(path, record):
    with path.open("ab") as stream:
        stream.write(record)
        stream.flush()
        os.fsync(stream.fileno())


def _load(root, *, allow_recovery=False):
    try:
        metadata = _read(root / METADATA)
        if (set(metadata) != set(PUBLIC_METADATA) or metadata["seat"] not in {"red", "blue"}
                or metadata["opponent_kind"] not in {"pure-search", "script", "manual"}
                or type(metadata["auto_advance_default"]) is not bool or type(metadata["auto_micro"]) is not bool
                or metadata["roster_paths"] != ROSTERS or metadata["ability_pack_path"] not in (None, "ability-pack.json")):
            raise recovery_required("invalid_session_metadata")
        data, cursor = (root / JOURNAL).read_bytes(), _read(root / CURSOR)
        pending = (root / WAL).exists()
        if pending:
            if allow_recovery is None:
                allow_recovery = metadata["auto_advance_default"]
            if not allow_recovery:
                raise recovery_required("pending_transaction")
            data, cursor = _recover(root, data, cursor)
        if not _matches_prefix(data, cursor) or len(data) != cursor["replay_byte_offset"]:
            raise recovery_required("replay_digest_mismatch")
        state = restore(root / JOURNAL)
        if not isinstance(state, BattleState) or state.rules_revision != 13 or state.version != cursor["event_count"]:
            raise recovery_required("event_cursor_mismatch")
        return _Session(root, metadata, state, _rng(cursor["rng_state"]), data)
    except SessionError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise recovery_required() from None


def read_snapshot(root: Path) -> SessionSnapshot:
    """Load the current immutable scope without advancing or repairing it."""
    with session_lock(root):
        return _load(root).snapshot()


def read_tool_snapshot(root: Path, *, proposal_ids=(), include_rosters=False) -> SessionSnapshot:
    """Read bound evidence and its decision from a single locked replay prefix."""
    with session_lock(root):
        session = _load(root)
        snapshot = session.snapshot()
        cache = _bound_cache(session) if proposal_ids else None
        proposals = {key: _proposal(cache, key) for key in proposal_ids}
        rosters = {side: (root / name).read_bytes() for side, name in ROSTERS.items()} if include_rosters else {}
        return SessionSnapshot(snapshot.session_id, snapshot.state, snapshot.decision,
                               MappingProxyType(proposals), MappingProxyType(rosters))


def _snapshot_scope(snapshot):
    state = snapshot.state
    return {"session_id": snapshot.session_id, "side": snapshot.decision.side,
            "window_id": state.window_id, "state_version": state.version}


def _bound_cache(session):
    cache = _cache(session.root)
    scope = session.scope()
    if cache.get("scope") == scope:
        return cache
    decision = session.menu()
    return {"scope": scope, "menu": [{"label": action.label, "command": action.command.model_dump(mode="json")}
                                    for action in decision.actions],
            "movable": list(decision.movable), "proposals": {}, "requests": cache["requests"]}


def save_proposals(root: Path, snapshot: SessionSnapshot, commands: tuple[Command, ...]) -> tuple[str, ...]:
    """Verify outside the lock and publish all results in one scope-checked write."""
    for command in commands:
        if (command.side, command.window_id, command.state_version) != (
            snapshot.decision.side, snapshot.state.window_id, snapshot.state.version
        ):
            raise SessionError("invalid_proposal_scope")
        try:
            checked_trial(snapshot.state, command)
        except ValueError:
            raise SessionError("illegal_proposal") from None
    with session_lock(root):
        session = _load(root)
        if session.scope() != _snapshot_scope(snapshot):
            raise SessionError("stale_window")
        if status := _terminal(session.engine.state):
            raise SessionError(status, status=status)
        cache = _bound_cache(session)
        keys = tuple(uuid4().hex for _ in commands)
        for key, command in zip(keys, commands, strict=True):
            cache["proposals"][key] = command.model_dump(mode="json")
        _write(root / PROPOSALS, cache)
        return keys


def save_proposal(root: Path, snapshot: SessionSnapshot, command: Command) -> str:
    return save_proposals(root, snapshot, (command,))[0]


def _proposal(cache, proposal_id):
    raw = cache["proposals"].get(proposal_id)
    if raw is None:
        raise SessionError("invalid_proposal")
    return COMMAND.validate_json(_json(raw))


def read_proposal(root: Path, snapshot: SessionSnapshot, proposal_id: str) -> Command:
    with session_lock(root):
        session = _load(root)
        if session.scope() != _snapshot_scope(snapshot):
            raise SessionError("stale_window")
        return _proposal(_bound_cache(session), proposal_id)


async def initial_battle(args, root):
    pack_name = args.battlepack
    if pack_name:
        if pack_name == aqshy_registry.PACK_ID:
            pack = aqshy_registry.load(args.battleplan_id, "red")
        else:
            pack = BattlepackConfig.model_validate_json(Path(pack_name).read_bytes())
            if pack.plan.id != args.battleplan_id:
                raise SessionError("battleplan_mismatch")
        board, plan = aqshy.validate_pack(pack), aqshy.settings(pack)
        cards = aqshy_registry.select_cards(None, None) if pack.config_version == 2 else ()
    else:
        plan, board = season_v10.preset(args.battleplan_id)
        cards = season_v10.select_cards(plan.season, ("midline", "charge-and-claim"), ("wings", "defence"))
    if "cp_per_round" not in plan.model_fields_set:
        plan = plan.model_copy(update={"cp_per_round": 4})
    sources = {side: root / name for side, name in ROSTERS.items()}
    state = load_battle(plan, red_roster=sources["red"], blue_roster=sources["blue"], rules_revision=13,
                        season_board=board, tactics=cards)
    ability_pack = None
    if args.ability_pack:
        ability_pack = AbilityPack.model_validate_json(args.ability_pack.read_bytes())
    elif plan.battlepack and plan.battlepack.config_version == 2 and len(state.roster_sources) == 2:
        ability_pack = await compile_exports(sources["red"], sources["blue"], "aqshy-local-v13", rules_revision=13)
        if ability_pack.unresolved:
            raise SessionError("unreviewed_roster_abilities")
    if ability_pack is not None:
        if ability_pack.source_hashes != tuple(row.source_sha256 for row in state.roster_sources):
            raise SessionError("ability_pack_roster_mismatch")
        _atomic(root / "ability-pack.json", (ability_pack.model_dump_json() + "\n").encode())
    state = state.model_copy(update={"choose_casualties": args.choose_casualties, "ability_pack": ability_pack})
    validate_setup(state)
    return state


def _terminal(state):
    if state.phase == "complete":
        return "complete"
    if state.decision_kind in REFEREE_WINDOWS:
        return "referee_required"
    return None


def automation(decision, *, seat, opponent, auto_micro):
    """Choose the authority for this window, without constructing an opponent."""
    route = route_window(decision)
    kind = route.key.decision_kind
    wanted = MICRO.get(kind)
    if kind == "rally_spend" and route.key.available_action_types - {"spend_rally"}:
        return "stop", "rally_player_choice"
    if route.policy in {"unsupported", "conservative"}:
        return "stop", "unsupported_window"
    if route.policy == "forced" and not decision.movable and len(decision.actions) == len(route.commands) == 1:
        return "forced", None
    if opponent == "manual":
        return "stop", None
    if decision.side == seat:
        if auto_micro and wanted and route.key.available_action_types == {wanted}:
            return "pure-search", None
        return "stop", None
    return opponent, None


async def _advance(session, *, max_steps=AUTO_STEPS, seconds=AUTO_SECONDS):
    deadline = monotonic() + seconds
    players = {}
    for _ in range(max_steps):
        if _terminal(session.engine.state):
            return None
        if monotonic() >= deadline:
            return "auto_time_limit"
        # Bound wall time without imposing the speculative search's work cap
        # on authoritative menu construction.
        token = current_budget.set(SearchBudget(deadline, remaining=10**9))
        try:
            decision = session.menu()
        except SearchExhausted:
            return "auto_time_limit"
        finally:
            current_budget.reset(token)
        mode, reason = automation(decision, seat=session.metadata["seat"], opponent=session.metadata["opponent_kind"],
                                  auto_micro=session.metadata["auto_micro"])
        if mode == "stop":
            return reason
        if monotonic() >= deadline:
            return "auto_time_limit"
        try:
            if mode == "forced":
                command = decision.actions[0].command
            else:
                key = mode, decision.side
                if key not in players:
                    players[key] = (ScriptPlayer() if mode == "script" else BrainPlayer(
                        decision.side, roster_bytes={side: (session.root / name).read_bytes()
                                                    for side, name in ROSTERS.items()},
                        search_seconds=min(.35, max(0., deadline - monotonic()))))
                player = players[key]
                if isinstance(player, BrainPlayer):
                    player.search_seconds = min(.35, max(0., deadline - monotonic()))
                command = (await player.choose(decision, "")).command
            if monotonic() >= deadline:
                return "auto_time_limit"
            session.submit(command)
        except SessionError as error:
            if error.status == "recovery_required":
                raise
            return "automatic_action_failed"
        except (ValueError, RuntimeError):
            if (session.root / WAL).exists():
                raise recovery_required("pending_transaction") from None
            return "automatic_action_failed"
    return "auto_step_limit"


def _public(session, *, reason=None, rendered=False, replayed=False):
    state = session.engine.state
    decision = session.menu()
    status = _terminal(state) or "awaiting_action"
    if status == "referee_required":
        reason = state.decision_kind
    # Only committed event summaries enter the public response.
    recent = []
    for line in session.replay.splitlines()[-9:]:
        for event in json.loads(line).get("events", ()):
            effect = event["effect"]
            recent.append({"seq": event["seq"], "kind": effect["kind"], **{
                k: effect[k] for k in ("side", "unit_id", "attacker_id", "target_id", "rolls", "die") if k in effect
            }})
    victory = state.glorious_victory
    return {"status": status, "session_id": session.metadata["session_id"], "seat": session.metadata["seat"],
            "active_side": state.active_side, "decision_side": decision.side, "window_id": state.window_id,
            "state_version": state.version, "battle_round": state.battle_round, "turn": state.turn, "phase": state.phase,
            "decision_kind": state.decision_kind, "vp": state.vp.model_dump(), "primary_vp": state.primary_vp.model_dump(),
            "tactic_vp": state.tactic_vp.model_dump(), "cp": state.cp.model_dump(), "underdog": state.round_underdog,
            "tactics_status": {side: season_v10.card_status(state, side) for side in ("red", "blue")},
            "objectives": tactics.control(state), "units": [
                {"id": unit.id, "side": unit.side, "models": len(unit.living_models), "health": unit.health,
                 "position": unit.position, "on_field": unit.on_field, "acted": unit.id in state.acted_units,
                 "control": unit.control, "obscured": unit.on_field and obscured(state, unit),
                 "guarded_hero": unit.on_field and guarded(state, unit)}
                for unit in state.units
            ], "legal_actions": [{"option": index, "action_type": action.command.kind, "label": action.label}
                                for index, action in enumerate(decision.actions, 1)],
            "movable_units": decision.movable, "recent_events": recent[-12:],
            "glorious_victory": ({"winner": victory.winner, "result": victory.result} if victory else None),
            **({"reason": reason} if reason else {}), **({"png_path": "latest.png"} if rendered else {}),
            **({"request_replayed": True} if replayed else {})}


def _publish(session, **kwargs):
    view = _public(session, **kwargs)
    _write(session.root / PROPOSALS, _bound_cache(session))
    meta = {**session.metadata, **{key: view[key] for key in ("window_id", "state_version", "status")}}
    _write(session.root / METADATA, {key: meta[key] for key in PUBLIC_METADATA})
    return view


async def start(args):
    root = args.dir
    root.mkdir(parents=True, exist_ok=True)
    with session_lock(root, initializing=True):
        if any(path.name != LOCK for path in root.iterdir()):
            raise SessionError("session_already_exists")
        with TemporaryDirectory(dir=root) as temp:
            inputs = Path(temp)
            # Validate the exact input bytes before publishing any match assets.
            for side, name in ROSTERS.items():
                (inputs / name).write_bytes(getattr(args, f"{side}_roster").read_bytes())
            state = await initial_battle(args, inputs)
            header = MatchplayBattleHeader(initial=state, config_sha256=season_v10.config_digest(state))
            for path in inputs.iterdir():
                _atomic(root / path.name, path.read_bytes())
        data = _record(header)
        rng = Random(args.seed)
        _atomic(root / JOURNAL, data)
        _write(root / CURSOR, _checkpoint(rng, _digest(data), len(data), state.version, data))
        metadata = {"session_id": uuid4().hex, "rules_revision": 13,
                    "battlepack": state.battleplan.battlepack.battlepack_id if state.battleplan.battlepack else None,
                    "battleplan_id": args.battleplan_id, "seat": args.seat, "opponent_kind": args.opponent,
                    "auto_advance_default": args.auto_advance, "auto_micro": args.auto_micro,
                    "choose_casualties": args.choose_casualties, "roster_paths": ROSTERS,
                    "ability_pack_path": "ability-pack.json" if state.ability_pack else None,
                    "window_id": state.window_id, "state_version": state.version, "status": "awaiting_action"}
        _write(root / METADATA, metadata)
        _write(root / PROPOSALS, {"requests": {}})
        session = _load(root)
        reason = await _advance(session) if args.auto_advance else None
        return _publish(session, reason=reason)


async def state_view(args):
    with session_lock(args.dir):
        # Only a mutating invocation can repair a pending transaction.
        session = _load(args.dir, allow_recovery=args.auto_advance)
        advance = args.auto_advance if args.auto_advance is not None else session.metadata["auto_advance_default"]
        reason = await _advance(session) if advance else None
        if args.render_png:
            _atomic(args.dir / "latest.png", render_png(session.engine.state))
        view = _publish if advance else _public
        return view(session, reason=reason, rendered=args.render_png)


async def commit(args):
    with session_lock(args.dir):
        session = _load(args.dir, allow_recovery=True)
        meta = session.metadata
        if args.seat is not None and args.seat != meta["seat"] and meta["opponent_kind"] != "manual":
            raise SessionError("unauthorized_seat")
        seat = args.seat or meta["seat"]
        fingerprint = _digest(_json([args.window_id, seat, args.option, args.proposal_id,
                                     args.commentary, args.taunt, args.auto_advance]).encode())
        if args.request_id is not None:
            if not 1 <= len(args.request_id) <= 128:
                raise SessionError("invalid_request_id")
            prior = _cache(args.dir)["requests"].get(args.request_id)
            if prior is not None:
                if prior["fingerprint"] != fingerprint:
                    raise SessionError("request_id_conflict")
                return _publish(session, replayed=True)
        state = session.engine.state
        if _terminal(state):
            return _publish(session)
        if state.window_id != args.window_id:
            raise SessionError("stale_window")
        if seat != decision_side(state):
            raise SessionError("unauthorized_seat")
        cache = _bound_cache(session)
        if args.option is not None:
            if not 1 <= args.option <= len(cache["menu"]):
                raise SessionError("invalid_option")
            command = COMMAND.validate_json(_json(cache["menu"][args.option - 1]["command"]))
        else:
            command = _proposal(cache, args.proposal_id)
        if (command.side != seat or command.window_id != state.window_id or command.state_version != state.version
                or isinstance(command, (ResolveRuling, ResolveMagicJudge))):
            raise SessionError("invalid_command_scope")
        request = ({"id": args.request_id, "receipt": {"fingerprint": fingerprint, "command_id": command.id}}
                   if args.request_id is not None else None)
        try:
            session.submit(command, commentary=public_text(args.commentary)[:140], taunt=public_text(args.taunt)[:80],
                           request=request)
        except SessionError:
            raise
        except ValueError:
            if (args.dir / WAL).exists():
                raise recovery_required("pending_transaction") from None
            raise SessionError("illegal_action") from None
        advance = args.auto_advance if args.auto_advance is not None else meta["auto_advance_default"]
        reason = await _advance(session) if advance else None
        return _publish(session, reason=reason)


@dataclass(frozen=True)
class ToolResult:
    """Trusted tool adapters project public fields and optionally offer verified commands."""
    public: dict
    proposals: tuple[Command, ...] = ()
    proposal_slots: tuple[dict, ...] = ()


def _window_info(snapshot, arguments):
    if arguments:
        raise SessionError("invalid_tool_arguments")
    return ToolResult({"decision_kind": snapshot.state.decision_kind, "decision_side": snapshot.decision.side,
                       "movable_units": snapshot.decision.movable})


TOOLS: dict[str, Callable[[SessionSnapshot, dict], ToolResult]] = {"window_info": _window_info, **TACTICAL_TOOLS}


def tool(args):
    handler = TOOLS.get(args.tool_name)
    if handler is None:
        raise SessionError("unknown_tool")
    try:
        arguments = json.loads(args.args)
        if not isinstance(arguments, dict):
            raise ValueError()
        # Reject nonstandard constants, including numbers which overflow float.
        _json(arguments)
    except (TypeError, ValueError):
        raise SessionError("invalid_tool_arguments") from None
    snapshot = read_tool_snapshot(args.dir, proposal_ids=referenced_proposals(args.tool_name, arguments),
                                  include_rosters=args.tool_name == "intel_brief")
    result = handler(snapshot, arguments)
    if result.proposal_slots and len(result.proposal_slots) != len(result.proposals):
        raise SessionError("invalid_tool_result")
    proposal_ids = save_proposals(args.dir, snapshot, result.proposals) if result.proposals else ()
    for slot, key in zip(result.proposal_slots, proposal_ids):
        slot["proposal_id"] = key
    return {"status": "ok", "window_id": snapshot.state.window_id, "state_version": snapshot.state.version,
            "result": result.public, "proposal_ids": proposal_ids}


def parser_error(message):
    print(_json({"status": "error", "reason": "invalid_arguments"}))
    raise SystemExit(2)


class _SessionParser(argparse.ArgumentParser):
    error = staticmethod(parser_error)


def _advance_arguments(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--auto-advance", dest="auto_advance", action="store_true")
    group.add_argument("--no-auto-advance", dest="auto_advance", action="store_false")
    parser.set_defaults(auto_advance=None)


def configure(parser):
    modes = parser.add_subparsers(dest="session_mode", required=True, parser_class=_SessionParser)
    create = modes.add_parser("start")
    create.add_argument("--dir", type=Path, required=True)
    create.add_argument("--rules", type=int, choices=(13,), default=13)
    create.add_argument("--battlepack")
    create.add_argument("--battleplan-id", required=True)
    create.add_argument("--seat", choices=("red", "blue"), required=True)
    create.add_argument("--opponent", choices=("pure-search", "script", "manual"), required=True)
    create.add_argument("--red-roster", type=Path, required=True)
    create.add_argument("--blue-roster", type=Path, required=True)
    create.add_argument("--ability-pack", type=Path)
    create.add_argument("--seed", type=int)
    create.add_argument("--auto-micro", action="store_true")
    create.add_argument("--choose-casualties", action="store_true")
    create.add_argument("--no-auto-advance", action="store_false", dest="auto_advance")
    read = modes.add_parser("state")
    read.add_argument("dir", type=Path)
    read.add_argument("--render-png", action="store_true")
    _advance_arguments(read)
    invoke = modes.add_parser("tool")
    invoke.add_argument("dir", type=Path)
    invoke.add_argument("tool_name")
    invoke.add_argument("--args", default="{}")
    submit = modes.add_parser("commit")
    submit.add_argument("dir", type=Path)
    submit.add_argument("--window-id", required=True)
    choice = submit.add_mutually_exclusive_group(required=True)
    choice.add_argument("--option", type=int)
    choice.add_argument("--proposal-id")
    submit.add_argument("--seat", choices=("red", "blue"))
    submit.add_argument("--request-id")
    submit.add_argument("--commentary", default="")
    submit.add_argument("--taunt", default="")
    _advance_arguments(submit)


def dispatch(args):
    try:
        if args.session_mode == "tool":
            result = tool(args)
        else:
            entry = {"start": start, "state": state_view, "commit": commit}[args.session_mode]
            result = asyncio.run(entry(args))
    except SessionError as error:
        result = {"status": error.status, "reason": error.code}
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        result = {"status": "error", "reason": "invalid_input_or_storage"}
    print(_json(result))
    return int(result["status"] in {"error", "recovery_required"})
