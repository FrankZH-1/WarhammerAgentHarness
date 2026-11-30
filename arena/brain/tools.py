"""Offline tactical tools over a single public session snapshot."""
from contextlib import contextmanager
from dataclasses import asdict
from itertools import combinations, islice
from math import ceil, dist, fsum
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator
from shapely import get_coordinates, union_all
from shapely.geometry import LineString, Point as PlanarPoint, box
from shapely.ops import nearest_points

from .. import advanced_v9, attack_v8, battle, combat_v8, move_preview, season_v10, tactics, warscroll_v11
from ..geometry import EPSILON, board_polygons
from ..model import (BeginFight, BeginManeuver, ChargeFinished, Data, DeclareAttack, FormationIntent,
                    Move, Moved, PendingCharge, Rally, React, Side)
from ..obscuring import obscured
from ..search_budget import SearchBudget, SearchExhausted, current_budget
from ..squadplay import occupied_models, separation, visible
from ..terrain_geometry import effective_board
from . import candidates, search
from .compiler import Work, checked_trial, signature
from .evaluator import Evaluator, damage_forecast, expected_damage, projected_control
from .knowledge import MatchKnowledge, ValuationTable, objective_slots


class IntelArgs(Data):
    side: Side | None = None


class StrikeArgs(Data):
    unit_id: str
    target_id: str
    mode: Literal["auto", "ranged", "melee"] = "auto"
    after_move: bool = True
    move_proposal_id: str | None = None


class ScreenArgs(Data):
    screen_unit_id: str
    block_enemy_id: str
    protect_unit_id: str
    min_back_gap: Annotated[float, Field(ge=0, le=72)] = 4.
    formation: FormationIntent = "spread"


class HoldArgs(Data):
    unit_id: str
    objective_id: str | None = None
    behind_ally_id: str | None = None
    min_gap: Annotated[float, Field(ge=0, le=72)] = 3.5
    require_obscuring: bool = False
    require_guarded_hero: bool = False
    deny_9_inch: bool = False

    @model_validator(mode="after")
    def one_anchor(self):
        if (self.objective_id is None) == (self.behind_ally_id is None):
            raise ValueError("select exactly one anchor")
        return self


class DoubleArgs(Data):
    draft_proposal_ids: Annotated[list[str], Field(max_length=4)]
    cp_reserve: Annotated[int, Field(ge=0)] = 0

    @model_validator(mode="after")
    def distinct_proposals(self):
        if len(set(self.draft_proposal_ids)) != len(self.draft_proposal_ids):
            raise ValueError("duplicate proposal")
        return self


class MicroArgs(Data):
    kind: Literal["combat_order", "reaction", "rally", "retreat", "split_attack"]
    unit_id: str | None = None

    @model_validator(mode="after")
    def require_unit(self):
        if self.kind in {"rally", "retreat", "split_attack"} and self.unit_id is None:
            raise ValueError("missing unit")
        return self


def invalid(code):
    from .session import SessionError
    return SessionError(code)


@contextmanager
def limited(deadline):
    budget = SearchBudget(deadline)
    token = current_budget.set(budget)
    try:
        yield budget
    finally:
        current_budget.reset(token)


def field_unit(state, key, *, side=None):
    unit = next((unit for unit in state.units if unit.id == key and unit.on_field), None)
    if unit is None or side is not None and unit.side != side:
        raise invalid("invalid_unit")
    return unit


def require_move(snapshot, unit):
    if (unit.id not in snapshot.decision.movable
            or not isinstance(snapshot.decision.move(unit.id, *unit.position), Move)):
        raise invalid("ordinary_move_required")


def gap(left, right, *, planar=False):
    return min((a[3].distance(b[3]) if planar else separation(a, b)
                for a in occupied_models(left) for b in occupied_models(right)), default=float("inf"))


def enemies(state, side):
    return tuple(unit for unit in state.units if unit.side != side and unit.on_field)


def movement(state, command):
    try:
        effects, _ = checked_trial(state, command)
    except ValueError:
        raise invalid("illegal_proposal") from None
    effect = next((effect for effect in effects if isinstance(effect, Moved)), None)
    if effect is None or not isinstance(command, Move) or command.unit_id != effect.unit_id:
        raise invalid("ordinary_move_required")
    return effect


def proposal_move(snapshot, key):
    command = snapshot.proposals.get(key)
    if command is None or (command.side, command.window_id, command.state_version) != (
        snapshot.decision.side, snapshot.state.window_id, snapshot.state.version
    ):
        raise invalid("invalid_proposal")
    if not isinstance(command, Move):
        raise invalid("ordinary_move_required")
    return movement(snapshot.state, command)


def intel_brief(snapshot, args):
    state = snapshot.state
    knowledge = MatchKnowledge.build(state, snapshot.roster_bytes)
    matrix = knowledge.matchups.baseline_damage
    observer = args.side or snapshot.decision.side
    units = []
    for unit in sorted(state.units, key=lambda unit: (unit.side != observer, unit.id)):
        value = knowledge.valuations.value(unit, state)
        matchups = [{"target_id": target.id, "ranged_expected_damage": matrix[unit.id, target.id, "ranged"],
                     "melee_expected_damage": matrix[unit.id, target.id, "melee"]}
                    for target in state.units if target.side != unit.side]
        matchups.sort(key=lambda row: (-max(row["ranged_expected_damage"], row["melee_expected_damage"]),
                                       row["target_id"]))
        units.append({"unit_id": unit.id, "side": unit.side, "roles": knowledge.roles[unit.id],
                      "valuation": asdict(knowledge.valuations.points(unit)), "combat_value": value.combat,
                      "marginal_value": value.marginal, "availability": value.availability,
                      "full_strength_matchups_top2": matchups[:2]})
    board = effective_board(state)
    controls = tactics.control(state)
    return {"side": observer, "units": units, "roster_costs": tuple(map(asdict, knowledge.valuations.costs)),
            "objectives": [{"objective_id": obj.id, "center": obj.center, "marker_diameter_mm": obj.marker_diameter_mm,
                            "control_radius_inches": obj.contest_range_inches or obj.radius,
                            "control": controls.get(obj.id)}
                           for obj in season_v10.live_objectives(state)],
            "terrain": [{"terrain_id": region.id, "obscuring": region.obscuring, "elevation": region.elevation,
                         "blocks_landing": region.blocks_landing, "footprint": region.vertices}
                        for region in board.terrain],
            "obstacles": [wall.name for wall in board.obstacles]}


def phase_view(state, phase, side, *, new_turn=False):
    """Reset only ledgers that expire across the modeled phase/turn boundary."""
    same = state.phase == phase and state.active_side == side and not new_turn
    updates = {"phase": phase, "active_side": side, "pending": None, "attack_counts": None, "charge": None}
    if not same:
        updates.update(phase_commands=(), acted_units=(), modifiers=tuple(
            item for item in state.modifiers if item.scope not in {"attack", "phase"}))
    if new_turn:
        updates.update(charged_units=(), ran_units=(), retreated_units=(), ran_or_retreated=(),
                       strike_effects=(), set_up_this_turn=(), modifiers=tuple(
                           item for item in updates["modifiers"] if
                           (item.expires_on_side != side if item.scope == "next_turn" else item.expires_after_turn > state.turn)))
    return state.model_copy(update=updates)


def charge_threshold(state, unit, target, move=0.):
    return max(warscroll_v11.charge_dice(state, unit), ceil(
        gap(unit, target) - state.battleplan.charge_finish_range - move - EPSILON))


def charge_witness(state, unit, target, deadline):
    """Find a concrete, authoritative contact route and its minimum witnessed roll."""
    try:
        battle.validate_charge(state, unit)
    except ValueError:
        return None
    dice = warscroll_v11.charge_dice(state, unit)
    threshold = charge_threshold(state, unit, target)
    reach = state.battleplan.charge_finish_range
    # The witness is bounded. Failure to find a route does not prove impossibility.
    with limited(deadline) as budget:
        for total in range(threshold, min(threshold + 2, 6 * dice) + 1):
            view = state.model_copy(update={"charge": PendingCharge(unit_id=unit.id,
                                                                    rolls=search.roll_with_total(total, dice))})
            for point in islice(battle.charge_centres(unit, target, total, reach), 4):
                try:
                    budget.check()
                    budget.planners.clear()
                    moved = battle.charge_move(view, point)
                except ValueError:
                    continue
                except SearchExhausted:
                    return None
                landed = move_preview.project(view, (moved, ChargeFinished(unit_id=unit.id, succeeded=True)))
                walls = board_polygons(effective_board(landed))
                if any(separation(a, b) <= reach + 1e-6 and visible(a, b, walls)
                       for a in occupied_models(landed.get_unit(unit.id)) for b in occupied_models(target)):
                    return total, landed
    return None


def forecast(state, attacker, target, mode, *, source=None, geometry=None):
    return damage_forecast(state, attacker.id, target.id, attack_mode=mode,
                           ability_source=source or ("fight" if mode == "melee" else "shoot"), geometry=geometry)


def ranged_exposure(state, target):
    shooting = phase_view(state, "shooting", battle.other_side(target.side), new_turn=True)
    geometry = attack_v8.AttackGeometry(shooting)
    return fsum(expected_damage(forecast(shooting, unit, target, "ranged", geometry=geometry))
                for unit in enemies(shooting, target.side) if geometry.can_reach(
                    unit, target, False, shooting.battleplan.combat_range))


def covering_exposure(state, unit):
    shooting = phase_view(state, "shooting", unit.side)
    geometry = attack_v8.AttackGeometry(shooting)
    return max((expected_damage(forecast(shooting, enemy, unit, "ranged", source="covering_fire", geometry=geometry))
                for enemy in enemies(shooting, unit.side) if geometry.can_reach(
                    enemy, unit, False, shooting.battleplan.combat_range)
                and unit.id in advanced_v9.covering_targets(shooting, enemy)), default=0.)


def counter_exposure(state, target, deadline):
    if state.rules_revision < 9 or state.cp.for_side(battle.other_side(target.side)) < 2:
        return 0., None
    charge = phase_view(state, "charge", target.side)
    geometry = attack_v8.AttackGeometry(charge)
    candidates_by_distance = sorted(enemies(charge, target.side), key=lambda unit: geometry.distance(unit, target))
    best, author = 0., None
    for unit in candidates_by_distance:
        if monotonic() >= deadline:
            break
        if not advanced_v9.counter_eligible(charge, unit):
            continue
        # Counter-charge cannot pass through another base or finish on an
        # unrelated enemy when estimating damage against this target.
        if witness := charge_witness(charge, unit, target, min(deadline, monotonic() + .009)):
            needed, landed = witness
            combat = phase_view(landed, "combat", target.side)
            value = expected_damage(forecast(combat, unit, target, "melee")) * tactics.charge_probability(
                needed, warscroll_v11.charge_dice(charge, unit), warscroll_v11.charge_reroll_available(charge, unit))
            if value > best:
                best, author = value, unit.id
    return best, author


def charge_exposure(covering, shots, counter, counter_id, cp, retaliation=0.):
    # One CP for Covering Fire plus two CP for Counter-charge. When only
    # one option is affordable, report both alternatives and the larger risk.
    command_total = covering + counter if cp >= 3 else max(covering, counter)
    return {"covering_fire_before_charge": covering, "shooting_next_enemy_turn": shots,
            "counter_charge_expected_damage": counter, "counter_charge_unit_id": counter_id,
            "melee_retaliation_at_full_strength": retaliation, "reaction_damage_within_cp": command_total,
            "example_total": command_total + shots + retaliation}


def strike_placement(snapshot, unit, target, deadline):
    # Aim from the closest base pair and preserve the normal-move exclusion
    # gap. The exact path and every base are still checked by the engine.
    start, finish = min(((left, right) for left in occupied_models(unit) for right in occupied_models(target)),
                        key=lambda pair: separation(*pair))
    left, right = nearest_points(start[3], finish[3])
    advance = max(0., min(unit.move, left.distance(right) - snapshot.state.battleplan.combat_range - .08))
    if not advance:
        return None
    direction = axis((left.x, left.y), (right.x, right.y))
    sample = candidates.MoveSample("strike_staging", along(unit.position, direction, advance))
    for _, projected in placements(snapshot, unit, (sample,), deadline, share=.018):
        if projected is not None and gap(projected.get_unit(unit.id), target) + EPSILON < gap(unit, target):
            return projected
    return None


def evaluate_strike(snapshot, args):
    deadline = monotonic() + .073
    state = snapshot.state
    unit = field_unit(state, args.unit_id, side=snapshot.decision.side)
    enemy = field_unit(state, args.target_id, side=battle.other_side(unit.side))
    mode = ("ranged" if state.phase == "shooting" else "melee") if args.mode == "auto" else args.mode
    if args.move_proposal_id:
        moved = proposal_move(snapshot, args.move_proposal_id)
        if moved.unit_id != unit.id:
            raise invalid("proposal_unit_mismatch")
        state = move_preview.project(state, (moved,))
        unit = state.get_unit(unit.id)
    summary = {"unit_id": unit.id, "target_id": enemy.id, "mode": mode,
               "estimated_after_move": args.after_move and not args.move_proposal_id,
               "move_witnessed": args.move_proposal_id is not None,
               "distance_inches": gap(unit, enemy)}
    if mode == "ranged":
        firing = phase_view(state, "shooting", unit.side)
        firing = firing.model_copy(update={"charged_units": tuple(key for key in firing.charged_units if key != unit.id)})
        dealt = expected_damage(forecast(firing, unit, enemy, mode))
        received = ranged_exposure(state, unit)
        return {**summary, "expected_damage": dealt, "expected_exposure": received,
                "net_exchange_ratio": dealt / received if received else None,
                "probability_upper_bound": None, "witnessed_route_probability": None,
                "caveats": ["ranged damage uses the available landing or the current position"]}

    combat = phase_view(state, "combat", unit.side)
    already_engaged = enemy in combat_v8.engaged(combat, unit)
    if already_engaged:
        dealt = expected_damage(forecast(combat, unit, enemy, "melee"))
        received = expected_damage(forecast(combat, enemy, unit, "melee"))
        return {**summary, "already_engaged": True, "probability_upper_bound": None,
                "witnessed_route_probability": None, "expected_damage": dealt, "expected_exposure": received,
                "net_exchange_ratio": dealt / received if received else None}

    charge = phase_view(state, "charge", unit.side)
    dice = warscroll_v11.charge_dice(charge, unit)
    reroll = warscroll_v11.charge_reroll_available(charge, unit)
    ordinary_move = state.decision_kind == "move" and unit.id in snapshot.decision.movable
    assumed_move = unit.move if args.after_move and not args.move_proposal_id and (
        state.active_side == unit.side and (state.phase in {"priority", "hero"} or ordinary_move)) else 0.
    pending = state.charge if state.charge and state.charge.unit_id == unit.id else None
    can_charge = state.phase != "complete" and not (state.phase == "charge" and (
        unit.id in state.acted_units or state.charge and pending is None))
    try:
        battle.validate_charge(charge, unit)
    except ValueError:
        can_charge = False
    needed = charge_threshold(charge, unit, enemy, assumed_move)

    def probability(threshold, retry):
        if pending:
            return 1. if sum(pending.rolls) >= threshold else (tactics.charge_probability(threshold, dice) if retry else 0.)
        return tactics.charge_probability(threshold, dice, retry)

    witness = None
    route_source = "move_proposal" if args.move_proposal_id else "current_position"
    if can_charge and assumed_move and ordinary_move:
        if staging := strike_placement(snapshot, unit, enemy, min(deadline, monotonic() + .018)):
            staged_unit = staging.get_unit(unit.id)
            staged_charge = phase_view(staging, "charge", unit.side)
            witness = charge_witness(staged_charge, staged_unit, enemy, min(deadline, monotonic() + .023))
            if witness:
                route_source = "verified_staging_move"
                state, unit = staging, staged_unit
    if can_charge and witness is None:
        witness = charge_witness(charge, unit, enemy, min(deadline, monotonic() + .028))
    witnessed_needed, landed = witness if witness else (None, None)
    success = probability(witnessed_needed, reroll if not pending else pending.reroll_pending) if witness else 0.
    upper_bound = probability(needed, reroll if not pending else pending.reroll_pending) if can_charge else 0.
    fail_shots = ranged_exposure(state, unit)
    before_charge = covering_exposure(state, unit) if state.phase in {"priority", "hero", "move", "shooting"} else 0.
    opponent_cp = state.cp.for_side(enemy.side)
    failed_counter, failed_counter_id = counter_exposure(state, unit, min(deadline, monotonic() + .014))
    failed = charge_exposure(before_charge, fail_shots, failed_counter, failed_counter_id, opponent_cp)
    succeeded = dealt = uncharged_dealt = None
    if landed is not None:
        striker = landed.get_unit(unit.id)
        melee = phase_view(landed, "combat", unit.side)
        dealt = expected_damage(forecast(melee, striker, enemy, "melee"))
        uncharged = melee.model_copy(update={"charged_units": tuple(key for key in melee.charged_units if key != unit.id)})
        uncharged_dealt = expected_damage(forecast(uncharged, striker, enemy, "melee"))
        counter, author = counter_exposure(landed, striker, deadline)
        shots = ranged_exposure(landed, striker)
        retaliation = expected_damage(forecast(melee, enemy, striker, "melee")) if enemy.id not in melee.acted_units else 0.
        succeeded = charge_exposure(before_charge, shots, counter, author, opponent_cp, retaliation)
    incoming = (1 - success) * failed["example_total"] + (success * succeeded["example_total"] if succeeded else 0.)
    outgoing = success * (dealt or 0.)
    return {**summary, "charge_dice": dice, "minimum_roll": needed, "witnessed_minimum_roll": witnessed_needed,
            "assumed_ordinary_move_inches": assumed_move, "probability_upper_bound": upper_bound,
            "witnessed_route_probability": success, "witnessed_route_source": route_source if witness else None,
            "without_reroll_probability_upper_bound": probability(needed, False) if can_charge else 0.,
            "with_reroll_probability_upper_bound": tactics.charge_probability(needed, dice, True) if can_charge else 0.,
            "reroll_available": pending.reroll_pending if pending else reroll,
            "failed_charge_exposure": failed, "succeeded_charge_exposure": succeeded,
            "failed_charge_damage": 0., "succeeded_charge_damage": dealt,
            "same_landing_damage_without_charge_traits": uncharged_dealt,
            "expected_damage": outgoing, "expected_exposure": incoming,
            "net_exchange_ratio": outgoing / incoming if incoming else None,
            "net_expected_damage": outgoing - incoming,
            "caveats": ["the distance envelope assumes unobstructed movement",
                        "the weighted exchange uses only witnessed charge routes",
                        "conditional exposure keeps current HP and excludes future movement and reaction chains"]}


def placements(snapshot, unit, samples, deadline, *, share):
    """One hard sub-deadline per sample so a crowded landing cannot consume the whole batch."""
    for sample in samples:
        remaining = deadline - monotonic()
        if remaining <= 0:
            return
        seconds = min(share, remaining)
        projected = None
        with limited(monotonic() + seconds):
            try:
                attempt, = candidates.propose_moves(snapshot.decision, unit.id, (sample,), seconds=seconds)
                if isinstance(attempt.command, Move):
                    effect = movement(snapshot.state, attempt.command)
                    projected = move_preview.project(snapshot.state, (effect,))
            except SearchExhausted:
                attempt = candidates.MoveAttempt(sample, "timeout")
        yield attempt, projected


def axis(origin, end):
    length = dist(origin, end)
    return ((end[0] - origin[0]) / length, (end[1] - origin[1]) / length) if length else (1., 0.)


def along(origin, direction, advance, lateral=0.):
    x, y = direction
    return origin[0] + advance * x - lateral * y, origin[1] + advance * y + lateral * x


def extent(unit, origin, direction):
    values = [(x - origin[0]) * direction[0] + (y - origin[1]) * direction[1]
              for _, _, _, shape in occupied_models(unit) for x, y in get_coordinates(shape)]
    return min(values), max(values)


def excludes_pile_in(enemy, protected, reach):
    # The circumscribed radius also bounds a freely rotated oval base.
    return all(shape.distance(PlanarPoint(x, y)) > reach + max(
        dist((x, y), tuple(vertex)) for vertex in get_coordinates(base)) + EPSILON
               for _, (x, y), _, base in occupied_models(enemy)
               for _, _, _, shape in occupied_models(protected))


def design_screen(snapshot, args):
    from .session import ToolResult
    limit = monotonic() + .298
    state, side = snapshot.state, snapshot.decision.side
    screen = field_unit(state, args.screen_unit_id, side=side)
    enemy = field_unit(state, args.block_enemy_id, side=battle.other_side(side))
    protected = field_unit(state, args.protect_unit_id, side=side)
    if screen.id == protected.id:
        raise invalid("invalid_screen_units")
    require_move(snapshot, screen)
    origin = protected.position
    direction = axis(origin, enemy.position)
    _, near_back = extent(protected, origin, direction)
    near_front, _ = extent(enemy, origin, direction)
    rear, front = extent(screen, screen.position, direction)
    lower = near_back + args.min_back_gap - rear
    upper = near_front - 3.025 - front
    corridor_infeasible = lower > upper
    ideal = upper if not corridor_infeasible else (lower + upper) / 2
    lane = LineString((protected.position, enemy.position))
    samples = tuple(candidates.MoveSample("screen_corridor", along(origin, direction, center, offset),
                                          formation=args.formation)
                    for center in dict.fromkeys((ideal, (lower + upper) / 2, lower))
                    for offset in (0., .65, -.65, 1.3, -1.3))
    fallback = (candidates.MoveSample("screen_fallback", screen.position),)
    best = None
    timed_out = False
    for attempt, projected in placements(snapshot, screen, (*fallback, *samples), limit, share=.055):
        if projected is None:
            timed_out |= attempt.status == "timeout"
            continue
        landed = projected.get_unit(screen.id)
        front_gap, back_gap = gap(landed, enemy, planar=True), gap(landed, protected, planar=True)
        spacing = front_gap > 3. + EPSILON and back_gap + EPSILON >= args.min_back_gap
        interposed = any(shape.intersects(lane) for _, _, _, shape in occupied_models(landed))
        feasible = spacing and interposed
        # Prioritize interposition, then minimize the shortfall of the weaker gap.
        value = (feasible, interposed, min(front_gap - 3., back_gap - args.min_back_gap))
        if best is None or value > best[0]:
            best = value, attempt.command, landed, front_gap, back_gap, spacing
        if feasible:
            break
    result = {"proposal_id": None, "feasible": False, "reason": None, "spacing_met": False,
              "anti_pile_in_safe": False, "achieved_enemy_gap": None, "achieved_back_gap": None,
              "spacing_measurement": "planar_base_edges",
              "direct_corridor_available": not corridor_infeasible,
              "corridor_basis": "footprint projection along the protected-to-enemy axis"}
    if best:
        (feasible, interposed, _), command, landed, front_gap, back_gap, spacing = best
        result.update(feasible=feasible, spacing_met=spacing, interposed=interposed,
                      anti_pile_in_safe=interposed and excludes_pile_in(enemy, protected,
                                                                       3. + state.battleplan.combat_range),
                      achieved_enemy_gap=front_gap, achieved_back_gap=back_gap, landing=landed.position)
    if not result["feasible"]:
        result["reason"] = ("corridor_infeasible" if corridor_infeasible else
                            "search_budget_exhausted" if timed_out or monotonic() >= limit else "no_verified_landing")
    return ToolResult(result, (command,), (result,)) if best else ToolResult(result)


def deny_coverage(state, unit):
    board = box(0., 0., state.board.width, state.board.height)
    footprint = union_all([shape.buffer(9.) for _, _, _, shape in occupied_models(unit)]).intersection(board)
    return {"radius_inches": 9., "planar_area_sq_inches": footprint.area,
            "board_fraction": footprint.area / board.area}


def design_hold_or_stage(snapshot, args):
    from .session import ToolResult
    deadline = monotonic() + .275
    state = snapshot.state
    unit = field_unit(state, args.unit_id, side=snapshot.decision.side)
    require_move(snapshot, unit)
    enemy_units = enemies(state, unit.side)
    objective, ally = None, None
    if args.objective_id is not None:
        objective = next((obj for obj in season_v10.live_objectives(state) if obj.id == args.objective_id), None)
        if objective is None:
            raise invalid("invalid_objective")
        seeds = tuple(candidates.MoveSample("hold_objective", point) for point in
                      (objective.center, *objective_slots(objective, unit.radius)))
    else:
        ally = field_unit(state, args.behind_ally_id, side=unit.side)
        if ally.id == unit.id:
            raise invalid("invalid_ally")
        threat = min(enemy_units, key=lambda enemy: gap(ally, enemy), default=unit)
        direction = axis(threat.position, ally.position)
        _, rear = extent(ally, ally.position, direction)
        front, _ = extent(unit, unit.position, direction)
        seeds = tuple(candidates.MoveSample("stage_behind", along(ally.position, direction,
                                                                  rear + args.min_gap - front, offset))
                      for offset in (0., 1., -1., 2., -2.))
    seeds = (*seeds[:6], *islice(candidates.tactical_move_seeds(state, unit), 5),
             candidates.MoveSample("hold_fallback", unit.position))
    initial = tactics.control(state)
    evaluator = Evaluator(ValuationTable.build(state))
    rows = []
    seen = set()
    for attempt, projected in placements(snapshot, unit, seeds, deadline, share=.037):
        if projected is None:
            continue
        landed = projected.get_unit(unit.id)
        key = occupied_models(landed)
        if key in seen:
            continue
        seen.add(key)
        cover = obscured(projected, landed)
        guard = attack_v8.guarded(projected, landed)
        if (args.require_obscuring and not cover) or (args.require_guarded_hero and not guard):
            continue
        after = tactics.control(projected)
        oc_delta = {point: value[unit.side] - initial[point][unit.side] for point, value in after.items()}
        threat = max((tactics.charge_probability(charge_threshold(projected, enemy, landed),
                                                 warscroll_v11.charge_dice(projected, enemy),
                                                 warscroll_v11.charge_reroll_available(projected, enemy))
                      for enemy in enemy_units if gap(enemy, landed) > state.battleplan.combat_range), default=0.)
        staging_gap = gap(landed, ally, planar=True) if ally else None
        behind = (staging_gap is not None and staging_gap >= args.min_gap - EPSILON and
                  extent(landed, ally.position, direction)[0] >= rear - EPSILON)
        if ally and not behind:
            continue
        chosen_oc = oc_delta[objective.id] if objective else sum(oc_delta.values())
        denial = deny_coverage(projected, landed) if args.deny_9_inch else None
        score = 2 * chosen_oc + evaluator.tactical_cover(projected, landed) - threat
        if objective:
            score -= .10 * tactics.objective_distance(projected, objective, landed)
        elif staging_gap is not None:
            score -= .15 * abs(staging_gap - args.min_gap)
        if denial:
            score += denial["board_fraction"]
        row = {"proposal_id": None, "landing": landed.position, "objective_oc_delta": oc_delta,
               "wholly_obscured": cover, "guarded_hero": guard, "charge_threat_upper_bound": threat,
               "staging_gap": staging_gap, "behind_ally": behind, "deny_9_inch": denial}
        rows.append((score, row, attempt.command))
        if monotonic() >= deadline:
            break
    rows.sort(key=lambda item: -item[0])
    slots = tuple(item[1] for item in rows[:3])
    return ToolResult({"unit_id": unit.id, "landings": slots}, tuple(item[2] for item in rows[:3]), slots)


def intersections(drafts):
    conflicts = []
    for (left_id, left), (right_id, right) in combinations(drafts, 2):
        for left_model, _, _, left_shape in occupied_models(left):
            for right_model, _, _, right_shape in occupied_models(right):
                if attack_v8.bounds_gap(left_shape.bounds, right_shape.bounds) > 0:
                    continue
                overlap = left_shape.intersection(right_shape).area
                if overlap > EPSILON:
                    conflicts.append({"proposal_ids": [left_id, right_id], "unit_ids": [left.id, right.id],
                                      "model_ids": [left_model, right_model], "min_planar_gap_inches": 0.,
                                      "overlap_area": overlap})
    return conflicts


def direct_charge_lane(unit, target, screens, geometry):
    """Conservative direct-lane proxy, with the authoritative contact separate."""
    if unit.flies:
        return True
    for model in occupied_models(unit):
        for destination in occupied_models(target):
            line = LineString((model[1], destination[1]))
            if not any(line.intersects(wall) for wall in geometry.walls) and not any(
                line.intersects(shape) for blocker in screens if blocker.id != target.id
                for _, _, _, shape in occupied_models(blocker)
            ):
                return True
    return False


def risk_position(state, opponent, cp_reserve, deadline):
    side = battle.other_side(opponent)
    shooting = phase_view(state, "shooting", opponent, new_turn=True)
    if state.battle_round < state.battleplan.rounds:
        # Round start replaces the current CP pool; apply the requested
        # reserve as a maximum spend, subject to the modeled rule grant.
        grant = 4 if season_v10.is_season(state) else state.battleplan.cp_per_round
        shooting = shooting.model_copy(update={"cp": shooting.cp.model_copy(update={side: grant})})
    geometry = attack_v8.AttackGeometry(shooting)
    charge = phase_view(shooting, "charge", opponent)
    combat = phase_view(shooting, "combat", opponent)
    allied = enemies(shooting, opponent)
    hostiles = enemies(shooting, side)
    melee_geometry = attack_v8.AttackGeometry(combat)
    losses, defences = {}, {}
    truncated = False

    def damage_row(target):
        return losses.setdefault(target.id, {"unit_id": target.id, "expected_damage": 0., "shooting_damage": 0.,
                                             "melee_damage": 0., "largest_threat": None})

    def record(unit, target, view, mode, pmf, weight=1.):
        damage = expected_damage(pmf) * weight
        if damage <= 0:
            return
        row = damage_row(target)
        row["expected_damage"] += damage
        row["shooting_damage" if mode == "ranged" else "melee_damage"] += damage
        largest = row["largest_threat"]
        if largest is None or damage > largest["expected_damage"]:
            row["largest_threat"] = {"unit_id": unit.id, "mode": mode, "expected_damage": damage}
        if cp_reserve and combat_v8.command_available(view, target, "all_out_defence"):
            defended = tactics.command_state(view, target, "all_out_defence")
            saved = max(0., damage - weight * expected_damage(forecast(defended, unit, target, mode)))
            if saved > 0:
                choice = defences.setdefault((target.id, mode), {"unit_id": target.id, "attacker_ids": [],
                                                                  "mode": mode, "cp_cost": 1,
                                                                  "expected_damage_prevented": 0.})
                choice["expected_damage_prevented"] += saved
                choice["attacker_ids"].append(unit.id)

    for attacker in hostiles:
        if monotonic() >= deadline:
            truncated = True
            break
        available = [(expected_damage(pmf), target, pmf) for target in allied if
                     geometry.can_reach(attacker, target, False, state.battleplan.combat_range)
                     and (pmf := forecast(shooting, attacker, target, "ranged", geometry=geometry))]
        if available:
            _, target, pmf = max(available, key=lambda item: (item[0], item[1].id))
            record(attacker, target, shooting, "ranged", pmf)
        if not melee_geometry.reach[attacker.id]["melee"]:
            continue
        engaged = tuple(target for target in allied if melee_geometry.can_reach(
            attacker, target, True, state.battleplan.combat_range) and target in combat_v8.engaged(combat, attacker))
        if engaged:
            _, target, pmf = max(
                ((expected_damage(pmf), target, pmf) for target in engaged if
                 (pmf := forecast(combat, attacker, target, "melee", geometry=melee_geometry))),
                key=lambda item: (item[0], item[1].id))
            record(attacker, target, combat, "melee", pmf)
            continue
        count = warscroll_v11.charge_dice(charge, attacker)
        nearby = sorted((target for target in allied if geometry.close(
            attacker, target, 6 * count + state.battleplan.charge_finish_range)),
            key=lambda target: (geometry.distance(attacker, target), target.id))
        best = None
        # Limit contact checks to the three nearest units with an open direct lane.
        for target in islice((target for target in nearby
                              if direct_charge_lane(attacker, target, allied, geometry)), 3):
            if monotonic() >= deadline:
                truncated = True
                break
            witness = charge_witness(charge, attacker, target, min(deadline, monotonic() + .009))
            if witness:
                needed, landed = witness
                view = phase_view(landed, "combat", opponent)
                pmf = forecast(view, view.get_unit(attacker.id), target, "melee")
                weight = tactics.charge_probability(needed, count, warscroll_v11.charge_reroll_available(charge, attacker))
                value = weight * expected_damage(pmf)
                if best is None or value > best[0]:
                    best = value, target, view, pmf, weight
        if best:
            _, target, view, pmf, weight = best
            record(view.get_unit(attacker.id), target, view, "melee", pmf, weight)

    projected = state
    # Use one aggregate representative casualty result per exposed unit. Camp
    # control and primary VP are scored separately by their own predicates.
    for row in losses.values():
        target = projected.get_unit(row["unit_id"])
        raw = row["expected_damage"]
        row["expected_damage"] = min(target.health, raw)
        for mode in ("ranged", "melee"):
            if choice := defences.get((target.id, mode)):
                choice["expected_damage_prevented"] = row["expected_damage"] - min(
                    target.health, raw - choice["expected_damage_prevented"])
        projected, removed = tactics.outcome(projected, target, round(row["expected_damage"]))
        row["representative_models_lost"] = removed
    current = tactics.control(projected)
    owned = sorted(key for key, outcome in current.items() if outcome["owner"] == side)
    vp = projected_control(projected)
    defence = max((choice for choice in defences.values() if choice["expected_damage_prevented"] > 0.),
                  key=lambda choice: choice["expected_damage_prevented"], default=None)
    ordered = sorted(losses.values(), key=lambda row: (-row["expected_damage"], row["unit_id"]))
    return {"retained_objective_ids": owned, "projected_primary_vp": vp.primary[0 if side == "red" else 1],
            "top_exposed_units": ordered[:3], "expected_damage": fsum(row["expected_damage"] for row in ordered),
            "all_out_defence": defence, "budget_truncated": truncated}


def simulate_double_turn_risk(snapshot, args):
    state = snapshot.state
    side = snapshot.decision.side
    opponent = battle.other_side(side)
    next_round = state.phase != "complete" and state.battle_round < state.battleplan.rounds
    result = {"approximate": True, "validation_mode": "landing_only", "side": side, "assumed_first_side": opponent,
              "next_round_exists": next_round, "true_double_turn": next_round and state.round_first != opponent,
              "caveats": ["no terrain transit damage, reaction chain or full opponent movement",
                          "direct charge lanes and bounded contact witnesses only",
                          "one target per enemy action; aggregate damage uses representative casualties",
                          "primary VP uses the current scoring ledger and remains separate from lost objectives"]}
    effects = tuple(proposal_move(snapshot, key) for key in args.draft_proposal_ids)
    if len({effect.unit_id for effect in effects}) != len(effects):
        raise invalid("duplicate_proposal_unit")
    each_landing = tuple((key, move_preview.project(state, (effect,)).get_unit(effect.unit_id))
                         for key, effect in zip(args.draft_proposal_ids, effects, strict=True))
    if overlaps := intersections(each_landing):
        return {**result, "conflicts": overlaps}
    if not next_round:
        return {**result, "conflicts": [], "comparison_complete": False, "reason": "no_next_round",
                "lost_objectives_delta": None, "expected_damage_delta": None}
    projected = move_preview.project(state, effects)
    baseline = risk_position(state, opponent, args.cp_reserve, monotonic() + .068)
    draft = risk_position(projected, opponent, args.cp_reserve, monotonic() + .068) if effects else baseline
    owned = {key for key, row in tactics.control(state).items() if row["owner"] == side}
    for row in (baseline, draft):
        row["lost_objective_ids"] = sorted(owned.difference(row["retained_objective_ids"]))
    comparable = not (baseline["budget_truncated"] or draft["budget_truncated"])
    return {**result, "conflicts": [], "baseline": baseline, "draft": draft,
            "lost_objectives_delta": (len(draft["lost_objective_ids"]) -
                                      len(baseline["lost_objective_ids"])) if comparable else None,
            "expected_damage_delta": (draft["expected_damage"] - baseline["expected_damage"]) if comparable else None,
            "comparison_complete": comparable}


def reaction_gain(state, command):
    pending = state.pending
    is_attack = command.choice == "all_out_attack"
    selected = command.target_id or pending.target_id
    unit = state.get_unit(pending.attacker_id if is_attack else selected)
    updated = tactics.command_state(state, unit, command.choice)
    before = fsum(expected_damage(pmf) for target, pmf in search.pending_distributions(state, pending)
                  if is_attack or target.id == selected)
    after = fsum(expected_damage(pmf) for target, pmf in search.pending_distributions(updated, pending)
                 if is_attack or target.id == selected)
    return after - before if is_attack else before - after


def evaluate_micro_and_cp(snapshot, args):
    from .session import ToolResult
    state, side = snapshot.state, snapshot.decision.side
    unit = field_unit(state, args.unit_id, side=side) if args.unit_id else None
    commands = tuple(action.command for action in snapshot.decision.actions)
    work, trace = Work(), search.SearchTrace()
    evaluator = Evaluator(ValuationTable.build(state))
    rows = []
    summary = {"kind": args.kind, "unit_id": args.unit_id, "choices": [], "budget_truncated": False}
    with limited(monotonic() + .127) as budget:
        planner = search.Planner(evaluator, work, budget, trace)
        try:
            if args.kind == "combat_order":
                for command in commands:
                    if isinstance(command, BeginFight) and planner.validate(state, command):
                        value = planner.minimax(state, side, 3, 1, pinned=command.unit_id)
                        fighter = state.get_unit(command.unit_id)
                        follow = search.combat_after(state, fighter)
                        next_side = combat_v8.window_side(follow)
                        row = {"unit_id": command.unit_id, "strike_order": combat_v8.order_of(
                            state, fighter), "minimax_value": value, "next_side_if_no_damage": next_side,
                               "eligible_follow_ups_if_no_damage": [other.id for other in combat_v8.fight_candidates(follow)
                                                                     if other.side == next_side]}
                        rows.append((value, row, command))
            elif args.kind == "reaction":
                for command in commands:
                    if isinstance(command, React) and state.pending and command.choice in {
                        "all_out_attack", "all_out_defence"
                    } and planner.validate(state, command):
                        net = planner.reaction(state, command)
                        row = {"command": command.choice, "target_id": command.target_id,
                               "net_damage_gain": reaction_gain(state, command), "cp_cost": 1,
                               "utility_after_cp": net}
                        rows.append((net, row, command))
                    elif isinstance(command, React) and command.choice == "pass" and planner.validate(state, command):
                        rows.append((0., {"command": "pass", "net_damage_gain": 0., "cp_cost": 0,
                                          "utility_after_cp": 0.}, command))
            elif args.kind == "rally":
                rally = tactics.Tactics(snapshot.decision).evaluate_charge_and_rally(unit.id)["rally"]
                dice_result = rally["seven"] or rally["six"]
                summary.update(expected_healing=dice_result["expected_healing_if_prioritized"],
                               expected_models_returned=fsum(value or 0. for value in dice_result["return_at_least"].values()),
                               allocation_search_complete=rally["allocation_search_complete"],
                               cp_shadow=evaluator.cp_shadow(state, side))
                for command in commands:
                    if isinstance(command, Rally) and command.unit_id == unit.id and planner.validate(state, command):
                        net = planner.rally(state, command)
                        rows.append((net, {"command": "rally", "cp_cost": 1, "utility_after_cp": net,
                                          "rally_dice": 6 + int(command.musician)}, command))
            elif args.kind == "retreat":
                summary["hold_utility"] = 0.
                for command in commands:
                    if (isinstance(command, BeginManeuver) and command.maneuver == "retreat"
                            and command.unit_id == unit.id and planner.validate(state, command)):
                        value = planner.retreat(state, command)
                        summary["retreat_utility"] = value
                        rows.append((value, {"command": "retreat", "utility_vs_hold": value}, command))
            else:
                for candidate in candidates.propose_attack_allocations(state, unit.id, limit=4).candidates:
                    command = candidate.command
                    row = {"command": command.kind, "expected_damage": candidate.expected_damage}
                    if isinstance(command, DeclareAttack):
                        row.update(allocations=[part.model_dump(mode="json") for part in command.allocations],
                                   crit_choices=command.crit_choices.model_dump(mode="json") if command.crit_choices else None,
                                   locked_attack=command.attack_id is not None)
                    rows.append((candidate.expected_damage or 0., row, command))
        except SearchExhausted:
            summary["budget_truncated"] = True
    rows = sorted(rows, key=lambda item: (-item[0], signature(item[2])))[:4]
    proposals = tuple(row[2] for row in rows)
    for index, (_, row, _) in enumerate(rows):
        row["proposal_id"] = None
        row["preferred"] = (index == 0
                            and (args.kind != "retreat" or rows[0][0] > 0)
                            and (args.kind != "combat_order" or unit is None or row["unit_id"] == unit.id))
        summary["choices"].append(row)
    return ToolResult(summary, proposals, tuple(summary["choices"]))


def tool_result(handler, arguments, snapshot):
    from .session import ToolResult
    result = handler(snapshot, arguments)
    return result if isinstance(result, ToolResult) else ToolResult(result)


def dispatch_tool(schema, handler):
    def run(snapshot, arguments):
        try:
            parsed = schema.model_validate(arguments)
        except ValidationError:
            raise invalid("invalid_tool_arguments") from None
        return tool_result(handler, parsed, snapshot)
    return run


TACTICAL_TOOLS = {
    handler.__name__: dispatch_tool(schema, handler)
    for schema, handler in ((IntelArgs, intel_brief), (StrikeArgs, evaluate_strike), (ScreenArgs, design_screen),
                            (HoldArgs, design_hold_or_stage), (DoubleArgs, simulate_double_turn_risk),
                            (MicroArgs, evaluate_micro_and_cp))
}


def referenced_proposals(name, args):
    """Validate evidence IDs before the session looks them up under its lock."""
    try:
        if name == "evaluate_strike":
            key = StrikeArgs.model_validate(args).move_proposal_id
            return (key,) if key is not None else ()
        if name == "simulate_double_turn_risk":
            return tuple(DoubleArgs.model_validate(args).draft_proposal_ids)
    except ValidationError:
        raise invalid("invalid_tool_arguments") from None
    return ()
