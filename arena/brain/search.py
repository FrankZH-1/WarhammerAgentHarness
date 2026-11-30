"""Cooperative offline search over verified commands and sparse battle snapshots."""
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from math import ceil, fsum
from time import monotonic, perf_counter_ns

from .. import advanced_v9, attack_math, battle, combat_v8, move_preview, rules_v13, tactics, terrain_transit, warscroll_v11
from ..live import Decision
from ..magic import return_slots
from ..model import AttackDeclared, BattleState, Command, Moved, Payload, PendingCharge, Unit
from ..primitives_v12 import may_attack
from ..search_budget import SearchBudget, SearchExhausted, current_budget
from ..squadplay import occupied_models, separation
from .candidates import sample_moves
from .compiler import _expanded, _heuristic, _priority_value, _score, is_pass, signature
from .evaluator import damage_forecast, expected_damage

BEAM_WIDTH = 3
FIGHT_PLIES = 3


@dataclass(frozen=True)
class Branch:
    probability: float
    state: BattleState
    damage: int = 0


def damage_branches(state, target, distribution):
    """Partition the exact HP-truncated PMF and choose a conditional median per bucket."""
    cut = max(1, ceil(target.health / 2))
    ranges = ((0, 1), (1, cut), (cut, target.health), (target.health, target.health + 1))
    for low, high in ranges:
        rows = [(damage, distribution[damage]) for damage in range(low, min(high, len(distribution)))
                if distribution[damage] > 0.]
        weight = fsum(chance for _, chance in rows)
        if not weight:
            continue
        cumulative = 0.
        for amount, chance in rows:
            cumulative += chance
            if cumulative >= weight / 2:
                break
        yield Branch(weight, tactics.outcome(state, target, amount)[0], amount)


def charge_branches(state, landed, chance):
    return (Branch(chance, landed), Branch(1. - chance, state))


@dataclass
class SearchTrace:
    nodes_expanded: int = 0
    max_depth_reached: int = 0
    budget_truncations: int = 0
    diagnostics: Counter = field(default_factory=Counter)
    selected_score: float | None = None

    def node(self, depth):
        self.nodes_expanded += 1
        self.max_depth_reached = max(self.max_depth_reached, depth)


@dataclass
class Root:
    command: Command
    trial: tuple[tuple[Payload, ...], BattleState]
    score: float = float("-inf")
    continuation: BattleState | tuple[Unit, Unit, tuple[Branch, ...]] | None = None


class Planner:
    def __init__(self, evaluator, work, budget, trace, preference=None):
        self.evaluator = evaluator
        self.work = work
        self.budget = budget
        self.trace = trace
        self.preference = preference

    def check(self):
        self.budget.check()

    def validate(self, state, command):
        self.check()
        # FormationPlanner keys include id(state). Keep its cache inside a
        # single trial so a discarded branch cannot alias a later snapshot.
        self.budget.planners.clear()
        return self.work.check(state, command)

    def value(self, state, side):
        self.check()
        return self.evaluator.evaluate(state, side).value

    def sample(self, decision, unit_id, seed):
        self.check()
        remaining = self.budget.deadline - monotonic()
        result, proposal = move_preview.preview(
            decision, unit_id=unit_id, destination=seed.anchor, waypoints=seed.waypoints,
            formation=seed.formation, pile_target=seed.pile_target, seconds=remaining,
        )
        if result["status"] == "search_exhausted":
            self.trace.diagnostics["preview_timeout"] += 1
            self.check()
        return proposal.command if proposal is not None else None

    def move_value(self, state, root):
        effects, after = root.trial
        moved = next((effect for effect in effects if isinstance(effect, Moved)), None)
        side = root.command.side
        if moved is None:
            if root.command.kind == "begin_maneuver":
                return (self.retreat(state, root.command) if root.command.maneuver == "retreat" else .08), None
            return self.micro(state, root), None
        projected = move_preview.project(state, (moved,))
        unit = state.get_unit(moved.unit_id)
        landing = projected.get_unit(unit.id)
        value = self.value(projected, side) - self.value(state, side)
        value += self.evaluator.tactical_cover(projected, landing) - self.evaluator.tactical_cover(state, unit)
        transit = terrain_transit.forecast(state, moved) if state.rules_revision >= 12 else None
        if transit:
            value -= .2 * transit["expected_mortal_damage_after_ward"]
        continuation = after if (root.command.kind == "move" and after.decision_kind == "move"
                                 and not (transit and transit["sources"])) else None
        return value, continuation

    def next_move(self, state, decision):
        available = tuple(key for key in decision.movable if key not in state.acted_units)
        if not available:
            return 0.
        child = Decision(state, decision.side, (), available)
        # One additional unit, at most two candidate landings. Other windows
        # require the real player and remain outside this projection.
        unit_id = self.preference.order(available)[0] if self.preference else available[0]
        best = 0.
        for seed in sample_moves(child, unit_id, limit=2, tactical=True):
            command = self.sample(child, unit_id, seed)
            if command is not None and (trial := self.validate(state, command)) is not None:
                self.trace.node(2)
                value, _ = self.move_value(state, Root(command, trial))
                best = max(best, value)
        return .6 * best

    def retreat(self, state, command):
        unit = state.get_unit(command.unit_id)
        # Even the best exit must replace this unit's board contribution.
        control = tactics.control(state)
        hold = sum(1.5 + unit.control * .05 for point in tactics.objective_reach(state, unit)
                   if control[point]["owner"] == unit.side)
        ward = (rules_v13.effective_ward_threshold(state, unit, kind="mortal", source_is_manifestation=False)
                if state.rules_revision >= 13 else unit.ward)
        wounds = fsum(min(unit.health, value) * chance for value, chance in
                      enumerate(attack_math.damage_distribution("D3", ward)))
        return .26 * local_pressure(state, unit, "melee") - hold - .38 * wounds - .15

    def rally(self, state, command):
        unit = state.get_unit(command.unit_id)
        dice = 6 + int(command.musician)
        alive = unit.living_models
        injury = sum(model.damage_taken for model in alive) if unit.models else unit.damage_taken
        dead = sorted((m for m in unit.models if not m.health and m.max_health <= dice),
                      key=lambda m: (m.max_health, m.model_id))
        returns = [(0, 0.)]
        for count in range(1, min(len(dead), dice) + 1):
            cheapest = dice + 1
            minimum = sum(model.max_health for model in dead[:count])
            if minimum > dice:
                break
            for group in combinations(dead, count):
                self.check()
                cost = sum(model.max_health for model in group)
                if cost < cheapest and len(return_slots(state, unit, count, tuple(m.model_id for m in group))) == count:
                    cheapest = cost
                    if cost == minimum:
                        break
            if cheapest <= dice:
                returns.append((cheapest, .30 * cheapest + .25 * count))
        benefit = fsum(chance * max(gain + .4 * min(injury, points - cost) for cost, gain in returns if cost <= points)
                       for points, chance in enumerate(attack_math.binomial(dice, .5)))
        return benefit - self.evaluator.cp_shadow(state, unit.side)

    def reaction(self, state, command):
        if is_pass(command):
            return 0.
        pending = state.pending
        attacker = state.get_unit(pending.attacker_id)
        attack = command.choice == "all_out_attack"
        recipient = attacker if attack else state.get_unit(command.target_id or pending.target_id)
        changed = tactics.command_state(state, recipient, command.choice)
        selected = None if attack else recipient.id
        before = self.damage_utility(state, pending_distributions(state, pending), selected)
        after = self.damage_utility(changed, pending_distributions(changed, pending), selected)
        gain = after - before if attack else before - after
        return gain - self.evaluator.cp_shadow(state, command.side)

    def damage_utility(self, state, distributions, selected):
        total = 0.
        for target, distribution in distributions:
            self.check()
            if selected is None or target.id == selected:
                loss = self.evaluator.valuations.value(target, state).combat
                wipe = distribution[target.health] if len(distribution) > target.health else 0.
                total += expected_damage(distribution) + wipe * min(3., loss / 40)
        return total

    def attack(self, state, root):
        command = root.command
        effects, after = root.trial
        pending = next((effect for effect in effects if isinstance(effect, AttackDeclared)), None)
        if pending is None and command.kind != "begin_attack":
            estimate = _heuristic(state, command, self.evaluator.valuations)
            return _score(state, command, root.trial, estimate, self.evaluator), None
        if pending:
            distributions = tuple(pending_distributions(state, pending))
            attacker = state.get_unit(pending.attacker_id)
        else:
            # Counts are still random here. Use their PMFs and leave the
            # actual Lock and the resulting allocation to the next live window.
            attacker = state.get_unit(command.attacker_id)
            mode = "melee" if state.phase == "combat" else "ranged"
            source = "fight" if mode == "melee" else "shoot"
            options = advanced_v9.attack_options(state, attacker, attack_mode=mode, ability_source=source)
            options = advanced_v9.select_weapons(options, command.weapon_choices)
            targets = [(state.get_unit(key), attack_math.attack_distribution(
                state, attacker, state.get_unit(key), tuple(rows.values()), attack_mode=mode, ability_source=source))
                for key, rows in options.items() if rows]
            distributions = (max(targets, key=lambda row: expected_damage(row[1])),) if targets else ()
            self.trace.diagnostics["random_count_boundary"] += 1
        value = 0.
        continuation = None
        can_continue = pending and len(distributions) == 1 and not attack_boundary(after, attacker, distributions[0][0])
        for target, distribution in distributions:
            self.check()
            branches = tuple(damage_branches(state, target, distribution))
            self.trace.diagnostics["damage_representatives"] += len(branches)
            # Compare surviving material, not a pose with fractional damage.
            before = self.evaluator.valuations.value(target, state).combat
            value += fsum(branch.probability * (
                .055 * (before - self.evaluator.valuations.value(branch.state.get_unit(target.id), branch.state).combat)
                + .16 * branch.damage) for branch in branches)
            if can_continue:
                continuation = (attacker, target, branches)
        if pending and not can_continue:
            self.trace.diagnostics["attack_boundary"] += 1
        if state.phase == "combat" and any(target.id not in state.acted_units for target, _ in distributions):
            value *= 1.25
        return value + .05, continuation

    def next_attack(self, state, continuation):
        attacker, target, branches = continuation
        source, mode = ("fight", "melee") if state.phase == "combat" else ("shoot", "ranged")
        result = 0.
        for branch in branches:
            self.check()
            if mode == "ranged":
                allies = (unit for unit in branch.state.units if unit.side == attacker.side and unit.on_field
                          and unit.id != attacker.id and unit.id not in state.acted_units
                          and may_attack(branch.state, unit, mode))
                victim = branch.state.get_unit(target.id)
                if not victim.on_field:
                    continue
                estimate = max((expected_damage(damage_forecast(branch.state, unit.id, victim.id,
                               attack_mode=mode, ability_source=source)) for unit in allies), default=0.)
                result += .16 * branch.probability * estimate
            else:
                following = combat_after(branch.state, attacker)
                result += .32 * branch.probability * self.minimax(following, attacker.side, 2, 1)
            if mode == "ranged":
                self.trace.node(2)
        return result

    def charge(self, state, root):
        command = root.command
        if is_pass(command):
            return 0.
        current = state.charge
        unit = state.get_unit(current.unit_id if current else command.unit_id)
        count = len(current.rolls) if current else warscroll_v11.charge_dice(state, unit)
        foes = battle.charge_enemies(state, unit)
        if not foes:
            return -1.
        own_rows = occupied_models(unit)
        nearby = sorted((min(separation(left, right) for left in own_rows for right in occupied_models(foe)), foe.id, foe)
                        for foe in foes)
        reach = state.battleplan.charge_finish_range
        lower = max(count, ceil(nearby[0][0] - reach - 1e-7))
        if lower > 6 * count:
            return -1.
        # Try exact contact with a fixed anchor, from the optimistic lower
        # bound upward. A witnessed landing is feasible at every larger roll.
        result = None
        keeping = current and not command.reroll
        for total in range(lower, min(6 * count, lower + 2) + 1):
            if keeping and total > sum(current.rolls):
                break
            self.check()
            ticket = PendingCharge(unit_id=unit.id, target_id=current.target_id if current else
                                   getattr(command, "target_id", None), rolls=roll_with_total(total, count))
            trial = state.model_copy(update={"charge": ticket})
            self.budget.planners.clear()
            for _, _, enemy in nearby[:2]:
                for center in list(battle.charge_centres(unit, enemy, total, reach))[:4]:
                    self.check()
                    try:
                        result = battle.charge_move(trial, center)
                    except ValueError:
                        continue
                    break
                if result is not None:
                    break
            if result is not None:
                break
        if result is None:
            self.trace.diagnostics["charge_route_unwitnessed"] += 1
            return -.01 if keeping else -.05
        landed = move_preview.project(state, (result,))
        probability = 1. if keeping else tactics.charge_probability(
            total, count, current is None and warscroll_v11.charge_reroll_available(state, unit))
        branches = charge_branches(state, landed, probability)
        self.trace.diagnostics["charge_success_failure"] += 1
        for _ in branches:
            self.trace.node(2)
        strike = max((expected_damage(damage_forecast(landed, unit.id, enemy.id, attack_mode="melee",
                                                       ability_source="fight"))
                      for enemy in combat_v8.engaged(landed, landed.get_unit(unit.id))), default=0.)
        cp_spent = sum(effect.cost for effect in root.trial[0] if effect.kind == "command_spent")
        return fsum(branch.probability * (1.1 + .35 * strike + .4 * (
            self.value(branch.state, unit.side) - self.value(state, unit.side))) for branch in branches
                    if branch.state is not state) - cp_spent * self.evaluator.cp_shadow(state, unit.side) - (
                        .05 if current is None else .01 if command.reroll else 0.)

    def minimax(self, state, perspective, remaining, depth, pinned=None):
        if not remaining:
            return 0.
        self.check()
        state = combat_tier(state)
        side = combat_v8.window_side(state)
        eligible = (state.get_unit(pinned),) if pinned else tuple(
            unit for unit in combat_v8.fight_candidates(state) if unit.side == side)
        if not eligible:
            return 0.
        if pinned:
            side = eligible[0].side
        options = []
        for unit in eligible:
            for enemy in combat_v8.engaged(state, unit):
                self.check()
                pmf = damage_forecast(state, unit.id, enemy.id, attack_mode="melee", ability_source="fight")
                impact = expected_damage(pmf) * (1.35 if enemy.id not in state.acted_units else 1.)
                if impact > 0.:
                    options.append((impact, unit, enemy, pmf))
        if not options:
            return self.minimax(combat_after(state, eligible[0]), perspective, remaining - 1, depth + 1)
        direction = 1 if side == perspective else -1
        scores = []
        for _, unit, enemy, pmf in sorted(options, key=lambda row: -row[0])[:2]:
            self.check()
            self.trace.node(depth)
            self.trace.diagnostics["minimax_activations"] += 1
            score = 0.
            boundary = attack_boundary(state, unit, enemy)
            if boundary:
                self.trace.diagnostics["minimax_boundary"] += 1
            for branch in damage_branches(state, enemy, pmf):
                urgent = 1.30 if enemy.id not in state.acted_units else 1.
                damage = direction * .4 * branch.damage * urgent
                reply = 0. if boundary else self.minimax(combat_after(branch.state, unit), perspective,
                                                        remaining - 1, depth + 1)
                score += branch.probability * (damage + .8 * reply)
            scores.append(score)
        return max(scores) if direction == 1 else min(scores)

    def micro(self, state, root):
        command = root.command
        if command.kind == "rally":
            return self.rally(state, command)
        if command.kind == "react":
            return self.reaction(state, command)
        if command.kind == "choose_priority":
            first = command.first_side
            self.check()
            position = self.evaluator.evaluate(state, first)
            enemy = battle.other_side(first)
            # First activation matters more when each army already threatens
            # the other. Board control still matters when no attacks are in reach.
            enemy_in_reach = max((local_pressure(state, unit, mode)
                                  for unit in state.units if unit.side == first and unit.on_field
                                  for mode in ("melee", "ranged")), default=0.)
            tempo = .1 * min(3., enemy_in_reach) + .04 * position.position
            tempo += .1 if state.turn and enemy != state.round_first else 0.
            return _priority_value(state, command) + tempo
        estimate = _heuristic(state, command, self.evaluator.valuations)
        return _score(state, command, root.trial, estimate, self.evaluator)


def pending_distributions(state, pending):
    attacker = state.get_unit(pending.attacker_id)
    mode = pending.attack_mode or ("melee" if state.phase == "combat" else "ranged")
    source = pending.ability_source or ("fight" if mode == "melee" else "shoot")
    by_target = (advanced_v9.allocated_batches(state, pending) if pending.allocations else
                 {pending.target_id: None} if pending.target_id else {})
    for key, batches in by_target.items():
        target = state.get_unit(key)
        yield target, attack_math.attack_distribution(state, attacker, target, batches, attack_mode=mode,
                                                       ability_source=source)


def attack_boundary(state, attacker, target):
    return bool(state.damage_plan or state.damage_window or state.pain_window or state.ruling or state.magic
                or target.models and len(target.living_models) > 1
                or combat_v8.command_available(state, target, "all_out_defence")
                or combat_v8.command_available(state, attacker, "all_out_attack"))


def roll_with_total(total, count):
    rolls = []
    for remaining in range(count - 1, -1, -1):
        die = min(6, total - remaining)
        rolls.append(die)
        total -= die
    return tuple(rolls)


def local_pressure(state, unit, mode):
    state = tactics.attack_state(state, mode)
    source = "fight" if mode == "melee" else "shoot"
    return max((expected_damage(damage_forecast(state, enemy.id, unit.id, attack_mode=mode, ability_source=source))
                for enemy in state.units if enemy.side != unit.side and enemy.on_field), default=0.)


def combat_tier(state):
    if state.fight_tier == "first" and not combat_v8.fight_candidates(state):
        return state.model_copy(update={"fight_tier": "open", "combat_side": state.active_side})
    return state


def combat_after(state, unit):
    acted = state.acted_units if unit.id in state.acted_units else (*state.acted_units, unit.id)
    return combat_tier(state.model_copy(update={"acted_units": acted, "fight": None,
                                               "fight_positioned": False, "combat_side": battle.other_side(unit.side)}))


def root_commands(decision, route, planner):
    window = route.key.decision_kind
    preference = planner.preference
    commands = (sorted(route.commands, key=lambda command: preference.priority(command, decision.state))
                if preference else route.commands)
    if window == "move":
        # Secure a useful state even when the first geometric repair consumes
        # the remaining budget. Native menu actions already have known routes.
        per_unit = Counter()
        for command in commands:
            if command.kind == "move" and per_unit[command.unit_id] == 0:
                per_unit[command.unit_id] = 1
                yield command
            elif command.kind != "move" and not is_pass(command):
                yield command
        seeds = []
        movable = decision.movable
        if preference and preference.plan.activation_order:
            focused = [key for key in preference.order(movable) if key in preference.plan.activation_order]
            movable = focused[:2] or movable
        for key in movable:
            planner.check()
            limit = 6 if preference else 3
            seeds.extend((key, seed) for seed in sample_moves(decision, key, limit=limit, tactical=True))
        order = {"woodland": 0, "guarded_hero": 0, "cover": 0, "objective_route": 1}
        def sample_priority(row):
            key, seed = row
            planned = preference.seed_priority(key, seed, decision.state) if preference else ()
            return (*planned, order.get(seed.kind, 2))

        for key, seed in sorted(seeds, key=sample_priority)[:6]:
            if (command := planner.sample(decision, key, seed)) is not None:
                yield command
        # Offer additional menu anchors after each unit had a first slot.
        for command in commands:
            if command.kind == "move" and per_unit[command.unit_id] < 2:
                per_unit[command.unit_id] += 1
                yield command
    else:
        yield from commands
        if window not in {"allocate_attacks", "charge", "charge_reroll", "combat", "fight_target"}:
            planner.check()
            yield from _expanded(decision, route, planner.work)


def search_command(decision, route, evaluator, work, deadline, trace, *, preference=None):
    """Lock a verified command before expending any of the optional search budget."""
    state = decision.state
    window = route.key.decision_kind
    first = next(((command, trial) for command in sorted(route.commands, key=lambda c: not is_pass(c))
                  if (trial := work.check(state, command)) is not None), None)
    if first is None:
        return None
    incumbent = Root(*first)
    if route.policy != "strategy":
        return incumbent.command
    budget = SearchBudget(deadline)
    planner = Planner(evaluator, work, budget, trace, preference)
    token = current_budget.set(budget)
    roots = []
    checked = set()
    try:
        def visit(root):
            nonlocal incumbent
            planner.check()
            started = perf_counter_ns()
            try:
                trace.node(1)
                if window == "move":
                    root.score, root.continuation = planner.move_value(state, root)
                elif window in {"shooting", "allocate_attacks", "fight_target"}:
                    root.score, root.continuation = planner.attack(state, root)
                elif window in {"charge", "charge_reroll", "charge_opponent"}:
                    root.score = planner.charge(state, root)
                elif window == "combat" and root.command.kind == "begin_fight":
                    root.score = planner.minimax(state, decision.side, FIGHT_PLIES, 1, root.command.unit_id)
                else:
                    root.score = planner.micro(state, root)
                if preference:
                    root.score += preference.bias(state, root.command, root.trial)
                roots.append(root)
                if root.score > incumbent.score:
                    incumbent = root
            finally:
                work.evaluation_ms += (perf_counter_ns() - started) / 1e6

        visit(incumbent)
        checked.add(signature(incumbent.command))
        commands = iter(root_commands(decision, route, planner))
        while True:
            planner.check()
            started = perf_counter_ns()
            try:
                command = next(commands, None)
            finally:
                work.candidate_ms += (perf_counter_ns() - started) / 1e6
            if command is None:
                break
            key = signature(command)
            if key in checked:
                continue
            checked.add(key)
            if (trial := planner.validate(state, command)) is not None:
                visit(Root(command, trial))
            if len(roots) >= (10 if window == "move" else 16):
                trace.diagnostics["root_cap"] += 1
                break
        beam = sorted(roots, key=lambda root: -root.score)[:BEAM_WIDTH]
        if window in {"move", "shooting", "allocate_attacks", "fight_target"}:
            # Commit a depth only once all compared beam roots have scores
            # at that depth. Partial opponent turns cannot bias the ranking.
            refined = []
            for root in beam:
                bonus = 0.
                if root.continuation is not None:
                    bonus = (planner.next_move(root.continuation, decision) if window == "move" else
                             planner.next_attack(state, root.continuation))
                refined.append((root.score + bonus, root))
            if refined:
                best_score, incumbent = max(refined, key=lambda row: row[0])
                incumbent.score = best_score
        planner.check()
    except SearchExhausted:
        trace.budget_truncations += 1
    finally:
        current_budget.reset(token)
    trace.selected_score = incumbent.score if incumbent.score != float("-inf") else None
    return incumbent.command
