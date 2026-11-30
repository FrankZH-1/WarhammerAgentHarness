"""Native DeepSeek JSON protocol and atomic peak-price reservations."""
from base64 import b64encode
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import json
from math import isfinite
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import ValidationError

from ..agent import DEEPSEEK_ENDPOINT, DEFAULT_MODEL, PEAK_RATES_USD
from .intents import PhasePlan, PlanError, validate_phase_plan

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class LLMError(RuntimeError):
    def __init__(self, reason, *, retryable=False, status=None):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable
        self.status = status


def build_request(system, dynamic, *, model=DEFAULT_MODEL, thinking=False, reasoning_effort="low",
                  max_tokens=None, top_p=None, png=None, temperature=None, presence_penalty=None,
                  frequency_penalty=None):
    if model not in PEAK_RATES_USD:
        raise LLMError("unsupported_model")
    if max_tokens is None:
        max_tokens = 2048 if thinking else 600
    if type(max_tokens) is not int or max_tokens <= 0:
        raise LLMError("invalid_max_tokens")
    content = dynamic
    if png is not None:
        if model != DEFAULT_MODEL:
            raise LLMError("vision_unsupported")
        if not png.startswith(PNG_SIGNATURE):
            raise LLMError("invalid_png")
        content = [{"type": "text", "text": dynamic},
                   {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64encode(png).decode("ascii")}}]
    data = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "thinking": {"type": "enabled" if thinking else "disabled"}, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"}}
    if thinking:
        if reasoning_effort not in {"low", "high", "max"}:
            raise LLMError("invalid_reasoning_effort")
        data["reasoning_effort"] = reasoning_effort
    else:
        data.update({key: value for key, value in (("temperature", temperature), ("presence_penalty", presence_penalty),
                                                   ("frequency_penalty", frequency_penalty)) if value is not None})
    if top_p is not None:
        if not thinking or model != DEFAULT_MODEL or not .95 <= top_p <= 1.:
            raise LLMError("invalid_top_p")
        data["top_p"] = top_p
    return data


def prompt_token_bound(data):
    # A UTF-8 byte can account for at most one text token. Add request and
    # message framing, and count image embeddings separately from base64.
    count = 128
    for message in data["messages"]:
        count += 32
        content = message["content"]
        if isinstance(content, str):
            count += len(content.encode("utf-8"))
        else:
            count += sum(16 + (1024 if part["type"] == "image_url" else len(part["text"].encode("utf-8")))
                         for part in content)
    return count


def _cost(model, prompt, cached, completion):
    hit_rate, input_rate, output_rate = map(lambda value: Decimal(str(value)), PEAK_RATES_USD[model])
    return (cached * hit_rate + (prompt - cached) * input_rate + completion * output_rate) / 1_000_000


def _cap(value):
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("USD caps must be finite and nonnegative") from None
    if not number.is_finite() or number < 0:
        raise ValueError("USD caps must be finite and nonnegative")
    return number


@dataclass(frozen=True)
class Usage:
    prompt: int
    cached: int | None
    completion: int
    reasoning: int | None

    @classmethod
    def read(cls, raw):
        if not isinstance(raw, dict):
            return None

        def nonnegative(value):
            return value if type(value) is int and value >= 0 else None

        prompt = nonnegative(raw.get("prompt_tokens"))
        completion = nonnegative(raw.get("completion_tokens"))
        if prompt is None or completion is None:
            return None
        cached = nonnegative(raw.get("prompt_cache_hit_tokens"))
        details = raw.get("completion_tokens_details")
        reasoning = nonnegative(details.get("reasoning_tokens")) if isinstance(details, dict) else None
        return cls(prompt, cached if cached is not None and cached <= prompt else None, completion, reasoning)


@dataclass(frozen=True)
class Reservation:
    number: int
    side: str
    model: str
    ceiling: Decimal
    prompt_limit: int
    completion_limit: int


@dataclass
class Account:
    calls: int = 0
    confirmed_calls: int = 0
    confirmed: Decimal = Decimal(0)
    held: Decimal = Decimal(0)


class BrainBudget:
    """Share one ledger across both sides, or across a series of matches."""
    def __init__(self, *, per_side_usd=None, total_usd=None, max_calls=180, max_calls_per_side=90, max_retries=1):
        limits = (max_calls, max_calls_per_side, max_retries)
        if any(type(limit) is not int or limit < 0 for limit in limits):
            raise ValueError("call and retry limits must be nonnegative integers")
        self._side_cap, self._total_cap = _cap(per_side_usd), _cap(total_usd)
        self.max_calls, self.max_calls_per_side, self.max_retries = limits
        self._total = Account()
        self._sides = {side: Account() for side in ("red", "blue")}
        self._operations = {}
        self._open = {}
        self._overruns = 0
        self._lock = Lock()

    def reserve(self, side, data, *, operation=None):
        model = data["model"]
        completion_limit = data["max_tokens"]
        if model not in PEAK_RATES_USD:
            raise LLMError("unsupported_model")
        if type(completion_limit) is not int or completion_limit <= 0:
            raise LLMError("invalid_max_tokens")
        prompt_limit = prompt_token_bound(data)
        ceiling = _cost(model, prompt_limit, 0, completion_limit)
        with self._lock:
            account = self._sides[side]
            key = (side, operation)
            prior = self._operations.get(key, 0) if operation is not None else 0
            if prior > self.max_retries:
                raise LLMError("retry_limit")
            for ledger, cap, limit in ((self._total, self._total_cap, self.max_calls),
                                       (account, self._side_cap, self.max_calls_per_side)):
                if ledger.calls >= limit:
                    raise LLMError("call_limit")
                if self._overruns or cap is not None and ledger.confirmed + ledger.held + ceiling > cap:
                    raise LLMError("usd_limit")
            for ledger in (self._total, account):
                ledger.calls += 1
                ledger.held += ceiling
            ticket = Reservation(self._total.calls, side, model, ceiling, prompt_limit, completion_limit)
            self._open[ticket.number] = ticket
            if operation is not None:
                self._operations[key] = prior + 1
            return ticket

    def settle(self, ticket, usage):
        with self._lock:
            if self._open.get(ticket.number) is not ticket:
                raise ValueError("invalid or already settled reservation")
            del self._open[ticket.number]
            if usage is None:
                return None
            amount = _cost(ticket.model, usage.prompt, usage.cached or 0, usage.completion)
            self._overruns += int(usage.prompt > ticket.prompt_limit or usage.completion > ticket.completion_limit)
            for ledger in (self._total, self._sides[ticket.side]):
                ledger.held -= ticket.ceiling
                ledger.confirmed += amount
                ledger.confirmed_calls += 1
            return float(amount)

    def snapshot(self):
        def row(ledger):
            return {"calls": ledger.calls, "confirmed_calls": ledger.confirmed_calls,
                    "confirmed_peak_usd": float(ledger.confirmed),
                    "unconfirmed_reserved_usd": float(ledger.held),
                    "soft_forecast_usd": float(2 * ledger.confirmed / ledger.confirmed_calls)
                    if ledger.confirmed_calls else None}

        with self._lock:
            return {**row(self._total), "reservation_overruns": self._overruns,
                    "by_side": {side: row(account) for side, account in self._sides.items()}}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_transport(request, timeout):
    with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
        return json.load(response)


@dataclass
class CallAudit:
    sent: bool = False
    data: dict = field(default_factory=dict)


class DeepSeekClient:
    def __init__(self, *, api_key="", transport=None, timeout=35.):
        if transport is None and not api_key:
            raise ValueError("a DeepSeek API key or offline transport is required")
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self._api_key = api_key
        self._transport = http_transport if transport is None else transport
        self.timeout = timeout

    def phase_plan(self, data, state, side, budget, *, operation=None, audit=None):
        audit = audit if audit is not None else CallAudit()
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request = Request(DEEPSEEK_ENDPOINT, body,
                          headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}"}, method="POST")
        # The ledger accounts for the exact serialized payload, even when a
        # caller shares a mutable input dict across workers.
        wire = json.loads(body)
        if wire["model"] != DEFAULT_MODEL and any(
            isinstance(row["content"], list) and any(part["type"] == "image_url" for part in row["content"])
            for row in wire["messages"]
        ):
            raise LLMError("vision_unsupported")
        ticket = budget.reserve(side, wire, operation=operation)
        audit.sent = True
        audit.data.update(model=ticket.model, reserved_peak_usd=float(ticket.ceiling))
        usage = None
        try:
            payload = self._transport(request, self.timeout)
            if not isinstance(payload, dict) or not payload:
                raise LLMError("empty_response", retryable=True)
            usage = Usage.read(payload.get("usage"))
            audit.data.update(request_id=str(payload.get("id") or "")[:200],
                              response_model=str(payload.get("model") or "")[:100])
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise LLMError("service_response" if payload.get("error") else "empty_response", retryable=True)
            choice = choices[0]
            finish = choice.get("finish_reason")
            audit.data["finish_reason"] = finish if isinstance(finish, str) else None
            if finish == "length":
                raise LLMError("truncated", retryable=True)
            message = choice.get("message")
            if finish in ("content_filter", "refusal") or isinstance(message, dict) and message.get("refusal"):
                raise LLMError("refused")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str) or not content.strip():
                raise LLMError("empty_content", retryable=True)
            try:
                plan = PhasePlan.model_validate_json(content)
            except ValidationError as error:
                issues = error.errors(include_input=False, include_context=False, include_url=False)
                audit.data["validation_issues"] = [{"field": ".".join(map(str, row["loc"])), "type": row["type"]}
                                                   for row in issues[:10]]
                reason = "invalid_json" if any(row["type"] == "json_invalid" for row in issues) else "schema_error"
                raise LLMError(reason, retryable=True) from None
            try:
                validate_phase_plan(plan, state, side)
            except PlanError as error:
                audit.data["plan_error"] = str(error)
                raise LLMError("invalid_plan", retryable=True) from None
            if usage is None:
                raise LLMError("missing_usage")
            return plan
        except HTTPError as error:
            raise LLMError("http_error", status=error.code, retryable=error.code in (408, 429) or error.code >= 500) from None
        except TimeoutError:
            raise LLMError("timeout", retryable=True) from None
        except URLError as error:
            reason = "timeout" if isinstance(error.reason, TimeoutError) else "transport_error"
            raise LLMError(reason, retryable=True) from None
        except (OSError, RuntimeError, ValueError) as error:
            if isinstance(error, LLMError):
                raise
            raise LLMError("transport_error", retryable=True) from None
        finally:
            audit.data["confirmed_peak_usd"] = budget.settle(ticket, usage)
            if usage is not None:
                audit.data.update(prompt_tokens=usage.prompt, cached_tokens=usage.cached,
                                  completion_tokens=usage.completion, reasoning_tokens=usage.reasoning)
