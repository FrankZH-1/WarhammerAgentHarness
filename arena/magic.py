from math import cos, hypot, pi, sin
import re
from typing import TYPE_CHECKING

from .formation import BasePose, footprint, terrain_elevation, validate_clearance, validate_coherency
from .geometry import EPSILON, board_polygons, edge_distance
from .model import (
    AbilityDamage, AbilitySpec, AbilityWindowClosed, Banish, BattleModel, BattleState, COHERENCY_DOUBLE_NEIGHBOURS,
    CloseAbilityWindow, DamageEffect, ModelDiceDamageEffect, PrayerModifiersEffect, RuleModifiersApplied,
    InvokeAbility, MagicResolved,
    MagicRolled, MagicUse, ManifestationPlaced, ManifestationRemoved, ModelPosition, ModelWeapon, ModelsReturned,
    Modifier, ModifierApplied, Payload, PendingMagic, Point, Primitive, ReserveSpec, ResolveMagicJudge, ReturnEffect,
    Ritual, Side, StatEffect, StrikeApplied, StrikeEffect, SummonEffect, Unbind, Unit,
)
from .obscuring import blocks_visibility
from .terrain_geometry import effective_board as _effective_board
from .squadplay import allocate_damage, combat_enemies, engaged_units, occupied_models, separation, visible

if TYPE_CHECKING:
    from .engine import Engine


def power(unit: Unit, role: str) -> int:
    return next((int(match[1]) for word in unit.keywords
                 if (match := re.fullmatch(rf"{role} \(([1-9][0-9]*)\)", word.upper()))), 0)


def used(state: BattleState, unit: Unit, *actions: str) -> int:
    return sum(item.unit_id == unit.id and item.action in actions for item in state.magic_uses)


def remaining_magic_uses(state: BattleState, caster: Unit) -> int:
    from .aqshy import dizzy

    capacity = max(power(caster, "WIZARD"), dizzy(state, caster)) + power(caster, "PRIEST")
    return capacity - used(state, caster, "cast", "chant", "banish")


def available_specs(state):
    if state.rules_revision >= 12:
        from .primitives_v12 import approved, magic_spec
        specs = tuple(spec for row in approved(state) if (spec := magic_spec(row, state.rules_revision)) is not None)
        return (*specs, *(spec.model_copy(update={"owner_id": unit.id}) for unit in state.units if unit.replacement_of
                          for spec in specs if spec.owner_id == unit.replacement_of))
    from .warscroll_v11 import magic_specs
    return (*state.ability_pack.entries, *magic_specs(state)) if state.ability_pack else ()


def spec_for(state: BattleState, caster: Unit, ability_id: str) -> AbilitySpec:
    spec = next((spec for spec in available_specs(state) if spec.id == ability_id and spec.side == caster.side
                 and (state.rules_revision < 12 or spec.owner_id is None or spec.owner_id == caster.id)), None)
    if spec is None or (spec.owner_id and spec.owner_id != caster.id):
        raise ValueError("ability has no approved specification for this caster")
    return spec


def eligible_targets(state: BattleState, spec: AbilitySpec, caster: Unit, *, resolving: bool = False) -> tuple[Unit, ...]:
    if spec.target == "self":
        return (caster,)
    friendly = spec.target == "friendly"
    used_targets = {use.target_id for use in state.magic_uses
                    if use.ability_id == spec.id and state.get_unit(use.unit_id).side == caster.side} if spec.exclude_used_targets else set()
    if resolving and state.magic:
        used_targets.discard(state.magic.target_id)
    candidates = []
    from .warscroll_v11 import enabled, special_target
    if state.rules_revision >= 12:
        from .primitives_v12 import magic_filter
        if selector := magic_filter(state, spec):
            if state.rules_revision < 13:
                return tuple(unit for unit in state.units if selector.matches(state, caster, unit))
            selected = tuple(unit for unit in state.units
                             if unit.id not in used_targets and selector.matches(state, caster, unit))
            if selected and spec.target == "nearest_enemy":
                from .attack_v8 import targeting_rows
                sources = targeting_rows(state, caster)
                distances = {unit.id: min(separation(left, right) for left in sources
                             for right in targeting_rows(state, unit)) for unit in selected}
                nearest = min(distances.values())
                return tuple(unit for unit in selected if distances[unit.id] <= nearest + EPSILON)
            return selected
    from .aqshy_official import enabled as official_aqshy
    from .attack_v8 import targeting_rows
    official = official_aqshy(state)
    sources = targeting_rows(state, caster) if official else occupied_models(caster)
    obstacles = board_polygons(state.board)
    for candidate in state.units:
        if not candidate.on_field or candidate.summons or candidate.id in used_targets or (candidate.side == caster.side) != friendly:
            continue
        rows = targeting_rows(state, candidate) if official else occupied_models(candidate)
        if spec.visible and blocks_visibility(state, caster, candidate, sources, rows):
            continue
        if any(separation(left, right) <= spec.range + EPSILON
               and (not spec.visible or visible(left, right, obstacles))
               for left in sources for right in rows):
            if state.rules_revision >= 12 or not enabled(state) or special_target(spec, candidate, sources):
                candidates.append(candidate)
    if candidates and spec.target == "nearest_enemy":
        distance = min(edge_distance(caster, candidate) for candidate in candidates)
        candidates = [candidate for candidate in candidates if edge_distance(caster, candidate) <= distance + EPSILON]
    return tuple(candidates)


def validate_actor(state: BattleState, caster: Unit, spec: AbilitySpec, *, intervention=False) -> None:
    if not caster.on_field or caster.summons or caster.side != state.active_side and spec.kind != "end_turn" and not intervention:
        raise ValueError("ability needs an eligible living caster")
    if intervention:
        from .combat_v8 import command_available
        if (state.rules_revision < 9 or state.phase != "hero" or not state.opponent_window or
                caster.side == state.active_side or spec.kind not in {"spell", "prayer"} or
                not command_available(state, caster, "magical_intervention")):
            raise ValueError("Magical Intervention is unavailable")
    elif state.rules_revision >= 9 and state.opponent_window and spec.kind != "end_turn":
        raise ValueError("opponent hero phase requires Magical Intervention")
    if spec.caster_keyword and spec.caster_keyword not in {keyword.upper() for keyword in caster.keywords}:
        raise ValueError("caster lacks the required faction keyword")
    if spec.kind == "end_turn":
        if (state.phase != ("end_turn" if state.rules_revision >= 9 else "score") or (caster.side != state.active_side and not spec.any_turn)
                or caster.side in state.closed_ability_windows):
            raise ValueError("this ability uses the caster's end-turn window")
        if isinstance(spec.effect, ReturnEffect) and not any(not model.health for model in caster.models):
            raise ValueError("no models are available to return")
    elif state.phase != "hero":
        raise ValueError("casting and chanting require the hero window")
    elif state.rules_revision >= 13:
        if spec.kind == "spell":
            if caster.id in state.miscast_units or used(state, caster, "cast") >= power(caster, "WIZARD"):
                raise ValueError("no casting uses remain for that wizard")
        elif used(state, caster, "chant") >= power(caster, "PRIEST"):
            raise ValueError("no chanting uses remain for that priest")
        if remaining_magic_uses(state, caster) < 1:
            raise ValueError("no magic uses remain for that caster")
    elif spec.kind == "spell":
        if caster.id in state.miscast_units or used(state, caster, "cast", "banish") >= power(caster, "WIZARD"):
            raise ValueError("no casting uses remain for that wizard")
    elif used(state, caster, "chant", "banish") >= power(caster, "PRIEST"):
        raise ValueError("no chanting uses remain for that priest")
    if state.rules_revision >= 11 and spec.kind in {"spell", "prayer"} and any(
        item.unit_id == caster.id and item.ability_id == spec.id and item.action in {"cast", "chant"} for item in state.magic_uses
    ):
        raise ValueError("unit already used this magic ability this phase")
    if spec.once_per_turn and any(item.ability_id == spec.id and state.get_unit(item.unit_id).side == caster.side
                                  for item in state.magic_uses if item.action in {"cast", "chant", "end_turn"}):
        raise ValueError("ability was already used by this side this turn")


def counter_options(state: BattleState, caster: Unit) -> tuple[Unit, ...]:
    from .aqshy import dizzy
    return tuple(wizard for wizard in state.units if wizard.side != caster.side and wizard.on_field and not wizard.summons
                 and used(state, wizard, "counter") < max(power(wizard, "WIZARD"), dizzy(state, wizard))
                 and edge_distance(wizard, caster) <= 30 + EPSILON)


def reserve_for(state: BattleState, reserve_id: str) -> ReserveSpec:
    pack = state.ability_pack
    reserve = next((reserve for reserve in pack.reserves if reserve.id == reserve_id), None) if pack else None
    if reserve is None:
        raise ValueError("unknown manifestation reserve")
    return reserve


def summoned_unit(state: BattleState, caster: Unit, reserve_id: str, destination: Point) -> Unit:
    reserve = reserve_for(state, reserve_id)
    if reserve.side != caster.side or reserve_id in state.exhausted_reserves or any(
        unit.summons == reserve_id for unit in state.units
    ):
        raise ValueError("manifestation is unavailable this turn")
    unit_id = f"reserve:{reserve.id}"
    base = footprint(reserve.base, BasePose(position=destination))
    elevation = terrain_elevation(_effective_board(state), base)
    placed = (unit_id, destination, elevation, base)
    occupied = {record[0]: record[3] for unit in state.units for record in occupied_models(unit)}
    validate_clearance(_effective_board(state), base, occupied)
    if min(separation(placed, record) for record in occupied_models(caster)) > reserve.placement_range + EPSILON:
        raise ValueError("manifestation is outside placement range")
    if any(separation(placed, other) <= reserve.min_enemy_gap + EPSILON
           for unit in state.units if unit.side != caster.side for other in occupied_models(unit)):
        raise ValueError("manifestation is too close to an enemy")
    weapons = (ModelWeapon(name="Reserve weapon", mode="melee", weapon=reserve.melee),) if reserve.melee else ()
    model = BattleModel(model_id=f"{unit_id}/1", position=destination, elevation=elevation, base=reserve.base,
                        max_health=reserve.max_health, weapons=weapons)
    return Unit(id=unit_id, name=reserve.name, position=destination, radius=reserve.base.semiaxes[0],
                elevation=elevation, side=caster.side, move=reserve.move if state.rules_revision >= 13 else 0,
                keywords=reserve.keywords if state.rules_revision >= 13 else (), max_health=reserve.max_health, save=reserve.save,
                weapon=None, control=0, summons=reserve.id, models=(model,))


def validate_banish(state: BattleState, caster: Unit, target: Unit) -> int:
    from .aqshy import dizzy
    if state.rules_revision >= 13:
        capacity = remaining_magic_uses(state, caster)
    else:
        capacity = max(max(power(caster, "WIZARD"), dizzy(state, caster)) - used(state, caster, "cast", "banish"),
                       power(caster, "PRIEST") - used(state, caster, "chant", "banish"))
    if state.phase != "hero" or caster.side != state.active_side or not caster.on_field or capacity < 1:
        raise ValueError("no banishment use is available")
    if target.side == caster.side or not target.summons or not target.on_field or edge_distance(caster, target) > 30 + EPSILON:
        raise ValueError("banishment needs an enemy manifestation within 30 inches")
    if any(use.action == "banish" and use.ability_id == target.summons for use in state.magic_uses):
        raise ValueError("this manifestation was already selected for banishment this turn")
    return reserve_for(state, target.summons).banish_value


def ability_actions(state: BattleState, side: Side, *, intervention=False):
    if state.magic:
        if state.magic.step == "counter":
            caster = state.get_unit(state.magic.caster_id)
            for wizard in counter_options(state, caster):
                yield f"{wizard.name or wizard.id} attempts to unbind ({state.magic.total})", Unbind, {"wizard_id": wizard.id}
            yield "Pass unbind", Unbind, {}
        return
    if state.ability_pack is None or state.phase not in {"hero", "score", "end_turn"}:
        return
    specs = available_specs(state)
    for caster in state.units:
        if caster.side != side or not caster.on_field:
            continue
        for spec in specs:
            if spec.side != caster.side or (spec.owner_id is not None and spec.owner_id != caster.id):
                continue
            try:
                validate_actor(state, caster, spec, intervention=intervention)
            except ValueError:
                continue
            for target in eligible_targets(state, spec, caster):
                fields = {"caster_id": caster.id, "ability_id": spec.id, "target_id": target.id, "intervention": intervention}
                label = f"{caster.name or caster.id} uses {spec.name} on {target.name or target.id}"
                if isinstance(spec.effect, SummonEffect):
                    for direction in range(8):
                        angle = direction * pi / 4
                        point = (caster.position[0] + 4 * cos(angle), caster.position[1] + 4 * sin(angle))
                        try:
                            summoned_unit(state, caster, spec.effect.reserve_id, point)
                        except ValueError:
                            continue
                        yield f"{label} at ({point[0]:.1f}, {point[1]:.1f})", InvokeAbility, {**fields, "destination": point}
                        break
                else:
                    yield label, InvokeAbility, fields
                    if spec.kind == "prayer" and state.rules_revision < 11:
                        yield f"{label} and bank ritual points", InvokeAbility, {**fields, "spend": False}
        if state.phase == "hero" and not intervention:
            for target in state.units:
                if not target.summons:
                    continue
                try:
                    validate_banish(state, caster, target)
                except ValueError:
                    continue
                yield f"{caster.name or caster.id} banishes {target.name}", Banish, {"caster_id": caster.id, "target_id": target.id}


def end_window_side(state: BattleState) -> Side | None:
    if state.rules_revision >= 9:
        from .advanced_v9 import window_side
        return window_side(state) if state.phase == "end_turn" else None
    if state.phase != "score" or not state.ability_pack:
        return None
    other = "blue" if state.active_side == "red" else "red"
    return next((side for side in (state.active_side, other) if side not in state.closed_ability_windows
                 and next(ability_actions(state, side), None) is not None), None)


def roll_amount(engine: "Engine", amount) -> tuple[int, tuple[int, ...]]:
    if isinstance(amount, int):
        return amount, ()
    value = engine.roll_die(int(amount[1:]))
    return value, (value,)


def ability_damage(engine: "Engine", target: Unit, amount: int, rolls=(), *, source=None, ability_id="") -> tuple[Payload, ...]:
    if engine.state.rules_revision >= 12:
        from .damage_v12 import PendingDamage
        from .model import AttackPool
        from .rules_v13 import mortal_components
        components = mortal_components(engine.state, source or target, ability_id, amount)
        return (PendingDamage((AttackPool(target_id=target.id, amount=amount, mortal_rolls=rolls,
                                          components=components),)),)
    wards = engine.roll_d6(amount) if target.ward is not None else ()
    blocked = sum(roll >= target.ward for roll in wards) if target.ward is not None else 0
    applied = min(target.health, amount - blocked)
    injuries, removed = allocate_damage(target, applied) if target.models else ((), ())
    effects = (AbilityDamage(target_id=target.id, amount=applied, rolls=rolls, ward_rolls=wards,
                             model_damage=injuries, removed_model_ids=removed),)
    if target.summons and target.health == applied:
        return (*effects, ManifestationRemoved(unit_id=target.id, reserve_id=target.summons, cause="destroyed"))
    return effects


def return_slots(state: BattleState, unit: Unit, limit: int, model_ids: tuple[str, ...] = ()) -> tuple[ModelPosition, ...]:
    occupied = {record[0]: record[3] for current in state.units for record in occupied_models(current)}
    squad = {record[0]: record[3] for record in occupied_models(unit)}
    anchors = tuple(model for model in unit.living_models if model.model_id not in state.returned_this_phase)
    positions = []
    candidates_by_id = {model.model_id: model for model in unit.models if not model.health}
    candidates_to_return = tuple(candidates_by_id[key] for key in model_ids) if model_ids else candidates_by_id.values()
    if state.rules_revision >= 8:
        existing = {enemy.id for enemy in engaged_units(state, unit, state.battleplan.combat_range)}
        forbidden = tuple(model for enemy in combat_enemies(state, unit) if enemy.id not in existing
                          for model in occupied_models(enemy))
        walls = board_polygons(state.board)
    for model in candidates_to_return:
        if len(positions) >= limit:
            break
        candidates = [model.position]
        for alive in anchors:
            gap = model.base.semiaxes[0] + alive.base.semiaxes[0] + .20
            candidates.extend((alive.position[0] + gap * cos(angle * pi / 4), alive.position[1] + gap * sin(angle * pi / 4))
                              for angle in range(8))
        for point in candidates:
            shape = footprint(model.base, BasePose(position=point, angle_degrees=model.angle_degrees))
            required = 2 if len(squad) + 1 >= COHERENCY_DOUBLE_NEIGHBOURS else 1
            if sum(shape.distance(squad[anchor.model_id]) <= unit.coherency_distance + EPSILON
                   for anchor in anchors) < required:
                continue
            try:
                elevation = terrain_elevation(_effective_board(state), shape)
                if state.rules_revision >= 8 and any(shape.distance(other[3]) < state.battleplan.combat_range - EPSILON
                        and visible((model.model_id, point, elevation, shape), other, walls) for other in forbidden):
                    continue
                validate_clearance(_effective_board(state), shape, occupied)
                validate_coherency({**squad, model.model_id: shape}, unit.coherency_distance)
            except ValueError:
                continue
            positions.append(ModelPosition(model_id=model.model_id, position=point, elevation=elevation,
                                           angle_degrees=model.angle_degrees))
            occupied[model.model_id] = squad[model.model_id] = shape
            break
    return tuple(positions)


def finish_effect(engine: "Engine", state: BattleState, spec: AbilitySpec, pending: PendingMagic,
                  effect: Primitive, *, option: int = 0, reason: str = "", judge_model: str | None = None) -> tuple[Payload, ...]:
    caster, target = state.get_unit(pending.caster_id), state.get_unit(pending.target_id)
    if target not in eligible_targets(state, spec, caster, resolving=True):
        raise ValueError("ability target is no longer eligible")
    result = MagicResolved(ability_id=spec.id, caster_id=caster.id, target_id=target.id, applied=True,
                           reason=reason, option=option, judge_model=judge_model)
    if state.rules_revision >= 11:
        from .warscroll_v11 import effect_events
        if (events := effect_events(engine, state, spec, pending, effect, result)) is not None:
            return events
    match effect:
        case PrayerModifiersEffect():
            from .primitives_v12 import magic_filter, modifier

            targets = (target,)
            if effect.group:
                selector = magic_filter(state, spec, enhanced=True)
                if selector is None:
                    raise ValueError("enhanced group prayer has no reviewed target filter")
                targets = tuple(unit for unit in state.units if selector.matches(state, caster, unit))
            mods = tuple(modifier(unit.id, spec.id, caster.side, "next_turn", change)
                         for unit in targets for change in effect.modifiers)
            return result, RuleModifiersApplied(modifiers=mods)
        case ModelDiceDamageEffect():
            from .rules_v13 import mortal_components, resolve_wards

            # A single legacy figure or a single terrain feature counts as one model.
            rolls = engine.roll_d6(len(target.living_models) if target.models and not target.faction_terrain else 1)
            amount = sum(die >= effect.success for die in rolls)
            if not amount:
                components = mortal_components(state, caster, spec.id, 0)
                return result, AbilityDamage(target_id=target.id, amount=0, rolls=rolls,
                                             ward_resolutions=resolve_wards(engine, state, target, components))
            return result, *ability_damage(engine, target, amount, rolls, source=caster, ability_id=spec.id)
        case DamageEffect():
            amount, rolls = roll_amount(engine, effect.amount)
            return result, *ability_damage(engine, target, amount, rolls, source=caster, ability_id=spec.id)
        case StatEffect():
            if state.rules_revision >= 12 and spec.until_caster_next_turn and effect.stat in {"hit", "wound"}:
                from .primitives_v12 import modifier
                from .model import AttackRollDelta
                return result, RuleModifiersApplied(modifiers=(modifier(target.id, spec.id, caster.side, "next_turn",
                    AttackRollDelta(direction="outgoing", stat=effect.stat, delta=effect.delta)),))
            return result, ModifierApplied(modifier=Modifier(target_id=target.id, stat=effect.stat, delta=effect.delta,
                                                              source=spec.id, expires_after_turn=max(1, state.turn),
                                                              **({"scope": "next_turn", "expires_on_side": caster.side}
                                                                 if spec.until_caster_next_turn else {})))
        case StrikeEffect():
            return result, StrikeApplied(unit_id=target.id, order=effect.order, source=spec.id)
        case ReturnEffect():
            amount, rolls = roll_amount(engine, effect.amount)
            return result, ModelsReturned(unit_id=target.id, models=return_slots(state, target, amount), rolls=rolls)
        case SummonEffect():
            if pending.destination is None:
                raise ValueError("summon destination is required")
            return result, ManifestationPlaced(unit=summoned_unit(state, caster, effect.reserve_id, pending.destination))


def after_resolution(engine: "Engine", state: BattleState, spec: AbilitySpec, ticket: PendingMagic,
                     roll: MagicRolled, *, effect: Primitive | None = None) -> tuple[Payload, ...]:
    if spec.judge_choices:
        return (roll.model_copy(update={"pending": ticket.model_copy(update={"step": "judge"})}),)
    return roll, *finish_effect(engine, state, spec, ticket, effect or spec.effect)


def resolve_magic(engine: "Engine", state: BattleState, command) -> tuple[Payload, ...]:
    if isinstance(command, InvokeAbility) and command.intervention:
        from .combat_v8 import spend_command
        caster = state.get_unit(command.caster_id)
        effects = _resolve_magic(engine, state, command)
        return (spend_command(state, caster, "magical_intervention"), *effects)
    return _resolve_magic(engine, state, command)


def _resolve_magic(engine: "Engine", state: BattleState, command) -> tuple[Payload, ...]:
    match command:
        case CloseAbilityWindow() if state.magic is None and end_window_side(state) == command.side:
            return (AbilityWindowClosed(side=command.side),)
        case InvokeAbility() if state.magic is None:
            caster = state.get_unit(command.caster_id)
            if caster.side != command.side:
                raise ValueError("cannot invoke using an opponent's caster")
            spec = spec_for(state, caster, command.ability_id)
            validate_actor(state, caster, spec, intervention=command.intervention)
            if spec.kind == "end_turn" and end_window_side(state) != command.side:
                raise ValueError("that side's end-turn ability window is closed")
            target = state.get_unit(command.target_id)
            if target not in eligible_targets(state, spec, caster):
                raise ValueError("invalid ability target")
            if isinstance(spec.effect, SummonEffect):
                if command.destination is None:
                    raise ValueError("summon destination is required")
                summoned_unit(state, caster, spec.effect.reserve_id, command.destination)
            elif command.destination is not None:
                raise ValueError("only summon abilities take a location")
            if not command.spend and (spec.kind != "prayer" or state.rules_revision >= 11):
                raise ValueError("v11 prayers choose ritual spending after rolling" if state.rules_revision >= 11
                                 else "only prayers can bank ritual points")
            ticket = PendingMagic(caster_id=caster.id, ability_id=spec.id, target_id=target.id, total=0,
                                  destination=command.destination, step="counter")
            action = {"spell": "cast", "prayer": "chant", "end_turn": "end_turn"}[spec.kind]
            use = MagicUse(unit_id=caster.id, action=action, ability_id=spec.id, target_id=target.id)
            if spec.kind == "end_turn":
                return after_resolution(engine, state, spec, ticket, MagicRolled(use=use, outcome="activated"))
            if state.rules_revision >= 11:
                from .warscroll_v11 import start_chant, start_shard_cast
                if spec.kind == "prayer":
                    return start_chant(engine, state, caster, ticket, use, command.intervention)
                if caster.id in state.shards_armed:
                    return start_shard_cast(engine, state, spec, caster, ticket, use)
            if spec.kind == "spell":
                rolls = engine.roll_d6(2)
                total = sum(rolls) - int(command.intervention)
                if rolls == (1, 1):
                    damage, damage_rolls = roll_amount(engine, "D3")
                    return (MagicRolled(use=use, dice=rolls, total=sum(rolls) if state.rules_revision >= 13 else total,
                                        outcome="miscast", miscast_unit=caster.id),
                            *ability_damage(engine, caster, damage, damage_rolls, ability_id="miscast"))
                if state.rules_revision >= 13 and isinstance(spec.effect, SummonEffect):
                    from .primitives_v12 import magic_roll_delta
                    total += magic_roll_delta(state, caster, "summon_cast")
                from .aqshy import magic_bonus
                total += magic_bonus(state, caster)
                if total < spec.threshold:
                    return (MagicRolled(use=use, dice=rolls, total=total, outcome="cast_failed"),)
                ticket = ticket.model_copy(update={"total": total})
                event = MagicRolled(use=use, dice=rolls, total=total, outcome="cast_ready")
                if counter_options(state, caster):
                    return (event.model_copy(update={"pending": ticket}),)
                return after_resolution(engine, state, spec, ticket, event)
            roll, = engine.roll_d6(1)
            previous = next((row.points for row in state.rituals if row.unit_id == caster.id), 0)
            if roll == 1:
                loss = engine.roll_die(3)
                return (MagicRolled(use=use, dice=(roll, loss), total=roll, outcome="ritual_lost",
                                    ritual=Ritual(unit_id=caster.id, points=max(0, previous - loss))),)
            total = previous + roll - int(command.intervention)
            spending = total >= spec.threshold and command.spend
            event = MagicRolled(use=use, dice=(roll,), total=total, outcome="prayer_ready" if spending else "ritual_banked",
                                ritual=Ritual(unit_id=caster.id, points=0 if spending else total))
            if spending:
                effect = spec.enhanced_effect if spec.enhanced_at is not None and total >= spec.enhanced_at else spec.effect
                return after_resolution(engine, state, spec, ticket.model_copy(update={"total": total}), event, effect=effect)
            return (event,)
        case Unbind() if state.magic and state.magic.step == "counter":
            ticket = state.magic
            caster = state.get_unit(ticket.caster_id)
            spec = spec_for(state, caster, ticket.ability_id)
            if command.wizard_id is None:
                return after_resolution(engine, state, spec, ticket, MagicRolled(outcome="counter_passed"))
            wizard = state.get_unit(command.wizard_id)
            if wizard not in counter_options(state, caster) or wizard.side != command.side:
                raise ValueError("wizard is outside the unbind window or has no remaining uses")
            rolls = engine.roll_d6(2)
            blocked = sum(rolls) > ticket.total
            event = MagicRolled(use=MagicUse(unit_id=wizard.id, action="counter", ability_id=spec.id),
                                dice=rolls, total=sum(rolls), outcome="unbound" if blocked else "counter_failed")
            if blocked:
                return event, MagicResolved(ability_id=spec.id, caster_id=caster.id, target_id=ticket.target_id, applied=False)
            return after_resolution(engine, state, spec, ticket, event)
        case Banish() if state.magic is None:
            caster, target = state.get_unit(command.caster_id), state.get_unit(command.target_id)
            if caster.side != command.side or state.opponent_window:
                raise ValueError("Banish is only available in your own hero window")
            threshold = validate_banish(state, caster, target)
            rolls = engine.roll_d6(2)
            if state.rules_revision >= 13:
                from .primitives_v12 import magic_roll_delta
                from .rules_v13 import is_manifestation

                additional = sum(unit.side == target.side and unit.on_field and is_manifestation(unit)
                                 for unit in state.units if unit.id != target.id)
                total = sum(rolls) + additional + magic_roll_delta(state, caster, "banish")
            else:
                total = sum(rolls) + sum(bool(unit.summons and unit.health and unit.side == target.side) for unit in state.units) - 1
            event = MagicRolled(use=MagicUse(unit_id=caster.id, action="banish", ability_id=target.summons),
                                dice=rolls, total=total, outcome="banished" if total >= threshold else "banish_failed")
            if total >= threshold:
                return event, ManifestationRemoved(unit_id=target.id, reserve_id=target.summons, cause="banished")
            return (event,)
        case ResolveMagicJudge() if state.magic and state.magic.step == "judge":
            ticket = state.magic
            caster = state.get_unit(ticket.caster_id)
            spec = spec_for(state, caster, ticket.ability_id)
            if command.option == 0:
                return (MagicResolved(ability_id=spec.id, caster_id=caster.id, target_id=ticket.target_id,
                                      applied=False, reason=command.reason, judge_model=command.judge_model),)
            if command.option > len(spec.judge_choices):
                raise ValueError("Judge chose an option outside the reviewed list")
            return finish_effect(engine, state, spec, ticket, spec.judge_choices[command.option - 1],
                                 option=command.option, reason=command.reason, judge_model=command.judge_model)
        case _:
            raise ValueError("command is not available in this ability window")
