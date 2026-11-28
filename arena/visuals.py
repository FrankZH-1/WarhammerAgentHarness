"""Presentation cues derived from committed events and authoritative positions."""
from dataclasses import dataclass

from .model import AttackDeclared, BattleState, MagicResolved, MagicRolled, ManifestationPlaced, Moved, Point, State
from .squadplay import engaged_units, occupied_models, separation


@dataclass(frozen=True)
class ActionCue:
    kind: str
    source: Point
    target: Point
    unit_id: str
    source_elevation: float = 0
    target_elevation: float = 0


def action_cue(effect, before: State, after: State, prior: ActionCue | None = None) -> ActionCue | None:
    if isinstance(effect, Moved):
        actor = before.get_unit(effect.unit_id)
        landed = after.get_unit(effect.unit_id)
        if effect.movement_kind == "charge" or getattr(before, "charge", None):
            contacts = engaged_units(after, landed, after.battleplan.combat_range)
            if contacts:
                victim = min(contacts, key=lambda unit: min(
                    separation(left, right) for left in occupied_models(landed) for right in occupied_models(unit)))
                return ActionCue("charge", landed.position, victim.position, actor.id, landed.elevation, victim.elevation)
            return ActionCue("charge", actor.position, landed.position, actor.id, actor.elevation, landed.elevation)
        return ActionCue(effect.movement_kind, actor.position, landed.position, actor.id, actor.elevation, landed.elevation)
    if isinstance(effect, AttackDeclared):
        actor = before.get_unit(effect.attacker_id)
        victim = before.get_unit(effect.target_id or effect.allocations[0].target_id)
        return ActionCue("fight" if before.phase == "combat" else "shoot", actor.position, victim.position,
                         actor.id, actor.elevation, victim.elevation)
    if isinstance(effect, MagicRolled) and effect.use and effect.use.target_id:
        actor = before.get_unit(effect.use.unit_id)
        victim = before.get_unit(effect.use.target_id)
        return ActionCue("spell", actor.position, victim.position, actor.id, actor.elevation, victim.elevation)
    if isinstance(effect, MagicResolved) and effect.applied:
        actor = before.get_unit(effect.caster_id)
        victim = before.get_unit(effect.target_id)
        return ActionCue("spell", actor.position, victim.position, actor.id, actor.elevation, victim.elevation)
    if isinstance(effect, ManifestationPlaced):
        if prior and prior.kind == "spell":
            return ActionCue("summon", prior.source, effect.unit.position, prior.unit_id,
                             prior.source_elevation, effect.unit.elevation)
        actor = before.get_unit(before.magic.caster_id) if isinstance(before, BattleState) and before.magic else None
        actor = actor or effect.unit
        return ActionCue("summon", actor.position, effect.unit.position, actor.id, actor.elevation, effect.unit.elevation)
    return None


def focus_unit(state: State) -> str | None:
    if getattr(state, "pending", None):
        return state.pending.attacker_id
    for name in ("charge", "maneuver", "fight", "rally", "magic", "power_through"):
        window = getattr(state, name, None)
        if window:
            return window.caster_id if name == "magic" else window.unit_id
    return None
