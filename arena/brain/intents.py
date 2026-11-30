"""Advisory, frozen L2 plans expressed in engine identifiers."""
from typing import Annotated, Literal

from pydantic import Field

from ..model import BattleState, Data, Side
from ..season_v10 import live_objectives

GoalKind = Literal["hold_objective", "contest_steal", "screen_unit", "stage_charge", "execute_charge",
                   "fire_lane", "assassinate", "retreat_preserve", "zone_deny"]
Stance = Literal["aggressive", "balanced", "protective", "all_in"]
Phase = Literal["hero", "move", "shooting", "charge", "combat", "end_turn"]


class UnitIntent(Data):
    unit_id: str
    role: str
    goal: GoalKind
    target_objective_id: str | None = None
    target_unit_id: str | None = None
    protect_unit_id: str | None = None
    stance: Stance = "balanced"
    require_obscuring: bool = False
    require_guarded_hero: bool = False
    allow_run: bool = True


class PhasePlan(Data):
    phase: Phase
    activation_order: tuple[str, ...]
    unit_intents: tuple[UnitIntent, ...]
    focus_fire_order: tuple[str, ...] = ()
    approved_cp_commands: tuple[str, ...] = ()
    commentary_theme_zh: Annotated[str, Field(max_length=100)] = ""


class PlanError(ValueError):
    """The plan does not match the current legal planning scope."""


def validate_phase_plan(plan: PhasePlan, state: BattleState, side: Side) -> PhasePlan:
    if plan.phase != state.phase or state.active_side != side:
        raise PlanError("phase or side does not match the active turn")
    field = {unit.id: unit for unit in state.units if unit.on_field and not unit.faction_terrain}
    friends = {key for key, unit in field.items() if unit.side == side}
    available = friends - set(state.acted_units)
    targets = field.keys() - friends
    objectives = {objective.id for objective in live_objectives(state)}
    lists = (plan.activation_order, tuple(intent.unit_id for intent in plan.unit_intents),
             plan.focus_fire_order, plan.approved_cp_commands)
    if any(len(keys) != len(set(keys)) for keys in lists):
        raise PlanError("duplicate activation, intent, focus or CP entry")
    if any(key not in available for key in (*plan.activation_order, *lists[1])):
        raise PlanError("activation or intent requires an unacted friendly field unit")
    if any(key not in targets for key in plan.focus_fire_order):
        raise PlanError("focus_fire_order requires live enemy field units")
    for intent in plan.unit_intents:
        if intent.target_unit_id is not None and intent.target_unit_id not in targets:
            raise PlanError("target_unit_id requires a live enemy field unit")
        if intent.protect_unit_id is not None and (intent.protect_unit_id not in friends
                                                  or intent.protect_unit_id == intent.unit_id):
            raise PlanError("protect_unit_id requires another live friendly field unit")
        if intent.target_objective_id is not None and intent.target_objective_id not in objectives:
            raise PlanError("target_objective_id requires a live objective")
    return plan
