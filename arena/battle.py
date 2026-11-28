from collections.abc import Callable, Iterator
from math import atan2, cos, dist, hypot, sin
from typing import TYPE_CHECKING

from shapely.geometry import Point as GeoPoint
from shapely.ops import nearest_points

from . import combat_v8, season_v10, warscroll_v11
from .geometry import EPSILON, board_polygons, validate_path
from .formation_solver import FormationPlan, plan_formation
from .magic import end_window_side, resolve_magic
from .model import (
    Ability, AbilityResolved, AbilityWindowClosed, ActivateSnipers, AllocateObjective, Banish, BattleState,
    BeginCharge, ChargeFinished,
    ChargeRolled, ChoosePriority, CombatPassed, Command, Contest, Counters, CpChanged, DeclareAttack,
    EndPhase, FinishCharge, FormationIntent, ModelMove, Modifier, ModifierApplied, ModifiersExpired, Move, Moved,
    CloseAbilityWindow, InvokeAbility, MagicResolved, MagicRolled, ManifestationPlaced, ManifestationRemoved, ModelsReturned,
    InitializeObjectives, ObjectiveAssigned, ObjectivesResolved, Payload, PendingCharge, PendingRuling, PhaseChanged, Point, PriorityRolled,
    ResolveMagicJudge, ResolveRuling, RollPriority, RoundStarted, RulingRequested, Scored, Side, SnipersActivated, TurnStarted, Unbind, Unit,
    UseAbility,
)
from .squadplay import in_combat, occupied_models, separation, update_models, visible

if TYPE_CHECKING:
    from .engine import Engine


NEXT_PHASE = {"hero": "move", "move": "shooting", "shooting": "charge", "charge": "combat"}


def other_side(side: Side) -> Side:
    return "blue" if side == "red" else "red"


def score_candidates(state: BattleState):
    assigned = {item.unit_id for item in state.assignments}
    for side in (state.active_side, other_side(state.active_side)):
        for unit in state.units:
            if unit.side != side or not unit.on_field or unit.id in assigned or unit.summons or unit.faction_terrain:
                continue
            options = objective_reach(state, unit)
            if len(options) > 1:
                yield unit, options


def objective_reach(state: BattleState, unit: Unit):
    if season_v10.is_season(state):
        return season_v10.objective_reach(state, unit)
    return tuple(point.id for point in state.board.objectives
                 if edge_distance_from_objective(unit, point.center) <= point.radius + EPSILON)


def edge_distance_from_objective(unit: Unit, center: Point) -> float:
    if unit.models:
        point = GeoPoint(center)
        return min((hypot(record[3].distance(point), record[2]) for record in occupied_models(unit)), default=float("inf"))
    return hypot(max(0.0, dist(unit.position, center) - unit.radius), unit.elevation)


def control_picker(state):
    from . import aqshy
    if not aqshy.enabled(state):
        candidate = next(score_candidates(state), None)
        return ("objective", *candidate) if candidate else None
    objectives = tuple(score_candidates(state))
    for side in (state.active_side, other_side(state.active_side)):
        if candidate := next((row for row in objectives if row[0].side == side), None):
            return "objective", *candidate
        if candidate := aqshy.control_candidate(state, side):
            return "terrain", *candidate
    return None


def decision_side(state: BattleState) -> Side:
    from .aqshy_official import mark_request
    if state.twist_first:
        return state.round_underdog
    if request := mark_request(state):
        return request[0]
    if state.pain_window:
        return state.get_unit(state.pain_window.damage.target_id).side
    if state.aqshy_turn and state.aqshy_turn.remaining and not state.damage_plan:
        return state.aqshy_turn.remaining[0]
    if state.attack_counts:
        return state.get_unit(state.attack_counts.attacker_id).side
    if state.round_abilities:
        return state.round_abilities.remaining[0]
    if state.damage_window:
        return state.get_unit(state.damage_window.damage.target_id).side
    if state.damage_plan:
        from .damage_v12 import owner
        return owner(state)
    if state.magic:
        caster = state.get_unit(state.magic.caster_id)
        return other_side(caster.side) if state.magic.step == "counter" else caster.side
    if state.backlash:
        return state.get_unit(state.backlash).side
    if state.charge and warscroll_v11.enabled(state):
        return state.get_unit(state.charge.unit_id).side
    if state.pending:
        return state.pending.next_side
    if season_v10.is_season(state) and state.phase == "priority" and not state.initial_control_resolved:
        candidate = control_picker(state)
        return candidate[1].side if candidate else state.active_side
    if state.phase == "priority" and state.priority_winner:
        return state.priority_winner
    if state.rules_revision == 7 and state.phase == "combat" and state.combat_side:
        return state.combat_side
    if state.rules_revision >= 9:
        from .advanced_v9 import window_side
        if side := window_side(state):
            return side
    if state.phase == "score" and (candidate := control_picker(state)):
        return candidate[1].side
    if state.rules_revision >= 8 and (side := combat_v8.window_side(state)):
        return side
    if side := end_window_side(state):
        return side
    return state.active_side


def movement(state: BattleState, unit: Unit, destination: Point, waypoints: tuple[Point, ...],
             allowance: float, clearance: float = 0, *, formation: FormationIntent = "auto",
             model_paths: tuple[ModelMove, ...] = (), accept: Callable[[FormationPlan], bool] | None = None, movement_kind="normal",
             range_only: bool = False, ignore_engagement=()) -> Moved:
    from .primitives_v12 import may_move
    if not may_move(state, unit):
        raise ValueError("static terrain or manifestation cannot move")
    if clearance and movement_kind != "power_through" and in_combat(state, unit, clearance):
        raise ValueError("a unit in combat cannot make a normal move")
    if clearance and state.rules_revision >= 8:
        clearance -= 2 * EPSILON
    if not unit.models:
        if model_paths or formation not in {"auto", "keep"}:
            raise ValueError("formation controls require a multi-model roster unit")
        elevation = validate_path(state, unit, destination, waypoints=waypoints, allowance=allowance, enemy_clearance=clearance,
                                  range_only=range_only, ignore_engagement=ignore_engagement)
        return Moved(unit_id=unit.id, destination=destination, elevation=elevation, waypoints=waypoints,
                     **({"movement_kind": movement_kind} if state.rules_revision >= 8 else {}))
    plan = plan_formation(state, unit, destination, waypoints, allowance, clearance, formation, model_paths, accept, range_only=range_only, ignore_engagement=ignore_engagement)
    elevation = max(position.elevation for position in plan.placements)
    return Moved(unit_id=unit.id, destination=destination, elevation=elevation, waypoints=waypoints,
                 model_positions=plan.placements, model_paths=plan.routes,
                 movement_order="sequential" if plan.sequential else "parallel",
                 **({"movement_kind": movement_kind} if state.rules_revision >= 8 else {}))


def charge_move(state: BattleState, destination: Point, waypoints: tuple[Point, ...] = (), *,
                formation: FormationIntent = "auto", model_paths: tuple[ModelMove, ...] = ()) -> Moved:
    assert state.charge is not None
    if state.charge.reroll_pending:
        raise ValueError("resolve charge reroll before placement")
    unit = state.get_unit(state.charge.unit_id)
    opponents = charge_enemies(state, unit)
    targets = tuple(record for enemy in opponents for record in occupied_models(enemy))
    reach = state.battleplan.charge_finish_range + EPSILON
    walls = board_polygons(state.board)
    # Use exact circle-to-circle distances even at a diagonal ½″ boundary.
    radii = {}
    for current in (unit, *opponents):
        if not current.models and current.terrain_profile is None:
            radii[current.id] = current.radius
        for model in current.living_models:
            if model.base.length_mm == model.base.width_mm:
                radii[model.model_id] = model.base.semiaxes[0]

    def makes_contact(landed: Unit) -> bool:
        for model in occupied_models(landed):
            for enemy in targets:
                if model[0] in radii and enemy[0] in radii:
                    gap = max(0.0, dist(model[1], enemy[1]) - radii[model[0]] - radii[enemy[0]])
                    distance = hypot(gap, model[2] - enemy[2])
                else:
                    distance = separation(model, enemy)
                if distance <= reach and visible(model, enemy, walls):
                    return True
        return False

    def reaches_enemy(plan: FormationPlan) -> bool:
        poses = {item.model_id: item for item in plan.placements}
        landed = update_models(unit, tuple(model.model_copy(update=poses[model.model_id].model_dump())
                                            if model.model_id in poses else model for model in unit.models))
        return makes_contact(landed)

    event = movement(state, unit, destination, waypoints, sum(state.charge.rolls), formation=formation,
                     model_paths=model_paths, accept=reaches_enemy if unit.models else None, movement_kind="charge")
    if not unit.models:
        landed = unit.model_copy(update={"position": destination, "elevation": event.elevation})
        if not makes_contact(landed):
            raise ValueError(f"charge must finish within {state.battleplan.charge_finish_range:g} inches of a visible enemy model")
    return event


def charge_centres(unit: Unit, target: Unit, allowance: float, reach: float) -> Iterator[Point]:
    if unit.models or target.models or target.terrain_profile:
        pairs = sorted(((a, b) for a in occupied_models(unit) for b in occupied_models(target)),
                       key=lambda pair: separation(*pair))
        for left, right in pairs[:3]:
            start, end = nearest_points(left[3], right[3])
            gap = start.distance(end)
            if gap <= EPSILON or gap > allowance + reach + EPSILON:
                continue
            offsets = (min(.25, reach / 2), reach)
            if len(unit.living_models) > 1:
                offsets += (reach + .25, reach + .75, reach + 1, reach + 1.5)
            for offset in offsets:
                fraction = max(0, 1 - offset / gap)
                yield (unit.position[0] + (end.x - start.x) * fraction,
                       unit.position[1] + (end.y - start.y) * fraction)
        return
    x, y = target.position
    angle = atan2(unit.position[1] - y, unit.position[0] - x)
    for offset in (0, .35, -.35, .7, -.7):
        for gap in (min(.05, reach / 2), reach):
            distance = unit.radius + target.radius + gap
            yield x + distance * cos(angle + offset), y + distance * sin(angle + offset)


def charge_enemies(state: BattleState, unit: Unit) -> tuple[Unit, ...]:
    # A stationary enemy manifestation is explicitly eligible at the end of
    # a charge even when its combat range is inactive in the charge phase.
    return tuple(enemy for enemy in state.units if enemy.side != unit.side and enemy.on_field)


def charge_options(state: BattleState) -> tuple[Point, ...]:
    assert state.charge is not None
    unit = state.get_unit(state.charge.unit_id)
    targets = sorted(charge_enemies(state, unit), key=lambda enemy: (
        enemy.id != state.charge.target_id,
        min(separation(left, right) for left in occupied_models(unit) for right in occupied_models(enemy)),
    ))
    destinations = []
    tried = set()
    for target in targets:
        for point in charge_centres(unit, target, sum(state.charge.rolls), state.battleplan.charge_finish_range):
            if point in tried:
                continue
            tried.add(point)
            try:
                charge_move(state, point)
            except ValueError:
                continue
            destinations.append(point)
            break
    return tuple(destinations)


def validate_charge(state: BattleState, unit: Unit) -> None:
    from .primitives_v12 import may_move
    if not unit.on_field or not may_move(state, unit):
        raise ValueError("charge needs a mobile unit on the battlefield")
    if state.rules_revision >= 8 and unit.id in state.ran_or_retreated:
        raise ValueError("a unit that ran or retreated this turn cannot charge")
    if unit.static_manifestation:
        raise ValueError("this reserve profile cannot charge")
    if in_combat(state, unit, state.battleplan.combat_range):
        raise ValueError("a unit in combat cannot start a charge")


def find_ability(unit: Unit, ability_id: str) -> Ability:
    for ability in unit.abilities:
        if ability.id == ability_id:
            return ability
    raise ValueError(f"unknown ability ID {ability_id!r} on {unit.id}")


def ability_effects(state: BattleState, unit: Unit, ability: Ability, approved: bool, reason: str = "") -> tuple[Payload, ...]:
    effects: list[Payload] = [AbilityResolved(unit_id=unit.id, ability_id=ability.id, approved=approved, reason=reason)]
    if approved and ability.cp_cost:
        effects.append(combat_v8.spend_command(state, unit, ability.id, ability.cp_cost)
                       if state.rules_revision >= 8 else CpChanged(side=unit.side, delta=-ability.cp_cost))
    if approved and ability.stat is not None and ability.delta:
        effects.append(ModifierApplied(modifier=Modifier(
            target_id=unit.id, stat=ability.stat, delta=ability.delta, source=ability.id,
            expires_after_turn=state.turn,
        )))
    return tuple(effects)


def score(state: BattleState) -> Scored:
    if season_v10.is_season(state):
        rows = season_v10.contests(state)
        primary = season_v10.Evaluation(state, state.active_side, rows).primary()
        return Scored(objectives=rows, awarded=Counters().change(primary.side, primary.vp))
    totals = {point.id: Counters() for point in state.board.objectives}
    assigned = {item.unit_id: item.objective_id for item in state.assignments}
    for unit in state.units:
        if not unit.on_field or unit.summons or unit.faction_terrain:
            continue
        objective_id = assigned.get(unit.id)
        if objective_id is None:
            objective_id = next((point.id for point in state.board.objectives
                                 if edge_distance_from_objective(unit, point.center) <= point.radius + EPSILON), None)
        if objective_id is not None:
            control = unit.control
            if unit.models:
                objective = next(point for point in state.board.objectives if point.id == objective_id)
                point = GeoPoint(objective.center)
                count = sum(hypot(record[3].distance(point), record[2]) <= objective.radius + EPSILON
                            for record in occupied_models(unit))
                standard = any("Standard Bearer" in model.roles for model in unit.living_models)
                control = unit.control * count + int(count > 0 and standard)
            totals[objective_id] = totals[objective_id].change(unit.side, control)
    previous = {point.objective_id: point.owner for point in state.objectives}
    contests = []
    awarded = Counters()
    for objective_id, control in totals.items():
        owner = previous.get(objective_id)
        if control.red != control.blue:
            owner = "red" if control.red > control.blue else "blue"
        if owner == state.active_side:
            awarded = awarded.change(owner, state.battleplan.vp_per_objective)
        contests.append(Contest(objective_id=objective_id, control=control, owner=owner))
    return Scored(objectives=tuple(contests), awarded=awarded)


def resolve_battle(engine: "Engine", state: BattleState, command: Command) -> tuple[Payload, ...]:
    from . import aqshy
    from .model import AllocateTerrain, RaisingTheHeat, RageExpired, SimmeringRage, TerrainAssigned, TerrainControlResolved

    if isinstance(command, AllocateTerrain):
        can_assign = state.phase == "score" or (state.phase == "priority" and not state.initial_control_resolved)
        candidate = control_picker(state) if can_assign else None
        if (not candidate or candidate[0] != "terrain" or command.assignment.unit_id != candidate[1].id
                or command.assignment.terrain_id not in candidate[2]):
            raise ValueError("invalid terrain assignment for this window")
        return (TerrainAssigned(assignment=command.assignment),)
    if state.ruling and not isinstance(command, ResolveRuling):
        raise ValueError("resolve the manual ruling first")
    if state.charge and not isinstance(command, FinishCharge):
        raise ValueError("finish or forfeit the pending charge first")
    if isinstance(command, (InvokeAbility, CloseAbilityWindow)) and state.phase == "score" and control_picker(state):
        raise ValueError("resolve the pending objective assignment first")
    if state.magic or isinstance(command, (InvokeAbility, Unbind, Banish, ResolveMagicJudge, CloseAbilityWindow)):
        return resolve_magic(engine, state, command)
    if state.rules_revision >= 8 and (effects := combat_v8.resolve_window(engine, state, command)) is not None:
        return effects
    season = season_v10.is_season(state)
    if season and state.phase == "priority" and not state.initial_control_resolved:
        candidate = control_picker(state)
        if candidate is not None and candidate[0] == "objective" and isinstance(command, AllocateObjective):
            _, unit, choices = candidate
            if command.assignment.unit_id == unit.id and command.assignment.objective_id in choices:
                return (ObjectiveAssigned(assignment=command.assignment),)
        if candidate is None and isinstance(command, InitializeObjectives):
            objectives = ObjectivesResolved(objectives=season_v10.contests(state), initial=True)
            if aqshy.enabled(state):
                return (RaisingTheHeat(attacker=state.battleplan.battlepack.attacker), objectives,
                        TerrainControlResolved(terrain=aqshy.terrain_contests(state)))
            return (objectives,)
        raise ValueError("resolve initial objective control before priority")
    match command:
        case ActivateSnipers() if season:
            unit = state.get_unit(command.unit_id)
            if not season_v10.snipers_available(state, unit):
                raise ValueError("Warpstone Snipers is unavailable")
            return (SnipersActivated(unit_id=unit.id),)
        case RollPriority() if state.phase == "priority" and state.priority_winner is None:
            red, blue = engine.roll_d6(2)
            winner = state.round_first if red == blue else "red" if red > blue else "blue"
            if season:
                if state.battle_round == 1:
                    raise ValueError("round one priority is decided by the deployment policy")
                return (PriorityRolled(red=red, blue=blue, winner=winner),)
            grant = state.battleplan.cp_per_round
            if state.rules_revision >= 8:
                if "cp_per_round" not in state.battleplan.model_fields_set:
                    grant = 4
                gains = tuple(CpChanged(side=side, delta=grant + int(state.vp.for_side(side) < state.vp.for_side(other_side(side)))
                                             - state.cp.for_side(side))
                              for side in ("red", "blue"))
            else:
                gains = (CpChanged(side="red", delta=grant), CpChanged(side="blue", delta=grant)) if grant else ()
            return (PriorityRolled(red=red, blue=blue, winner=winner), *gains)
        case ChoosePriority() if state.phase == "priority" and (
            state.priority_winner is not None or season and state.battle_round == 1
        ):
            if season:
                decided, underdog = season_v10.priority(state, command)
                grants = tuple(CpChanged(side=side, delta=4 + int(underdog.side == side) - state.cp.for_side(side))
                               for side in ("red", "blue"))
                if state.rules_revision >= 12:
                    from .aqshy_official import start_round
                    rage = (SimmeringRage(dice=state.fury_level),) if aqshy.enabled(state) else ()
                    return decided, underdog, *grants, *rage, *start_round(state, command.first_side, underdog.side)
                return decided, underdog, *grants, TurnStarted(side=command.first_side)
            return (TurnStarted(side=command.first_side),)
        case Move() if state.phase == "move":
            unit = engine.available_unit(command.unit_id, command.side)
            if warscroll_v11.normal_move_blocked(state, unit):
                raise ValueError("a unit set up this turn cannot move in the movement phase")
            from .primitives_v12 import may_move
            if unit.static_manifestation or not may_move(state, unit):
                raise ValueError("this profile cannot move")
            return (movement(state, unit, command.destination, command.waypoints, unit.move, state.battleplan.combat_range,
                             formation=command.formation, model_paths=command.model_paths),)
        case DeclareAttack() if state.phase in {"shooting", "combat"}:
            return (engine.declare_attack(command),)
        case BeginCharge() if state.phase == "charge":
            unit = engine.available_unit(command.unit_id, command.side)
            validate_charge(state, unit)
            return (warscroll_v11.roll_charge(engine, state, unit, command.target_id),)
        case FinishCharge() if state.charge:
            unit_id = state.charge.unit_id
            if command.destination is None:
                if command.waypoints or command.model_paths or command.formation != "auto":
                    raise ValueError("a forfeited charge cannot include waypoints")
                return (ChargeFinished(unit_id=unit_id, succeeded=False),)
            return (charge_move(state, command.destination, command.waypoints, formation=command.formation,
                                model_paths=command.model_paths), ChargeFinished(unit_id=unit_id, succeeded=True))
        case UseAbility() if state.phase == "hero":
            unit = engine.available_unit(command.unit_id, command.side)
            ability = find_ability(unit, command.ability_id)
            if state.cp.for_side(unit.side) < ability.cp_cost:
                raise ValueError("insufficient CP for ability")
            if state.rules_revision >= 8 and ability.cp_cost and not combat_v8.command_available(state, unit, ability.id, ability.cp_cost):
                raise ValueError("command is unavailable this phase")
            if ability.stat is None:
                return (RulingRequested(ruling=PendingRuling(unit_id=unit.id, ability_id=ability.id)),)
            return ability_effects(state, unit, ability, True)
        case ResolveRuling() if state.ruling:
            unit = state.get_unit(state.ruling.unit_id)
            ability = find_ability(unit, state.ruling.ability_id)
            mapped = ability.model_copy(update={"stat": command.stat, "delta": 1})
            return ability_effects(state, unit, mapped, command.stat is not None, command.reason)
        case AllocateObjective() if state.phase == "score":
            candidate = control_picker(state)
            if candidate is None or candidate[0] != "objective" or (command.assignment.unit_id != candidate[1].id
                                     or command.assignment.objective_id not in candidate[2]):
                raise ValueError("invalid objective assignment for this window")
            return (ObjectiveAssigned(assignment=command.assignment),)
        case EndPhase() if state.phase == "combat":
            passed = CombatPassed(side=command.side)
            return (passed, PhaseChanged(phase="score")) if state.combat_passes else (passed,)
        case EndPhase() if state.phase == "score":
            if control_picker(state):
                raise ValueError("assign the contending unit before resolving control")
            if end_window_side(state):
                raise ValueError("resolve the end-turn ability window first")
            follow: Payload = TurnStarted(side=other_side(state.active_side))
            if state.turn % 2 == 0:
                follow = (PhaseChanged(phase="complete") if state.battle_round == state.battleplan.rounds
                          else RoundStarted(number=state.battle_round + 1))
            expiry = (ModifiersExpired(turn=state.turn),) if state.modifiers else ()
            reset = tuple(CpChanged(side=side, delta=-state.cp.for_side(side))
                          for side in ("red", "blue") if state.cp.for_side(side)) if state.rules_revision >= 8 and state.turn % 2 == 0 else ()
            from .advanced_v9 import expiring_reserves
            expired = expiring_reserves(state, follow) if state.rules_revision >= 9 else ()
            scoring = season_v10.end_scoring(state) if season else (score(state),)
            rage_expiry = (RageExpired(),) if aqshy.enabled(state) and state.turn % 2 == 0 else ()
            return (*scoring, *expiry, *reset, *rage_expiry, follow, *expired)
        case EndPhase() if state.phase in NEXT_PHASE:
            return (PhaseChanged(phase=NEXT_PHASE[state.phase]),)
        case _:
            raise ValueError("command not available in this phase")


def battle_changes(state: BattleState, effect: Payload) -> dict:
    official = state.rules_revision >= 8
    if official and (changes := combat_v8.state_changes(state, effect)) is not None:
        return changes
    match effect:
        case PriorityRolled():
            return {"priority_winner": effect.winner}
        case RoundStarted():
            return {"battle_round": effect.number, "phase": "priority", "priority_winner": None,
                    "returned_this_phase": ()}
        case TurnStarted():
            return {"turn": state.turn + 1, "active_side": effect.side, "phase": "hero", "acted_units": (),
                    "combat_side": None, "combat_passes": 0, "assignments": (),
                    "round_first": effect.side if state.turn % 2 == 0 else state.round_first,
                    "magic_uses": (), "miscast_units": (), "exhausted_reserves": (), "closed_ability_windows": (),
                    "returned_this_phase": (), **({
                        "opponent_window": False, "phase_commands": (), "charged_units": (),
                        "ran_or_retreated": (), "ran_units": (), "retreated_units": (),
                        "set_up_this_turn": (), "strike_effects": (),
                        "modifiers": tuple(modifier for modifier in state.modifiers
                                           if not (modifier.scope == "next_turn" and modifier.expires_on_side == effect.side)),
                    } if official else {})}
        case PhaseChanged():
            return {"phase": effect.phase, "acted_units": (), "returned_this_phase": (),
                    "combat_side": state.active_side if effect.phase == "combat" else None, **({
                        "opponent_window": False, "phase_commands": (), "fight_tier": "pre", "first_units": (),
                        "modifiers": tuple(modifier for modifier in state.modifiers if modifier.scope != "phase"),
                    } if official else {})}
        case CombatPassed():
            return {"combat_side": other_side(effect.side), "combat_passes": state.combat_passes + 1}
        case ChargeRolled():
            return {"charge": effect.charge}
        case ChargeFinished():
            return {"charge": None, "acted_units": (*state.acted_units, effect.unit_id), **(
                {"charged_units": (*state.charged_units, effect.unit_id)} if official and effect.succeeded else {})}
        case CpChanged():
            return {"cp": state.cp.change(effect.side, effect.delta)}
        case ModifierApplied():
            return {"modifiers": (*state.modifiers, effect.modifier)}
        case ModifiersExpired():
            return {"modifiers": tuple(m for m in state.modifiers if m.scope == "next_turn" or m.expires_after_turn > effect.turn)}
        case ObjectiveAssigned():
            return {"assignments": (*state.assignments, effect.assignment)}
        case RulingRequested():
            return {"ruling": effect.ruling}
        case AbilityResolved():
            return {"ruling": None, "acted_units": (*state.acted_units, effect.unit_id)}
        case MagicRolled():
            changes = {"magic": effect.pending}
            if effect.use:
                changes["magic_uses"] = (*state.magic_uses, effect.use)
            if effect.ritual:
                changes["rituals"] = (*tuple(row for row in state.rituals if row.unit_id != effect.ritual.unit_id), effect.ritual)
            if effect.miscast_unit:
                changes["miscast_units"] = (*state.miscast_units, effect.miscast_unit)
            return changes
        case MagicResolved():
            return {"magic": None}
        case AbilityWindowClosed():
            return {"closed_ability_windows": (*state.closed_ability_windows, effect.side)}
        case ManifestationPlaced():
            if not effect.unit.summons or any(unit.id == effect.unit.id or unit.summons == effect.unit.summons for unit in state.units):
                raise ValueError("duplicate or invalid manifested unit")
            return {"units": (*state.units, effect.unit)}
        case ManifestationRemoved():
            if state.get_unit(effect.unit_id).summons != effect.reserve_id:
                raise ValueError("manifestation removal has no matching unit")
            changes = {"units": tuple(unit for unit in state.units if unit.id != effect.unit_id),
                       "exhausted_reserves": (*state.exhausted_reserves, effect.reserve_id)}
            if state.rules_revision >= 13:
                changes.update(
                    rule_modifiers=tuple(row for row in state.rule_modifiers if row.unit_id != effect.unit_id),
                    modifiers=tuple(row for row in state.modifiers if row.target_id != effect.unit_id),
                    strike_effects=tuple(row for row in state.strike_effects if row.unit_id != effect.unit_id),
                )
            return changes
        case ModelsReturned():
            unit = state.get_unit(effect.unit_id)
            poses = {pose.model_id: pose for pose in effect.models}
            if len(poses) != len(effect.models) or not poses.keys() <= {m.model_id for m in unit.models if not m.health}:
                raise ValueError("returned models must belong to the unit's casualties")
            updated = update_models(unit, tuple(model.model_copy(update={**poses[model.model_id].model_dump(), "damage_taken": 0})
                                                if model.model_id in poses else model for model in unit.models))
            return {"units": tuple(updated if item.id == unit.id else item for item in state.units),
                    "returned_this_phase": (*state.returned_this_phase, *poses)}
        case _:
            raise ValueError("event is unavailable for this rules version")
