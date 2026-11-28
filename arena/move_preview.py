"""Bounded, read-only movement proposal validation."""
from dataclasses import dataclass
from math import cos, dist, isfinite, pi, sin
from time import monotonic
from uuid import uuid4

from . import combat_v8
from .battle import charge_move, movement
from .engine import apply_event
from .formation_solver import center
from . import warscroll_v11
from .model import (BattleState, ChargeFinished, Command, FightPositioned, FinishCharge, FinishManeuver, FinishPowerThrough, PowerThroughFinished,
                    ManeuverFinished, Move, Moved, PileIn, RecordedEvent)
from .search_budget import SearchBudget, SearchExhausted, current_budget


@dataclass(frozen=True)
class MoveProposal:
    scope: tuple[str, int, str]
    command: Command
    landing: BattleState
    moved: Moved
    allowance: float


def scope(decision):
    return decision.state.window_id, decision.state.version, decision.side


def project(state, effects):
    for effect in effects:
        state = apply_event(state, RecordedEvent(seq=state.version + 1, effect=effect))
    return state


def allowance_for(state, unit, command):
    if isinstance(command, FinishCharge):
        return sum(state.charge.rolls)
    if isinstance(command, FinishPowerThrough):
        return unit.move
    if isinstance(command, PileIn):
        return 3.
    if isinstance(command, FinishManeuver):
        ticket = state.maneuver
        return {"run": unit.move + ticket.roll, "retreat": unit.move, "redeploy": ticket.roll}[ticket.maneuver]
    return unit.move


def validate(state, unit, command):
    if isinstance(command, Move):
        if (state.phase != "move" or state.opponent_window or state.active_side != command.side
                or unit.side != command.side or unit.id in state.acted_units or unit.static_manifestation
                or warscroll_v11.normal_move_blocked(state, unit)):
            raise ValueError("unit is unavailable for normal movement")
        return movement(state, unit, command.destination, command.waypoints, unit.move,
                        state.battleplan.combat_range, formation=command.formation, model_paths=command.model_paths)
    if isinstance(command, FinishCharge):
        if state.charge.reroll_pending:
            raise ValueError("resolve charge reroll first")
        return charge_move(state, command.destination, command.waypoints, formation=command.formation,
                           model_paths=command.model_paths)
    if isinstance(command, FinishManeuver):
        return combat_v8.maneuver_event(state, command)
    if isinstance(command, FinishPowerThrough):
        from .advanced_v9 import power_move
        return power_move(state, command)
    return combat_v8.pile_in_event(state, command)


def clamp_route(origin, waypoints, destination, allowance):
    previous = origin
    route = []
    for point in (*waypoints, destination):
        length = dist(previous, point)
        if length > allowance and length:
            point = tuple(a + (b - a) * allowance / length for a, b in zip(previous, point))
            return tuple(route), point, True
        allowance -= length
        route.append(point)
        previous = point
    return waypoints, destination, False


def nearby(point):
    for radius in (.125, .25, .5, .75, 1., 1.25, 1.5):
        for n in range(12):
            angle = n * pi / 6
            yield (point[0] + radius * cos(angle), point[1] + radius * sin(angle))


def route_repairs(origin, route, suggested, clamped, requested, board):
    if clamped:
        yield route, suggested, True
    if route:
        from shapely.geometry import LineString
        from .geometry import board_polygons

        walls = board_polygons(board)
        legs = tuple(LineString((start, end)) for start, end in zip((origin, *route), (*route, suggested)))
        anchors = sorted(range(len(route)), key=lambda i: (
            not any(wall.distance(legs[j]) < 1.5 for j in (i, i + 1) for wall in walls), i))
        options = {i: iter(nearby(route[i])) for i in anchors}
        for layer in range(7 * 12):
            if layer == 12:
                # A different route may still fit the original destination,
                # even if the proposed detour exceeded its movement allowance.
                yield (), requested, False
                if clamped:
                    yield (), suggested, True
            for i in anchors:
                yield (*route[:i], next(options[i]), *route[i + 1:]), suggested, clamped
    for point in nearby(suggested):
        yield route, point, clamped
        if route:
            yield (), point, clamped


def preview(decision, *, unit_id, destination, waypoints=(), formation="auto", pile_target=None,
            seconds=None):
    started = monotonic()
    state = decision.state
    if not isinstance(state, BattleState) or state.rules_revision < 8:
        raise ValueError("free placement requires a v8 or later battle")
    if len(waypoints) > 8 or any(not isfinite(n) for point in (*waypoints, destination) for n in point):
        raise ValueError("use finite coordinates and at most eight waypoints")
    original = decision.move(unit_id, *destination, tuple(waypoints), formation=formation, pile_target=pile_target)
    if pile_target is not None and not isinstance(original, PileIn):
        raise ValueError("pile_target is only available for Pile-in")
    unit = state.get_unit(next(key for key in decision.movable if key.casefold() == unit_id.casefold()))
    if not unit.health or unit.side != decision.side:
        raise ValueError("choose a living friendly unit")
    if isinstance(original, PileIn) and original.target_id is not None and not any(
        target.id == original.target_id for target in combat_v8.engaged(state, unit)
    ):
        raise ValueError("choose an enemy already in combat with this unit")
    maximum = allowance_for(state, unit, original)
    complex_move = len(unit.living_models) >= 7 or any(m.base.length_mm != m.base.width_mm for m in unit.living_models)
    limit = seconds if seconds is not None else (.235 if complex_move else .085)
    token = current_budget.set(SearchBudget(started + limit))
    violations = []
    clamped = False
    try:
        try:
            moved = validate(state, unit, original)
            chosen = original
        except ValueError as error:
            violations.append(str(error))
            route, suggested, clamped = clamp_route(unit.position, tuple(waypoints), destination, maximum)
            for candidate_route, point, candidate_clamped in route_repairs(
                unit.position, route, suggested, clamped, destination, state.board,
            ):
                budget = current_budget.get()
                budget.check()
                budget.keep_detours = bool(waypoints and not candidate_route)
                points = (unit.position, *candidate_route, point)
                if sum(dist(a, b) for a, b in zip(points, points[1:])) > maximum + 1e-8:
                    continue
                try:
                    chosen = original.model_copy(update={"destination": point, "waypoints": candidate_route})
                    moved = validate(state, unit, chosen)
                    clamped = candidate_clamped
                    break
                except ValueError:
                    continue
            else:
                return {"status": "no_legal_landing", "violations": violations, "clamped_to_budget": clamped,
                        "waypoints_repaired": False, "hint": "尝试缩短末段，沿障碍边缘重设航点，或另选落点。"}, None
    except SearchExhausted as error:
        return {"status": "search_exhausted", "violations": [*violations, str(error)],
                "clamped_to_budget": clamped, "waypoints_repaired": False, "hint": "尝试较短、较直的航线或另选落点。"}, None
    finally:
        current_budget.reset(token)
    actual = center(tuple(row.position for row in moved.model_positions)) if moved.model_positions else moved.destination
    if moved.model_paths:
        chosen = chosen.model_copy(update={"destination": actual, "waypoints": (), "formation": "auto",
                                           "model_paths": moved.model_paths})
    actual_waypoints = moved.model_paths[0].waypoints if len(moved.model_paths) == 1 else moved.waypoints
    effects = [moved]
    if isinstance(chosen, FinishCharge):
        effects.append(ChargeFinished(unit_id=unit.id, succeeded=True))
    if isinstance(chosen, FinishManeuver):
        effects.append(ManeuverFinished(unit_id=unit.id, maneuver=state.maneuver.maneuver))
    if isinstance(chosen, FinishPowerThrough):
        effects.append(PowerThroughFinished(unit_id=unit.id))
    if isinstance(chosen, PileIn):
        effects.append(FightPositioned(unit_id=unit.id, target_id=chosen.target_id))
    landing = project(state, effects)
    key = uuid4().hex[:16]
    return {
        "status": "repaired" if violations else "legal",
        "violations": violations, "clamped_to_budget": clamped, "offset_inches": dist(destination, actual),
        "destination": actual, "waypoints": actual_waypoints, "waypoints_repaired": moved.waypoints != original.waypoints,
        "formation": formation, "proposal_id": key,
        "model_positions": [row.model_dump(mode="json") for row in moved.model_positions],
        "model_paths": [row.model_dump(mode="json", exclude_defaults=True) for row in moved.model_paths],
        "movement_order": moved.movement_order,
    }, MoveProposal(scope(decision), chosen, landing, moved, maximum)
