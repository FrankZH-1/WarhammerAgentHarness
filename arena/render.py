from io import BytesIO
from math import atan2, cos, pi, sin
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from shapely import union_all
from shapely.geometry import Point as GeoPoint, box

from . import season_v10
from .i18n import zh_phase, zh_role_markers, zh_side, zh_tactic, zh_tactic_stage, zh_unit_name
from .model import Point, State
from .squadplay import occupied_models
from .visuals import ActionCue

PALETTE = {"red": ("#842d39", "#f8dcdf"), "blue": ("#225778", "#d9ebf4")}
ACTION_COLORS = {"shoot": "#a03d22", "fight": "#a03d22", "charge": "#a63b5b", "spell": "#683fa2", "summon": "#683fa2"}
LANDMARKS = (("掩体", "#99733e"), ("遮蔽", "#695094"), ("禁停区", "#b64f3c"), ("高台", "#536784"))
CJK_FONTS = (
    Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    Path("/System/Library/Fonts/STHeiti Light.ttc"),
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in CJK_FONTS:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def render(state: State, path: Path, *, focus_unit_id: str | None = None, action_cue: ActionCue | None = None) -> None:
    draw_table(state, focus_unit_id=focus_unit_id, action_cue=action_cue).save(path)


def render_png(state: State, *, focus_unit_id: str | None = None, action_cue: ActionCue | None = None) -> bytes:
    stream = BytesIO()
    draw_table(state, focus_unit_id=focus_unit_id, action_cue=action_cue).save(stream, format="PNG")
    return stream.getvalue()


def draw_table(state: State, *, focus_unit_id: str | None = None, action_cue: ActionCue | None = None) -> Image.Image:
    width, height = 1024, 768
    image = Image.new("RGB", (width, height), "#ecf0ed")
    draw = ImageDraw.Draw(image)
    title = _font(22)
    label = _font(13)
    small = _font(11)
    ink = "#23352e"
    scale = min(740 / state.board.width, 626 / state.board.height)
    season = state.battleplan.season if season_v10.is_season(state) else None
    left, top = 35, 108 if season else 91

    def pixel(point: Point) -> Point:
        x, y = point
        return left + x * scale, top + (state.board.height - y) * scale

    def circle(point: Point, radius: float) -> tuple[float, float, float, float]:
        x, y = pixel(point)
        r = radius * scale
        return x - r, y - r, x + r, y + r

    def outline(geometry, color, thickness):
        if geometry.geom_type == "Polygon":
            draw.line([pixel(point) for point in geometry.exterior.coords], fill=color, width=thickness)
            for ring in geometry.interiors:
                draw.line([pixel(point) for point in ring.coords], fill=color, width=thickness)
        elif geometry.geom_type in {"LineString", "LinearRing"} and not geometry.is_empty:
            draw.line([pixel(point) for point in geometry.coords], fill=color, width=thickness)
        elif hasattr(geometry, "geoms"):
            for item in geometry.geoms:
                outline(item, color, thickness)

    dimensions = f'{state.board.width:g}" × {state.board.height:g}"'
    draw.text((left, 16), f"{season.name if season else '战局态势图'}  /  {dimensions}", fill=ink, font=title)
    draw.text((left, 47), f"{zh_phase(state.phase)}   事件 {state.version}   |   红方 {state.vp.red} : {state.vp.blue} 蓝方",
              fill=ink, font=label)
    right, bottom = pixel((state.board.width, 0))
    draw.rectangle((left, top, right, bottom), fill="#fbfcf7", outline="#9baa9f")
    if season:
        for zone in season.territories:
            draw.polygon([pixel(point) for point in zone.vertices], fill=PALETTE[zone.side][1], outline=PALETTE[zone.side][0])
        draw.text((left, 69), f"主分 {state.primary_vp.red}:{state.primary_vp.blue}   ·   "
                  f"战术分 {state.tactic_vp.red}:{state.tactic_vp.blue}   ·   "
                  f"劣势方 {zh_side(state.round_underdog) if state.round_underdog else '无'}", fill=ink, font=small)
    for axis, end in enumerate((state.board.width, state.board.height)):
        ticks = sorted({*range(0, int(end) + 1, 6), end})
        for i, value in enumerate(ticks):
            if i == len(ticks) - 2 and end - value < 2.5:
                continue
            text = f"{value:g}"
            if axis == 0:
                x, _ = pixel((value, 0))
                draw.line((x, top, x, bottom), fill="#dce5de")
                for y, anchor in ((top - 6, "mb"), (bottom + 7, "mt")):
                    draw.text((x, y), text, fill=ink, font=small, anchor=anchor)
            else:
                _, y = pixel((0, value))
                draw.line((left, y, right, y), fill="#dce5de")
                for x, anchor in ((left - 6, "rm"), (right + 6, "lm")):
                    draw.text((x, y), text, fill=ink, font=small, anchor=anchor)

    for obstacle in state.board.obstacles:
        draw.polygon([pixel(point) for point in obstacle.vertices], fill="#c1b8a7", outline="#77644f")
    for region in state.board.terrain:
        vertices = [pixel(point) for point in region.vertices]
        if region.elevation:
            draw.polygon(vertices, fill="#e2e8ef")
        if region.cover:
            draw.polygon(vertices, fill="#eee4cc" if not region.elevation else "#e3e4dc")
        color = LANDMARKS[2][1] if region.blocks_landing else LANDMARKS[3][1] if region.elevation else LANDMARKS[0][1] if region.cover else "#6e8761"
        draw.line([*vertices, vertices[0]], fill=color, width=3 if region.blocks_landing else 2)
        if region.obscuring:
            for p1, p2 in zip(vertices, (*vertices[1:], vertices[0])):
                x0, y0 = p1
                dx, dy = p2[0] - x0, p2[1] - y0
                steps = max(1, int((dx * dx + dy * dy) ** .5 / 7))
                for step in range(0, steps, 2):
                    lo, hi = step / steps, min(step + 1, steps) / steps
                    draw.line((x0 + dx * lo, y0 + dy * lo, x0 + dx * hi, y0 + dy * hi), fill=LANDMARKS[1][1], width=3)
        if region.elevation:
            x, y = min(vertices)
            draw.text((x + 4, y + 4), f'+{region.elevation:g}"', fill=ink, font=small)

    if season:
        for zone in season.deployment_zones:
            vertices = [pixel(point) for point in zone.vertices]
            for a, b in zip(vertices, (*vertices[1:], vertices[0])):
                dx, dy = b[0] - a[0], b[1] - a[1]
                steps = max(1, int((dx * dx + dy * dy) ** .5 / 5))
                for step in range(0, steps, 2):
                    draw.line((a[0] + dx * step / steps, a[1] + dy * step / steps,
                               a[0] + dx * (step + 1) / steps, a[1] + dy * (step + 1) / steps),
                              fill=PALETTE[zone.side][0], width=2)
        draw.text((left, bottom + 28), "实色区域为领地，虚线为部署边界", font=small, fill=ink)
    bounds = []
    owners = {point.objective_id: point.owner for point in state.objectives}
    for objective in state.board.objectives:
        owner = owners.get(objective.id)
        color = PALETTE[owner][0] if owner is not None else "#697563"
        draw.ellipse(circle(objective.center, objective.display_radius), outline=color, width=2)
        if season:
            draw.ellipse(circle(objective.center, objective.marker_diameter_mm / 50.8), fill=color, outline="#ffffff")
        x, y = pixel(objective.center)
        pos = (x, y + objective.display_radius * scale + 2)
        draw.text(pos, objective.id, fill=color, font=small, anchor="mt")
        bounds.append(draw.textbbox(pos, objective.id, font=small, anchor="mt"))

    living = sorted((unit for unit in state.units if unit.on_field), key=lambda unit: (unit.side, unit.id))
    codes = {}
    side_count = {"red": 0, "blue": 0}
    shapes = {}
    for unit in living:
        side_count[unit.side] += 1
        codes[unit.id] = f"{unit.side[0].upper()}{side_count[unit.side]:02}"
        shapes[unit.id] = occupied_models(unit)
    focus = next((unit for unit in living if unit.id == focus_unit_id), None)
    if focus:
        focus_shapes = [row[3] for row in shapes[focus.id]]
        reach = getattr(getattr(state, "battleplan", None), "combat_range", 3.0)
        limits = box(0, 0, state.board.width, state.board.height)
        outline(union_all([shape.buffer(reach) for shape in focus_shapes]).boundary.intersection(limits), "#ae8037", 2)
        outline(GeoPoint(focus.position).buffer(focus.move).boundary.intersection(limits), "#327f6b", 1)

    for unit in living:
        color = PALETTE[unit.side][0]
        if unit.terrain_profile:
            terrain_color = "#765a9e" if unit.terrain_profile.impassable else "#b08544"
            vertices = [pixel(point) for point in shapes[unit.id][0][3].exterior.coords]
            draw.polygon(vertices, fill=terrain_color)
            draw.line(vertices, fill=color, width=3)
            draw.text(pixel(unit.position), zh_unit_name(unit.name), font=small, fill="#ffffff", anchor="mm")
        for index, (_, pos, _, shape) in enumerate(shapes[unit.id]):
            if not unit.terrain_profile:
                draw.polygon([pixel(point) for point in shape.exterior.coords], fill=color,
                             outline="#ffd15c" if unit is focus else "#ffffff")
            x0, y0, x1, y1 = shape.bounds
            bounds.append((*pixel((x0, y1)), *pixel((x1, y0))))
            if unit is focus and unit.models:
                roles = unit.living_models[index].roles
                if roles:
                    draw.text(pixel(pos), zh_role_markers(roles), fill="#ffffff", font=small, anchor="mm")

    if action_cue is not None and action_cue.source != action_cue.target:
        start, end = pixel(action_cue.source), pixel(action_cue.target)
        color = ACTION_COLORS.get(action_cue.kind, "#14755f")
        angle = atan2(end[1] - start[1], end[0] - start[0])
        draw.line((start, end), fill="#f7f2e3", width=5)
        draw.line((start, end), fill=color, width=2)
        draw.polygon([end, *((end[0] - 12*cos(angle+a),end[1] - 12*sin(angle+a)) for a in (pi/6,-pi/6))], fill=color)


    def intersects(a,b):
        return a[0] < b[2]+2 and a[2]+2 > b[0] and a[1] < b[3]+2 and a[3]+2 > b[1]

    overflow = []
    for unit in sorted(living, key=lambda unit: (unit.id != focus_unit_id, codes[unit.id])):
        code = codes[unit.id]
        x0 = min(row[3].bounds[0] for row in shapes[unit.id])
        x1 = max(row[3].bounds[2] for row in shapes[unit.id])
        y0 = min(row[3].bounds[1] for row in shapes[unit.id])
        y1 = max(row[3].bounds[3] for row in shapes[unit.id])
        lx, ty = pixel((x0, y1))
        rx, by = pixel((x1, y0))
        candidates = (((lx+rx)/2,ty-4,"mb"), ((lx+rx)/2,by+4,"mt"), (lx-4,(ty+by)/2,"rm"),
                      (rx+4,(ty+by)/2,"lm"), (lx,ty-9,"lb"), (rx,by+9,"rt"))
        for x,y,anchor in candidates:
            rect = draw.textbbox((x,y),code,font=small,anchor=anchor)
            if rect[0]<left or rect[2]>right or rect[1]<top or rect[3]>bottom or any(intersects(rect, other) for other in bounds):
                continue
            draw.text((x,y),code,fill=PALETTE[unit.side][0],font=small,anchor=anchor,stroke_width=1,stroke_fill="#ffffff")
            bounds.append(rect)
            break
        else:
            overflow.append(code)

    side_x = 819
    draw.text((side_x, 90), "地形与目标点", font=label, fill=ink)
    for i, (name, color) in enumerate((*LANDMARKS, ("红方目标点", PALETTE["red"][0]),
                                        ("蓝方目标点", PALETTE["blue"][0]), ("中立目标点", "#697563"))):
        y = 116+i*15
        draw.line((side_x,y+5,side_x+16,y+5), fill=color,width=3)
        draw.text((side_x+21,y), name, font=small,fill=ink)
    has_faction_terrain = any(unit.terrain_profile for unit in living)
    if has_faction_terrain:
        draw.text((side_x, 225), "赭色：可穿越地形  紫色：不可穿越", font=small, fill=ink)
    if focus:
        focus_y = 241 if has_faction_terrain else 231
        focus_name = zh_unit_name(focus.name or focus.id)
        draw.text((side_x, focus_y), f"当前焦点 {codes[focus.id]}·{focus_name}"[:18], font=small, fill=ink)
        draw.text((side_x, focus_y + 16), "金圈：交战范围  绿圈：移动参考", font=small, fill=ink)
    draw.text((side_x, 273), "参战单位" + (" · *见列表" if overflow else ""), font=label, fill=ink)
    for i, unit in enumerate(living[:56]):
        code = codes[unit.id]
        name = zh_unit_name(unit.name or unit.id)
        pos = (side_x + (i // 28) * 101, 296 + (i % 28) * 16)
        draw.text(pos, f"{code}{'*' if code in overflow else ' '} {name}"[:16 if len(living) <= 28 else 9],
                  fill=PALETTE[unit.side][0], font=small)
    if season:
        for index, side in enumerate(("red", "blue")):
            x = left + 365 * index
            draw.text((x, bottom + 52), f"{zh_side(side)} 战术卡", fill=PALETTE[side][0], font=label)
            for row_index, row in enumerate(item for item in state.tactics if item.side == side):
                next_stage = season_v10.STAGES[row.completed] if row.completed < 3 else None
                draw.text((x, bottom + 72 + 19 * row_index),
                          f"{zh_tactic(row.card_id)}  {row.completed}/3  {zh_tactic_stage(next_stage)}",
                          fill=ink, font=small)
    return image
