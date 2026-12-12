"""Composite a white-background handwriting page with a seeded paper and scanner pass."""
from io import BytesIO
from pathlib import Path
from datetime import datetime
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from .config import save_json
from .engines.handwriting_web import TOP, SIZE
from .gel import NOTE, GEL, notebook, scan_notebook, shape_ink

PAPERS = {NOTE: (255, 255, 255), '米色信纸': (251, 247, 234), '白色横线': (253, 253, 251), '素白纸': (255, 255, 255)}
INKS = {'中性笔黑': (8, 8, 10), '中性笔细黑': (10, 10, 12),
        '炭黑': (25, 26, 28), '蓝黑': (25, 39, 68), '蓝色': (28, 62, 132)}


def scan(raw, spacing, paper, ink, strength, seed, size=78, variation=0):
    page = Image.open(BytesIO(raw)).convert('L')
    if page.size != SIZE:
        page = page.resize(SIZE, Image.Resampling.LANCZOS)
    w, h = page.size
    rng = np.random.default_rng(seed)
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
    coverage = shape_ink(page, size, spacing, variation, ink, seed, document=paper == NOTE)
    if strength:
        # A gel refill deposits a mostly even line; avoid the washed-out ink islands.
        pressure = .32 if ink in GEL else 1
        coverage *= np.clip(1 + power * pressure * (.09 * field(28, 36) + .05 * field(164, 242)), .75, 1)
    if paper == NOTE and strength:
        # A document scan has a clipped white point, little texture and no binding shadow.
        rgb = scan_notebook(sheet, spacing, power, seed, coverage, INKS[ink]).astype(np.float32)
        light = field(7, 9) * 1.6 + rng.standard_normal((h, w), dtype=np.float32) * 1.25
        rgb += ((light + 1.6)*power)[:, :, None]
        return Image.fromarray(np.clip(rgb, 0, 255).astype('uint8'))
    sheet.paste(INKS[ink], (0, 0, w, h), Image.fromarray((coverage * 255).astype('uint8')))
    if not strength:
        return sheet
    angle = rng.uniform(-.42, .42) * power
    sheet = sheet.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=PAPERS[paper])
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
           report=lambda message: None, *, source=None):
    folder = Path(folder) / datetime.now().strftime('墨笺-%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True)
    originals = folder / '原图'
    originals.mkdir()
    for i, raw in enumerate(pages):
        report(f'正在保存第 {i+1} / {len(pages)} 页…')
        name = f'{i+1:03}.png'
        (originals / name).write_bytes(raw)
        scan(raw, spacing, paper, ink, strength, seed + i, size, variation).save(folder / name)
    if source is not None:
        text, config = source
        (folder / '原文.txt').write_text(text, encoding='utf-8')
        save_json(folder / '配置.json', config)
    return folder
