"""Reproducible benchmark snapshots and scripted scene events for Phase 3C3."""
from pathlib import Path
from random import Random

from .battle import movement
from .demo import load_battle
from .engine import Engine, apply_event
from .geometry import validate_setup
from .live import Action, Decision
from .model import (
    AttackDeclared, AttackResolved, BaseSize, BattleModel, Battleplan, BeginCharge, Commit, Counters,
    DeclareAttack, EndPhase, MagicRolled, MagicUse, ManifestationPlaced, ManifestationRemoved, ModelDamage,
    ModelPosition, ModelWeapon, ModelsReturned, Move, PhaseChanged, RecordedEvent, Scored, Unit, Weapon,
)
from .replay import CoreBattleHeader, append_record
from .squadplay import update_models


def tabletop(count: int):
    if count not in {60, 120}:
        raise ValueError("fixture size must be 60 or 120")
    opening = load_battle(Battleplan())
    rifle = Weapon(range=60, attacks=1, hit=4, wound=4, damage=1)
    blade = Weapon(range=3, attacks=1, hit=4, wound=4, damage=1)
    arms = (ModelWeapon(name="Practice rifle", mode="ranged", weapon=rifle), ModelWeapon(name="Blade", mode="melee", weapon=blade))
    units = []
    for side in ("red", "blue"):
        for index in range(count // 10):
            x = (5, 12, 19)[index % 3]
            x = x if side == "red" else 60 - x
            y = (5, 12, 26, 36)[index // 3]
            ellipse = index % 3 == 1
            base = BaseSize(length_mm=35 if ellipse else 25, width_mm=25)
            spacing = 1.17 if ellipse else 1.13
            offsets = ((-spacing, 0), (0, 0), (spacing, 0), (-spacing / 2, 1.23), (spacing / 2, 1.23))
            key = f"{side}:scale-{index + 1:02}"
            models = tuple(BattleModel(model_id=f"{key}/line/{n+1}", position=(x + dx, y + dy),
                                       base=base, angle_degrees=90 if ellipse else 0, max_health=2,
                                       roles=("Champion",) if n == 0 else ("Musician",) if n == 3 else (),
                                       weapons=arms)
                           for n, (dx, dy) in enumerate(offsets))
            units.append(update_models(Unit(id=key, name=f"{side.title()} squad {index+1:02}", side=side,
                                          position=(x,y), radius=base.semiaxes[0], move=5, max_health=10,
                                          control=1, save=5, weapon=None, models=models), models))
    state = opening.model_copy(update={"units": tuple(units), "phase": "move", "turn": 1,
                                       "rules_revision": 8, "cp": Counters(red=4, blue=4)})
    validate_setup(state)
    return state


def scenario(count: int):
    initial = tabletop(count)
    actor = initial.units[0]
    victim = initial.units[count // 10]
    casualty = victim.models[-1]
    destination = (actor.position[0]+.45, actor.position[1]+1.55)
    move = movement(initial, actor, destination, ((actor.position[0], actor.position[1]+.65),),
                    actor.move, initial.battleplan.combat_range, formation="keep")
    reserve_model = BattleModel(model_id="reserve:scale-orb/1", position=(29,7), angle_degrees=35,
                               base=BaseSize(length_mm=60,width_mm=35), max_health=3, weapons=())
    reserve = Unit(id="reserve:scale-orb", side="red", name="Practice orb", position=reserve_model.position,
                   radius=reserve_model.base.semiaxes[0], move=0, max_health=3, control=0, save=5,
                   weapon=None, models=(reserve_model,), summons="scale-orb")
    # Synthetic event fixture, authored to cover replay branches in a short sequence.
    effects = (
        move, PhaseChanged(phase="shooting"),
        AttackDeclared(attacker_id=actor.id, target_id=victim.id, side="red", first_reaction="red"),
        AttackResolved(target_id=victim.id, hit_rolls=(5,5), wound_rolls=(5,5), save_rolls=(1,1), ward_rolls=(),
                       damage_pool=2, blocked_damage=0, damage_allocated=2, target_damage_taken=2,
                       model_damage=(ModelDamage(model_id=casualty.model_id, damage_taken=2),), removed_model_ids=(casualty.model_id,)),
        PhaseChanged(phase="hero"),
        ModelsReturned(unit_id=victim.id, models=(ModelPosition(model_id=casualty.model_id, position=casualty.position,
                                                              angle_degrees=casualty.angle_degrees),)),
        MagicRolled(use=MagicUse(unit_id=actor.id, action="cast", ability_id="scale-orb", target_id=victim.id),
                    dice=(4,4), total=8, outcome="cast_ready"),
        ManifestationPlaced(unit=reserve),
        ManifestationRemoved(unit_id=reserve.id, reserve_id=reserve.summons, cause="banished"),
        Scored(objectives=tuple(point.model_copy(update={"owner": "red"}) if index == 0 else point
                                for index, point in enumerate(initial.objectives)), awarded=Counters(red=1)),
        PhaseChanged(phase="complete"),
    )
    return initial, effects


def build_replay(path: Path, count: int):
    state, effects = scenario(count)
    with path.open("x", encoding="utf-8") as stream:
        append_record(stream, CoreBattleHeader(initial=state))
        for effect in effects:
            command = EndPhase(id=f"scene-fixture-{state.version}", side=state.active_side,
                               window_id=state.window_id, state_version=state.version)
            recorded = RecordedEvent(seq=state.version + 1, effect=effect)
            append_record(stream, Commit(command=command, events=(recorded,), commentary="3C3 scene fixture"))
            state = apply_event(state, recorded)
    return state


def decisions(count: int) -> tuple[Decision, ...]:
    initial = tabletop(count)
    windows = []
    for index in range(8):
        side = "red" if index % 2 == 0 else "blue"
        phase = ("move", "charge", "shooting", "move")[index//2]
        state = initial.model_copy(update={"phase": phase, "active_side": side, "turn": index+1,
                                           "battle_round": index//2+1, "version": 20+index})
        candidates = [unit for unit in state.units if unit.side == side][:3]
        enemies = [unit for unit in state.units if unit.side != side][:3]
        options = []
        for key, (unit, enemy) in enumerate(zip(candidates, enemies)):
            values = {"id": f"bench-{index}-{key}", "side": side, "window_id": state.window_id, "state_version": state.version}
            if phase == "move":
                sign = 1 if side == "red" else -1
                cmd = Move(unit_id=unit.id, destination=(unit.position[0]+sign*.5, unit.position[1]+.45),
                           formation="keep", **values)
                label = f"{unit.id} moves to {cmd.destination}"
            elif phase == "charge":
                cmd = BeginCharge(unit_id=unit.id, **values)
                label = f"{unit.id} rolls to charge"
            else:
                cmd = DeclareAttack(attacker_id=unit.id, target_id=enemy.id, **values)
                label = f"{unit.id} shoots {enemy.id}"
            try:
                Engine(state, Random(11), lambda _: None).submit(cmd)
            except ValueError:
                continue
            options.append(Action(label, cmd))
        end = EndPhase(id=f"bench-{index}-end", side=side, state_version=state.version, window_id=state.window_id)
        Engine(state, Random(11), lambda _: None).submit(end)
        options.append(Action("End phase", end))
        windows.append(Decision(state, side, tuple(options), committed_action={"kind": "benchmark_setup", "step": index}))
    return tuple(windows)
