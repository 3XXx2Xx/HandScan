"""Composite a white-background handwriting page with a seeded paper and scanner pass."""
from io import BytesIO
from pathlib import Path
from datetime import datetime
import json
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from . import SHORT_NAME
from .config import save_json
from .engines.handwriting_web import TOP, SIZE, NOTE_MARGIN
from .gel import (DEFAULT_OFFSET, DEFAULT_SKEW, NOTE, GEL, notebook, scan_map,
                  scan_notebook, shape_ink)

PAPERS = {NOTE: (255, 255, 255), '米色信纸': (251, 247, 234), '白色横线': (253, 253, 251), '素白纸': (255, 255, 255)}
INKS = {'中性笔黑': (8, 8, 10), '中性笔细黑': (10, 10, 12),
        '炭黑': (25, 26, 28), '蓝黑': (25, 39, 68), '蓝色': (28, 62, 132)}


DEFAULT_STAGGER = 28


def _text_bands(page, spacing, margin, size):
    """Return disjoint body bands in source pixels, never cutting a stroke."""
    metadata = page.info.get('handscan.lines', page.info.get('mojian.lines'))
    if metadata is not None:
        try:
            bands = json.loads(metadata)
            end = 0
            for top, bottom in bands:
                if not (type(top) is type(bottom) is int and end <= top < bottom <= page.height):
                    return []
                end = bottom
            return bands
        except (TypeError, ValueError):
            return []

    # Legacy pages and the font engine have no layout metadata. Separate only
    # at clear horizontal gaps; skip artwork and indented display equations.
    ink = np.asarray(page) < 250
    rows = np.flatnonzero(ink.any(axis=1))
    if not rows.size:
        return []
    bands = []
    for run in np.split(rows, np.where(np.diff(rows) > max(2, size*.13))[0] + 1):
        top, bottom = int(run[0]), int(run[-1])+1
        if bottom-top <= spacing and ink[top:bottom, :round(margin+.75*size)].any():
            bands.append((top, bottom))
    return bands


def stagger_lines(page, spacing, size, notebook, seed, page_index, amount):
    """Translate handwriting before adding rules or scan effects. Never wrap ink."""
    if not amount:
        return page
    scale = page.width / SIZE[0]
    margin = (NOTE_MARGIN if notebook else 112) * scale
    bands = _text_bands(page, spacing*scale, margin, size*scale)
    rng = np.random.default_rng([seed, 31, page_index])
    # Mild neighbor correlation around the original margin, not a random walk.
    z = rng.standard_normal(len(bands)+1)
    drift = .94*z[1:] + .34*z[:-1]
    reach = min(size*scale, margin*.40) * amount/100
    result = page.copy()
    guard = round(margin*.6)
    for (top, bottom), step in zip(bands, drift):
        dx = round(reach * np.clip(.46*step, -1., 1.))
        if not dx:
            continue
        strip = page.crop((0, top, page.width, bottom))
        box = ImageOps.invert(strip).getbbox()
        if not box:
            continue
        # Leave a safe gutter for later page rotation, even on full-width lines.
        left_room = max(0, box[0]-guard)
        right_room = max(0, page.width-guard-box[2])
        dx = max(-left_room, min(dx, right_room))
        if dx:
            result.paste(255, (0, top, page.width, bottom))
            result.paste(strip, (dx, top))
    return result

def scan(raw, spacing, paper, ink, strength, seed, size=78, variation=0, *,
         skew=DEFAULT_SKEW, offset=DEFAULT_OFFSET, stagger=DEFAULT_STAGGER, page_index=0):
    # Pose uses the stack seed; preserve independent per-page ink and noise.
    page_seed = seed + page_index
    page = Image.open(BytesIO(raw)).convert('L')
    page = stagger_lines(page, spacing, size, paper == NOTE, seed, page_index, stagger)
    if page.size != SIZE:
        page = page.resize(SIZE, Image.Resampling.LANCZOS)
    w, h = page.size
    rng = np.random.default_rng(page_seed)
    power = strength / 100

    def field(cols, rows):
        data = rng.standard_normal((rows, cols), dtype=np.float32)
        return np.asarray(Image.fromarray(data).resize((w, h), Image.Resampling.BICUBIC))

    sheet = Image.new('RGB', page.size, PAPERS[paper])
    if paper == NOTE:
        notebook(sheet, spacing, plain_rules=not strength)
    elif paper != '素白纸':
        pen = ImageDraw.Draw(sheet)
        rule = (194, 191, 170) if paper == '米色信纸' else (193, 203, 209)
        for y in range(TOP + spacing + 9, h - 65, spacing):
            pen.line((84, y, w - 84, y), fill=rule, width=2)

    # The ink layer is extracted before adding rules so their color stays independent.
    coverage = shape_ink(page, size, spacing, variation, ink, page_seed, document=paper == NOTE)
    if strength:
        # A gel refill deposits a mostly even line; avoid the washed-out ink islands.
        pressure = .32 if ink in GEL else 1
        coverage *= np.clip(1 + power * pressure * (.09 * field(28, 36) + .05 * field(164, 242)), .75, 1)
    if paper == NOTE and strength:
        # A document scan has a clipped white point, little texture and no binding shadow.
        rgb = scan_notebook(sheet, spacing, power, seed, coverage, INKS[ink], skew,
                            offset=offset, page_index=page_index).astype(np.float32)
        light = field(7, 9) * 1.6 + rng.standard_normal((h, w), dtype=np.float32) * 1.25
        rgb += ((light + 1.6)*power)[:, :, None]
        return Image.fromarray(np.clip(rgb, 0, 255).astype('uint8'))
    sheet.paste(INKS[ink], (0, 0, w, h), Image.fromarray((coverage * 255).astype('uint8')))
    if not strength:
        return sheet
    if skew or offset:
        coords = scan_map(w, h, skew, seed, offset=offset, page_index=page_index)
        sheet = Image.fromarray(cv2.remap(np.asarray(sheet), *coords, cv2.INTER_CUBIC,
                                         borderValue=PAPERS[paper]))
        del coords
    sheet = sheet.filter(ImageFilter.GaussianBlur(radius=.24 + power * .85))
    x = np.linspace(0, 1, w, dtype=np.float32)
    # Broad illumination gradients, soft binding shadow, fibres and sensor grain.
    texture = field(5, 6) * 3.2 + field(116, 160) * 1.7 + field(195, h) * 1.1
    texture += rng.standard_normal((h, w), dtype=np.float32) * 4.7
    texture -= 4 + 22*np.exp(-x*39) + 10*np.exp((x-1)*48)
    rgb = np.asarray(sheet).astype(np.float32)
    rgb += (texture * power)[:, :, None]
    return Image.fromarray(np.clip(rgb, 0, 255).astype('uint8'))


def export(folder, pages, spacing, paper, ink, strength, seed, size=78, variation=0,
           report=lambda message: None, *, source=None, skew=DEFAULT_SKEW, offset=DEFAULT_OFFSET,
           stagger=DEFAULT_STAGGER):
    folder = Path(folder) / datetime.now().strftime(f'{SHORT_NAME}-%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True)
    originals = folder / '原图'
    originals.mkdir()
    for i, raw in enumerate(pages):
        report(f'正在保存第 {i+1} / {len(pages)} 页…')
        name = f'{i+1:03}.png'
        (originals / name).write_bytes(raw)
        scan(raw, spacing, paper, ink, strength, seed, size, variation,
             skew=skew, offset=offset, stagger=stagger, page_index=i).save(folder / name)
    if source is not None:
        text, config = source
        (folder / '原文.txt').write_text(text, encoding='utf-8')
        save_json(folder / '配置.json', config)
    return folder
