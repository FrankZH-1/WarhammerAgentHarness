import asyncio
from base64 import b64encode
import json
import os
from pathlib import Path
from stat import S_IMODE
from time import monotonic
from typing import Annotated
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pydantic import Field

from .i18n import zh_side
from .live import Decision, Presenter, Proposal
from .model import AttackResolved, BattleState, Data
from .render import render_png
from .prompt import MatchPrompt, canonical, dynamic_context
from .visuals import focus_unit

DEFAULT_MODEL = "deepseek-flash"
DEEPSEEK_ENDPOINT = "https://api.deepseek.com/chat/completions"
KEY_PATH = Path.home() / ".config" / "tabletop-arena" / "deepseek.key"
# Published USD rates per million tokens on 2026-11-27. Off-peak rates are half.
# https://api-docs.deepseek.com/quick_start/pricing/
PEAK_RATES_USD = {
    DEFAULT_MODEL: (0.006, 0.30, 1.20),
    "deepseek-v4-pro": (0.044, 1.32, 3.96),
}


def estimate_cost_usd(row: dict) -> tuple[float, float] | None:
    rates = PEAK_RATES_USD.get(row["model"])
    prompt = row.get("prompt_tokens")
    cached = row.get("cached_tokens")
    completion = row.get("completion_tokens")
    if rates is None or any(type(value) is not int for value in (prompt, cached, completion)):
        return None
    if not 0 <= cached <= prompt or completion < 0:
        return None
    cache_rate, input_rate, output_rate = rates
    peak = (cached * cache_rate + (prompt - cached) * input_rate + completion * output_rate) / 1_000_000
    return peak / 2, peak


def usage_metrics(usage: dict) -> dict:
    def known(field):
        value = usage.get(field)
        return value if type(value) is int and value >= 0 else None

    prompt, hit, miss = map(known, ("prompt_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"))
    if prompt is not None and hit is not None and miss is None and hit <= prompt:
        miss = prompt - hit
    return {"prompt_tokens": prompt, "cached_tokens": hit, "uncached_input_tokens": miss,
            "completion_tokens": known("completion_tokens")}


class ModelServiceError(RuntimeError):
    """The provider needs human intervention before the match can use it."""


def request_completion(api_key: str, timeout: float, data: dict) -> dict:
    request = Request(DEEPSEEK_ENDPOINT, json.dumps(data).encode(), method="POST",
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code in {401, 402, 403, 429}:
            raise ModelServiceError(f"DeepSeek HTTP {exc.code}. Check the API key, balance, permissions or rate limit.") from exc
        try:
            detail = json.loads(exc.read(8192)).get("error", {}).get("message", "")
            detail = " ".join(str(detail).replace(api_key, "[redacted]").split())[:180] if api_key else ""
        except (ValueError, AttributeError, OSError):
            detail = ""
        raise ValueError(f"DeepSeek HTTP {exc.code}" + (f" ({detail})" if detail else "")) from exc


def read_api_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    if KEY_PATH.exists():
        if S_IMODE(KEY_PATH.stat().st_mode) & 0o077:
            raise ValueError(f"set permissions to 600 for {KEY_PATH}")
        key = KEY_PATH.read_text(encoding="utf-8").strip()
        if key:
            return key
    raise ValueError(f"set DEEPSEEK_API_KEY or save it in {KEY_PATH}")


class ModelChoice(Data):
    option: Annotated[int, Field(ge=1)]
    commentary: Annotated[str, Field(max_length=140)] = ""
    taunt: Annotated[str, Field(max_length=80)] = ""


def public_text(value: str) -> str:
    # Caption is plain text in TTS's Unity UI.
    return " ".join(value.replace("<", "‹").replace(">", "›").split())


class DeepSeekPlayer:
    max_attempts = 3

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, *, vision: bool = False,
                 timeout: float = 35, call_limit: int = 24, presenter: Presenter | None = None,
                 match_prompt: MatchPrompt | None = None, budget=None, space_vision_only: bool = False):
        self._api_key = api_key
        self.model = model
        self.vision = vision
        self.timeout = timeout
        self.presenter = presenter
        self.call_limit = call_limit
        self.calls: list[dict] = []
        self.last_action = ""
        self.match_prompt = match_prompt
        self.budget = budget
        self.space_vision_only = space_vision_only

    async def choose(self, decision: Decision, feedback: str) -> Proposal:
        self.record_rejection(feedback)
        if self.match_prompt is None:
            self.match_prompt = MatchPrompt.build(decision.state, ModelChoice.model_json_schema())
        if len(decision.actions) == 1 and not decision.movable:
            return Proposal(decision.select(1))
        if sum(row["status"] != "fallback" for row in self.calls) >= self.call_limit:
            raise ValueError("model call budget exhausted")
        if self.presenter is not None:
            await self.presenter.notice(f"{zh_side(decision.side)} [{self.model}] 正在思考行动...")
        state = decision.state
        request = self.build_request(decision, feedback)
        row = {
            "side": decision.side, "window": state.window_id, "model": self.model,
            "endpoint": DEEPSEEK_ENDPOINT,
            "vision": self.vision and (not self.space_vision_only or bool(decision.movable)), "status": "pending",
            "prompt_tokens": None, "cached_tokens": None, "completion_tokens": None,
        }
        self.calls.append(row)
        start = monotonic()
        try:
            response = await asyncio.wait_for(asyncio.to_thread(self._request, request), timeout=self.timeout + 1)
            row.update(usage_metrics(response.get("usage") or {}))
            choice = ModelChoice.model_validate_json(response["choices"][0]["message"]["content"])
            command = decision.select(choice.option)
            self.last_action = decision.actions[choice.option - 1].label
            return Proposal(command, public_text(choice.commentary), public_text(choice.taunt))
        except ModelServiceError as exc:
            row.update(status="rejected", error=str(exc))
            raise
        except (ValueError, LookupError, TypeError, OSError) as exc:
            row.update(status="rejected", error=str(exc).splitlines()[0])
            raise ValueError(f"model response failed: {row['error']}") from exc
        finally:
            row["latency_ms"] = round((monotonic() - start) * 1000)

    def build_request(self, decision: Decision, feedback: str = "", *, legacy: bool = False) -> dict:
        if legacy:
            text = json.dumps(self.legacy_context(decision, feedback), ensure_ascii=False)
            system = (
                "You are a player in a tabletop demo. Choose an option number from legal_actions. "
                "Prefer moving toward an objective and attacking when legal. Guard when helpful. "
                'Return only a JSON object such as {"option": 1, "commentary": "Advance", "taunt": ""}. '
                "Keep commentary and taunt brief and suitable for a public caption."
            )
        else:
            if self.match_prompt is None:
                self.match_prompt = MatchPrompt.build(decision.state, ModelChoice.model_json_schema())
            text = canonical(dynamic_context(decision, feedback))
            system = self.match_prompt.system
        content = text
        if self.vision and (not self.space_vision_only or decision.movable):
            focus = focus_unit(decision.state) or (decision.action_cue.unit_id if decision.action_cue else None)
            image = b64encode(render_png(decision.state, focus_unit_id=focus, action_cue=decision.action_cue)).decode("ascii")
            content = [{"type": "text", "text": text},
                       {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}}]
        return {"model": self.model, "stream": False, "thinking": {"type": "disabled"},
                "response_format": {"type": "json_object"}, "temperature": 0, "max_tokens": 200,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}

    def legacy_context(self, decision: Decision, feedback: str) -> dict:
        state = decision.state
        context = {
            "side": decision.side, "round": state.battle_round, "turn": state.turn,
            "phase": state.decision_kind,
            "cp": state.cp.model_dump(), "vp": state.vp.model_dump(),
            "units": [{"id": unit.id, "side": unit.side, "position": unit.position,
                       "hp": unit.health, "range": unit.weapon.range if unit.weapon else max(
                           (slot.weapon.range for model in unit.living_models for slot in model.weapons
                            if slot.mode == "ranged"), default=None),
                       **({"name": unit.name, "models_alive": len(unit.living_models)} if unit.models else {})}
                      for unit in state.units],
            "objectives": [{"id": point.id, "position": point.center} for point in state.board.objectives],
            "legal_actions": {number: action.label for number, action in enumerate(decision.actions, 1)},
        }
        if isinstance(state, BattleState):
            context["turn_owner"] = state.active_side
            context["round_first"] = state.round_first
            context["priority_winner"] = state.priority_winner
            context["charge"] = state.charge.model_dump(mode="json") if state.charge else None
            if state.rules_revision >= 8:
                context["maneuver"] = state.maneuver.model_dump(mode="json") if state.maneuver else None
                context["rally"] = state.rally.model_dump(mode="json") if state.rally else None
                context["fight"] = state.fight.model_dump(mode="json") if state.fight else None
            if state.damage_window:
                damage = state.damage_window.damage
                context["damage_to_allocate"] = {"target": damage.target_id, "amount": (
                    damage.damage_allocated if isinstance(damage, AttackResolved) else damage.amount
                )}
            if state.ability_pack:
                context["magic"] = state.magic.model_dump(mode="json") if state.magic else None
                context["rituals"] = [row.model_dump(mode="json") for row in state.rituals]
            context["terrain"] = [{"id": region.id, "no_stop": region.blocks_landing,
                                   "elevation": region.elevation} for region in state.board.terrain]
            for data, unit in zip(context["units"], state.units):
                data["elevation"] = unit.elevation
                data["melee_range"] = unit.melee.range if unit.melee else None
        if self.last_action:
            context["your_previous_action"] = self.last_action
        if feedback:
            context["previous_error"] = feedback
        return context

    def _request(self, data: dict) -> dict:
        reservation = self.budget.reserve(data) if self.budget is not None else None
        try:
            result = request_completion(self._api_key, self.timeout, data)
        except ModelServiceError:
            if self.budget is not None:
                self.budget.stop()
            raise
        if reservation is not None:
            self.budget.settle(reservation, result, self.model)
        return result

    def record_accepted(self, decision: Decision) -> None:
        if self.calls and self.calls[-1]["window"] == decision.state.window_id:
            self.calls[-1]["status"] = "accepted"

    def record_rejection(self, feedback: str) -> None:
        if feedback and self.calls and self.calls[-1]["status"] == "pending":
            self.calls[-1].update(status="rejected", error=feedback)

    def record_fallback(self, decision: Decision, feedback: str) -> None:
        self.record_rejection(feedback)
        self.calls.append({"side": decision.side, "window": decision.state.window_id,
                           "model": self.model, "status": "fallback", "error": feedback})
