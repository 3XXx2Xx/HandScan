"""Standalone Python 3.12 worker; launched with the upstream checkout as cwd."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import json
import re
import sys

MTH = Path.cwd()


def blocks(text):
    # Keep ordinary lines literal, including list markers and punctuation.
    start = None
    for number, line in enumerate(text.splitlines(), 1):
        if start is not None:
            if '$$' not in line:
                formula.append(line)
                continue
            end, _, rest = line.partition('$$')
            if rest.strip():
                raise ValueError(f'第 {number} 行：独立公式的结束符 $$ 后请换行。')
            yield start, 'display', '\n'.join(formula + [end]).strip()
            start = None
        elif line.strip() == '---':
            yield number, 'page', None
        elif line.lstrip().startswith('$$'):
            body, close, rest = line.lstrip()[2:].partition('$$')
            if close:
                if rest.strip():
                    raise ValueError(f'第 {number} 行：请将 $$ 公式单独成行。')
                yield number, 'display', body.strip()
            else:
                start, formula = number, [body]
        else:
            parts = re.split(r'(?<!\\)\$', line)
            if len(parts) % 2 == 0:
                raise ValueError(f'第 {number} 行：行内公式缺少配对的 $，普通美元符号请写成 \\$。')
            if any(not item.strip() for item in parts[1::2]):
                raise ValueError(f'第 {number} 行：行内公式内容为空，$$ 公式请单独成行。')
            yield number, 'line', parts
    if start is not None:
        raise ValueError(f'第 {start} 行：独立公式缺少结束符 $$。')


def write_pages(archive, text, size, spacing, variation, seed, dimensions, margin, top, bottom,
                font_path=None, density='自然'):
    from dataclasses import replace
    sys.path.insert(0, str(MTH / 'src'))
    import numpy as np
    from PIL import Image
    from markdown_to_handwrite.config import load_config
    from markdown_to_handwrite.handwriting import HandwritingEngine
    from markdown_to_handwrite.markdown_parser import InlinePart
    from markdown_to_handwrite.renderer import ReportRenderer
    from markdown_to_handwrite.math_renderer import LatexRenderError, FormulaRenderer

    class Renderer(ReportRenderer):
        def _report_formula_error(self, latex, error):
            # Upstream normally substitutes a blank image on inline syntax errors.
            raise error

    cfg = load_config(MTH / 'examples/config.json')
    cfg.background.style = 'plain'
    pen = cfg.handwriting
    scale = 2 if size <= 56 else 1
    width, height = (n * scale for n in dimensions)
    rows = (dimensions[1] - bottom - top - 1) // spacing
    pitch, em, left, origin = (n * scale for n in (spacing, size, margin, top))
    available = width - 2*left
    pen.body_font_pt = em * 72 / cfg.page.dpi
    pen.math_font_pt = pen.body_font_pt * 1.1
    pen.seed = seed if variation else 0
    pen.dry_brush_probability = 0
    factor = variation / 68
    # The same fine, low-jitter strokes draw formulas in both modes.
    pen.sdt_stroke_width = 12.4
    pen.sdt_coordinate_jitter = .32 * factor
    pen.sdt_width_jitter = .045
    pen.elastic_strength_ratio = .005
    pen.ink_density_jitter = .025
    pen.math_rule_jitter_ratio = .009
    pen.math_rule_wobble_ratio = .006
    pen.math_rule_tilt_ratio = .014
    pen.word_spacing_px = .03 * em
    pen.perturb_x_sigma_px = pen.perturb_y_sigma_px = .015*em*factor
    for attr in ('advance_jitter_sigma_ratio', 'perturb_theta_sigma', 'math_perturb_y_sigma_ratio',
                 'sdt_width_jitter', 'elastic_strength_ratio', 'baseline_wave_amplitude_ratio',
                 'stroke_weight_variation_sigma_ratio', 'ink_density_jitter', 'math_rule_tilt_ratio',
                 'math_rule_wobble_ratio', 'math_rule_jitter_ratio'):
        setattr(pen, attr, getattr(pen, attr)*factor)
    renderer = Renderer(cfg, base_dir=MTH)
    if not renderer.engine.uses_sdt_trajectories:
        raise RuntimeError('轨迹字库不可用，请检查 MarkdownToHandwrite 的 SDT 资源。')
    if font_path:
        # FormulaRenderer retains its own SDT engine. Replace only the body
        # renderer, so glyph measurement and drawing use the same font.
        body = replace(pen, sdt_trajectory_enabled=False, font_path=font_path,
                       word_spacing_px=0, elastic_strength_ratio=.011*factor,
                       perturb_theta_sigma=.031*factor)
        renderer.engine = HandwritingEngine(body, reference_size_px=em)
        if Path(renderer.engine.font_path) != Path(font_path):
            raise RuntimeError(f'正文未能加载指定字体：{font_path}')
    page = Image.new('L', (width, height), 255)
    row = 0

    def flush():
        nonlocal row
        if row:
            with archive.open(f'{len(archive.namelist())+1}.png', 'w') as stream:
                page.save(stream, format='PNG')
            page.paste(255, (0, 0, width, height))
            row = 0

    # Tight and natural use the ink bounds; loose retains the former centred layout.
    compact = density == '紧凑'
    loose = density == '宽松'
    math_size = round(em * (1 if compact else 1.1))
    indent = round(em * (1 if compact else 2.5))

    def place(image, inset=None):
        nonlocal row
        display = inset is not None
        if not display:
            box = image.getbbox()
            if not box:
                return
            image = image.crop(box)
        if not display and pitch < image.height <= pitch * 1.12:
            image = image.resize((image.width, pitch-2*scale), Image.Resampling.LANCZOS)
        count = (image.height + pitch - 1)//pitch
        if display:
            gap = round(.4*pitch) if loose else (2 if compact else 4)*scale
            count = (image.height + gap + pitch-1)//pitch
            # A few pixels of overshoot shouldn't cost an entire extra row.
            target = (count-1)*pitch - gap
            if not loose and target >= image.height*(.87 if compact else .94):
                image = image.resize((round(image.width*target/image.height), target), Image.Resampling.LANCZOS)
                count -= 1
        if count > rows:
            raise ValueError('单个公式或文字行超过一页，请减小字号或拆分公式')
        if row + count > rows:
            flush()
        spare = count*pitch - image.height
        offset = max(0, spare - 2*scale)
        x = left
        if display:
            x += inset
        if display and (count > 1 or loose):
            # Avoid heavy intersections, but never add a row solely to clear a rule.
            ink = np.asarray(image.getchannel('A'), dtype=float).sum(axis=1)
            indices = np.arange(image.height)
            def cost(dy):
                phase = (indices+dy) % pitch
                distance = np.minimum(phase, pitch-phase)
                return (ink @ np.exp(-.5*(distance/(2.5*scale))**2))/ink.sum() + .018*((dy-spare/2)/pitch)**2
            pad = min(4*scale, spare//2)
            offset = min(range(pad, spare-pad+1), key=cost)
        page.paste(image.convert('L'), (x, origin + row*pitch + offset), image.getchannel('A'))
        row += count

    pending = []

    def place_formulas():
        if not pending:
            return
        widths = [img.width for _,img,_ in pending]
        offsets = [(available-w)//2 if loose or w > available*.72 else min(indent, available-w)
                   for w in widths]
        if not loose and len(pending)>1 and all('=' in expr for expr,_,_ in pending):
            # Measure simple left sides separately, without consuming the ink RNG.
            probe = FormulaRenderer(renderer.formula_renderer.engine, seed=pen.seed)
            anchors = []
            for expr,_,_ in pending:
                lhs = expr.partition('=')[0].strip()
                if not lhs or '{' in lhs or '\n' in lhs:
                    break
                try:
                    left_box = probe.render(lhs, math_size, available).getbbox()
                except LatexRenderError:
                    break
                if left_box is None:
                    break
                anchors.append(left_box[2]-left_box[0])
            if len(anchors) == len(pending):
                start = max(anchors)
                span = max(w+start-a for w,a in zip(widths,anchors))
                if span <= available:
                    pad = (available-span)//2 if span>available*.72 else min(indent,available-span)
                    offsets = [pad+start-a for a in anchors]
        for (_, image, source_line), inset in zip(pending, offsets):
            try:
                place(image, inset)
            except ValueError as exc:
                raise ValueError(f'第 {source_line} 行：{exc}') from exc
        pending.clear()

    for number, kind, value in blocks(text):
        if kind != 'display':
            place_formulas()
        try:
            if kind == 'page':
                flush()
            elif kind == 'display':
                if not value:
                    raise ValueError('独立公式不能为空')
                image = renderer.formula_renderer.render(value, math_size, available, seed_extra=str(number))
                bounds = image.getbbox()
                if not bounds:
                    raise ValueError('公式没有可见内容')
                pending.append((value, image.crop(bounds), number))
            elif any(s.strip() for s in value):
                parts = [InlinePart('math' if i%2 else 'text', s.replace(r'\$', '$'))
                         for i,s in enumerate(value) if s]
                for line in renderer._layout_rich_parts(parts, em, available, pitch, seed_extra=str(number)):
                    image = Image.new('RGBA', (line.width, line.height))
                    x = 0
                    for visual, base in line.visuals:
                        image.alpha_composite(visual, (x, line.baseline-base))
                        x += visual.width
                    place(image)
        except (LatexRenderError, ValueError) as exc:
            raise ValueError(f'第 {number} 行：{exc}') from exc
    place_formulas()
    flush()
    if not archive.namelist():
        raise ValueError('未找到可绘制的内容。')


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['--check']:
            sys.path.insert(0, str(MTH / 'src'))
            from markdown_to_handwrite.config import load_config
            from markdown_to_handwrite.renderer import ReportRenderer
            config = load_config(MTH / 'examples/config.json')
            if not ReportRenderer(config, base_dir=MTH).engine.uses_sdt_trajectories:
                raise RuntimeError('未检测到 SDT 轨迹资源')
            print('OK')
            sys.exit(0)
        # Windows pipe offsets are unreliable for ZIP header updates.
        buffer = BytesIO()
        with ZipFile(buffer, 'w') as archive:
            write_pages(archive, **json.load(sys.stdin))
        sys.stdout.buffer.write(buffer.getbuffer())
    except (ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
