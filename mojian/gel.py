"""Local deformations and gel-pen rendering. All lengths are in output pixels."""
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from .engines.handwriting_web import NOTE_TOP, NOTE_MARGIN

NOTE = '课堂笔记'
GEL = {'中性笔黑': .32, '中性笔细黑': .03}


def notebook(sheet, spacing, *, plain_rules=True):
    # In scan mode, sample the rules separately, after the page deformation.
    w, h = sheet.size
    lines = Image.new('L', (2*w, 2*h), 255)
    draw = ImageDraw.Draw(lines)
    x0, x1 = NOTE_MARGIN * 2, (w-NOTE_MARGIN) * 2
    if plain_rules:
        for y in range(NOTE_TOP, h-80, spacing):
            draw.line((x0, 2*y, x1, 2*y), fill=43, width=3)
    for i in range(19):
        x = x0+round((x1-x0)*i/18)
        draw.line((x, 2*NOTE_TOP, x, 2*NOTE_TOP+12), fill=48, width=2)
    try:
        face = ImageFont.truetype('times.ttf', 48)
    except OSError:
        face = ImageFont.load_default(size=42)
    draw.text((x1-450, 160), 'No.', font=face, fill=18)
    draw.line((x1-450, 224, x1, 224), fill=36, width=3)
    draw.text((x1-450, 232), 'Date       /       /', font=face, fill=18)
    sheet.paste(lines.resize(sheet.size, Image.Resampling.LANCZOS))


def scan_notebook(sheet, spacing, power, seed, mask, ink):
    """The printed rules and ink share page geometry, but not edge softness."""
    w, h = sheet.size
    rng = np.random.default_rng([seed, 1])
    x, y = np.meshgrid(np.arange(w, dtype='f'), np.arange(h, dtype='f'))
    tilt = rng.choice([-1, 1])*rng.uniform(.003, .009)*power
    x += tilt*(y-h/2)
    y -= tilt*(x-w/2)

    def field(rows, cols):
        grid = rng.standard_normal((rows, cols), dtype=np.float32)
        return cv2.resize(grid, (w, h), interpolation=cv2.INTER_CUBIC)

    # Broad, correlated page curl; adjacent lines follow the same contour.
    y += power*(1.60*field(8, 6) + .39*field(12, 17))
    x += power*1.35*field(7, 4)
    rgb = cv2.remap(np.asarray(sheet), x, y, cv2.INTER_CUBIC, borderValue=(255,)*3)
    # Apply document contrast after the final resampling, to the ink mask only.
    # Keep intermediate greys on fine strokes rather than thresholding the page.
    mask = cv2.remap(mask, x, y, cv2.INTER_CUBIC)
    contrast = 1 + 1.16*power
    mask = np.clip((mask - .46)*contrast + .46, 0, 1)
    page = Image.fromarray(rgb)
    page.paste(ink, (0, 0, w, h), Image.fromarray(np.rint(mask*255).astype('uint8')))
    rgb = np.array(page)

    # Sample a subpixel strip. As its centre drifts, the two edges trade grey
    # levels without interrupting the dark core or introducing pixel jitter.
    count = len(range(NOTE_TOP, h-80, spacing))
    width = rng.standard_normal((count, 14), dtype=np.float32)
    width = cv2.resize(width, (w, count), interpolation=cv2.INTER_CUBIC)
    width = 1.5 + power*(.36 + .13*width + .11*rng.standard_normal((count,1)))
    core = 43*max(0, 1-power*2)
    for i in range(count):
        centre = NOTE_TOP + spacing*i
        band = slice(centre-18, centre+19)
        distance = np.abs(y[band] - centre)
        coverage = np.clip(.5 + (width[i]*.5-distance)/1.14, 0, 1)
        coverage *= np.clip(np.minimum(x[band], w-x[band]) - NOTE_MARGIN + .5, 0, 1)
        gray = np.rint(255 - (255-core)*coverage).astype('uint8')
        np.minimum(rgb[band], gray[:, :, None], out=rgb[band])
    return rgb


def shape_ink(page, size, spacing, variation, ink, seed, *, document=False):
    """Warp ink only. A smooth vector field keeps connected strokes connected."""
    alpha = 255 - np.asarray(page)
    h, w = alpha.shape
    rng = np.random.default_rng(seed)
    if variation:
        # Large scale: line drift. Medium: glyph width and slant. Small: radicals.
        def displacement(step_x, step_y):
            grid = rng.standard_normal((round(h/step_y)+1, round(w/step_x)+1, 2), dtype=np.float32)
            return cv2.resize(grid.clip(-2, 2), (w, h), interpolation=cv2.INTER_CUBIC)

        flow = displacement(size*5, spacing) * (.059*size)
        flow += displacement(.86*size, .86*size) * (.055*size)
        flow += displacement(.32*size, .32*size) * (.025*size)
        flow *= variation/100
        # Keep small line gaps legible even with the variation slider at maximum.
        limit = max(2, (spacing-size)*.34)
        np.clip(flow[:,:,1], -limit, limit, out=flow[:,:,1])
        flow[:,:,0] += np.arange(w, dtype=np.float32)
        flow[:,:,1] += np.arange(h, dtype=np.float32)[:,None]
        alpha = cv2.remap(alpha, flow, None, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT)

    if ink in GEL:
        # Reinforce fine strokes more than broad ones, with a round, uniform edge.
        tip = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3,3))
        edge = cv2.dilate(alpha, tip).astype(np.float32) - alpha
        density = cv2.GaussianBlur(alpha, (0,0), 1.35).astype(np.float32) / 255
        alpha = alpha + edge * np.clip(GEL[ink] + .20 - density*.55, 0, .62)
        if not document:
            alpha = cv2.GaussianBlur(alpha, (3,3), .46)
        alpha = np.clip((alpha-10)*1.27, 0, 255)
    return alpha.astype(np.float32) / 255
