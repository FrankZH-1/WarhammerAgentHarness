"""Validated wire dice expressions and their discrete distributions."""
from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Annotated

from pydantic import Field

PATTERN = r"^(?:(?:[1-9]|10)?D[36])(?:\+(?:[0-9]|1[0-9]|20))?$"
DiceValue = Annotated[int, Field(gt=0)] | Annotated[str, Field(pattern=PATTERN)]


@dataclass(frozen=True)
class DiceExpr:
    count: int
    sides: int
    flat: int

    @property
    def pmf(self):
        return distribution(self)

    def roll(self, die):
        rolls = tuple(die(self.sides) for _ in range(self.count))
        return sum(rolls) + self.flat, rolls


@lru_cache(maxsize=256)
def parse(value: int | str) -> DiceExpr:
    if type(value) is int and value > 0:
        return DiceExpr(0, 0, value)
    if isinstance(value, str) and re.fullmatch(PATTERN, value):
        dice, _, flat = value.partition("+")
        count, sides = dice.split("D")
        return DiceExpr(int(count or 1), int(sides), int(flat or 0))
    raise ValueError(f"unsupported dice expression {value!r}")


@lru_cache(maxsize=256)
def distribution(expr: DiceExpr):
    weights = {expr.flat: 1}
    for _ in range(expr.count):
        next_weights = {}
        for total, weight in weights.items():
            for die in range(1, expr.sides + 1):
                key = total + die
                next_weights[key] = next_weights.get(key, 0) + weight
        weights = next_weights
    denominator = expr.sides ** expr.count
    return tuple((total, weight / denominator) for total, weight in sorted(weights.items()))
