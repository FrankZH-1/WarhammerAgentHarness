"""Resolve one ability's damage pools before advancing to the next ability."""
from dataclasses import dataclass

from . import advanced_v9, aqshy, combat_v8
from .model import (
    AllocateDamage, AttackPool, DamageGroup, DamagePlan, DamagePlanOpened, DamagePoolsReady,
    DamagePoolV12, DamagePoolClosed, DamagePoolSelected, DamageWindowOpened, FightFinished,
    AbilityDamage, AttackResolved, CoherencyLosses, FinishCharge, FinishManeuver, FinishPowerThrough,
    Moved, PainWindowOpened, PileIn, SelectDamagePool, Side, TransitHazardRolled,
)


@dataclass(frozen=True)
class PendingDamage:
    """Unallocated damage from one ability. Internal, never serialized as an event.

    Movement providers supply additional groups in resolution order, after the
    moving ability's own groups. Ward rolls belong to the selected pool.
    """
    pools: tuple[AttackPool, ...]
    source: str = ""
    transit_terrain_ids: tuple[str, ...] = ()
    effect_owner: Side | None = None


def prepare(engine, state, command, effects):
    """Separate ability results from damage, preserving ordered ability groups."""
    events, groups = [], []
    continuation, unit_id = "resume", None
    if isinstance(command, (FinishCharge, PileIn, FinishPowerThrough)):
        continuation, unit_id = (
            ("charge", state.charge.unit_id) if isinstance(command, FinishCharge) else
            ("pile_in", state.fight.unit_id) if isinstance(command, PileIn) else
            ("power_through", state.power_through.unit_id)
        )
    for effect in effects:
        if isinstance(effect, DamagePoolsReady):
            if state.pending:
                continuation = "eruption" if state.pending.ability_source == "eruption_of_fury" else "attack"
                unit_id = state.pending.attacker_id
            groups.append(PendingDamage(effect.pools, "attack" if state.pending else "power_through"))
        elif isinstance(effect, PendingDamage):
            groups.append(effect)
        else:
            events.append(effect)
    if engine.movement_damage:
        for event in events:
            if isinstance(event, Moved):
                groups.extend(engine.movement_damage(engine, state, event))
    if not groups:
        return effects

    source = (getattr(command, "ability_id", None) or (state.magic.ability_id if state.magic else None)
              or (state.maneuver.maneuver if isinstance(command, FinishManeuver) else command.kind))
    index = 0
    ordered = []
    for group in groups:
        rows = []
        for offset, pool in enumerate(group.pools):
            index += 1
            rows.append(DamagePoolV12(pool_id=f"{state.version + 1}:{index}", pool=pool,
                                      owner=state.get_unit(pool.target_id).side, source=group.source or source,
                                      transit_terrain_id=group.transit_terrain_ids[offset] if group.transit_terrain_ids else None))
        ordered.append(DamageGroup(pools=tuple(rows), effect_owner=group.effect_owner))
    return (*events, DamagePlanOpened(plan=DamagePlan(groups=tuple(ordered), continuation=continuation, unit_id=unit_id)))


def owner(state):
    group = state.damage_plan.groups[0]
    if group.effect_owner and len(group.pools) > 1:
        return group.effect_owner
    active = state.twist_resume or state.active_side
    return active if any(row.owner == active for row in group.pools) else group.pools[0].owner


def choices(state):
    group = state.damage_plan.groups[0]
    return group.pools if group.effect_owner else tuple(row for row in group.pools if row.owner == owner(state))


def changes(state, effect):
    if isinstance(effect, DamagePlanOpened):
        if state.damage_plan or state.damage_window or state.pools or effect.plan.selected_pool_id is not None:
            raise ValueError("another damage resolution is already open")
        if any(state.get_unit(row.pool.target_id).side != row.owner
               for group in effect.plan.groups for row in group.pools):
            raise ValueError("damage pool owner does not match the target")
        if not aqshy.enabled(state) and (effect.plan.continuation == "eruption" or any(
            row.pool.direct_allocation or row.pool.direct_d3_count for group in effect.plan.groups for row in group.pools
        )):
            raise ValueError("direct allocation and eruption continuation need an Aqshy battle")
        result = {"damage_plan": effect.plan}
        if effect.plan.continuation in {"attack", "eruption"}:
            result.update(pending=None, modifiers=tuple(row for row in state.modifiers if row.scope != "attack"))
        return result
    plan = state.damage_plan
    if plan is None:
        raise ValueError("no damage plan is open")
    if isinstance(effect, DamagePoolSelected):
        if plan.selected_pool_id or effect.pool_id not in {row.pool_id for row in choices(state)}:
            raise ValueError("damage pool cannot be selected")
        return {"damage_plan": plan.model_copy(update={"selected_pool_id": effect.pool_id})}
    if not plan.selected_pool_id or effect.pool_id != plan.selected_pool_id:
        raise ValueError("cannot close a different damage pool")
    remaining = tuple(row for row in plan.groups[0].pools if row.pool_id != effect.pool_id)
    groups = (*((DamageGroup(pools=remaining, effect_owner=plan.groups[0].effect_owner),) if remaining else ()), *plan.groups[1:])
    return {"damage_plan": plan.model_copy(update={"groups": groups, "selected_pool_id": None}) if groups else None,
            "damage_window": None}


def remaining_health(unit, effects):
    health = unit.health
    for effect in effects:
        if isinstance(effect, AbilityDamage):
            health -= effect.amount
        elif isinstance(effect, AttackResolved):
            health -= effect.damage_allocated
        elif isinstance(effect, CoherencyLosses):
            injuries = {row.model_id: row.damage_taken for event in effects
                        if isinstance(event, (AbilityDamage, AttackResolved)) for row in event.model_damage}
            health -= sum(model.max_health - injuries.get(model.model_id, model.damage_taken)
                          for model in unit.living_models if model.model_id in effect.model_ids)
    return health


def finish(state, row, damage=None, model_ids=()):
    effects = () if damage is None else advanced_v9.damage_results(
        state.get_unit(row.pool.target_id), damage, model_ids)
    plan = state.damage_plan
    completed = DamagePoolClosed(pool_id=row.pool_id, skipped=damage is None)
    if len(plan.groups) == 1 and len(plan.groups[0].pools) == 1 and state.fight and plan.unit_id == state.fight.unit_id:
        if plan.continuation == "attack" or plan.continuation == "pile_in" and (
            not state.get_unit(plan.unit_id).on_field or row.pool.target_id == plan.unit_id and damage is not None
            and not remaining_health(state.get_unit(plan.unit_id), effects)
        ):
            return (*effects, completed, FightFinished(unit_id=plan.unit_id))
    return (*effects, completed)


def resolve(engine, state, command):
    plan = state.damage_plan
    if state.damage_window:
        if not isinstance(command, AllocateDamage) or command.side != state.get_unit(state.damage_window.damage.target_id).side:
            raise ValueError("finish this unit's casualty allocation first")
        row = next(row for row in choices(state) if row.pool_id == plan.selected_pool_id)
        return finish(state, row, state.damage_window.damage, command.model_ids)
    if not isinstance(command, SelectDamagePool) or command.side != owner(state):
        raise ValueError("select a damage pool owned by its commander")
    row = next((row for row in choices(state) if row.pool_id == command.pool_id), None)
    if row is None:
        raise ValueError("unknown damage pool for this commander")
    return select(engine, state, row)


def allocate(state, row, target, amount, damage):
    if state.choose_casualties and amount and len(target.living_models) > 1 and not target.summons:
        return (DamageWindowOpened(damage=damage),)
    return finish(state, row, damage)


def pool_target(state, row):
    return next((unit for unit in state.units if unit.id == row.pool.target_id and unit.on_field), None)


def select(engine, state, row):
    selected = (DamagePoolSelected(pool_id=row.pool_id),)
    pool = row.pool
    if row.transit_terrain_id:
        die = engine.roll_die(3)
        selected = (*selected, TransitHazardRolled(terrain_id=row.transit_terrain_id, target_id=pool.target_id,
                                                 pool_id=row.pool_id, die=die))
        amount = die if die >= 2 else 0
        components = tuple(component.model_copy(update={"amount": amount}) for component in pool.components)
        pool = pool.model_copy(update={"amount": amount, "mortal_rolls": (die,), "components": components})
    target = pool_target(state, row)
    if target is None:
        return (*selected, *finish(state, row))
    season = aqshy.enabled(state)
    if season and pool.direct_d3_count:
        from .rules_v13 import mortal_components
        dice = tuple(engine.roll_die(3) for _ in range(pool.direct_d3_count))
        components = tuple(component.model_copy(update={"ward_allowed": False})
                           for component in mortal_components(state, target, row.source, sum(dice)))
        pool = pool.model_copy(update={"amount": sum(dice), "mortal_rolls": dice, "components": components})
    target, amount, damage = advanced_v9.roll_ward(engine, state, pool)
    from .rules_v13 import is_manifestation
    if (season and amount and not pool.direct_allocation and not target.faction_terrain
            and not is_manifestation(target) and state.rage_dice.for_side(target.side)):
        return (*selected, PainWindowOpened(pool_id=row.pool_id, remaining=amount, damage=damage))
    if season:
        amount = min(target.health, amount)
        damage = aqshy.capped(damage, target, amount)
    return (*selected, *allocate(state, row, target, amount, damage))


def skip_dead(engine, state):
    if state.damage_plan.selected_pool_id:
        return ()
    row = next((row for row in choices(state) if pool_target(state, row) is None), None)
    return select(engine, state, row) if row else ()


EVENTS = (DamagePlanOpened, DamagePoolSelected, DamagePoolClosed)
