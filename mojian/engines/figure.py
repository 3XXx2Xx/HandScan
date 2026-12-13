"""Small, offline SVG subset for handwritten diagrams. No browser or resource loader."""
import math
import random
import re
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw


NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?"
TOKEN = re.compile(NUMBER + r"|[MLHVQCZ]|[^,\s]")
SHAPES = {
    "line": "x1 y1 x2 y2", "path": "d", "polygon": "points", "polyline": "points",
    "rect": "x y width height", "circle": "cx cy r data-marker", "ellipse": "cx cy rx ry",
    "text": "x y text-anchor font-size",
}


def number(token):
    if not re.fullmatch(NUMBER, token) or abs(float(token)) > 100000:
        raise ValueError(f"无效的图形数值：{token[:24]}")
    return float(token)


def paths(tokens):
    """Absolute commands, with implicit repeats and independent subpaths."""
    points, cmd, i = [], None, 0
    while i < len(tokens):
        if tokens[i] in ("M", "L", "H", "V", "Q", "C", "Z"):
            cmd = tokens[i]
            i += 1
        if not cmd or (not points and cmd != "M"):
            raise ValueError("路径应从 M 开始，仅支持大写 M L H V Q C Z")
        if cmd == "Z":
            yield points + [points[0]]
            points, cmd = [], None
            continue
        count = {"M": 2, "L": 2, "H": 1, "V": 1, "Q": 4, "C": 6}[cmd]
        if i + count > len(tokens):
            raise ValueError(f"路径指令 {cmd} 缺少坐标")
        a = list(map(number, tokens[i:i+count]))
        i += count
        if cmd == "M":
            if points:
                yield points
            points, cmd = [tuple(a)], "L"
        elif cmd == "L":
            points.append(tuple(a))
        elif cmd == "H":
            points.append((a[0], points[-1][1]))
        elif cmd == "V":
            points.append((points[-1][0], a[0]))
        else:
            control = [points[-1], *zip(a[::2], a[1::2])]
            for step in range(1, 33):
                t, p = step/32, control
                while len(p) > 1:
                    p = [((1-t)*x+t*u, (1-t)*y+t*v) for (x,y),(u,v) in zip(p,p[1:])]
                points.append(p[0])
    if points:
        yield points


def geometry(tag, node):
    def val(k):
        return number(node.get(k, "0"))

    if tag == "path":
        yield from paths(TOKEN.findall(node.get("d", "")))
    elif tag == "line":
        yield [(val("x1"), val("y1")), (val("x2"), val("y2"))]
    elif tag in ("polyline", "polygon"):
        a = list(map(number, TOKEN.findall(node.get("points", ""))))
        if len(a) < 4 or len(a)%2:
            raise ValueError("折线或多边形需要成对的坐标")
        points = list(zip(a[::2], a[1::2]))
        yield points + points[:1] if tag == "polygon" else points
    elif tag == "rect":
        x, y = val("x"), val("y")
        w, h = val("width"), val("height")
        yield [(x,y), (x+w,y), (x+w,y+h), (x,y+h), (x,y)]
    else:
        x, y = val("cx"), val("cy")
        rx, ry = (val("r"),)*2 if tag == "circle" else (val("rx"), val("ry"))
        yield [(x + rx*math.cos(i*math.pi/48), y + ry*math.sin(i*math.pi/48))
               for i in range(97)]


def pen_runs(coords):
    """Keep smooth curves together; change wrist direction at real corners."""
    run = [coords[0]]
    for point in coords[1:]:
        x, y = run[-1]
        dx, dy = point[0]-x, point[1]-y
        if math.hypot(dx, dy) < 1e-6:
            continue
        if len(run) > 1:
            u, v = x-run[-2][0], y-run[-2][1]
            if u*dx + v*dy < .87 * math.hypot(u, v) * math.hypot(dx, dy):
                yield run
                run = [run[-1]]
        run.append(point)
    if len(run) > 1:
        yield run


def smooth_noise(rng, length, stride):
    """Interpolate random values in units of distance, not SVG vertex count."""
    knots = [rng.uniform(-1, 1) for _ in range(int(length/stride)+2)]

    def at(s):
        t = s/stride
        i = min(int(t), len(knots)-2)
        f = t-i
        return knots[i] + (knots[i+1]-knots[i])*f*f*(3-2*f)
    return at


def trace(run, em, amount, rng, step, clearance, guided=False):
    """Yield distance, pen position and pressure. Preserve the ends of each run."""
    lengths = [math.dist(a,b) for a,b in zip(run, run[1:])]
    total = sum(lengths)
    loop = math.dist(run[0], run[-1]) < 1e-5
    bow = rng.choice((-1,1))*rng.uniform(.006, .015)*min(total, 15*em)
    phase = rng.uniform(0, math.tau)
    wrist = smooth_noise(rng, total, em*rng.uniform(.95, 1.65))
    tip = smooth_noise(rng, total, .16*em)
    pressure = smooth_noise(rng, total, .85*em)
    gain = amount*min(1, total/(2.5*em))
    base = rng.uniform(-.07, .07)
    s = 0.0
    yield 0, run[0], 1 + amount*(base + .15*pressure(0) - (0 if loop else .22))
    for (x,y),(u,v),length in zip(run, run[1:], lengths):
        nx, ny = (y-v)/length, (u-x)/length
        n = math.ceil(length/step)
        for j in range(1,n+1):
            f = j/n
            d = s+length*f
            t = d/total
            # Gentle whole-stroke curvature, wrist drift, then fine tip motion.
            if loop:
                arc = .46*bow*(math.sin(2*math.tau*t+phase)-math.sin(phase))
            else:
                arc = bow*4*t*(1-t)*(1 + .32*math.sin(math.tau*t+phase))
            fade = min(1, d/(.8*em), (total-d)/(.8*em))
            offset = gain*(arc + fade*em*(.061*wrist(d) + .014*tip(d)))
            px, py = x+(u-x)*f, y+(v-y)*f
            if guided and loop:
                offset = gain*(.27*arc + fade*em*(.021*wrist(d) + .009*tip(d)))
            elif guided and len(run) == 2 and total > 1.75*em:
                offset = gain*(.17*arc + fade*em*(.014*wrist(d) + .006*tip(d)))
            offset *= clearance(px, py)
            point = (px + nx*offset, py + ny*offset)
            taper = 0 if loop else .22*max(0, 1-d/(.28*em)) + .45*max(0, 1-(total-d)/(.45*em))
            weight = .36*pressure(d) + .075*tip(d) if guided else .15*pressure(d)
            yield d, point if d < total else run[-1], 1 + amount*(base + weight - taper)
        s += length


def guided_trace(run, em, amount, rng, step, clearance, hand, dashed):
    """Use a straightedge on long strokes and a compass on large closed curves."""
    total = sum(math.dist(a,b) for a,b in zip(run, run[1:]))
    loop = math.dist(run[0], run[-1]) < 1e-5
    if loop and total < 2*em:
        # In particular, do not lose small unfilled circles.
        return trace(run, em, amount, rng, step, clearance)
    straight = len(run) == 2 and total > 1.75*em and not dashed
    if loop:
        k = hand.randrange(len(run)-1)
        run = run[k:-1] + run[:k+1]
    tilt = hand.uniform(-.009, .009)
    light = hand.uniform(.7, .93) if dashed else hand.uniform(.86, 1.08)
    end = hand.uniform(.06, .27)*em*amount
    start = hand.uniform(.015, .16)*em*amount
    if len(run) == 2:
        dx = (run[1][0]-run[0][0])/total
        dy = (run[1][1]-run[0][1])/total
    marks = []
    for d, (x,y), pressure in trace(run, em, amount, rng, step, clearance, guided=True):
        if straight:
            # Mild alignment error, reduced around junctions.
            z = tilt*(d-total*.5)*amount*(.28 + .72*clearance(x,y))
            x, y = x-dy*z, y+dx*z
        elif len(run) == 2 and not dashed:
            # Arrowheads and small marks are drawn by hand.
            t = d/total
            z = amount*min(em, total)*(.04*math.sin(t*math.pi) + .08*(t-.5))
            x, y = x-dy*z, y+dx*z
        marks.append((d, (x,y), pressure*light))
    if straight:
        _, (x,y), p = marks[0]
        marks.insert(0, (-start, (x-dx*start, y-dy*start), .62*p))
        _, (x,y), p = marks[-1]
        for fraction, pressure in ((.52, .66), (1, .28)):
            s = end*fraction
            marks.append((total+s, (x+dx*s, y+dy*s), p*pressure))
    elif loop:
        # The compass lead travels a little past its starting point.
        cx = sum(x for x,y in run[:-1])/(len(run)-1)
        cy = sum(y for x,y in run[:-1])/(len(run)-1)
        over = hand.uniform(.02, .069)*total
        shift = hand.choice((-1,1))*em*.115*amount
        for s, (x,y), p in marks[1:]:
            if s > over:
                break
            f = s/over
            dr = shift*math.sin(f*math.pi*.82)/max(1, math.hypot(x-cx, y-cy))
            marks.append((total+s, (x+(x-cx)*dr, y+(y-cy)*dr), p*(.78-.57*f)))
    return marks


def draw_marker(draw, x, y, radius, pen, kind, amount, rng):
    """Stamp the pen on the double-resolution mask, keeping (x, y) fixed."""
    def dab(u, v, r):
        r = max(.5, 2*r)
        draw.ellipse((2*u-r, 2*v-r, 2*u+r, 2*v+r), fill=255)

    if kind == "dot":
        # Press, drag a short distance, then lift with less pressure.
        angle = rng.uniform(-1.45, .65)
        size = radius*(1 + amount*rng.uniform(-.24, .18))
        drag = amount*rng.uniform(.5, .95)
        for k in range(-5, 6):
            t = k/5
            u = t*size*drag
            v = t*t*size*amount*.28
            width = size*(1 - drag*(.47 + .19*t + .12*t*t))
            dab(x + u*math.cos(angle) - v*math.sin(angle),
                y + u*math.sin(angle) + v*math.cos(angle), width)
        return

    # Two independent strokes pass through the measurement, not a printed glyph.
    tilt = rng.uniform(-.25, .25)*amount
    for direction in (1, -1):
        angle = direction*math.pi/4 + tilt + amount*rng.uniform(-.21, .21)
        length = radius*math.sqrt(2)*(1 + amount*rng.uniform(-.2,.2))
        skew = amount*rng.uniform(-.23,.23)
        bend = amount*rng.uniform(-.26,.26)
        width = min(pen/2, radius*.32)*(1 + amount*rng.uniform(-.22,.22))
        steps = max(16, math.ceil(2*length))
        for k in range(-steps, steps+1):
            t = k/steps
            u, v = length*(t + skew*abs(t)), radius*bend*t*t
            dab(x + u*math.cos(angle) - v*math.sin(angle),
                y + u*math.sin(angle) + v*math.cos(angle),
                width*(1 - amount*(.4*t*t + .25*t)))


def drawing_tool(node, inherited, mode):
    value = node.get("data-tool", inherited)
    if value not in ("ruler", "freehand"):
        raise ValueError('data-tool 请填写 "ruler"（尺规辅助）或 "freehand"（纯手绘）')
    return value if mode == "自动" else mode

def render_figure(source, width, height, em, variation, seed, label, drawing="自动"):
    if len(source) > 48000 or "<!" in source or "<?" in source:
        raise ValueError("请使用简短的纯 SVG 图块，不含声明或外部引用")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise ValueError(f"图块 XML 有误：{exc}") from exc
    def name(node):
        return node.tag.removeprefix("{http://www.w3.org/2000/svg}")

    box = TOKEN.findall(root.get("viewBox", ""))
    if name(root) != "svg" or len(box) != 4 or len(root) > 256:
        raise ValueError('请用 <svg viewBox="0 0 360 240"> 包裹不超过 256 个图元')
    if set(root.attrib) - {"viewBox", "width", "height", "fill", "stroke", "stroke-width", "data-tool"}:
        raise ValueError("svg 根元素请只指定 viewBox、尺寸、线条属性和 data-tool")
    mode = {"自动": "自动", "纯手绘": "freehand", "尺规辅助": "ruler"}.get(drawing)
    if mode is None:
        raise ValueError("作图方式无效")
    default_tool = drawing_tool(root, "freehand", mode)
    ox, oy, w, h = map(number, box)
    if min(w,h) < 1 or max(w/h,h/w) > 12:
        raise ValueError("请检查图块 viewBox 的宽高与比例")
    scale = min(width/w, height/h, 20*em/w, 13*em/h)
    image = Image.new("RGBA", (round(w*scale), round(h*scale)))
    # Draw at double resolution so pressure changes survive rounding to pixels.
    mask = Image.new("L", (image.width*2, image.height*2))
    draw = ImageDraw.Draw(mask)
    rng = random.Random(seed)
    hand = random.Random(f"{seed}:guide")
    budget = 60000
    amount = variation/100

    strokes = []
    # Protect T-junctions and arrow tips, even when their long edge is drawn first.
    # Index endpoints by neighbourhood to avoid testing every pair of paths.
    anchors = {}
    radius = 1.55*em

    def register(x, y):
        cx, cy = math.floor(x/radius), math.floor(y/radius)
        for a in range(cx-1, cx+2):
            for b in range(cy-1, cy+2):
                anchors.setdefault((a,b), set()).add((x,y))

    def clearance(x, y):
        nearby = anchors.get((math.floor(x/radius), math.floor(y/radius)))
        if not nearby:
            return 1.0
        f = min(1, min(math.hypot(x-u, y-v) for u,v in nearby)/radius)
        return f*f*(3-2*f)

    def stroke(runs, pen, dash, guided):
        nonlocal budget
        step = (.059 if guided else .075)*em
        if dash:
            step = min(step, min(dash)/(6 if guided else 5))
        step = max(1, step)
        tick = 1
        on = True
        remaining = 0
        for run in runs:
            budget -= sum(math.ceil(math.dist(a,b)/step) for a,b in zip(run,run[1:]))
            if budget < 0:
                raise ValueError("图形过于复杂或坐标超出画布过多，请简化路径")
            last = None
            if guided:
                on, remaining, tick = True, 0, 1
                marks = guided_trace(run, em, amount, rng, step, clearance, hand, bool(dash))
            else:
                marks = trace(run, em, amount, rng, step, clearance)
            for distance, (x,y), pressure in marks:
                p = (round(2*x),round(2*y))
                if last is not None:
                    if dash:
                        if remaining <= 0:
                            if guided:
                                jitter = hand.uniform(-.52, .51)
                                tick = 1 + amount*hand.uniform(-.27, .25)
                            else:
                                jitter = rng.uniform(-.26, .26)
                            remaining += max(step if guided else 1, dash[0 if on else 1]*(1 + amount*jitter))
                        remaining -= distance-prev
                    if on:
                        width = max(1, round(pen*tick*(weight+pressure)))
                        draw.line([last,p], fill=255, width=width)
                        r = (width-1)/2
                        draw.ellipse((p[0]-r,p[1]-r,p[0]+r,p[1]+r), fill=255)
                    if dash and remaining <= 0:
                        on = not on
                last, prev, weight = p, distance, pressure

    for i, node in enumerate(root):
        tag = name(node)
        if tag not in SHAPES or len(node):
            raise ValueError(f"图块不支持 <{tag}> 或嵌套元素，请改用基本图元")
        guided = drawing_tool(node, default_tool, mode) == "ruler" and amount > 0
        extra = set(node.attrib) - set(SHAPES[tag].split()) - {"data-tool",
            "stroke", "stroke-width", "stroke-dasharray", "fill", "stroke-linecap", "stroke-linejoin"}
        if extra:
            raise ValueError(f"图块不支持属性 {sorted(extra)[0]}")
        if tag == "text":
            s = (node.text or "").strip()
            if not 0 < len(s) <= 128 or ("$" in s and not re.fullmatch(r"\$[^$]+\$", s)):
                raise ValueError("标注请用短文字或完整的 $公式$")
            align = node.get("text-anchor", "start")
            if align not in ("start", "middle", "end"):
                raise ValueError("text-anchor 请用 start、middle 或 end")
            size = number(node.get("font-size", "16"))*scale
            ink = label(s, round(min(em*1.35, max(em*.62, size))), i)
            bounds = ink.getbbox()
            if not bounds:
                raise ValueError(f"无法绘制图形标注：{s}")
            ink = ink.crop(bounds)
            x = (number(node.get("x", "0"))-ox)*scale
            y = (number(node.get("y", "0"))-oy)*scale
            x -= {"start":0, "middle":.5, "end":1}[align]*ink.width
            if x < -1 or x+ink.width > image.width+1 or y > image.height+1 or y-ink.height < -1:
                raise ValueError(f"标注 {s} 超出画布，请向内移动或扩大 viewBox")
            if guided:
                wobble = random.Random(f"{seed}:mark:{i}")
                angle = wobble.uniform(-8, 8)*amount
                turned = ink.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
                if turned.width <= image.width and turned.height <= image.height:
                    ink = turned
                x += wobble.uniform(-.25, .25)*em*amount
                y += wobble.uniform(-.18, .2)*em*amount
                if y < em*1.55 and (x < .16*image.width or x > .84*image.width):
                    y -= em*.25*amount
                x = max(0, min(image.width-ink.width, x))
                y = max(ink.height, min(y, image.height))
            image.alpha_composite(ink, (round(x),round(y)-ink.height))
            continue
        pen = node.get("stroke-width", root.get("stroke-width", "1.35"))
        pen = round(max(1, min(.25*em, number(pen)*scale)))
        dash = node.get("stroke-dasharray", "none")
        dash = [] if dash == "none" else [number(v)*scale for v in TOKEN.findall(dash)]
        if dash and (len(dash) != 2 or min(dash) <= 0):
            raise ValueError("虚线请设置两个正数，如 stroke-dasharray=\"6 4\"")
        if tag in ("circle", "ellipse"):
            cx = (number(node.get("cx", "0"))-ox)*scale
            cy = (number(node.get("cy", "0"))-oy)*scale
            register(cx, cy)
        filled = node.get("fill") in ("black", "#000", "#000000")
        if tag == "circle":
            r = number(node.get("r", "0"))*scale
            marker = node.get("data-marker")
            if marker is None and filled and 0 < r < .18*em and not dash:
                marker = "dot"
            if marker is not None:
                if marker not in ("dot", "cross") or not 0 < r <= em:
                    raise ValueError("数据标记 data-marker 请用 dot 或 cross，半径应为正且不超过一个字高")
                draw_marker(draw, cx, cy, r, pen, marker, amount, random.Random(f"{seed}:point:{i}"))
                continue
        for points in geometry(tag, node):
            coords = [((x-ox)*scale, (y-oy)*scale) for x,y in points]
            runs = list(pen_runs(coords))
            for run in runs:
                register(*run[0])
                register(*run[-1])
            if len(coords) >= 3 and filled:
                draw.polygon([(x*2,y*2) for x,y in coords], fill=255)
            strokes.append((runs, pen, dash, guided))
    for runs, pen, dash, guided in strokes:
        stroke(runs, pen, dash, guided)
    layer = Image.new("RGBA", image.size)
    layer.putalpha(mask.resize(image.size, Image.Resampling.LANCZOS))
    image = Image.alpha_composite(layer, image)
    if not image.getbbox():
        raise ValueError("图块没有可见内容，请检查图元和 viewBox")
    if amount and default_tool == "ruler":
        # Align the whole drawing, not individual labels, and avoid edge clipping.
        x0, y0, x1, y1 = image.getbbox()
        if min(x0, y0, image.width-x1, image.height-y1) > max(image.size)*.01:
            image = image.rotate(amount*hand.choice((-1,1))*.85, resample=Image.Resampling.BICUBIC)
    return image
