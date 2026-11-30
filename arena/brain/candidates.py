"""Bounded movement and attack proposals checked in isolated engine branches."""
from dataclasses import dataclass
from itertools import combinations
from math import cos, dist, isfinite, pi, sin
from random import Random
from time import monotonic
from typing import Literal
from uuid import uuid4

from shapely.geometry import LineString, Point as GeoPoint
from shapely.ops import unary_union

from .. import advanced_v9, attack_math, move_preview, season_v10, terrain_v12, warscroll_v11
from ..battle import decision_side
from ..engine import Engine
from ..geometry import board_polygons, terrain_polygons
from ..live import Decision
from ..model import (AttackAllocation, BattleState, BeginAttack, Command, DeclareAttack, EndRoundAbilities,
                     FormationIntent, Moved, PlaceRelocated, Point, SetUpReserve, Unit)
from ..squadplay import occupied_models
from ..terrain_geometry import effective_board
from .knowledge import board_topology, objective_slots, roles, topology_overlay

CandidateStatus = Literal["native_legal", "repaired_legal", "unsolved", "timeout"]


@dataclass(frozen=True)
class MoveSample:
    kind: str
    anchor: Point
    waypoints: tuple[Point, ...] = ()
    formation: FormationIntent = "auto"
    pile_target: str | None = None


@dataclass(frozen=True)
class MoveAttempt:
    sample: MoveSample
    status: CandidateStatus
    command: Command | None = None
    landing: Point | None = None
    offset_inches: float | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class AttackCandidate:
    command: BeginAttack | DeclareAttack
    expected_damage: float | None


@dataclass(frozen=True)
class AttackProposals:
    candidates: tuple[AttackCandidate, ...]
    rejected: tuple[str, ...]


def _trial(state: BattleState, command: Command):
    engine = Engine(state, Random(0), lambda _: None)
    commit = engine.submit(command)
    return commit, engine.state


def _toward(origin: Point, destination: Point, reach: float) -> Point:
    length = dist(origin, destination)
    factor = min(1., reach / length) if length else 0.
    return tuple(a + (b - a) * factor for a, b in zip(origin, destination, strict=True))


def sample_objective_slots(state: BattleState, unit: Unit) -> tuple[MoveSample, ...]:
    topology = board_topology(state)
    overlay = topology_overlay(state, topology)
    objectives = sorted((obj for obj, _ in topology.objectives if obj.id not in overlay.removed_objective_ids),
                        key=lambda obj: (dist(unit.position, obj.center), obj.id))
    samples = []
    # The inner semiaxis guarantees a conservative edge hint for an oval.
    base = min((model.base.semiaxes[1] for model in unit.living_models), default=unit.radius)
    for objective in objectives[:2]:
        slots = sorted(objective_slots(objective, base), key=lambda point: dist(unit.position, point))
        samples.extend(MoveSample("objective", point) for point in (slots[0], objective.center))
        for objective_id, _, area in (*topology.cover, *overlay.added_cover):
            if objective_id == objective.id:
                p = area.representative_point()
                samples.append(MoveSample("cover", (p.x, p.y)))
                break
    if "HERO" in {tag.upper() for tag in unit.keywords}:
        guards = tuple(other for other in state.units if other.side == unit.side and other.id != unit.id
                       and other.on_field and not other.faction_terrain and not other.summons
                       and "HERO" not in {tag.upper() for tag in other.keywords})
        if guards:
            guard = min(guards, key=lambda other: dist(unit.position, other.position))
            goal = objectives[0].center if objectives else unit.position
            samples.append(MoveSample("guarded_hero", _toward(guard.position, goal, state.battleplan.combat_range * .7)))
    return tuple(samples)


def sample_threat_boundary(state: BattleState, unit: Unit) -> tuple[MoveSample, ...]:
    from ..warscroll_v11 import charge_dice

    enemies = tuple(other for other in state.units if other.side != unit.side and other.on_field
                    and not other.faction_terrain)
    if not enemies:
        return ()
    threat = min(enemies, key=lambda other: dist(unit.position, other.position))
    distance = dist(threat.position, unit.position)
    if distance == 0:
        return ()
    dx, dy = ((u - e) / distance for u, e in zip(unit.position, threat.position, strict=True))
    staging = threat.move + 6 * charge_dice(state, threat) + unit.radius + threat.radius
    ex, ey = threat.position
    ux, uy = unit.position
    return (MoveSample("stage_charge", (ex + dx * staging, ey + dy * staging)),
            MoveSample("zone_deny", (ux - dx * min(9., unit.move), uy - dy * min(9., unit.move)), formation="spread"))


def sample_screen_line(state: BattleState, unit: Unit) -> tuple[MoveSample, ...]:
    friends = [other for other in state.units if other.side == unit.side and other.id != unit.id and other.on_field
               and not other.faction_terrain and not other.summons]
    enemies = [other for other in state.units if other.side != unit.side and other.on_field and not other.faction_terrain]
    if not friends or not enemies:
        return ()
    protect = min(friends, key=lambda other: dist(unit.position, other.position))
    threat = min(enemies, key=lambda other: ("HAMMER" not in roles(other), dist(protect.position, other.position)))
    gap = dist(protect.position, threat.position)
    depth = max(3.25, state.battleplan.combat_range + protect.radius + unit.radius + .25)
    if gap <= depth:
        return ()
    x, y = _toward(protect.position, threat.position, depth)
    dx, dy = ((b - a) / gap for a, b in zip(protect.position, threat.position, strict=True))
    return tuple(MoveSample("screen_line", (x - dy * width, y + dx * width), formation="spread")
                 for width in (0., 1.5, -1.5))


def _route_hints(start, finish, obstacles, radius):
    # Try the shortest one/two-corner detour around the first intersected
    # polygon. This is a seed only; the formation solver handles the sweep.
    if start == finish:
        return ()
    direct = LineString((start, finish))
    walls = tuple(shape.buffer(radius + .06, join_style="mitre") for shape in obstacles)
    crossed = [wall for wall in walls if direct.crosses(wall) and not wall.covers(GeoPoint(start))]
    if not crossed:
        return ()
    wall = min(crossed, key=lambda shape: shape.distance(GeoPoint(start)))
    corners = tuple(wall.convex_hull.exterior.coords)[:-1]
    # Offset the hull corners slightly so exact tangency is not the only route.
    center = wall.centroid
    corners = tuple((x + .01 * (x - center.x), y + .01 * (y - center.y)) for x, y in corners)
    routes = [*((point,) for point in corners),
              *(route for pair in combinations(corners, 2) for route in (pair, pair[::-1]))]
    valid = []
    for route in routes:
        chain = (start, *route, finish)
        segments = tuple(zip(chain[:-1], chain[1:], strict=True))
        if not any(LineString(segment).crosses(obstacle) for segment in segments for obstacle in walls):
            valid.append((sum(dist(*segment) for segment in segments), route))
    return min(valid, default=(0., ()))[1]


def _single_base_anchor(start, goal, allowance, board, radius, occupied, blocked_landing, walls, flies):
    goal = _toward(start, goal, allowance * .97)
    dx, dy = (b - a for a, b in zip(start, goal, strict=True))
    probes = []
    for angle in (0., pi/12, -pi/12, pi/6, -pi/6, pi/3, -pi/3, pi/2, -pi/2):
        for scale in (1., .8, .6, .4, .2):
            x = start[0] + scale * (dx * cos(angle) - dy * sin(angle))
            y = start[1] + scale * (dx * sin(angle) + dy * cos(angle))
            if not (radius < x < board.width - radius and radius < y < board.height - radius):
                continue
            target = GeoPoint(x, y)
            if blocked_landing.intersects(target) or occupied.intersects(target) or walls.intersects(target):
                continue
            if not flies:
                leg = LineString((start, (x, y)))
                if occupied.intersects(leg) or walls.intersects(leg):
                    continue
            probes.append((dist((x, y), goal), (x, y)))
    return min(probes)[1] if probes else goal


def tactical_move_seeds(state, unit):
    """Offer cover, escort and route destinations before general movement seeds."""
    for region, area in terrain_polygons(effective_board(state)):
        if (region.cover or region.obscuring) and area.distance(GeoPoint(unit.position)) <= unit.move:
            point = area.representative_point()
            yield MoveSample("woodland" if region.obscuring else "cover", (point.x, point.y))
    if "HERO" in {tag.upper() for tag in unit.keywords}:
        for friend in state.units:
            if (friend.id != unit.id and friend.on_field and friend.side == unit.side
                    and "INFANTRY" in {tag.upper() for tag in friend.keywords}
                    and dist(unit.position, friend.position) <= unit.move + 5):
                yield MoveSample("guarded_hero", friend.position)
    for point in season_v10.live_objectives(state):
        yield MoveSample("objective_route", point.center)


def sample_moves(decision: Decision, unit_id: str, *, limit: int = 12, tactical=False) -> tuple[MoveSample, ...]:
    state = decision.state
    unit = state.get_unit(unit_id)
    probe = decision.move(unit_id, *unit.position)
    allowance = move_preview.allowance_for(state, unit, probe)
    topology = board_topology(state)
    overlay = topology_overlay(state, topology)
    samples = (*sample_objective_slots(state, unit), *sample_threat_boundary(state, unit), *sample_screen_line(state, unit))
    if tactical and not any((state.charge, state.fight, state.maneuver, state.power_through)):
        samples = (*tactical_move_seeds(state, unit), *samples)
    if state.charge or state.fight:
        samples = (*(MoveSample("contact", other.position, formation="engage") for other in state.units
                     if other.on_field and other.side != unit.side), *samples)
    radius = max((model.base.semiaxes[0] for model in unit.living_models), default=unit.radius)
    single = len(unit.living_models) <= 1 and not any((state.charge, state.fight, state.maneuver, state.power_through))
    if single:
        occupied = unary_union([row[3].buffer(radius + .02) for other in state.units if other.id != unit.id
                                and not other.summons and not other.terrain_profile for row in occupied_models(other)])
        dynamic_board = effective_board(state)
        blocked_landing = unary_union([shape.buffer(radius + .02) for region, shape in terrain_polygons(dynamic_board)
                                      if region.blocks_landing])
        walls = unary_union([shape.buffer(radius + .02) for shape in board_polygons(state.board)])
    result = []
    seen = set()
    for sample in samples:
        desired = _toward(unit.position, sample.anchor, allowance * .97)
        anchor = (min(state.board.width - radius, max(radius, desired[0])),
                  min(state.board.height - radius, max(radius, desired[1])))
        if single and (unit.flies or not _route_hints(unit.position, anchor, board_polygons(state.board), radius)):
            anchor = _single_base_anchor(unit.position, anchor, allowance, state.board, radius, occupied,
                                         blocked_landing, walls, unit.flies)
        obstacles = board_polygons(state.board) if single else (*topology.route_obstacles, *overlay.route_obstacles)
        route = () if unit.flies else _route_hints(unit.position, anchor, obstacles, radius)
        # Keep the routed attempt inside the ticket's planar allowance before
        # the solver accounts for elevation and each individual model.
        chain = (unit.position, *route, anchor)
        budget = allowance * .98
        waypoints = []
        for start, finish in zip(chain[:-1], chain[1:], strict=True):
            length = dist(start, finish)
            if length >= budget or finish == anchor:
                anchor = _toward(start, finish, budget)
                break
            waypoints.append(finish)
            budget -= length
        key = anchor, tuple(waypoints), sample.formation
        if key not in seen:
            result.append(MoveSample(sample.kind, anchor, tuple(waypoints), sample.formation, sample.pile_target))
            seen.add(key)
        if len(result) >= limit:
            break
    return tuple(result) if limit > 0 else ()


def propose_moves(decision: Decision, unit_id: str, samples: tuple[MoveSample, ...] | None = None,
                  *, seconds: float = .35) -> tuple[MoveAttempt, ...]:
    if not isfinite(seconds) or seconds < 0:
        raise ValueError("movement budget must be finite and nonnegative")
    if samples is None:
        samples = sample_moves(decision, unit_id)
    deadline = monotonic() + seconds
    results = []
    for sample in samples:
        remaining = deadline - monotonic()
        if remaining <= 0:
            results.append(MoveAttempt(sample, "timeout", reasons=("movement budget exhausted",)))
            continue
        try:
            result, preview = move_preview.preview(decision, unit_id=unit_id, destination=sample.anchor,
                                                    waypoints=sample.waypoints, formation=sample.formation,
                                                    pile_target=sample.pile_target, seconds=remaining)
            if preview is None:
                status = "timeout" if result["status"] == "search_exhausted" else "unsolved"
                results.append(MoveAttempt(sample, status, reasons=tuple(result["violations"])))
                continue
            commit, _ = _trial(decision.state, preview.command)
            movement = next((row.effect for row in commit.events if isinstance(row.effect, Moved)), None)
            if movement is None:
                raise ValueError("submission produced no authoritative movement")
        except ValueError as exc:
            results.append(MoveAttempt(sample, "unsolved", reasons=(str(exc),)))
            continue
        landing = (move_preview.center(tuple(row.position for row in movement.model_positions))
                   if movement.model_positions else movement.destination)
        repaired = result["status"] == "repaired"
        results.append(MoveAttempt(sample, "repaired_legal" if repaired else "native_legal", preview.command,
                                   landing, dist(sample.anchor, landing) if repaired else 0., tuple(result["violations"])))
    return tuple(results)


def validate_special_placement(state: BattleState, command: Command):
    """Try placement commands through their normal specialized engine routes."""
    if command.kind not in {"place_relocated", "set_up_reserve", "use_tunnels", "use_vermintide", "place_faction_terrain"}:
        raise ValueError("expected a special placement command")
    return _trial(state, command)[0]


def propose_special_placements(state: BattleState, *, limit: int = 3) -> tuple[Command, ...]:
    if limit < 1:
        raise ValueError("placement candidate limit must be positive")
    side = decision_side(state)
    fields = dict(side=side, window_id=state.window_id, state_version=state.version)
    kinds = []

    if state.decision_kind == "magic_relocate":
        unit = state.get_unit(state.magic.target_id)
        if positions := warscroll_v11.suggested_landing(state, unit):
            kinds.append((PlaceRelocated, {"positions": positions}))
    elif state.decision_kind in {"start_of_round", "move", "end_turn"}:
        if state.rules_revision >= 12:
            kinds.extend((kind, data) for _, kind, data in terrain_v12.options(state, side, budget=limit)
                         if kind is not EndRoundAbilities)
        if state.decision_kind == "move":
            for unit in state.units:
                if len(kinds) >= limit:
                    break
                if advanced_v9.reserve_available(state, unit) and (positions := advanced_v9.suggest_reserve(state, unit)):
                    kinds.append((SetUpReserve, {"unit_id": unit.id, "positions": positions}))
    result = []
    for kind, data in kinds[:limit]:
        command = kind(id=uuid4().hex, **fields, **data)
        try:
            validate_special_placement(state, command)
        except ValueError:
            continue
        result.append(command)
    return tuple(result)


def _allocations(state, attacker, options, mode, source):
    inventory = {}
    for target_id, profiles in options.items():
        target = state.get_unit(target_id)
        for key, profile in profiles.items():
            pmf = attack_math.attack_distribution(state, attacker, target, (profile,), attack_mode=mode, ability_source=source)
            utility = sum(i * p for i, p in enumerate(pmf))
            inventory.setdefault(key, []).append((target_id, profile.attacks, utility))
    if not inventory:
        return
    for choices in inventory.values():
        choices.sort(key=lambda entry: (-entry[2], entry[0]))
    for preferred in (None, *tuple(options)[:4]):
        group = []
        for (model_id, slot_id), choices in inventory.items():
            target, count, _ = next((row for row in choices if row[0] == preferred), choices[0])
            group.append(AttackAllocation(model_id=model_id, weapon_slot_id=slot_id, target_id=target, attack_count=count))
        yield tuple(group)
    # Try one deliberate split, even when a single slot holds all attacks.
    group = []
    for index, ((model_id, slot_id), choices) in enumerate(inventory.items()):
        target, count, _ = choices[(index % 2) % len(choices)]
        if index == 0 and len(choices) > 1 and count > 1:
            group.append(AttackAllocation(model_id=model_id, weapon_slot_id=slot_id,
                                          target_id=choices[1][0], attack_count=count // 2))
            count -= count // 2
        group.append(AttackAllocation(model_id=model_id, weapon_slot_id=slot_id, target_id=target, attack_count=count))
    yield tuple(group)


def propose_attack_allocations(state: BattleState, attacker_id: str, *, limit: int = 12) -> AttackProposals:
    if not 1 <= limit <= 24:
        raise ValueError("attack candidate limit must be between 1 and 24")
    attacker = state.get_unit(attacker_id)
    locked = state.attack_counts
    if locked and locked.attacker_id != attacker_id:
        return AttackProposals((), ("another attacker owns the locked dice",))
    if state.decision_kind not in {"shooting", "fight_target", "allocate_attacks"} or state.pending:
        return AttackProposals((), ("no ordinary attack declaration in this window",))
    mode = locked.attack_mode if locked else ("melee" if state.phase == "combat" else "ranged")
    source = locked.ability_source if locked else ("fight" if mode == "melee" else "shoot")
    options = advanced_v9.attack_options(state, attacker, attack_mode=mode, ability_source=source)
    fields = dict(side=decision_side(state), window_id=state.window_id, state_version=state.version, attacker_id=attacker.id)
    rejected, results = [], []
    for choices in ((),) if locked else advanced_v9.weapon_choice_options(options):
        selected = advanced_v9.lock_options(options, locked) if locked else advanced_v9.select_weapons(options, choices)
        if any(isinstance(profile.attacks, str) for rows in selected.values() for profile in rows.values()):
            command = BeginAttack(id=uuid4().hex, **fields, weapon_choices=choices)
            try:
                _trial(state, command)
            except ValueError as exc:
                rejected.append(str(exc))
            else:
                results.append(AttackCandidate(command, None))
            continue
        seen = set()
        for rows in _allocations(state, attacker, selected, mode, source):
            key = frozenset(rows)
            if key in seen:
                continue
            seen.add(key)
            profiles = {(row.model_id, row.weapon_slot_id): selected[row.target_id][row.model_id, row.weapon_slot_id]
                        for row in rows}
            for crit in advanced_v9.crit_options(profiles) if state.rules_revision >= 13 else (None,):
                attack_id = locked.attack_id if locked else None
                try:
                    declaration = advanced_v9.declare_attack(state, attacker, None, rows, crit_choices=crit,
                                                              weapon_choices=choices, attack_id=attack_id, options=options,
                                                              attack_mode=mode, ability_source=source)
                    command = DeclareAttack(id=uuid4().hex, **fields, allocations=rows, crit_choices=crit,
                                             weapon_choices=choices, attack_id=attack_id)
                    _trial(state, command)
                except ValueError as exc:
                    rejected.append(str(exc))
                    continue
                damage = 0.
                for target, batches in advanced_v9.allocated_batches(state, declaration).items():
                    pmf = attack_math.attack_distribution(state, attacker, state.get_unit(target), batches,
                                                           attack_mode=mode, ability_source=source)
                    damage += sum(i * p for i, p in enumerate(pmf))
                results.append(AttackCandidate(command, damage))
    results.sort(key=lambda row: -(row.expected_damage or 0))
    split = next((row for row in results if isinstance(row.command, DeclareAttack)
                  and len({part.target_id for part in row.command.allocations}) > 1), None)
    chosen = results[:limit]
    if split is not None and limit > 1 and split not in chosen:
        chosen[-1] = split
    if not results and not rejected:
        rejected.append("no eligible weapon allocations")
    return AttackProposals(tuple(chosen), tuple(rejected))
