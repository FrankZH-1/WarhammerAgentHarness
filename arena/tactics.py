"""Read-only forecasts for the currently supplied decision and verified placements."""
from itertools import combinations, product
import json
from math import ceil, fsum
from time import monotonic

from pydantic import Field
from shapely.geometry import Point as GeoPoint

from . import advanced_v9, attack_math, attack_v8, combat_v8, season_v10, warscroll_v11
from .battle import edge_distance_from_objective, objective_reach as battle_objective_reach, score
from .casualties import damage_events
from .geometry import EPSILON
from .magic import return_slots
from .model import AbilityDamage, BattleState, Data, FinishCharge, FormationIntent, Modifier, Point
from .move_preview import preview, project, scope
from .search_budget import SearchBudget, SearchExhausted, current_budget
from .squadplay import occupied_models, separation


def charge_probability(needed, dice=2, reroll=False):
    outcomes = 6 ** dice
    successes = sum(sum(roll) >= needed for roll in product(range(1, 7), repeat=dice))
    return (successes * (2 * outcomes - successes) / outcomes ** 2 if reroll else successes / outcomes)


def control(state):
    season = season_v10.is_season(state)
    confirmed = {row.objective_id: row.owner for row in state.objectives}
    rows = season_v10.contests(state) if season else score(state).objectives
    return {row.objective_id: {"red": row.control.red, "blue": row.control.blue,
                              "difference": row.control.red - row.control.blue, "owner": row.owner,
                              **({"confirmed_owner": confirmed.get(row.objective_id), "projected_owner": row.owner,
                                  "ownership_basis": "projected"} if season else {})}
            for row in rows}


def objective_reach(state, unit):
    return list(battle_objective_reach(state, unit)) if not unit.summons else []


def objective_distance(state, point, unit):
    if season_v10.is_season(state):
        center = GeoPoint(point.center)
        return max(0., min(row[3].distance(center) for row in occupied_models(unit)) - point.marker_diameter_mm / 50.8)
    return edge_distance_from_objective(unit, point.center)


def attack_state(state, mode):
    if mode == "auto":
        mode = "melee" if state.phase == "combat" else "ranged"
    phase = "combat" if mode == "melee" else "shooting"
    if state.phase == phase:
        return state
    return state.model_copy(update={"phase": phase, "phase_commands": (),
                                    "modifiers": tuple(mod for mod in state.modifiers
                                                       if mod.scope not in {"attack", "phase"})})


def outcome(state, target, amount):
    if not amount:
        return state, 0
    damage = AbilityDamage(target_id=target.id, amount=amount, rolls=(), ward_rolls=())
    effects = damage_events(target, damage) if target.models else (damage,)
    after = project(state, effects)
    remaining = after.get_unit(target.id)
    return after, (len(target.living_models) - len(remaining.living_models) if target.models else int(not remaining.health))


def forecast(state, attacker, target, *, retaliate=False):
    pending = state.pending
    if state.rules_revision >= 13 and pending and pending.attacker_id == attacker.id:
        profiles = advanced_v9.allocated_batches(state, pending).get(target.id, ())
    elif state.attack_counts and state.attack_counts.attacker_id == attacker.id:
        lock = state.attack_counts
        options = advanced_v9.attack_options(state, attacker, covering=lock.covering, attack_mode=lock.attack_mode,
                                              ability_source=lock.ability_source)
        profiles = tuple(advanced_v9.lock_options(options, lock).get(target.id, {}).values())
    elif state.rules_revision >= 13:
        profiles = tuple(attack_math.batches(state, attacker, target))
        selected = advanced_v9.default_weapon_choices({target.id: {(row.model_id, row.slot_id): row for row in profiles}})
        if selected:
            options = {target.id: {(row.model_id, row.slot_id): row for row in profiles}}
            profiles = tuple(advanced_v9.select_weapons(options, selected)[target.id].values())
    else:
        profiles = tuple(attack_math.batches(state, attacker, target))
    if not profiles:
        return {"legal_target": False, "expected_damage": 0., "expected_models_lost": 0.,
                "wipe_probability": 0., "expected_counter_damage": None}
    distribution = attack_math.attack_distribution(state, attacker, target, profiles)
    losses, counter = [], []
    for amount, probability in enumerate(distribution):
        if probability <= 0:
            continue
        after, removed = outcome(state, target, amount)
        losses.append(removed * probability)
        if retaliate:
            survivor = after.get_unit(target.id)
            if survivor.health and survivor.id not in state.acted_units and combat_v8.engaged(after, survivor):
                counter.append(probability * fsum(value * weight for value, weight in enumerate(
                    attack_math.attack_distribution(after, survivor, attacker))))
    return {"legal_target": True, "expected_damage": fsum(i * p for i, p in enumerate(distribution)),
            "expected_models_lost": fsum(losses),
            "wipe_probability": distribution[target.health] if len(distribution) > target.health else 0.,
            "expected_counter_damage": fsum(counter) if retaliate else None}


def command_state(state, unit, order):
    applied = Modifier(target_id=unit.id, stat="hit" if order == "all_out_attack" else "save", delta=1,
                       source=order, expires_after_turn=max(1, state.turn),
                       scope="attack" if order == "all_out_attack" else "phase")
    return state.model_copy(update={"modifiers": (*state.modifiers, applied)})


class MoveArgs(Data):
    unit_id: str
    destination: Point
    waypoints: tuple[Point, ...] = Field(default=(), max_length=8)
    formation: FormationIntent = "auto"
    pile_target: str | None = None


class ThreatArgs(Data):
    unit_ids: tuple[str, ...] = Field(default=(), max_length=16)
    proposal_id: str | None = None


class CombatArgs(Data):
    attacker_id: str
    target_id: str
    mode: str = Field(default="auto", pattern="^(auto|melee|ranged)$")
    all_out_attack: bool = False
    all_out_defence: bool = False
    proposal_id: str | None = None


class UnitArgs(Data):
    unit_id: str
    proposal_id: str | None = None


class RetreatArgs(Data):
    unit_id: str
    retreat_proposal_id: str | None = None


TOOLS = {"validate_and_repair_move": MoveArgs, "assess_threat_map": ThreatArgs,
         "simulate_combat": CombatArgs, "evaluate_charge_and_rally": UnitArgs,
         "compare_retreat_vs_hold": RetreatArgs}


class Tactics:
    def __init__(self, decision):
        if not isinstance(decision.state, BattleState) or decision.state.rules_revision < 8:
            raise ValueError("ToolAgent requires a v8 or later battle")
        self.decision = decision
        self.state = decision.state
        self.proposals = {}

    def proposal(self, key):
        item = self.proposals.get(key)
        if item is None or item.scope != scope(self.decision) or item.landing.board != self.state.board:
            raise ValueError("unknown or stale proposal_id")
        return item

    def view(self, key):
        return self.proposal(key).landing if key else self.state

    def execute(self, name, arguments):
        if name not in TOOLS:
            raise ValueError("unknown tactical tool")
        validated = TOOLS[name].model_validate_json(json.dumps(arguments, allow_nan=False)).model_dump()
        return getattr(self, name)(**validated)

    def validate_and_repair_move(self, **arguments):
        started = monotonic()
        result, proposal = preview(self.decision, **arguments)
        if self.state.rules_revision >= 12:
            from .terrain_transit import forecast as transit_forecast
            result["transit_hazards"] = transit_forecast(self.state, proposal.moved) if proposal else {
                "sources": (), "expected_mortal_damage_after_ward": None, "before_casualties": True,
                "analysis_complete": False}
        if proposal:
            self.proposals[result["proposal_id"]] = proposal
            uid = proposal.moved.unit_id
            landed = proposal.landing
            unit = landed.get_unit(uid)
            before = control(self.state)
            after = control(landed)
            geometry = attack_v8.AttackGeometry(landed)
            result["tactics"] = {
                "objectives_in_range": objective_reach(landed, unit),
                "oc_changes": {key: {"before": before[key], "after": value} for key, value in after.items()
                               if value != before[key]},
                "guarded_hero": attack_v8.guarded(landed, unit, geometry),
                **self._preview_threats(landed, unit, geometry, started + (.207 if len(unit.living_models) >= 7 else .078)),
            }
        return result

    def _preview_threats(self, state, unit, geometry, deadline):
        enemies = sorted((enemy for enemy in state.units if enemy.side != unit.side and enemy.on_field),
                         key=lambda enemy: ((enemy.position[0] - unit.position[0])**2
                                            + (enemy.position[1] - unit.position[1])**2, enemy.id))
        shooting = attack_state(state, "ranged")
        melee = attack_state(state, "melee")
        attacks = {"ranged": [], "melee": []}
        threats = []
        protection = {}
        complete = True
        budget = SearchBudget(deadline)
        token = current_budget.set(budget)
        try:
            for enemy in enemies:
                budget.check()
                if len(threats) < 3:
                    threat = {"unit_id": enemy.id, **self._charge_estimate(
                        state, enemy, geometry.distance(unit, enemy), after_move=True)}
                    threats.append(threat)
                    protection[enemy.id] = self._protection(shooting, enemy, unit, geometry)
                for mode, when in (("ranged", shooting), ("melee", melee)):
                    if self._has_attack(when, unit, enemy, geometry):
                        attacks[mode].append(enemy.id)
        except SearchExhausted:
            complete = False
        finally:
            current_budget.reset(token)
        return {"attack_targets": attacks, "enemy_charge_threats": threats, "incoming_protection": protection,
                "analysis_complete": complete and len(protection) == min(len(enemies), 3)}

    @staticmethod
    def _has_attack(state, attacker, target, geometry):
        return geometry.can_reach(attacker, target, state.phase == "combat", state.battleplan.combat_range) and bool(
            attack_v8.attack_profiles(state, attacker, target, geometry))

    @staticmethod
    def _protection(state, attacker, target, geometry=None):
        counts = dict.fromkeys(("obscuring", "cover", "guarded_hero", "guarded_range_block"), 0)
        total = 0
        for _, row in attack_v8.protection(state, attacker, target, False, geometry=geometry):
            total += 1
            for key, value in row.items():
                counts[key] += int(value)
        return {"total_attackers": total, **counts,
                "all_obscuring": total > 0 and counts["obscuring"] == total,
                "all_cover": total > 0 and counts["cover"] == total}

    @staticmethod
    def _charge_estimate(state, attacker, gap, after_move):
        dice = warscroll_v11.charge_dice(state, attacker)
        reroll = warscroll_v11.charge_reroll_available(state, attacker)
        floor = max(dice, ceil(gap - (attacker.move if after_move else 0.) - state.battleplan.charge_finish_range - EPSILON))
        return {"minimum_roll_lower_bound": floor, "success_probability_upper_bound": charge_probability(floor, dice, reroll),
                "within_7_estimate": floor <= 7, "within_9_estimate": floor <= 9}

    def assess_threat_map(self, unit_ids=(), proposal_id=None):
        state = self.view(proposal_id)
        units = [unit for unit in state.units if unit.on_field]
        focus = [state.get_unit(key) for key in unit_ids] if unit_ids else units
        geometry = attack_v8.AttackGeometry(state)
        shooting = attack_state(state, "ranged")
        summary = {}
        for unit in focus:
            if not unit.on_field:
                continue
            pairs = sorted(((geometry.distance(unit, enemy), enemy) for enemy in units if enemy.side != unit.side),
                           key=lambda row: (row[0], row[1].id))
            summary[unit.id] = {
                "objective_edge_inches": {point.id: objective_distance(state, point, unit)
                                          for point in season_v10.live_objectives(state)},
                "guarded_hero": attack_v8.guarded(state, unit, geometry),
                "enemies": [
                    {"unit_id": enemy.id, "edge_inches": gap,
                     "visible": geometry.sees(unit, enemy),
                     "protection_from_enemy_counts": self._protection(shooting, enemy, unit, geometry),
                     "can_shoot_now": self._has_attack(shooting, unit, enemy, geometry),
                     "enemy_can_shoot_now": self._has_attack(shooting, enemy, unit, geometry),
                     "enemy_charge": self._charge_estimate(state, enemy, gap, after_move=True)}
                    for gap, enemy in (pairs if unit_ids else pairs[:3])
                ],
            }
        return {"units": summary, "objectives": control(state), "pairs": "selected" if unit_ids else "nearest_three",
                "threat_assumption": "movement plus charge is a range estimate; paths and future activations are unverified"}

    def simulate_combat(self, attacker_id, target_id, mode="auto", all_out_attack=False, all_out_defence=False,
                        proposal_id=None):
        viewed = self.view(proposal_id)
        state = attack_state(viewed, mode)
        attacker, target = state.get_unit(attacker_id), state.get_unit(target_id)
        if not attacker.on_field or not target.on_field or attacker.side == target.side:
            raise ValueError("combat requires living opponents")
        melee = state.phase == "combat"
        base = forecast(state, attacker, target)
        same_phase = viewed.phase == state.phase
        eligible = {}
        for unit, order in ((attacker, "all_out_attack"), (target, "all_out_defence")):
            already = any(mod.source == order and mod.target_id == unit.id for mod in state.modifiers)
            ledger = state if same_phase else state.model_copy(update={"phase_commands": ()})
            eligible[order] = base["legal_target"] and not already and combat_v8.command_available(ledger, unit, order)
        variants = {}
        for unit, order in ((attacker, "all_out_attack"), (target, "all_out_defence")):
            variant = forecast(command_state(state, unit, order), attacker, target) if eligible[order] else None
            variants[order] = {"available": eligible[order], "cp": 1,
                               "damage_delta": variant["expected_damage"] - base["expected_damage"] if variant else None,
                               "models_lost_delta": variant["expected_models_lost"] - base["expected_models_lost"] if variant else None}
        effective = state
        for enabled, unit, order in ((all_out_attack, attacker, "all_out_attack"), (all_out_defence, target, "all_out_defence")):
            if enabled and eligible[order]:
                effective = command_state(effective, unit, order)
        return {**forecast(effective, attacker, target, retaliate=melee),
                "without_new_commands": base, "commands": variants,
                "availability": "phase ledger" if same_phase else "hypothetical future phase",
                "counter_assumption": "default casualty order; surviving defender can later activate without additional pile-in" if melee else None}

    def evaluate_charge_and_rally(self, unit_id, proposal_id=None):
        state = self.view(proposal_id)
        unit = state.get_unit(unit_id)
        if not unit.on_field:
            raise ValueError("choose a living unit")
        if proposal_id and self.proposal(proposal_id).moved.unit_id != unit_id:
            raise ValueError("proposal is for a different unit")
        musician = combat_v8.has_musician(unit)
        dice = 6 + int(musician)
        healable = sum(model.damage_taken for model in unit.living_models) if unit.models else unit.damage_taken
        dead = sorted((model for model in unit.models if not model.health and model.max_health <= dice),
                      key=lambda model: (model.max_health, model.model_id))
        cheapest = {0: 0}
        # Same profile and position search rules as real Rally. Group sizes are capped by the seven dice.
        deadline = monotonic() + .10
        complete = True
        for count in range(1, min(len(dead), dice) + 1):
            candidate_costs = {}
            for group in combinations(dead, count):
                if monotonic() >= deadline:
                    complete = False
                    break
                cost = sum(model.max_health for model in group)
                if cost > dice or cost >= candidate_costs.get(count, dice + 1):
                    continue
                ids = tuple(model.model_id for model in group)
                if len(return_slots(state, unit, count, ids)) == count:
                    candidate_costs[count] = cost
                    if cost == sum(model.max_health for model in dead[:count]):
                        break
            if count in candidate_costs:
                cheapest[count] = candidate_costs[count]
            if not complete or count not in cheapest:
                break

        def rally(dice_count):
            distribution = attack_math.binomial(dice_count, .5)
            return {"dice": dice_count, "points_distribution": distribution,
                    "expected_healing_if_prioritized": fsum(p * min(i, healable) for i, p in enumerate(distribution)),
                    "return_at_least": {n: (fsum(distribution[cheapest[n]:]) if n in cheapest else (0. if complete else None))
                                        for n in range(1, min(7, len(dead)) + 1)},
                    "expected_healing_after_max_returns": fsum(
                        p * min(healable, points - cheapest[max(n for n, cost in cheapest.items() if cost <= points)])
                        for points, p in enumerate(distribution))}

        poses = occupied_models(unit)
        enemies = {other.id: self._charge_estimate(state, unit,
                   min(separation(a,b) for a in poses for b in occupied_models(other)), after_move=False)
                   for other in state.units if other.side != unit.side and other.on_field}
        roll = sum(self.state.charge.rolls) if self.state.charge and self.state.charge.unit_id == unit_id else None
        route = None
        if proposal_id and isinstance(self.proposal(proposal_id).command, FinishCharge):
            route = self._charge_route(self.proposal(proposal_id))
        dice = warscroll_v11.charge_dice(state, unit)
        pending = self.state.charge
        reroll = pending.reroll_pending if pending and pending.unit_id == unit_id else warscroll_v11.charge_reroll_available(state, unit)
        return {"roll_probabilities": {n: charge_probability(n, dice, reroll) for n in range(dice, 6 * dice + 1)},
                **({"charge_dice": dice, "can_reroll": reroll} if warscroll_v11.enabled(state) else {}), "range_only": enemies,
                "rolled": roll, "verified_route": route,
                "rally": {"legal_now": combat_v8.rally_eligible(state, unit), "healable": healable,
                          "dead_models": len(unit.models) - len(unit.living_models), "musician": musician,
                          "allocation_search_complete": complete, "six": rally(6), "seven": rally(7) if musician else None}}

    def _charge_route(self, proposal):
        from .battle import charge_move
        token = current_budget.set(SearchBudget(monotonic() + .12))
        command = proposal.command
        witnessed = int(proposal.allowance)
        complete = True
        try:
            dice = len(self.state.charge.rolls)
            for roll in range(dice, witnessed):
                rolls = (roll,) if dice == 1 else (min(6, roll - 1), max(1, roll - 6))
                state = self.state.model_copy(update={"charge": self.state.charge.model_copy(update={"rolls": rolls})})
                try:
                    charge_move(state, command.destination, command.waypoints,
                                formation=command.formation, model_paths=command.model_paths)
                except ValueError:
                    continue
                witnessed = roll
                break
        except SearchExhausted:
            complete = False
        finally:
            current_budget.reset(token)
        return {"required_roll": witnessed if complete else None, "witnessed_roll": witnessed,
                "probability_for_witnessed_route": charge_probability(witnessed, len(self.state.charge.rolls),
                                                                     self.state.charge.reroll_pending)}

    def compare_retreat_vs_hold(self, unit_id, retreat_proposal_id=None):
        unit = self.state.get_unit(unit_id)
        if not unit.on_field:
            raise ValueError("choose a living unit")
        pending = self.state.maneuver
        rolled = pending.roll if pending and pending.unit_id == unit_id and pending.maneuver == "retreat" else None
        landed = self.state
        if retreat_proposal_id:
            proposed = self.proposal(retreat_proposal_id)
            if proposed.moved.unit_id != unit_id or proposed.moved.movement_kind != "retreat":
                raise ValueError("proposal is not a retreat for this unit")
            landed = proposed.landing
        landed_unit = landed.get_unit(unit_id)
        distribution = (attack_math.damage_distribution(rolled if rolled is not None else "D3", unit.ward))
        outcomes = [(p, *outcome(landed, landed_unit, min(n, unit.health))) for n,p in enumerate(distribution) if p]
        combat = attack_state(self.state, "melee")
        contacts = combat_v8.engaged(combat, unit)
        return {"hold": {"engaged": [enemy.id for enemy in contacts], "objectives": control(self.state),
                         "trades": {enemy.id: {"outgoing": forecast(combat, unit, enemy)["expected_damage"],
                                              "incoming": forecast(combat, enemy, unit)["expected_damage"]}
                                    for enemy in contacts}},
                "retreat": {"legal_to_start_now": combat_v8.maneuver_allowed(self.state, unit, "retreat"),
                            "roll": rolled, "expected_mortal_before_ward": rolled if rolled is not None else 2.,
                            "expected_damage_after_ward": fsum(min(n, unit.health)*p for n,p in enumerate(distribution)),
                            "expected_models_lost": fsum(p*n for p,_,n in outcomes),
                            "objectives_before_damage": control(landed) if retreat_proposal_id else None,
                            "objective_ownership_probabilities": {
                                key: {side: fsum(p for p, final, _ in outcomes if control(final)[key]["owner"] == side)
                                      for side in ("red", "blue", None)}
                                for key in control(landed)} if retreat_proposal_id else None,
                            "shoot_and_charge_locked": True}}
