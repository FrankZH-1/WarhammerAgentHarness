"""Cooperative limit for speculative geometry searches."""
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic


class SearchExhausted(RuntimeError):
    pass


@dataclass
class SearchBudget:
    deadline: float
    remaining: int = 6000
    planners: dict = field(default_factory=dict)
    keep_detours: bool = False

    def check(self):
        self.remaining -= 1
        if self.remaining < 0 or monotonic() >= self.deadline:
            raise SearchExhausted("formation search budget exhausted")


current_budget: ContextVar[SearchBudget | None] = ContextVar("formation_budget", default=None)


def check_budget():
    if (budget := current_budget.get()) is not None:
        budget.check()
