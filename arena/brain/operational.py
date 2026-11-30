"""L2 phase planning and advisory preferences for legal B2b search."""
import asyncio
from collections import Counter
from dataclasses import dataclass
from math import ceil, dist
from time import perf_counter_ns
from uuid import uuid4

from shapely.geometry import LineString, Point

from ..agent import DEFAULT_MODEL, public_text
from ..attack_v8 import guarded
from ..move_preview import project
from ..obscuring import obscured
from ..prompt import canonical
from ..render import render_png
from ..season_v10 import live_objectives
from ..tactics import objective_distance
from .intents import PhasePlan, PlanError, validate_phase_plan
from .knowledge import MatchKnowledge
from .llm import CallAudit, LLMError, build_request

PROFILES = ("pure-search", "fast", "competitive")
THINKING = ("auto", "on", "off")
MAIN_PHASES = frozenset(("hero", "move", "shooting", "charge", "combat", "end_turn"))
FOLLOWUPS = frozenset(("allocate_attacks", "fight_target", "run_place", "charge_place", "pile_in", "retreat_place"))
COMPLEX_PHASES = frozenset(("move", "shooting", "charge", "combat"))
CP_ACTIONS = {"rally": "rally", "begin_maneuver": "redeploy", "counter_charge": "counter_charge",
              "covering_fire": "covering_fire"}
TRUNCATION_RETRY_CAP = 8192


def retry_output_budget(data):
    """Make the one retry after an exhausted output budget materially different."""
    limit = data["max_tokens"]
    if limit >= TRUNCATION_RETRY_CAP:
        return None
    return {**data, "max_tokens": min(2 * limit, TRUNCATION_RETRY_CAP)}


def retry_phase_contract(data):
    """Correct a context echo without changing the cached system prefix."""
    instruction = (
        "\n上次输出未满足契约。仅返回一个 PhasePlan JSON 对象，顶层只允许 phase、activation_order、"
        "unit_intents、focus_fire_order、approved_cp_commands、commentary_theme_zh。"
        "不得抄写 schema、example、roster、matchups 或战场摘要。图片只帮助判断站位。"
        "不确定的列表留空。"
    )
    *prefix, last = data["messages"]
    content = last["content"]
    if isinstance(content, str):
        content += instruction
    else:
        content = [*content, {"type": "text", "text": instruction}]
    return {**data, "messages": [*prefix, {**last, "content": content}]}


def scope(state, side):
    return state.battle_round, state.turn, state.phase, side


def actor_of(command, state):
    return (getattr(command, "attacker_id", None) or getattr(command, "unit_id", None)
            or getattr(command, "caster_id", None)
            or next((ticket.unit_id for ticket in (state.fight, state.maneuver, state.charge) if ticket), None))


def targets_of(command, trial=None):
    declared = next((effect for effect in trial[0] if effect.kind == "attack_declared"), None) if trial else None
    source = declared if declared is not None else command
    return {key for key in (getattr(source, "target_id", None),
                            *(row.target_id for row in getattr(source, "allocations", ()))) if key}


def _rank(order, key):
    return order.index(key) if key in order else len(order)


@dataclass(frozen=True)
class PhasePreference:
    plan: PhasePlan

    def order(self, keys):
        return sorted(keys, key=lambda key: _rank(self.plan.activation_order, key))

    def intent(self, key):
        return next((row for row in self.plan.unit_intents if row.unit_id == key), None)

    def priority(self, command, state):
        return (_rank(self.plan.activation_order, actor_of(command, state)),
                min((_rank(self.plan.focus_fire_order, target) for target in targets_of(command)),
                    default=len(self.plan.focus_fire_order)))

    def seed_priority(self, key, seed, state):
        intent = self.intent(key)
        if intent is None:
            return (2, 0.)
        points = {point.id: point.center for point in live_objectives(state)}
        if (intent.require_obscuring or intent.goal == "fire_lane") and seed.kind in {"woodland", "cover"}:
            return (0, 0.)
        if intent.require_guarded_hero and seed.kind == "guarded_hero":
            return (0, 0.)
        if intent.goal == "screen_unit" and seed.kind == "screen_line":
            return (0, 0.)
        if intent.target_objective_id in points:
            return (1, dist(seed.anchor, points[intent.target_objective_id]))
        return (2, 0.)

    def bias(self, state, command, trial):
        actor = actor_of(command, state)
        order = self.plan.activation_order
        intent = self.intent(actor)
        weight = 1.2 / (1 + _rank(order, actor)) if actor in order else 0.
        targeted = targets_of(command, trial)
        order = self.plan.focus_fire_order
        if (rank := min((_rank(order, key) for key in targeted), default=len(order))) < len(order):
            weight += 1.4 / (1 + rank)
        if intent and intent.target_unit_id in targeted:
            weight += .35
        cp = CP_ACTIONS.get(command.kind)
        if cp == "redeploy" and command.maneuver != "redeploy":
            cp = None
        if cp and cp in self.plan.approved_cp_commands:
            weight += .2
        if intent is None:
            return weight
        if command.kind == "begin_maneuver" and command.maneuver == "run" and not intent.allow_run:
            weight -= 1.
        moved = next((effect for effect in trial[0] if effect.kind == "moved" and effect.unit_id == actor), None)
        if moved is None:
            return weight
        original = state.get_unit(actor)
        after = project(state, (moved,))
        unit = after.get_unit(actor)
        point = next((point for point in live_objectives(state) if point.id == intent.target_objective_id), None)
        if point:
            weight += .2 * max(-3., min(3., objective_distance(state, point, original)
                                       - objective_distance(after, point, unit)))
        if intent.require_obscuring or intent.goal == "fire_lane":
            weight += .55 * (obscured(after, unit) - obscured(state, original))
        if intent.require_guarded_hero:
            weight += .55 * (guarded(after, unit) - guarded(state, original))
        if intent.goal == "screen_unit" and intent.protect_unit_id:
            protect = state.get_unit(intent.protect_unit_id).position
            enemies = (row for row in state.units if row.on_field and row.side != unit.side and not row.faction_terrain)
            threat = (state.get_unit(intent.target_unit_id) if intent.target_unit_id else
                      min(enemies, key=lambda row: dist(row.position, protect), default=None))
            if threat is not None:
                # Screen the approach lane near the protected unit, rather than
                # treating either side of the protected unit as equivalent.
                midpoint = tuple((left + right) / 2 for left, right in zip(protect, threat.position, strict=True))
                lane = LineString((protect, midpoint))
                gain = lane.distance(Point(original.position)) - lane.distance(Point(unit.position))
                weight += .15 * max(-3., min(3., gain))
        return weight

    def commentary(self, state, command):
        actor = actor_of(command, state)
        if not actor or command.kind == "end_phase":
            return ""
        intent = self.intent(actor)
        focus = targets_of(command) & set(self.plan.focus_fire_order)
        if intent is None and not focus and actor not in self.plan.activation_order:
            return ""
        unit = state.get_unit(actor)
        labels = {"move": "调整阵位", "begin_attack": "准备攻击", "declare_attack": "集中火力" if focus else "发起攻击",
                  "begin_charge": "发起冲锋", "begin_fight": "先行接战", "rally": "集结重整",
                  "pile_in": "调整近战阵位", "finish_charge": "执行冲锋"}
        action = labels.get(command.kind, "执行本阶段行动")
        text = f"{unit.name or actor}{action}。"
        theme = self.plan.commentary_theme_zh
        if theme and any("\u4e00" <= char <= "\u9fff" for char in theme):
            text += f"战术意图：{theme}"
        return public_text(text)[:140]


def _remaining(plan, state, side):
    acted = set(state.acted_units)
    remaining = tuple(key for key in plan.activation_order if key not in acted)
    if plan.activation_order != (*tuple(key for key in plan.activation_order if key in acted), *remaining):
        raise PlanError("a queued unit acted before an earlier planned unit")
    partial = plan.model_copy(update={"activation_order": remaining,
                                     "unit_intents": tuple(row for row in plan.unit_intents if row.unit_id not in acted)})
    # References belonging to a consumed activation no longer influence play.
    return validate_phase_plan(partial, state, side)


def _system(state, roster_bytes):
    knowledge = MatchKnowledge.build(state, roster_bytes)
    cards = []
    for unit in sorted(state.units, key=lambda row: row.id):
        points = knowledge.valuations.points(unit)
        cards.append({"id": unit.id, "name": unit.name, "side": unit.side,
                      "roles": knowledge.roles[unit.id], "move": unit.move, "max_hp": unit.max_health,
                      "save": unit.save, "ward": unit.ward, "oc": unit.control, "points": points.points})
    matrix = knowledge.matchups.baseline_damage
    featured = {}
    for card in cards:
        key = card["id"]
        for mode in ("ranged", "melee"):
            rows = sorted(((value, target) for (source, target, attack_mode), value in matrix.items()
                           if source == key and attack_mode == mode and value > 0.),
                          key=lambda row: (-row[0], row[1]))[:2]
            if rows:
                featured.setdefault(key, {})[mode] = [(target, round(value, 2)) for value, target in rows]
    example = PhasePlan(phase="move", activation_order=(), unit_intents=(),
                        commentary_theme_zh="控制中央并保护后排").model_dump(mode="json")
    return ("你是 AoS 第四版作战参谋。只输出符合 Schema 的 JSON 对象。每个阶段先排序本方未行动单位，"
            "可为空或只列最重要的单位。目标、护卫、集火均引用当前快照中的 ID。单位只能执行裁判引擎允许的动作。"
            "以得分、站位和保全战力为先。commentary_theme_zh 用简短简体中文描述战术意图，可少量使用阵营风味。"
            "不输出坐标命令、投骰值或解释文字。静态对位是满编基线，实际射程和修正按查询状态。\n"
            + canonical({"rules_revision": state.rules_revision, "battleplan": state.battleplan.id,
                         "charge_finish_inches": state.battleplan.charge_finish_range,
                         "combat_range_inches": state.battleplan.combat_range,
                         "roster": cards, "matchups": featured, "schema": PhasePlan.model_json_schema(),
                         "example": example}))


def _dynamic(decision):
    state = decision.state
    seen = set()
    choices = []
    for action in decision.actions:
        c = action.command
        row = (c.kind, actor_of(c, state), tuple(sorted(targets_of(c))))
        if row not in seen:
            seen.add(row)
            choices.append(row)
    return canonical({"side": decision.side, "turn": state.turn, "round": state.battle_round,
                      "phase": state.phase, "vp": state.vp.model_dump(), "cp": state.cp.model_dump(),
                      "acted": state.acted_units, "movable": decision.movable, "options": choices[:64],
                      "objectives": [{"id": pt.id, "xy": pt.center, "owner": next(
                          (row.owner for row in state.objectives if row.objective_id == pt.id), None)}
                                     for pt in live_objectives(state)],
                      "units": [{"id": unit.id, "side": unit.side, "xy": unit.position, "hp": unit.health,
                                 "models": len(unit.living_models), "oc": unit.control,
                                 "faction_terrain": unit.faction_terrain}
                                for unit in state.units if unit.on_field]})


class OperationalPlanner:
    def __init__(self, client, budget, *, profile="fast", model=DEFAULT_MODEL, thinking="auto", vision=False,
                 renderer=None, roster_bytes=None, reasoning_effort="low", top_p=None,
                 max_retries=1, max_replans=1, max_tokens=None):
        if profile not in PROFILES[1:] or thinking not in THINKING:
            raise ValueError("invalid L2 profile or thinking mode")
        if min(max_retries, max_replans) < 0:
            raise ValueError("L2 retry and replan limits must be nonnegative")
        self.client, self.budget = client, budget
        self.profile, self.model, self.thinking = profile, model, thinking
        self.vision, self.renderer, self.roster_bytes = vision, renderer or render_png, roster_bytes
        self.reasoning_effort, self.top_p, self.max_tokens = reasoning_effort, top_p, max_tokens
        self.max_retries, self.max_replans = max_retries, max_replans
        self.trace = []
        self._prefix = None
        self._scope = None
        self._plan = None
        self._attempted = False
        self._replans = 0
        self._owner = uuid4().hex

    async def advise(self, decision, route):
        state = decision.state
        side = decision.side
        current = scope(state, side)
        if current != self._scope:
            if self._plan is not None:
                self.trace.append({"kind": "expired", "reason": "phase_scope", "scope": self._scope,
                                   "window_id": state.window_id})
            self._scope, self._plan, self._attempted, self._replans = current, None, False, 0
        kind = state.decision_kind
        if route.policy != "strategy" or state.phase not in MAIN_PHASES or state.active_side != side:
            return None
        main = kind == state.phase and not state.opponent_window
        if not main and kind not in FOLLOWUPS:
            return None
        if self._plan is not None:
            try:
                return PhasePreference(_remaining(self._plan, state, side))
            except PlanError as error:
                self._plan = None
                self.trace.append({"kind": "degrade", "reason": "stale_plan", "scope": current,
                                   "window_id": state.window_id, "detail": str(error)})
                if self._replans < self.max_replans:
                    self._replans += 1
                    self._attempted = False
        if not main or self._attempted:
            return None
        self._attempted = True
        try:
            if self._prefix is None:
                self._prefix = _system(state, self.roster_bytes)
            enabled = self.thinking == "on" or (
                self.thinking == "auto" and self.profile == "competitive" and state.phase in COMPLEX_PHASES)
            if self.vision and self.model != DEFAULT_MODEL:
                raise LLMError("vision_unsupported")
            png = self.renderer(state) if self.vision else None
            data = build_request(self._prefix, _dynamic(decision), model=self.model, thinking=enabled,
                                 reasoning_effort=self.reasoning_effort, max_tokens=self.max_tokens,
                                 top_p=self.top_p if enabled else None, png=png)
        except LLMError as error:
            self._degrade(state, error.reason)
            return None
        except Exception:
            self._degrade(state, "prompt_error")
            return None
        operation = (self._owner, current, self._replans)
        for attempt in range(1 + min(self.max_retries, self.budget.max_retries)):
            start = perf_counter_ns()
            audit = CallAudit()
            error = None
            try:
                self._plan = await asyncio.to_thread(self.client.phase_plan, data, state, side, self.budget,
                                                     operation=operation, audit=audit)
            except LLMError as failure:
                error = failure
            except Exception:
                error = LLMError("transport_error")
            finally:
                if audit.sent:
                    self.trace.append({"kind": "llm", "scope": current, "window_id": state.window_id,
                                       "attempt": attempt + 1, "replan": self._replans, "thinking": enabled,
                                       "vision": png is not None, "max_tokens": data["max_tokens"],
                                       "llm_ms": (perf_counter_ns() - start) / 1e6,
                                       "reason": error.reason if error else None, "status": error.status if error else None,
                                       **audit.data})
            if error is None:
                plan = self._plan.model_copy(update={"commentary_theme_zh": public_text(self._plan.commentary_theme_zh)})
                self._plan = plan
                self.trace.append({"kind": "plan", "scope": current, "window_id": state.window_id,
                                   "replan": self._replans, "plan": plan.model_dump(mode="json")})
                return PhasePreference(plan)
            if not error.retryable or attempt >= min(self.max_retries, self.budget.max_retries):
                self._degrade(state, error.reason)
                return None
            if error.reason == "truncated":
                retry = retry_output_budget(data)
                if retry is None:
                    self._degrade(state, error.reason)
                    return None
                data = retry
            elif error.reason == "schema_error":
                data = retry_phase_contract(data)
        return None

    def _degrade(self, state, reason):
        self.trace.append({"kind": "degrade", "reason": reason, "scope": self._scope, "window_id": state.window_id})


def operational_metrics(rows):
    rows = tuple(rows)
    calls = [row for row in rows if row["kind"] == "llm"]
    times = sorted(row["llm_ms"] for row in calls)
    paired = [row for row in calls if row.get("cached_tokens") is not None]
    prompt = sum(row["prompt_tokens"] for row in paired)
    confirmed = [row["confirmed_peak_usd"] for row in calls if row.get("confirmed_peak_usd") is not None]
    return {"l2_calls": len(calls), "model_calls": len(calls),
            "reasoning_tokens": sum(row.get("reasoning_tokens") or 0 for row in calls),
            "cache_hit_rate": sum(row["cached_tokens"] for row in paired) / prompt if prompt else None,
            "confirmed_peak_usd": sum(confirmed),
            "unconfirmed_reserved_usd": sum(row["reserved_peak_usd"] for row in calls
                                             if row.get("confirmed_peak_usd") is None),
            "soft_forecast_usd": 2 * sum(confirmed) / len(confirmed) if confirmed else None,
            "l2_retries": sum(row["attempt"] > 1 for row in calls),
            "l2_replans": sum(row["kind"] == "plan" and row["replan"] > 0 for row in rows),
            "l2_errors": dict(Counter(row["reason"] for row in calls if row["reason"])),
            "l2_degradations": dict(Counter(row["reason"] for row in rows if row["kind"] == "degrade")),
            "llm_ms": {"total": sum(times), "p95": times[ceil(.95 * len(times)) - 1] if times else None}}
