"""Local, reviewed warscroll rules and v11 decision continuations."""
from math import sqrt

from shapely import union_all
from shapely.geometry import Point, box

from .formation import BasePose, footprint, terrain_elevation, validate_clearance, validate_coherency
from .geometry import EPSILON, board_polygons, terrain_polygons
from .model import (
    AbilityDamage, AbilitySpec, ActivateShards, AttackResolved, BacklashQueued, BacklashReleased,
    BattleState, ChargeDiceEffect, ChargeDiceReduced, ChargeRerollResolved, ChargeRolled, CoherencyLosses,
    DiscardCastDie, HealEffect, MagicResolved, MagicRolled, ModelPosition, PendingCharge, PhaseChanged,
    PlaceRelocated, RelocateEffect, RelocationProtected, ReserveDestroyed, ResolveBacklash, ResolveChant,
    ResolveChargeReroll, RoundStarted, ShardsActivated, TurnStarted, UnitDestroyed, UnitHealed, UnitRelocated,
)
from .squadplay import occupied_models, update_models, visible

SKITTERLEAP = "7580-d73f-4dda-cbfa"
TRANSLOCATION = "7a2f-7e4f-f4dd-ad5a"
HEALING_STORM = "fd50-2bf5-d357-963b"
SHARDS = "89bc-bbb4-a341-bc51"
VENGEANCE = "2d7e-dba9-bd57-a7ee"
STARFALL = "c012-a1f9-fc99-fc24"
SOURCES = {
    SKITTERLEAP: "70e0e6addf6abbe732813bb8f75ca44f0044701ae839ed57d38f8a0deb12f793",
    TRANSLOCATION: "3aea113afa10a64841d5559536e8006e5569adb4c11aa04617980bb4f1b036ff",
    HEALING_STORM: "7c1692084eca2233a9e61e7a72f004a08e2add3b6043ffec8fb5d796403d31e3",
    SHARDS: "a8186ad2cf1def4eedd71cdbb914c2d2ec64b0bf860bc1a0ebc4dc1000a23b7e",
    VENGEANCE: "2b5fcd3c7648f13d2b2895c80bf0675b0203a77311e01ecfbd1289c56ec0b8d6",
    STARFALL: "981bb3976373e6407348d928c9b2898f763c2d4a51651c1dba5eea26e7b642a3",
}
NAMES = {SKITTERLEAP: "Skitterleap", TRANSLOCATION: "Translocation", HEALING_STORM: "Healing Storm",
         SHARDS: "Warpstone Shards", VENGEANCE: "Ride for Vengeance", STARFALL: "Starfall"}
UNIT_ABILITIES = {SHARDS, VENGEANCE}
COMMANDS = (ActivateShards, DiscardCastDie, ResolveChant, PlaceRelocated, ResolveBacklash, ResolveChargeReroll)
EVENTS = (UnitRelocated, RelocationProtected, UnitHealed, ShardsActivated, BacklashQueued, BacklashReleased,
          UnitDestroyed, ChargeDiceReduced, ChargeRerollResolved)


def enabled(state):
    return isinstance(state, BattleState) and state.rules_revision >= 11


def approved(state):
    if enabled(state) and state.rules_revision >= 12:
        from .primitives_v12 import approved as reviewed
        return tuple(row for row in reviewed(state) if row.id in SOURCES)
    pack = state.ability_pack if enabled(state) else None
    return tuple(row for row in pack.warscroll_abilities if SOURCES.get(row.id) == row.source_hash
                 and (row.owner_id is not None) == (row.id in UNIT_ABILITIES)) if pack else ()


def magic_specs(state):
    if enabled(state) and state.rules_revision >= 12:
        return  # The v12 directory supplies casting specifications directly.
    for row in approved(state):
        options = {
            SKITTERLEAP: dict(kind="spell", threshold=6, target="friendly", range=13,
                              caster_keyword="SKAVEN", once_per_turn=False, effect=RelocateEffect()),
            TRANSLOCATION: dict(kind="prayer", threshold=4, target="friendly", range=12,
                                caster_keyword="STORMCAST ETERNALS", effect=RelocateEffect(), enhanced_at=8,
                                enhanced_effect=RelocateEffect(protected=True)),
            HEALING_STORM: dict(kind="prayer", threshold=4, target="friendly", range=12,
                                caster_keyword="STORMCAST ETERNALS", once_per_turn=False, effect=HealEffect(),
                                enhanced_at=8, enhanced_effect=HealEffect(group=True)),
            STARFALL: dict(kind="spell", threshold=7, target="enemy", range=18,
                           caster_keyword="STORMCAST ETERNALS", effect=ChargeDiceEffect()),
        }
        if row.id in options:
            yield AbilitySpec(id=row.id, name=NAMES[row.id], side=row.side, source_hash=row.source_hash, visible=True, **options[row.id])


def keyword(unit, name):
    return any(" ".join(word.upper().replace("-", " ").split()) == name for word in unit.keywords)


def special_target(spec, target, sources):
    if spec.id not in {SKITTERLEAP, TRANSLOCATION, HEALING_STORM, STARFALL}:
        return True
    if target.faction_terrain:
        return False
    if spec.id == STARFALL:
        return keyword(target, "INFANTRY") or keyword(target, "CAVALRY")
    if spec.id == SKITTERLEAP:
        if not keyword(target, "SKAVEN") or not keyword(target, "HERO"):
            return False
    elif not keyword(target, "STORMCAST ETERNALS"):
        return False
    # Horizontal projection of the range at each target model's elevation.
    for row in occupied_models(target):
        areas = [source[3].buffer(sqrt(max(0., (spec.range + EPSILON) ** 2 - (source[2] - row[2]) ** 2)), quad_segs=64)
                 for source in sources if abs(source[2] - row[2]) <= spec.range + EPSILON]
        if not union_all(areas).covers(row[3]):
            return False
    return True


def owns(state, unit, ability_id):
    return any(row.id == ability_id and row.side == unit.side and row.owner_id == unit.id for row in approved(state))


def normal_move_blocked(state, unit):
    return enabled(state) and unit.id in state.set_up_this_turn


def setup_enemies(state, unit):
    from .attack_v8 import targeting_rows
    return tuple(row[3] for enemy in state.units if enemy.side != unit.side and enemy.on_field
                 and (enemy.garrison_terrain_id or (enemy.faction_terrain and enemy.move > 0)
                      or (not enemy.faction_terrain and (not enemy.static_manifestation or state.phase == "combat")))
                 for row in targeting_rows(state, enemy))


def setup_positions(state, unit, positions, *, gap):
    from .model import BaseSize
    bases = {model.model_id: model.base for model in unit.living_models}
    if not unit.models and unit.health:
        bases = {unit.id: BaseSize(length_mm=unit.radius * 50.8, width_mm=unit.radius * 50.8)}
    if not bases or {pose.model_id for pose in positions} != bases.keys() or len(positions) != len(bases):
        raise ValueError("setup must place every living model exactly once")
    occupied = {row[0]: row[3] for other in state.units if other.id != unit.id for row in occupied_models(other)}
    enemies = setup_enemies(state, unit)
    from .terrain_geometry import effective_board
    board = effective_board(state)
    placed, result = {}, []
    for pose in positions:
        shape = footprint(bases[pose.model_id], BasePose(position=pose.position, angle_degrees=pose.angle_degrees))
        validate_clearance(board, shape, {**occupied, **placed})
        if any(shape.distance(enemy) <= gap + EPSILON for enemy in enemies):
            raise ValueError(f"setup must be more than {gap:g} inches from enemy units")
        placed[pose.model_id] = shape
        result.append(pose.model_copy(update={"elevation": terrain_elevation(board, shape)}))
    validate_coherency(placed, unit.coherency_distance)
    return tuple(result)


def forbidden_centers(state, unit):
    # A legal base includes its own centre. Covering the whole table with
    # forbidden centres is sufficient evidence of impossibility, even for an oval.
    enemies = [shape.buffer(9., quad_segs=16) for shape in setup_enemies(state, unit)]
    from .terrain_geometry import effective_board
    terrain = [shape for region, shape in terrain_polygons(effective_board(state)) if region.blocks_landing]
    occupied = [row[3] for other in state.units if other.id != unit.id for row in occupied_models(other)]
    return union_all([*enemies, *terrain, *board_polygons(state.board), *occupied])


def no_landing(state, unit):
    return forbidden_centers(state, unit).covers(box(0, 0, state.board.width, state.board.height))


def suggested_landing(state, unit):
    old_x, old_y = unit.position
    banned = forbidden_centers(state, unit)
    from .season_v10 import live_objectives
    anchors = [point.center for point in live_objectives(state)]
    anchors.extend((x, y) for x in range(2, int(state.board.width), 3) for y in range(2, int(state.board.height), 3))
    living = tuple((m.model_id, m.position, m.angle_degrees) for m in unit.living_models)
    living = living or ((unit.id, unit.position, 0.),)
    for x, y in anchors:
        if banned.covers(Point(x, y)):
            continue
        proposed = tuple(ModelPosition(model_id=key, position=(x + pos[0] - old_x, y + pos[1] - old_y),
                                       angle_degrees=angle) for key, pos, angle in living)
        try:
            return setup_positions(state, unit, proposed, gap=9.)
        except ValueError:
            continue
    return ()


def wounds_to_heal(unit):
    return sum(model.damage_taken for model in unit.living_models) if unit.models else unit.damage_taken if unit.health else 0


def effect_events(engine, state, spec, ticket, effect, resolved):
    from .magic import eligible_targets
    if isinstance(effect, RelocateEffect):
        return (MagicRolled(outcome="relocation_ready", total=ticket.total,
                            pending=ticket.model_copy(update={"step": "relocate", "protected": effect.protected})),)
    if isinstance(effect, HealEffect):
        caster = state.get_unit(ticket.caster_id)
        targets = eligible_targets(state, spec, caster, resolving=True) if effect.group else (state.get_unit(ticket.target_id),)
        results = []
        for target in targets:
            die = engine.roll_die(3)
            results.append(UnitHealed(unit_id=target.id, die=die, amount=min(die, wounds_to_heal(target))))
        return (resolved, *results)
    if isinstance(effect, ChargeDiceEffect):
        if state.rules_revision >= 12:
            from .primitives_v12 import modifier
            from .model import ChargeDiceDelta, RuleModifiersApplied
            return (resolved, RuleModifiersApplied(modifiers=(modifier(ticket.target_id, spec.id,
                    state.get_unit(ticket.caster_id).side, "next_turn", ChargeDiceDelta(delta=-1)),)))
        return (resolved, ChargeDiceReduced(unit_id=ticket.target_id, expires_on_side=state.get_unit(ticket.caster_id).side))
    return None


def shards_available(state, unit):
    return (enabled(state) and state.phase == "hero" and not state.opponent_window and state.active_side == unit.side
            and unit.on_field and not state.magic and not state.backlash and unit.id not in state.shards_used
            and owns(state, unit, SHARDS))


def cast_misfire(engine, caster, roll):
    from .magic import ability_damage
    die = engine.roll_die(3)
    return (roll.model_copy(update={"outcome": "miscast", "miscast_unit": caster.id}), *ability_damage(engine, caster, die, (die,), ability_id="miscast"))


def finish_cast_roll(engine, state, spec, caster, ticket, event):
    from .magic import after_resolution, counter_options
    if ticket.total < spec.threshold:
        return (event.model_copy(update={"outcome": "cast_failed"}),)
    ready = event.model_copy(update={"outcome": "cast_ready"})
    if counter_options(state, caster):
        return (ready.model_copy(update={"pending": ticket.model_copy(update={"step": "counter"})}),)
    return after_resolution(engine, state, spec, ticket, ready)


def start_shard_cast(engine, state, spec, caster, ticket, use):
    from .magic import after_resolution
    dice = engine.roll_d6(3)
    total = sum(dice)
    roll = MagicRolled(use=use, dice=dice, total=total, outcome="shards_rolled", shards_consumed=caster.id)
    if dice.count(1) >= 2:
        return cast_misfire(engine, caster, roll)
    ticket = ticket.model_copy(update={"total": total, "dice": dice})
    if total == 13:
        recorded, *effect = after_resolution(engine, state, spec, ticket, roll.model_copy(update={"outcome": "shards_perfect"}))
        return recorded, BacklashQueued(unit_id=caster.id), *effect
    return (roll.model_copy(update={"pending": ticket.model_copy(update={"step": "discard"})}),)


def start_chant(engine, state, caster, ticket, use, intervention):
    from .model import Ritual
    die, = engine.roll_d6(1)
    previous = next((row.points for row in state.rituals if row.unit_id == caster.id), 0)
    if die == 1:
        loss = engine.roll_die(3)
        return (MagicRolled(use=use, dice=(die, loss), total=die, outcome="ritual_lost",
                            ritual=Ritual(unit_id=caster.id, points=max(0, previous - loss))),)
    from .aqshy import magic_bonus
    total = previous + die - int(intervention) + magic_bonus(state, caster)
    return (MagicRolled(use=use, dice=(die,), total=total, outcome="chant_rolled", pending=ticket.model_copy(
        update={"step": "chant", "dice": (die,), "total": total, "intervention": intervention})),)


def vengeance(state, unit):
    return owns(state, unit, VENGEANCE) and any(
        death.side == unit.side and any(keyword == "WARRIOR CHAMBER" for keyword in (
            " ".join(word.upper().replace("-", " ").split()) for word in death.keywords
        )) for death in state.destruction_history
    )


def charge_reroll_available(state, unit):
    if enabled(state) and state.rules_revision >= 12:
        from .primitives_v12 import charge_reroll
        return charge_reroll(state, unit)
    return vengeance(state, unit)


def charge_dice(state, unit):
    if enabled(state) and state.rules_revision >= 12:
        from .model import ChargeDiceDelta
        from .primitives_v12 import effects
        return max(1, 2 + sum(row.delta for row in effects(state, unit) if isinstance(row, ChargeDiceDelta)))
    return max(1, 2 - sum(row.unit_id == unit.id for row in state.charge_dice_penalties)) if enabled(state) else 2


def roll_charge(engine, state, unit, target_id=None):
    return ChargeRolled(charge=PendingCharge(unit_id=unit.id, target_id=target_id,
                                            rolls=engine.roll_d6(charge_dice(state, unit)),
                                            reroll_pending=charge_reroll_available(state, unit)))


def destruction(state, after, event):
    cause = {AttackResolved: "attack", AbilityDamage: "ability", CoherencyLosses: "coherency",
             ReserveDestroyed: "reserve_expired"}.get(type(event.effect))
    if cause is None:
        return None
    key = event.effect.target_id if isinstance(event.effect, (AttackResolved, AbilityDamage)) else event.effect.unit_id
    unit = state.get_unit(key)
    if unit.health and not after.get_unit(key).health:
        if state.rules_revision >= 12:
            if unit.summons:
                return None
            if unit.faction_terrain:
                from .model import FactionTerrainDestroyed
                return FactionTerrainDestroyed(unit_id=key, source_seq=event.seq)
        return UnitDestroyed(unit_id=key, side=unit.side, keywords=unit.keywords, cause=cause, source_seq=event.seq)
    return None


def resolve(engine, state, command):
    from .magic import ability_damage, after_resolution, spec_for
    from .model import Ritual
    if state.damage_window:
        return None
    if state.charge and state.charge.reroll_pending:
        if not isinstance(command, ResolveChargeReroll):
            raise ValueError("choose whether to reroll before placing the charge")
        charge = state.charge
        final = engine.roll_d6(len(charge.rolls)) if command.reroll else charge.rolls
        return (ChargeRerollResolved(unit_id=charge.unit_id, original=charge.rolls, final=final, rerolled=command.reroll),)
    if state.magic and state.magic.step in {"discard", "chant", "relocate"}:
        ticket = state.magic
        caster = state.get_unit(ticket.caster_id)
        spec = spec_for(state, caster, ticket.ability_id)
        if ticket.step == "discard" and isinstance(command, DiscardCastDie):
            kept = tuple(die for i, die in enumerate(ticket.dice) if i != command.index)
            ticket = ticket.model_copy(update={"total": sum(kept)})
            return finish_cast_roll(engine, state, spec, caster, ticket, MagicRolled(
                dice=kept, total=sum(kept), discard_index=command.index, outcome="cast_ready"))
        if ticket.step == "chant" and isinstance(command, ResolveChant):
            if not command.spend:
                return (MagicRolled(outcome="ritual_banked", total=ticket.total,
                                    ritual=Ritual(unit_id=caster.id, points=ticket.total)),)
            if ticket.total < spec.threshold:
                raise ValueError("chant total is below the prayer threshold")
            effect = spec.enhanced_effect if spec.enhanced_at is not None and ticket.total >= spec.enhanced_at else spec.effect
            return after_resolution(engine, state, spec, ticket, MagicRolled(
                total=ticket.total, outcome="prayer_ready", ritual=Ritual(unit_id=caster.id, points=0)), effect=effect)
        if ticket.step == "relocate" and isinstance(command, PlaceRelocated):
            unit = state.get_unit(ticket.target_id)
            fields = dict(ability_id=spec.id, caster_id=caster.id, target_id=unit.id)
            if not command.positions:
                if not no_landing(state, unit):
                    raise ValueError("no proof that the whole unit cannot be set up; submit another placement")
                return (MagicResolved(**fields, applied=False, reason="无合法重设落位"),)
            if state.rules_revision >= 12:
                from .primitives_v12 import modifier, placement
                from .model import AttackRollDelta, RuleModifiersApplied
                positions = setup_positions(state, unit, command.positions, gap=placement(spec, state.rules_revision).enemy_gap)
                protection = (RuleModifiersApplied(modifiers=(modifier(unit.id, spec.id, caster.side, "round",
                    AttackRollDelta(direction="incoming", stat="hit", delta=-1)),)),) if ticket.protected else ()
            else:
                positions = setup_positions(state, unit, command.positions, gap=9.)
                protection = (RelocationProtected(unit_id=unit.id, battle_round=state.battle_round),) if ticket.protected else ()
            return (UnitRelocated(unit_id=unit.id, positions=positions), *protection, MagicResolved(**fields, applied=True))
        raise ValueError("finish the pending magic decision first")
    if state.backlash and not state.magic:
        if not isinstance(command, ResolveBacklash):
            raise ValueError("the Grey Seer's delayed backlash must resolve first")
        unit = state.get_unit(state.backlash)
        damage = ()
        if unit.on_field:
            die = engine.roll_die(3)
            damage = ability_damage(engine, unit, die, (die,), ability_id=SHARDS)
        return (BacklashReleased(unit_id=unit.id), *damage)
    if isinstance(command, ActivateShards):
        unit = state.get_unit(command.unit_id)
        if unit.side != command.side or not shards_available(state, unit):
            raise ValueError("Warpstone Shards is unavailable this phase")
        return (ShardsActivated(unit_id=unit.id),)
    if isinstance(command, COMMANDS):
        raise ValueError("command is unavailable in this v11 window")
    return None


def changes(state, effect):
    from .combat_v8 import heal_unit
    def replace_unit(unit):
        return {"units": tuple(unit if other.id == unit.id else other for other in state.units)}
    match effect:
        case ShardsActivated():
            return {"shards_used": (*state.shards_used, effect.unit_id), "shards_armed": (*state.shards_armed, effect.unit_id)}
        case BacklashQueued():
            return {"backlash": effect.unit_id}
        case BacklashReleased():
            return {"backlash": None}
        case UnitDestroyed():
            return {"destruction_history": (*state.destruction_history, effect)}
        case UnitHealed():
            unit = state.get_unit(effect.unit_id)
            if effect.amount != min(effect.die, wounds_to_heal(unit)):
                raise ValueError("healing event exceeds the unit's allocated wounds")
            return replace_unit(heal_unit(unit, effect.amount))
        case UnitRelocated():
            unit = state.get_unit(effect.unit_id)
            poses = {pose.model_id: pose for pose in effect.positions}
            if unit.models:
                if poses.keys() != {model.model_id for model in unit.living_models} or len(poses) != len(effect.positions):
                    raise ValueError("relocation must retain every living model ID")
                relocated = update_models(unit, tuple(model.model_copy(update=poses[model.model_id].model_dump())
                                                       if model.health else model for model in unit.models))
            else:
                pose, = effect.positions
                if pose.model_id != unit.id:
                    raise ValueError("relocation uses the wrong unit")
                relocated = unit.model_copy(update={"position": pose.position, "elevation": pose.elevation})
            relocated = relocated.model_copy(update={"garrison_terrain_id": None})
            result = {**replace_unit(relocated), "set_up_this_turn": tuple(dict.fromkeys((*state.set_up_this_turn, unit.id)))}
            if state.turn_ledger is not None:
                result["turn_ledger"] = state.turn_ledger.model_copy(update={
                    "setup_units": tuple(dict.fromkeys((*state.turn_ledger.setup_units, unit.id)))})
            return result
        case RelocationProtected():
            return {"incoming_hit_penalties": (*state.incoming_hit_penalties, effect)}
        case ChargeDiceReduced():
            return {"charge_dice_penalties": (*state.charge_dice_penalties, effect)}
        case ChargeRerollResolved():
            charge = state.charge
            if (charge is None or not charge.reroll_pending or charge.unit_id != effect.unit_id or charge.rolls != effect.original
                    or len(effect.final) != len(charge.rolls) or not effect.rerolled and effect.final != effect.original):
                raise ValueError("reroll event disagrees with the pending charge")
            return {"charge": charge.model_copy(update={"rolls": effect.final, "reroll_pending": False, "rerolled": effect.rerolled})}
        case MagicRolled(shards_consumed=unit_id) if unit_id is not None:
            return {"shards_armed": tuple(key for key in state.shards_armed if key != unit_id)}
        case TurnStarted():
            result = {"shards_used": (), "shards_armed": ()}
            if state.rules_revision == 11:
                result["charge_dice_penalties"] = tuple(
                    row for row in state.charge_dice_penalties if row.expires_on_side != effect.side)
            return result
        case PhaseChanged(phase="complete") | RoundStarted():
            return {"incoming_hit_penalties": ()} if state.rules_revision == 11 else {}
        case PhaseChanged(phase=phase) if phase != "hero":
            return {"shards_armed": ()}
    return {}
