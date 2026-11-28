"""Official Games Workshop Simplified Chinese terminology for Warhammer Age of Sigmar 4th Edition."""
import re

from .model import State

SIDES: dict[str, str] = {
    "red": "红方",
    "blue": "蓝方",
    "neutral": "中立",
}

FACTIONS: dict[str, str] = {
    "Stormcast Eternals": "雷铸神兵",
    "Skaven": "斯卡文鼠人",
}

UNITS: dict[str, str] = {
    "Gnawhole": "啮洞",
    "Synthetic Stormreach Portal": "风暴传送门（合成）",
    # Stormcast Eternals (雷铸神兵)
    "Knight-Arcanum": "奥法骑士",
    "Liberators": "解放者",
    "Stormstrike Palladors": "风暴圣骑",
    "Lord-Vigilant on Gryph-stalker": "骑乘狮鹫猎手的警戒领主",
    "Lord-Terminos": "终局领主",
    "Lord-Veritant": "真理领主",
    "Knight-Questor": "寻径骑士",
    "Reclusians": "苦修圣徒",
    "Prosecutors": "神罚巡游者",
    # Skaven (斯卡文鼠人)
    "Grey Seer": "灰先知",
    "Clanrats": "氏族鼠",
    "Warplock Jezzails": "次元抬枪小组",
    "Clawlord on Gnaw-beast": "骑乘啮兽的尖爪领主",
    "Warlock Engineer": "工程术士",
    "Rat Ogors": "鼠巨魔",
    "Ratling Warpblaster": "鼠特林次元炮",
    # Synthetic / test manifestations
    "Scale Orb": "显化灵球",
}

ABILITIES: dict[str, str] = {
    "Claw-picked": "精锐爪群",
    "Synchronised Strikes": "协同打击",
    "Volatile Ground": "不稳定地面",
    "Tunnels Through Reality": "穿越现实的地道",
    "The Endless Vermintide": "无尽鼠潮",
    "Splinters of the Vermindoom": "鼠灾裂隙",
    "Warpstone Snipers": "次元石狙击手",
    "Skitterleap": "鼠跃术",
    "Translocation": "神圣转移",
    "Healing Storm": "治疗风暴",
    "Warpstone Shards": "次元石碎片",
    "Ride for Vengeance": "复仇冲锋",
    "Starfall": "群星坠落",
    "Lightning Blast": "闪电爆轰",
    "Thundershock": "震雷冲击",
    "Wither": "凋零术",
    "Warpgale": "次元风暴",
    "Seething Swarm": "沸腾鼠潮",
}

ROLES: dict[str, str] = {
    "Champion": "勇士",
    "Musician": "乐手",
    "Standard Bearer": "旗手",
}

ROLE_MARKERS: dict[str, str] = {
    "Champion": "勇",
    "Musician": "乐",
    "Standard Bearer": "旗",
}

PHASES: dict[str, str] = {
    "start_of_round": "大回合开始",
    "magic_discard": "施法弃骰",
    "magic_chant": "祈祷点选择",
    "magic_relocate": "重设落位",
    "magic_backlash": "次元石反噬",
    "charge_reroll": "冲锋重掷",
    "priority": "优先权",
    "hero": "英雄阶段",
    "move": "移动阶段",
    "shooting": "射击阶段",
    "charge": "冲锋阶段",
    "combat": "近战阶段",
    "attack": "攻击阶段",
    "score": "计分阶段",
    "complete": "对局结束",
    "reaction": "反应窗口",
    "damage": "伤害分配",
    "rally": "集结",
    "maneuver": "机动窗口",
    "fight": "近战激活",
    "magic": "施法窗口",
    "ruling": "裁判裁定",
    "end_turn": "回合末能力",
    "select_damage_pool": "选择伤害池",
    "power_through_place": "强行突破移动",
    "shooting_opponent": "对手射击阶段",
    "charge_opponent": "对手冲锋阶段",
    "opponent_hero": "对手英雄阶段窗口",
    "opponent_move": "对手移动阶段窗口",
}

ORDERS: dict[str, str] = {
    "all_out_attack": "全力进攻",
    "all_out_defence": "全力防御",
    "covering_fire": "掩护射击",
    "counter_charge": "反冲锋",
    "magical_intervention": "法术干预",
    "power_through": "强行突破",
    "endless_vermintide": "无尽鼠潮",
    "rally": "集结",
    "redeploy": "重新部署",
    "guard": "警戒防御",
    "pass": "放弃反应",
}

MANEUVERS: dict[str, str] = {
    "power_through": "强行突破",
    "normal": "普通移动",
    "run": "奔跑",
    "retreat": "撤退",
    "redeploy": "重新部署",
    "pile_in": "群殴移动",
    "charge": "冲锋",
}

STATS: dict[str, str] = {
    "hit": "命中",
    "wound": "致伤",
    "save": "保护",
}

STRIKE_ORDERS: dict[str, str] = {
    "first": "先攻",
    "normal": "正常顺序",
    "last": "后攻",
}

TERRAIN: dict[str, str] = {
    "Low wall": "矮墙",
    "Ruins": "废墟",
    "Flat platform": "平顶高台（掩体）",
    "Unstable ridge": "崎岖岩脊（禁停）",
    "Narrow ledge": "窄缘峭壁（禁停）",
    "Woodland base": "林地底座（掩体/遮蔽）",
}

_SQUAD_PATTERN = re.compile(r"^(Red|Blue)\s+squad\s+(\d+)$", re.IGNORECASE)


def zh_side(side: str | None) -> str:
    if side is None:
        return SIDES["neutral"]
    return SIDES.get(side.lower(), side)


def zh_faction(name: str) -> str:
    return FACTIONS.get(name, name)


def zh_unit_name(name: str) -> str:
    if name in UNITS:
        return UNITS[name]
    if matched := _SQUAD_PATTERN.match(name.strip()):
        prefix = "红方小队" if matched.group(1).lower() == "red" else "蓝方小队"
        return f"{prefix} {matched.group(2)}"
    return name


def zh_ability_name(name: str) -> str:
    return ABILITIES.get(name, name)


def zh_role(role: str) -> str:
    return ROLES.get(role, role)


def zh_roles(roles: tuple[str, ...] | list[str]) -> str:
    return "/".join(zh_role(role) for role in roles)


def zh_role_markers(roles: tuple[str, ...] | list[str]) -> str:
    return "".join(ROLE_MARKERS.get(role, role[:1]) for role in roles)[:3]


def zh_phase(phase: str) -> str:
    if phase in PHASES:
        return PHASES[phase]
    if ":" in phase:
        head, tail = phase.split(":", 1)
        return f"{PHASES.get(head, head)}·{PHASES.get(tail, MANEUVERS.get(tail, tail))}"
    return phase


def zh_order(order: str) -> str:
    return ORDERS.get(order, order.replace("_", " "))


def zh_maneuver(kind: str) -> str:
    return MANEUVERS.get(kind, kind)


def zh_stat(stat: str) -> str:
    return STATS.get(stat, stat)


def zh_strike(order: str) -> str:
    return STRIKE_ORDERS.get(order, order)


def zh_terrain_name(name: str) -> str:
    return TERRAIN.get(name, name)


def unit_label(state: State, unit_id: str | None) -> str:
    if not unit_id:
        return ""
    for unit in state.units:
        if unit.id == unit_id:
            return zh_unit_name(unit.name or unit.id)
    return zh_unit_name(unit_id)


V12_ABILITIES = {
    "ed84-8b06-6ddb-8e45": "Claw-picked",
    "2e6e-9b41-9d38-a395": "Synchronised Strikes",
    "6fab-6d2e-bb4f-7588": "Volatile Ground",
    "a81b-3802-2d67-c5a7": "Tunnels Through Reality",
    "9d13-1e94-8089-8cac": "The Endless Vermintide",
    "splinters_of_the_vermindoom": "Splinters of the Vermindoom",
    "826-ccd8-49f5-d5e8": "Warpstone Snipers",
}


def ability_label(state: State, ability_id: str | None) -> str:
    if not ability_id:
        return ""
    if ability_id in V12_ABILITIES:
        return zh_ability_name(V12_ABILITIES[ability_id])
    pack = getattr(state, "ability_pack", None)
    if getattr(state, "rules_revision", 0) >= 11:
        from .warscroll_v11 import NAMES
        if ability_id in NAMES:
            return zh_ability_name(NAMES[ability_id])
    if pack is not None:
        for entry in pack.entries:
            if entry.id == ability_id:
                return zh_ability_name(entry.name)
        for reserve in pack.reserves:
            if reserve.id == ability_id:
                return zh_unit_name(reserve.name)
    for unit in state.units:
        for ability in unit.abilities:
            if ability.id == ability_id:
                return zh_ability_name(ability.label)
    return zh_ability_name(ability_id)


def zh_tactic(card_id: str) -> str:
    names = {"midline": "中线推进", "wings": "两翼穿插", "charge-and-claim": "接战夺地", "defence": "纵深防守"}
    return names.get(card_id, card_id.replace("_", " ").title())


def zh_tactic_stage(stage: str | None) -> str:
    return {"affray": "初阶", "strike": "进阶", "domination": "终阶", None: "已完成"}[stage]
