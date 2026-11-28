"""Structured tool loop for the v8 match player interface."""
import asyncio
from base64 import b64encode
from dataclasses import dataclass, field
from time import monotonic
from threading import Lock
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, field_validator

from .agent import (DEFAULT_MODEL, DeepSeekPlayer, ModelServiceError, estimate_cost_usd, public_text,
                    usage_metrics)
from .i18n import ABILITIES, FACTIONS, UNITS, zh_side
from .live import Proposal
from .model import Data
from .prompt import MatchPrompt, canonical, dynamic_context
from .render import render_png
from .tactics import TOOLS, Tactics
from .visuals import focus_unit


class ToolCall(Data):
    tool: Literal["validate_and_repair_move", "assess_threat_map", "simulate_combat",
                  "evaluate_charge_and_rally", "compare_retreat_vs_hold"]
    arguments: dict


class CallTools(Data):
    action: Literal["call_tool"]
    calls: Annotated[tuple[ToolCall, ...], Field(min_length=1, max_length=2)]


class CommitAction(Data):
    action: Literal["commit"]
    option: int | None = Field(default=None, ge=1)
    proposal_id: str | None = None
    commentary: str = Field(max_length=140)
    taunt: str = Field(max_length=80)
    turn_plan: str = Field(max_length=140)

    @field_validator("proposal_id", mode="before")
    @classmethod
    def normalize_proposal_id(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


RESPONSE = TypeAdapter(Annotated[CallTools | CommitAction, Field(discriminator="action")])


def localized(value):
    for name, translation in (UNITS | ABILITIES | FACTIONS).items():
        value = value.replace(name, translation)
    for name, translation in (("All-out Attack", "全力进攻"), ("All-out Defence", "全力防御"),
                              ("Guarded Hero", "英雄护卫"), ("Obscuring", "遮蔽")):
        value = value.replace(name, translation)
    return public_text(value)


def build_prompt(state):
    data = MatchPrompt.build(state, RESPONSE.json_schema()).system.split("\n", 1)[1]
    glossary = (
        "你是战锤西格玛时代战术选手。目标是赢得 VP，审查走位后的控点、威胁与 CP 收益。"
        '只输出 JSON。工具示例 {"action":"call_tool","calls":[{"tool":"validate_and_repair_move","arguments":'
        '{"unit_id":"red:unit","destination":[15,22],"waypoints":[[12,20]],"formation":"keep"}}]}。'
        '提交示例 {"action":"commit","proposal_id":"已验证编号","commentary":"解放者占据目标点。",'
        '"taunt":"","turn_plan":"控制中央，留下1 CP用于全力防御。"}。'
        "也可改用 option 选择 legal_actions 中的编号。commentary、taunt、turn_plan 必须填写，"
        "可用空字符串。使用官方简体中文名称，保留命令中的单位 ID。"
        "reaction 有全力进攻或全力防御时，先用 simulate_combat，attacker_id 和 target_id 从 pending 读取。"
        "看 commands.all_out_attack.damage_delta（越正越好）或 all_out_defence.damage_delta（越负越好）。"
        "对当前目标有明显收益且 CP 充裕就使用；无收益时保留 CP。"
        "hero 考虑集结前先用 evaluate_charge_and_rally，检查治疗量和复活概率；"
        "撤退前先用 compare_retreat_vs_hold，比较控点与伤亡。"
        "move、charge、maneuver、pile_in 中用 validate_and_repair_move 校验自创路线。"
        "检查 all_obscuring（部分遮蔽仍暴露）、guarded_hero、oc_changes、enemy_charge_threats，"
        "未达战术目的且还有轮次就改坐标再校验。最后优先提交已经达到目标的合法提案或编号选项。"
        "目的地和航点单位是英寸。回合计划仅供本方；在最终提交时更新。"
        "有 benchmark_objective 时以该局面任务为当前目标。最后一轮必须提交。不要连续重复同一工具请求。\n"
    )
    return glossary + data + "\n" + canonical({name: spec.model_json_schema() for name, spec in TOOLS.items()})


def space_window(decision):
    return bool(decision.movable)


class BudgetExhausted(RuntimeError):
    pass


@dataclass
class ApiBudget:
    calls_limit: int
    dollars: float
    attempts: int = 0
    reserved: float = 0.
    stopped: bool = False
    lock: Lock = field(default_factory=Lock, repr=False)

    def stop(self):
        with self.lock:
            self.stopped = True

    def reserve(self, request):
        if request["model"] != DEFAULT_MODEL:
            raise ValueError("the USD-capped benchmark requires deepseek-flash")
        # Count UTF-8 bytes for a conservative bound on text tokens; image tokens
        # have a separate published maximum. Include per-message framing.
        tokens = 96
        for message in request["messages"]:
            content = message["content"]
            tokens += 32 + (len(content.encode()) if isinstance(content, str) else sum(
                len(part["text"].encode()) if part["type"] == "text" else 1024 for part in content))
        ceiling = (tokens * .30 + request["max_tokens"] * 1.20) / 1_000_000
        with self.lock:
            if self.stopped or self.attempts >= self.calls_limit or self.reserved + ceiling > self.dollars:
                raise BudgetExhausted("paid request cap, USD cap or provider stop reached")
            self.attempts += 1
            self.reserved += ceiling
        return ceiling

    def settle(self, reserve, payload, model):
        row = {"model": model, **usage_metrics(payload.get("usage") or {})}
        if (cost := estimate_cost_usd(row)) is not None:
            with self.lock:
                self.reserved += cost[1] - reserve


class ToolAgentPlayer(DeepSeekPlayer):
    max_attempts = 1

    def __init__(self, *args, system=None, rounds=3, **kwargs):
        super().__init__(*args, **kwargs)
        if not 1 <= rounds <= 4:
            raise ValueError("tool rounds must be between 1 and 4")
        self.system = system
        self.rounds = rounds
        self.turn_plan = ""
        self._next_plan = None
        self.window_rows = []
        self.tool_rows = []

    async def choose(self, decision, feedback):
        if len(decision.actions) == 1 and not decision.movable:
            return Proposal(decision.select(1))
        if self.system is None:
            self.system = build_prompt(decision.state)
        if self.presenter is not None:
            await self.presenter.notice(f"{zh_side(decision.side)} [{self.model}] 正在评估战术...")
        state = decision.state
        started = monotonic()
        window_deadline = started + self.timeout
        space = space_window(decision)
        phase = state.decision_kind
        limit = self.rounds if space or phase in {"priority", "hero", "combat", "charge"} else min(2, self.rounds)
        window = {"side": decision.side, "window": state.window_id, "phase": phase, "space": space, "status": "pending"}
        self.window_rows.append(window)
        tactics = Tactics(decision)
        dynamic = dynamic_context(decision, feedback)
        text = canonical({**dynamic, "movable": decision.movable, "tool_rounds": limit}) + "\n" + canonical({"turn_plan": self.turn_plan})
        content = text
        if space:
            focus = focus_unit(state) or (decision.movable[0] if len(decision.movable) == 1 else None)
            png = b64encode(render_png(state, focus_unit_id=focus, action_cue=decision.action_cue)).decode("ascii")
            content = [{"type": "text", "text": text},
                       {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}", "detail": "original"}}]
        messages = [{"role": "system", "content": self.system}, {"role": "user", "content": content}]
        seen = {}
        try:
            failure = ""
            for round_number in range(limit + 1):
                if len(self.calls) >= self.call_limit:
                    raise ValueError("model call budget exhausted")
                remaining = window_deadline - monotonic()
                if remaining <= 0:
                    raise ValueError("tool window timed out")
                row = {"side": decision.side, "window": state.window_id, "model": self.model, "player": "tool-ai",
                       "status": "pending", "vision": space, "round": round_number, "retry": bool(failure)}
                self.calls.append(row)
                request = {"model": self.model, "stream": False, "thinking": {"type": "disabled"}, "temperature": 0,
                           "max_tokens": 400, "response_format": {"type": "json_object"}, "messages": messages[:]}
                call_started = monotonic()
                try:
                    payload = await asyncio.wait_for(asyncio.to_thread(self._request, request), timeout=remaining)
                    row.update(usage_metrics(payload.get("usage") or {}))
                    raw = payload["choices"][0]["message"]["content"]
                    response = RESPONSE.validate_json(raw)
                    if isinstance(response, CommitAction):
                        row["commit_id"] = True
                        if (response.option is None) == (response.proposal_id is None):
                            raise ValueError("commit requires exactly one of option/proposal_id")
                        command = (decision.select(response.option) if response.option is not None
                                   else tactics.proposal(response.proposal_id).command)
                        self._next_plan = localized(response.turn_plan)[:140]
                        row["status"] = "commit_pending"
                        return Proposal(command, localized(response.commentary)[:140], localized(response.taunt)[:80])
                    if round_number >= limit:
                        raise ValueError("tool limit reached; expected commit")
                except BudgetExhausted:
                    row["status"] = "budget_blocked"
                    window["status"] = "stopped"
                    raise
                except ModelServiceError:
                    row["status"] = "service_failed"
                    window["status"] = "stopped"
                    raise
                except (ValueError, LookupError, TypeError, OSError, TimeoutError) as error:
                    failure = str(error).splitlines()[0][:200] or type(error).__name__
                    row.update(status="rejected", error=failure)
                    if round_number >= limit:
                        raise ValueError(failure) from error
                    messages.append({"role": "user", "content": canonical({"previous_error": failure,
                        "next": "commit only" if round_number + 1 == limit else "correct JSON and continue"})})
                    continue
                finally:
                    row["latency_ms"] = round((monotonic() - call_started) * 1000, 2)

                row["status"] = "tool_round"
                results = []
                failure = ""
                for call in response.calls:
                    begin = monotonic()
                    key = canonical(call.model_dump())
                    repeated = key in seen
                    try:
                        result = seen[key] if repeated else tactics.execute(call.tool, call.arguments)
                        seen[key] = result
                    except (ValueError, LookupError, TypeError) as error:
                        errors = getattr(error, "errors", None)
                        if callable(errors):
                            failure = "; ".join(
                                ".".join(map(str, issue["loc"])) + ": " + issue["msg"]
                                for issue in errors()[:3])[:220]
                        else:
                            failure = str(error).splitlines()[0][:200]
                        result = {"status": "invalid_arguments", "error": failure}
                    facts = {name: result[name] for name in ("status", "offset_inches", "clamped_to_budget")
                             if name in result}
                    self.tool_rows.append({"side": decision.side, "window": state.window_id, "tool": call.tool,
                                           "arguments": call.arguments, "result": result, "repeat": repeated,
                                           "latency_ms": round((monotonic() - begin) * 1000, 2),
                                           "valid": result.get("status") != "invalid_arguments", **facts})
                    compact = {key: value for key, value in result.items() if key not in {"model_paths", "model_positions"}}
                    results.append({"tool": call.tool, "result": compact})
                messages.extend(({"role": "assistant", "content": raw},
                                 {"role": "user", "content": canonical({"results": results,
                                     "next": "commit only" if round_number + 1 == limit else "call_tool or commit"})}))
        finally:
            window["latency_ms"] = round((monotonic() - started) * 1000, 2)

    def record_accepted(self, decision):
        if self.calls and self.calls[-1]["window"] == decision.state.window_id and self.calls[-1]["status"] == "commit_pending":
            self.calls[-1]["status"] = "accepted"
            self.window_rows[-1].update(status="accepted", turn_plan=self._next_plan)
            self.turn_plan = self._next_plan or ""
        self._next_plan = None

    def record_fallback(self, decision, feedback):
        if self.calls and self.calls[-1]["status"] == "commit_pending":
            self.calls[-1].update(status="rejected", error=feedback)
        if self.window_rows and self.window_rows[-1]["window"] == decision.state.window_id:
            self.window_rows[-1].update(status="fallback", error=feedback)
        super().record_fallback(decision, feedback)
        self._next_plan = None
