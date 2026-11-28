"""AoS 4 advanced commands, declared attack pools, and deployment reserves."""
from dataclasses import replace

from . import attack_math, attack_v8, combat_v8, dice, rules_v13, warscroll_v11
from .casualties import damage_events
from .formation import BasePose, footprint, terrain_elevation, validate_clearance, validate_coherency
from .formation_solver import center
from .geometry import EPSILON
from .model import (
    AbilityDamage, AllocateDamage, AttackAllocation, AttackCountsRolled, AttackDeclared, AttackPool, AttackResolved,
    AttackSlot, LockedAttackCount,
    CritChoices, CritSlotChoice, DamageComponent, ChargeRolled, CloseAbilityWindow, CounterCharge, CoveringFire, DamagePoolFinished, DamagePoolsReady,
    DamageWindowOpened, EndPhase, FinishPowerThrough, ManifestationRemoved, ModelPosition, OpponentWindowOpened,
    PendingCharge, PhaseChanged, PowerThrough, PowerThroughFinished, PowerThroughStarted, ReserveDestroyed,
    ReserveSetUp, RoundStarted, SelectDamagePool, SetUpReserve,
)
from .squadplay import allocate_damage, occupied_models, update_models


def targets(pending):
    return tuple(dict.fromkeys(row.target_id for row in pending.allocations)) or (pending.target_id,)


def attack_options(state, attacker, *, covering=False, attack_mode=None, ability_source=None):
    covering = covering or ability_source == "covering_fire"
    geometry = attack_v8.AttackGeometry(state)
    return {target.id: {(batch.model_id, batch.slot_id): batch for batch in attack_math.batches(
        state, attacker, target, covering=covering, profiles=profiles, attack_mode=attack_mode,
        ability_source=ability_source)}
        for target in state.units if target.side != attacker.side and target.on_field
        if (profiles := attack_v8.attack_profiles(state, attacker, target, geometry, covering=covering, **({"attack_mode": attack_mode} if attack_mode else {})))}


def multiple_crits(profiles):
    return {key: available for key, batch in profiles.items()
            if len(available := tuple(crit for crit in rules_v13.CRITS if crit in batch.slot.traits)) > 1}


def resolve_crit_choices(profiles, choices):
    required = multiple_crits(profiles)
    choices = choices or CritChoices()
    overrides = {(row.model_id, row.weapon_slot_id): row.crit for row in choices.overrides}
    if len(overrides) != len(choices.overrides) or not overrides.keys() <= required.keys():
        raise ValueError("duplicate or ineligible critical choice slot")
    if choices.default and all(key in overrides for key in required):
        raise ValueError("default critical choice has no eligible slot")
    resolved = []
    for key, available in sorted(required.items()):
        selection = overrides.get(key, choices.default)
        if selection not in available:
            raise ValueError("each weapon with multiple critical abilities needs one eligible choice")
        resolved.append(CritSlotChoice(model_id=key[0], weapon_slot_id=key[1], crit=selection))
    return tuple(resolved)


def crit_options(profiles):
    required = multiple_crits(profiles)
    if not required:
        yield None
        return
    # Offer a small menu without the combinatorial product of weapon slots.
    common = set.intersection(*(set(row) for row in required.values()))
    if not common:
        yield CritChoices(overrides=tuple(CritSlotChoice(model_id=key[0], weapon_slot_id=key[1], crit=available[0])
                                         for key, available in sorted(required.items())))
    for crit in rules_v13.CRITS:
        if crit in common:
            yield CritChoices(default=crit)


def slot_groups(options):
    groups = {}
    for profiles in options.values():
        for key, row in profiles.items():
            if row.slot.choice_group:
                groups.setdefault((row.model_id, row.slot.choice_group), set()).add(key)
    return tuple(groups.values())


def default_weapon_choices(options):
    return tuple(AttackSlot(model_id=model, weapon_slot_id=slot)
                 for group in slot_groups(options) if len(group) > 1 for model, slot in (min(group),))


def weapon_choice_options(options, limit=4):
    groups = tuple(tuple(sorted(group)) for group in slot_groups(options) if len(group) > 1)
    choices = tuple(group[0] for group in groups)
    yield default_weapon_choices(options)
    emitted = 1
    for index, group in enumerate(groups):
        for alternate in group[1:]:
            if emitted == limit:
                return
            keys = (*choices[:index], alternate, *choices[index + 1:])
            yield tuple(AttackSlot(model_id=model, weapon_slot_id=slot) for model, slot in keys)
            emitted += 1


def select_weapons(options, choices):
    selected = {choice.key for choice in choices}
    groups = tuple(group for group in slot_groups(options) if len(group) > 1)
    if (len(selected) != len(choices) or selected - set().union(*groups)
            or any(len(group & selected) != 1 for group in groups)):
        raise ValueError("choose exactly one available weapon from each exclusive group")
    excluded = set().union(*groups) - selected
    return {target: filtered for target, profiles in options.items()
            if (filtered := {key: row for key, row in profiles.items() if key not in excluded})}


def roll_counts(engine, attacker, options, *, covering=False):
    state = engine.state
    slots = {}
    for target, profiles in options.items():
        for key, row in profiles.items():
            slots.setdefault(key, (row, []))[1].append(target)
    if not any(isinstance(row.attacks, str) for row, targets in slots.values()):
        raise ValueError("no selected weapon has random attacks")
    counts = []
    for (model, index), (row, targets) in sorted(slots.items()):
        expression = row.slot.weapon.attacks
        raw, rolls = dice.parse(expression).roll(engine.roll_die)
        counts.append(LockedAttackCount(model_id=model, weapon_slot_id=index, expression=expression, rolls=rolls,
                                        modifier=row.attacks_modifier, attacks=max(1, raw + row.attacks_modifier),
                                        targets=tuple(targets)))
    mode = "melee" if state.phase == "combat" else "ranged"
    return AttackCountsRolled(attack_id=f"attack:{state.version + 1}", attacker_id=attacker.id, attack_mode=mode,
                              ability_source="covering_fire" if covering else "fight" if mode == "melee" else "shoot",
                              covering=covering, counts=tuple(counts))


def lock_options(options, lock):
    return {target: filtered for target, profiles in options.items()
            if (filtered := {count.key: replace(profiles[count.key], attacks=count.attacks) for count in lock.counts
                             if target in count.targets and count.key in profiles})}


def declare_attack(state, attacker, target_id, allocations=(), *, covering=False, crit_choices=None,
                   attack_id=None, weapon_choices=(), lock=None, options=None, attack_mode=None, ability_source=None):
    lock = state.attack_counts if lock is None else lock
    if lock:
        if attack_id != lock.attack_id or attacker.id != lock.attacker_id or covering != lock.covering or weapon_choices:
            raise ValueError("declare using the current locked attack ID without changing weapons")
        attack_mode, ability_source = lock.attack_mode, lock.ability_source
    elif attack_id is not None:
        raise ValueError("there is no locked attack with this ID")
    if options is None:
        options = attack_options(state, attacker, covering=covering, attack_mode=attack_mode, ability_source=ability_source)
    if covering:
        options = {target_id: options.get(target_id, {})}
    options = lock_options(options, lock) if lock else select_weapons(options, weapon_choices)
    if not lock and any(isinstance(batch.attacks, str) for rows in options.values() for batch in rows.values()):
        raise ValueError("use BeginAttack to lock random attack counts")
    if lock and {key for rows in options.values() for key in rows} != {count.key for count in lock.counts}:
        raise ValueError("locked attacks have no longer legal targets")
    if target_id is not None:
        if target_id not in options:
            raise ValueError("no model can attack that target: check range, visibility and attack restrictions")
        allocations = tuple(AttackAllocation(model_id=batch.model_id, weapon_slot_id=batch.slot_id,
                                             target_id=target_id, attack_count=batch.attacks)
                            for batch in options[target_id].values())
    elif not allocations:
        raise ValueError("declare an attack target")
    needed = {key: batch.attacks for batches in options.values() for key, batch in batches.items()}
    # Covering Fire has exactly one prescribed target and cannot split.
    if covering:
        needed = {key: batch.attacks for key, batch in options[target_id].items()}
    spent = {}
    profiles = {}
    pairs = set()
    penalties = []
    for row in allocations:
        key = row.model_id, row.weapon_slot_id
        batch = options.get(row.target_id, {}).get(key)
        if batch is None or (*key, row.target_id) in pairs:
            raise ValueError("ineligible or duplicate model weapon allocation")
        pairs.add((*key, row.target_id))
        profiles[key] = batch
        spent[key] = spent.get(key, 0) + row.attack_count
        penalties.append(batch.terrain_penalty)
    if spent != needed:
        raise ValueError("allocate the exact attack count of every eligible weapon; use split attacks if needed")
    resolved = resolve_crit_choices(profiles, crit_choices) if state.rules_revision >= 13 else ()
    return AttackDeclared(attack_id=attack_id, attack_mode=attack_mode, ability_source=ability_source,
                          crit_choices=resolved, attacker_id=attacker.id, target_id=target_id, side=attacker.side, allocations=allocations,
                          profile_penalties=tuple(penalties), covering=covering, first_reaction=attacker.side)


def attack_choices(state, unit, *, weapon_choices=(), options=None):
    if options is None:
        options = attack_options(state, unit)
    if state.attack_counts:
        options = lock_options(options, state.attack_counts)
    else:
        options = select_weapons(options, weapon_choices)
    if any(isinstance(batch.attacks, str) for rows in options.values() for batch in rows.values()):
        return
    slots = set().union(*(batches.keys() for batches in options.values()))
    for key, batches in options.items():
        if batches.keys() == slots:
            for crit in crit_options(batches) if state.rules_revision >= 13 else (None,):
                yield key, (), crit
    if len(options) > 1 and slots:
        allocations = []
        for index, (model_id, slot_id) in enumerate(sorted(slots)):
            eligible = tuple(key for key in options if (model_id, slot_id) in options[key])
            target = eligible[index % len(eligible)] if state.attack_counts else eligible[0]
            batch = options[target][model_id, slot_id]
            first = batch.attacks
            if state.attack_counts and len(slots) == 1 and len(eligible) > 1 and first > 1:
                first, second = (first + 1) // 2, first // 2
                allocations.append(AttackAllocation(model_id=model_id, weapon_slot_id=slot_id, target_id=eligible[1],
                                                     attack_count=second))
            allocations.append(AttackAllocation(model_id=model_id, weapon_slot_id=slot_id, target_id=target,
                                                 attack_count=first))
        if len({row.target_id for row in allocations}) > 1:
            profiles = {(row.model_id, row.weapon_slot_id): options[row.target_id][row.model_id, row.weapon_slot_id]
                        for row in allocations}
            for crit in crit_options(profiles) if state.rules_revision >= 13 else (None,):
                yield None, tuple(allocations), crit


def allocated_batches(state, pending):
    from .model import ModelWeapon

    attacker = state.get_unit(pending.attacker_id)
    slots = {model.model_id: model.weapons for model in attacker.living_models}
    if not attacker.models:
        mode = pending.attack_mode or ("melee" if state.phase == "combat" else "ranged")
        weapon = attacker.melee if mode == "melee" else attacker.weapon
        slots[attacker.id] = (ModelWeapon(name="Weapon", mode=mode, weapon=weapon),)
    crits = {(row.model_id, row.weapon_slot_id): row.crit for row in pending.crit_choices}
    by_target = {}
    for row, penalty in zip(pending.allocations, pending.profile_penalties, strict=True):
        target = state.get_unit(row.target_id)
        slot = slots[row.model_id][row.weapon_slot_id]
        batch, = attack_math.batches(state, attacker, target, covering=pending.covering,
                                    profiles=((row.model_id, slot, penalty),), slot_ids=(row.weapon_slot_id,),
                                    attack_mode=pending.attack_mode, ability_source=pending.ability_source)
        selected = (None if pending.ability_source == "eruption_of_fury" else
                    crits.get((row.model_id, row.weapon_slot_id), batch.selected_crit))
        by_target.setdefault(row.target_id, []).append(replace(batch, attacks=row.attack_count, selected_crit=selected))
    return by_target


def roll_pools(engine, state, pending):
    attacker = state.get_unit(pending.attacker_id)
    pools = []
    melee = pending.attack_mode == "melee" if pending.attack_mode else state.phase == "combat"
    for key, batches in allocated_batches(state, pending).items():
        normal, mortal, dice = engine.roll_weapon_batches(state.get_unit(key), batches, state.rules_revision)
        components = ()
        if state.rules_revision >= 13:
            ability = pending.ability_source or ("covering_fire" if pending.covering else "fight" if melee else "shoot")
            source = rules_v13.damage_source(attacker, ability)
            components = tuple(DamageComponent(amount=amount, kind=kind, source=source)
                               for kind, amount in (("normal", normal), ("mortal", mortal)) if amount)
        pools.append(AttackPool(target_id=key, amount=normal + mortal, components=components, weapon_rolls=dice, melee_attacker_id=(
            attacker.id if state.rules_revision >= 10 and melee else None)))
    return DamagePoolsReady(pools=tuple(pools))


def pool_side(state):
    sides = {state.get_unit(pool.target_id).side for pool in state.pools}
    return state.active_side if state.active_side in sides else combat_v8.other(state.active_side)


def roll_ward(engine, state, pool):
    target = state.get_unit(pool.target_id)
    resolutions = ()
    if state.rules_revision >= 13:
        if sum(component.amount for component in pool.components) != pool.amount:
            raise ValueError("damage components must account for the full pool")
        resolutions = rules_v13.resolve_wards(engine, state, target, pool.components)
        wards = tuple(die for row in resolutions for die in row.ward_rolls)
        blocked = sum(row.blocked for row in resolutions)
    else:
        wards = engine.roll_d6(pool.amount) if target.ward is not None else ()
        blocked = sum(die >= target.ward for die in wards) if target.ward is not None else 0
    remaining = pool.amount - blocked
    amount = remaining if state.battleplan.battlepack is not None else min(target.health, remaining)
    if pool.weapon_rolls:
        rolls = pool.weapon_rolls
        damage = AttackResolved(target_id=target.id, melee_attacker_id=pool.melee_attacker_id, hit_rolls=tuple(d for row in rolls for d in row.hits),
                                wound_rolls=tuple(d for row in rolls for d in row.wounds),
                                save_rolls=tuple(d for row in rolls for d in row.saves), ward_rolls=wards,
                                damage_pool=pool.amount, blocked_damage=blocked, damage_allocated=amount, ward_resolutions=resolutions,
                                target_damage_taken=target.damage_taken + amount, weapon_rolls=rolls,
                                hit_modifier=rolls[0].hit_modifier, wound_modifier=rolls[0].wound_modifier)
    else:
        damage = AbilityDamage(target_id=target.id, amount=amount, rolls=pool.mortal_rolls, ward_rolls=wards, ward_resolutions=resolutions)
    return target, amount, damage


def damage_results(target, damage, chosen=()):
    amount = damage.damage_allocated if isinstance(damage, AttackResolved) else damage.amount
    if target.models and not target.summons:
        events = damage_events(target, damage, chosen)
    elif target.models:
        records, removed = allocate_damage(target, amount)
        events = (damage.model_copy(update={"model_damage": records, "removed_model_ids": removed}),)
    else:
        events = (damage,)
    if target.summons and target.health == amount:
        events = (*events, ManifestationRemoved(unit_id=target.id, reserve_id=target.summons, cause="destroyed"))
    return events


def finish_pool(state, target, damage, chosen=()):
    return (*damage_results(target, damage, chosen), DamagePoolFinished(target_id=target.id))


def covering_targets(state, unit):
    if (not unit.on_field or unit.id in state.ran_units or combat_v8.engaged(state, unit)
            or not combat_v8.command_available(state, unit, "covering_fire")):
        return ()
    geometry = attack_v8.AttackGeometry(state)
    qualifying = []
    for target in state.units:
        if (not target.on_field or target.side == unit.side or target.summons or target.faction_terrain
                or not attack_v8.attack_profiles(state, unit, target, geometry, covering=True)):
            continue
        qualifying.append((geometry.distance(unit, target), target.id))
    nearest = min((gap for gap, _ in qualifying), default=float("inf"))
    return tuple(key for gap, key in qualifying if gap <= nearest + EPSILON)


def counter_eligible(state, unit):
    from .battle import validate_charge
    if not combat_v8.command_available(state, unit, "counter_charge", 2) or unit.id in state.acted_units:
        return False
    try:
        validate_charge(state, unit)
    except ValueError:
        return False
    return True


def health_characteristic(unit):
    if unit.health_characteristic is not None:
        return unit.health_characteristic
    values = {model.max_health for model in unit.models} if unit.models else {unit.max_health}
    if len(values) != 1:
        raise ValueError("mixed Health models require an explicit warscroll Health characteristic")
    return values.pop()


def power_targets(state, unit):
    if unit.id not in state.charged_units or not combat_v8.command_available(state, unit, "power_through"):
        return ()
    value = health_characteristic(unit)
    return tuple(enemy for enemy in combat_v8.engaged(state, unit)
                 if (not (enemy.summons or enemy.faction_terrain) or enemy.move > 0)
                 and health_characteristic(enemy) < value)


def power_move(state, command):
    from .battle import movement
    ticket = state.power_through
    if command.destination is None:
        combat_v8.check_no_route(command)
        return None
    unit = state.get_unit(ticket.unit_id)
    return movement(state, unit, command.destination, command.waypoints, unit.move, state.battleplan.combat_range,
                    formation=command.formation, model_paths=command.model_paths, movement_kind="power_through",
                    ignore_engagement=ticket.engaged_ids)


def reserve_available(state, unit):
    return (state.phase == "move" and not state.opponent_window and unit.side == state.active_side
            and unit.location == "reserve" and unit.health and unit.reserve_arrival
            and state.battle_round >= unit.reserve_arrival.earliest_round)


def reserve_placement(state, unit, positions):
    if warscroll_v11.enabled(state):
        return warscroll_v11.setup_positions(state, unit, positions, gap=unit.reserve_arrival.min_enemy_gap)
    bases = {model.model_id: model.base for model in unit.models}
    if not bases:
        from .model import BaseSize
        bases = {unit.id: BaseSize(length_mm=unit.radius * 50.8, width_mm=unit.radius * 50.8)}
    if {pose.model_id for pose in positions} != bases.keys() or len(positions) != len(bases):
        raise ValueError("reserve setup must place the entire unit exactly once")
    occupied = {row[0]: row[3] for other in state.units for row in occupied_models(other)}
    enemies = tuple(row[3] for enemy in state.units if enemy.side != unit.side and enemy.on_field
                    and ((not enemy.static_manifestation and not enemy.faction_terrain)
                         or (enemy.faction_terrain and enemy.move > 0) or enemy.garrison_terrain_id)
                    for row in attack_v8.targeting_rows(state, enemy))
    placed = {}
    result = []
    for pose in positions:
        shape = footprint(bases[pose.model_id], BasePose(position=pose.position, angle_degrees=pose.angle_degrees))
        validate_clearance(state.board, shape, {**occupied, **placed})
        if any(shape.distance(enemy) <= unit.reserve_arrival.min_enemy_gap + EPSILON for enemy in enemies):
            raise ValueError(f"reserve must be more than {unit.reserve_arrival.min_enemy_gap:g} inches from enemy units")
        placed[pose.model_id] = shape
        result.append(pose.model_copy(update={"elevation": terrain_elevation(state.board, shape)}))
    validate_coherency(placed, unit.coherency_distance)
    return tuple(result)


def suggest_reserve(state, unit):
    if unit.models:
        template = tuple(ModelPosition(model_id=m.model_id, position=m.position, angle_degrees=m.angle_degrees)
                         for m in unit.models)
        from .formation_solver import grid
        from math import ceil, sqrt
        headings = tuple(model.angle_degrees for model in unit.models)
        width = ceil(sqrt(len(unit.models)))
        seats = grid(unit.models, headings, unit.position, 0., width, .12)
        reformed = tuple(pose.model_copy(update={"position": seat}) for pose, seat in zip(template, seats))
    else:
        template = (ModelPosition(model_id=unit.id, position=unit.position),)
        reformed = template
    points = ((state.board.width * x, state.board.height * y)
              for x in ((.20, .35, .5, .65, .8) if unit.side == "red" else (.8, .65, .5, .35, .20))
              for y in (.25, .5, .75))
    for x, y in points:
        for positions in (template, reformed):
            mx, my = center(tuple(pose.position for pose in positions))
            proposal = tuple(pose.model_copy(update={"position": (pose.position[0]+x-mx, pose.position[1]+y-my)})
                             for pose in positions)
            try:
                return reserve_placement(state, unit, proposal)
            except ValueError:
                continue
    return ()


def expiring_reserves(state, next_phase):
    if isinstance(next_phase, RoundStarted) and next_phase.number == state.battleplan.reserve_expiry_round:
        return tuple(ReserveDestroyed(unit_id=unit.id) for unit in state.units if unit.location == "reserve"
                     and unit.reserve_arrival and unit.reserve_arrival.source == "deploy")
    return ()


def window_side(state):
    if state.pools and not state.damage_window:
        return pool_side(state)
    if state.power_through:
        return state.get_unit(state.power_through.unit_id).side
    if state.phase == "end_turn":
        return next((side for side in (state.active_side, combat_v8.other(state.active_side))
                     if side not in state.closed_ability_windows), None)
    if state.opponent_window and state.phase in {"shooting", "charge"}:
        return combat_v8.other(state.active_side)
    return None


def resolve(engine, state, command):
    if state.pools:
        if state.damage_window:
            damage = state.damage_window.damage
            target = state.get_unit(damage.target_id)
            if not isinstance(command, AllocateDamage) or command.side != target.side:
                raise ValueError("finish this unit's casualty allocation first")
            return finish_pool(state, target, damage, command.model_ids)
        if not isinstance(command, SelectDamagePool) or command.side != pool_side(state):
            raise ValueError("select a damage pool owned by its commander")
        pool = next((pool for pool in state.pools if pool.target_id == command.target_id
                     and state.get_unit(pool.target_id).side == command.side), None)
        if pool is None:
            raise ValueError("unknown damage pool for this commander")
        target, amount, damage = roll_ward(engine, state, pool)
        if state.choose_casualties and amount and len(target.living_models) > 1 and not target.summons:
            return (DamageWindowOpened(damage=damage),)
        return finish_pool(state, target, damage)
    if state.power_through:
        ticket = state.power_through
        if not isinstance(command, FinishPowerThrough) or command.side != window_side(state):
            raise ValueError("finish Power Through movement first")
        movement = power_move(state, command)
        return (*((movement,) if movement else ()), PowerThroughFinished(unit_id=ticket.unit_id),
                DamagePoolsReady(pools=(AttackPool(target_id=ticket.target_id, amount=ticket.mortal,
                                                   mortal_rolls=(ticket.mortal,),
                                                   components=rules_v13.mortal_components(
                                                       state, state.get_unit(ticket.unit_id), "power_through", ticket.mortal)),)))
    if state.pending or state.damage_window or state.magic or state.charge or state.maneuver or state.rally or state.fight or state.ruling:
        return None
    match command:
        case CoveringFire() | CounterCharge():
            unit = state.get_unit(command.unit_id)
            if not state.opponent_window or unit.side != command.side or command.side == state.active_side:
                raise ValueError("command needs the opposing phase window")
            if isinstance(command, CoveringFire):
                if state.phase != "shooting" or command.target_id not in covering_targets(state, unit):
                    raise ValueError("Covering Fire needs the closest eligible target")
                spend = combat_v8.spend_command(state, unit, "covering_fire")
                if state.rules_revision >= 13:
                    rows = attack_options(state, unit, covering=True)[command.target_id]
                    options = select_weapons({command.target_id: rows}, command.weapon_choices)
                    selected = options[command.target_id]
                    resolve_crit_choices(selected, command.crit_choices)
                    if any(isinstance(batch.attacks, str) for batch in selected.values()):
                        lock = roll_counts(engine, unit, options, covering=True)
                        return (lock, spend, declare_attack(state, unit, command.target_id, covering=True,
                                crit_choices=command.crit_choices, attack_id=lock.attack_id, lock=lock, options=options))
                return (spend, declare_attack(state, unit, command.target_id, covering=True,
                                              crit_choices=command.crit_choices, weapon_choices=command.weapon_choices))
            if state.phase != "charge" or not counter_eligible(state, unit):
                raise ValueError("Counter-charge is unavailable")
            return (combat_v8.spend_command(state, unit, "counter_charge", 2),
                    warscroll_v11.roll_charge(engine, state, unit))
        case PowerThrough():
            unit = state.get_unit(command.unit_id)
            if state.phase != "end_turn" or unit.side != command.side or command.side != window_side(state):
                raise ValueError("Power Through requires the owning end-turn window")
            if command.target_id not in {enemy.id for enemy in power_targets(state, unit)}:
                raise ValueError("Power Through requires a charged unit and an engaged lower-Health target")
            return (combat_v8.spend_command(state, unit, "power_through"),
                    PowerThroughStarted(unit_id=unit.id, target_id=command.target_id, mortal=engine.roll_die(3),
                                        engaged_ids=tuple(enemy.id for enemy in combat_v8.engaged(state, unit))))
        case SetUpReserve():
            unit = state.get_unit(command.unit_id)
            if command.side != unit.side or not reserve_available(state, unit):
                raise ValueError("this reserve cannot set up in the current window")
            return (ReserveSetUp(unit_id=unit.id, positions=reserve_placement(state, unit, command.positions)),)
        case EndPhase() if state.phase in {"shooting", "charge"}:
            side = window_side(state) or state.active_side
            if command.side != side:
                raise ValueError("wrong side for this window")
            return (PhaseChanged(phase="charge" if state.phase == "shooting" else "combat"),) if state.opponent_window else (
                OpponentWindowOpened(),)
        case EndPhase() | CloseAbilityWindow() if state.phase == "end_turn":
            from .model import AbilityWindowClosed
            if command.side != window_side(state):
                raise ValueError("wrong end-turn side")
            done = AbilityWindowClosed(side=command.side)
            return (done, PhaseChanged(phase="score")) if state.closed_ability_windows else (done,)
    if state.opponent_window and state.phase in {"shooting", "charge"}:
        raise ValueError("only opponent-window commands are available")
    return None


def state_changes(state, effect):
    match effect:
        case DamagePoolsReady():
            return {"pools": effect.pools, "pending": None,
                    "modifiers": tuple(m for m in state.modifiers if m.scope != "attack")}
        case DamagePoolFinished():
            if effect.target_id not in {pool.target_id for pool in state.pools}:
                raise ValueError("cannot close a missing damage pool")
            remaining = tuple(pool for pool in state.pools if pool.target_id != effect.target_id)
            result = {"pools": remaining, "damage_window": None}
            if not remaining and state.fight:
                result.update(combat_v8.finished_fight(state))
            return result
        case PowerThroughStarted():
            return {"power_through": effect}
        case PowerThroughFinished():
            return {"power_through": None}
        case ReserveSetUp() | ReserveDestroyed():
            unit = state.get_unit(effect.unit_id)
            if unit.location != "reserve":
                raise ValueError("reserve event needs an off-table unit")
            if isinstance(effect, ReserveDestroyed):
                unit = unit.model_copy(update={"location": "lost_reserve", "damage_taken": unit.max_health,
                    "models": tuple(m.model_copy(update={"damage_taken": m.max_health}) for m in unit.models)})
                result = {}
            else:
                poses = {p.model_id: p for p in effect.positions}
                if unit.models:
                    unit = update_models(unit, tuple(m.model_copy(update=poses[m.model_id].model_dump()) for m in unit.models))
                else:
                    pose, = effect.positions
                    unit = unit.model_copy(update={"position": pose.position, "elevation": pose.elevation})
                unit = unit.model_copy(update={"location": "field"})
                result = {"set_up_this_turn": (*state.set_up_this_turn, unit.id),
                          "acted_units": (*state.acted_units, unit.id)}
            return {**result, "units": tuple(unit if row.id == unit.id else row for row in state.units)}
    return None
