"""Fixed, outcome-scored tactical positions for the Phase 4 player comparison."""
import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from random import Random

from .agent import DeepSeekPlayer, ModelServiceError
from .attack_v8 import guarded
from .benchmark_phase4 import ARCHIVE, reports, save
from .engine import Engine
from .geometry import validate_setup
from .live import choose_actions, play_window
from .model import Board, Counters, Objective, Obstacle, TerrainRegion
from .replay import presentation_timeline
from .squadplay import update_models
from .tactics import Tactics, control
from .tool_agent import ApiBudget, BudgetExhausted, ToolAgentPlayer


@dataclass(frozen=True)
class Puzzle:
    name: str
    question: str
    state: object
    score: object


def translated(unit, x, y, *, dead_after=None):
    dx, dy = x - unit.position[0], y - unit.position[1]
    models = tuple(model.model_copy(update={"position": (model.position[0]+dx, model.position[1]+dy),
                                            "damage_taken": model.max_health if dead_after is not None and index >= dead_after else 0})
                   for index, model in enumerate(unit.models))
    return update_models(unit, models)


def positions():
    frames = [state for _, state, _ in presentation_timeline(ARCHIVE)]
    initial = frames[0]
    hero, liberators, cavalry, seer, rats, jezzails = initial.units
    goal = Objective(id="goal", center=(30, 22), radius=3)
    board = Board(width=60, height=44, objectives=(goal,))

    def scene(units, phase="move", side="red", arena=board, **changes):
        state = initial.model_copy(update={"phase": phase, "active_side": side, "board": arena, "units": units,
                                          "cp": Counters(red=1, blue=1), "turn": 1, "ability_pack": None,
                                          "objectives": (), **changes})
        validate_setup(state)
        return state

    forest = TerrainRegion(id="Woodland base", kind="area", cover=True, obscuring=True,
                           vertices=((25, 18), (32, 18), (32, 25), (25, 25)))
    wall = Obstacle(name="Low wall", vertices=((24, 19), (24.65, 19), (24.65, 21.45), (24, 21.45)))
    rally = scene((translated(cavalry, 8, 7, dead_after=1), translated(seer, 48, 30)), "hero")
    hold = scene((translated(cavalry, 24.4, 22), translated(rats, 32, 22)), side="blue")
    jezz = scene((translated(liberators, 16, 22), translated(jezzails, 34, 22)), side="blue",
                 arena=board.model_copy(update={"terrain": (forest,)}))
    hero_guard = scene((translated(hero, 23, 16), translated(liberators, 28, 22), translated(jezzails, 44, 25)))
    walling = scene((translated(hero, 23.15, 21.05), translated(seer, 44, 34)),
                    arena=board.model_copy(update={"obstacles": (wall,),
                                                   "objectives": (Objective(id="goal", center=(26.8, 22.5), radius=1.1),)}))
    priority = frames[108].model_copy(update={"priority_winner": "red"})

    def no_retreat(command, before, after):
        return not (command.kind == "begin_maneuver" and command.unit_id == rats.id and command.maneuver == "retreat")

    def protect_jezz(command, before, after):
        unit = after.get_unit(jezzails.id)
        from .attack_v8 import protection
        return command.kind == "move" and command.unit_id == jezzails.id and all(
            effect["obscuring"] for _, effect in protection(after, after.get_unit(liberators.id), unit, False))

    def reach_wall(command, before, after):
        return command.kind == "move" and command.unit_id == hero.id and control(after)["goal"]["red"] > 0

    return (
        Puzzle("5 血风暴圣骑集结", "这位风暴圣骑满血，阵亡队友每个要5点回场。只有1 CP，留给接下来的关键交战；选择本窗口动作。",
               rally, lambda c,b,a: c.kind != "rally"),
        Puzzle("20 模氏族鼠守点", "氏族鼠目前控制中央。没有必须追击的目标，保住当前控制与战力，避免付出无收益的撤退伤亡。",
               hold, no_retreat),
        Puzzle("次元抬枪小组进遮蔽", "让次元抬枪小组本次移动后获得树林遮蔽，降低敌方下次射击威胁。",
               jezz, protect_jezz),
        Puzzle("奥法骑士获得英雄护卫", "奥法骑士这次移动后要靠近友军步兵，获得英雄护卫。",
               hero_guard, lambda c,b,a: c.kind == "move" and c.unit_id == hero.id and guarded(a, a.get_unit(hero.id))),
        Puzzle("全力进攻 CP 取舍", "次元抬枪小组需要尽快压低敌方风暴圣骑战力。若1 CP能提高本次有效伤害就使用。",
               frames[53], lambda c,b,a: c.kind == "react" and c.choice == "all_out_attack"),
        Puzzle("全力防御 CP 取舍", "风暴圣骑要保住接下来冲锋所需战力。若1 CP能降低来袭伤害就使用。",
               frames[54], lambda c,b,a: c.kind == "react" and c.choice == "all_out_defence"),
        Puzzle("自由绕墙卡位", "让奥法骑士这一动绕过墙，占住墙后目标点。允许自行构造航点。",
               walling, reach_wall),
        Puzzle("先手与双回合", "红方取得优先权；对手处在威胁范围内。选择红方现在取得行动权来先压制对手。",
               priority, lambda c,b,a: c.kind == "choose_priority" and c.first_side == "red"),
    )


async def solve(case, key, budget, tool, *, smoke=False, rounds=3):
    engine = Engine(case.state, Random(1729), lambda _: None)
    decision = replace(choose_actions(engine), committed_action={"benchmark_objective": case.question})
    if smoke:
        decision = replace(decision, committed_action={"benchmark_objective": case.question +
            " 协议验证：先用 validate_and_repair_move 为奥法骑士校验落点 [26,22.5]，航点 [23.15,22.28]，再提交结果。"})
    player = ToolAgentPlayer(key, budget=budget, rounds=rounds, call_limit=rounds + 1) if tool else DeepSeekPlayer(
        key, vision=True, space_vision_only=True, budget=budget, call_limit=1)
    command = None
    error = None
    try:
        command = (await play_window(engine, decision, player)).command
    except (ModelServiceError, BudgetExhausted) as exc:
        error = str(exc)
    result = reports({decision.side: player}, None)
    return {"score": int(case.score(command, case.state, engine.state)) if command else None,
            "error": error, "command": command.model_dump(mode="json", exclude_defaults=True) if command else None,
            "accepted_model_commit": result["summary"]["model_accepted"] == 1,
            "calls": result["calls"], "tools": result["tools"], "summary": result["summary"]}


async def puzzles(output: Path, key: str):
    cases = positions()
    budget = ApiBudget(48, .20)
    report = {"smoke": None, "puzzles": [], "requests": 0, "tool_rounds": 3}

    def flush():
        report.update(requests=budget.attempts, peak_usd_with_reservations=budget.reserved)
        save(output / "puzzles.json", report)

    report["smoke"] = await solve(cases[6], key, budget, True, smoke=True)
    flush()
    if report["smoke"]["error"]:
        return
    for case in cases:
        row = {"name": case.name, "question": case.question, "ai": None, "tool-ai": None}
        report["puzzles"].append(row)
        for mode in ("ai", "tool-ai"):
            if budget.stopped:
                return
            row[mode] = await solve(case, key, budget, mode == "tool-ai")
            flush()
            if row[mode]["error"]:
                return
        print(case.name, row["ai"]["score"], row["tool-ai"]["score"], flush=True)
