"""Local deformations and gel-pen rendering. All lengths are in output pixels."""
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from .engines.handwriting_web import NOTE_TOP, NOTE_MARGIN, SIZE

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


DEFAULT_SKEW = 55
DEFAULT_OFFSET = 60


def page_pose(seed, index, skew=DEFAULT_SKEW, offset=DEFAULT_OFFSET):
    """Clockwise degrees and right/down pixels, reproducible in any page order."""
    # A small alignment bias and a preferred feed direction belong to the stack.
    stack = np.random.default_rng([seed, 21])
    baseline = np.clip(stack.normal(0, .045, 3), -.09, .09)
    turn = stack.choice([-1, 1])
    heading = stack.uniform(-np.pi, np.pi)

    # The mixture selects a spread, not whether a visible slip must occur.
    # Normalize the overlapping Gaussian draws to keep unit marginal variance.
    loose = np.random.default_rng([seed, 25, index]).random() < .18
    local = sum(k * np.random.default_rng([seed, 22, index+j]).standard_normal(3)
                for j, k in enumerate((.12, 1., .12))) / np.sqrt(1 + 2*.12**2)
    if loose:
        # Signed normals may cross zero. Share some variation between tilt and
        # travel, but let a sheet slide without rotating (and vice versa).
        tilt = turn * (.46 + .32 * local[0])
        along = .46 + .32 * (.6 * local[0] + .8 * local[1])
        across = .14 * local[2]
        c, s = np.cos(heading), np.sin(heading)
        delta = (tilt, along*c - across*s, along*s + across*c)
    else:
        delta = .14 * local
    a, x, y = np.clip(baseline + delta, -1, 1)
    degrees = 2.6 * a * (skew / 100)
    # Reserve space for rotation of the outermost rules, even on letter paper.
    sine = abs(np.sin(np.deg2rad(degrees)))
    max_x = min(60, 71 - SIZE[1]/2 * sine)
    max_y = min(44, 51 - SIZE[0]/2 * sine)
    return degrees, max_x * x * (offset / 100), max_y * y * (offset / 100)


def scan_map(w, h, skew, seed, *, offset=DEFAULT_OFFSET, page_index=0):
    """Inverse sampling grid shared by the header, rules and handwriting."""
    amount = skew / 100
    degrees, dx, dy = page_pose(seed, page_index, skew, offset)
    angle = np.deg2rad(degrees)
    cosine, sine = np.float32(np.cos(angle)), np.float32(np.sin(angle))
    rng = np.random.default_rng([seed, 23])
    u = np.arange(w, dtype='f')[None, :] - np.float32((w-1)/2 + dx)
    v = np.arange(h, dtype='f')[:, None] - np.float32((h-1)/2 + dy)
    px, py = (rng.uniform(-.012, .012, 2) * amount).astype('f')
    depth = 1 + px * (u/w) + py * (v/h)
    x = (cosine*u + sine*v) / depth + (w-1)/2
    y = (cosine*v - sine*u) / depth + (h-1)/2
    drift = np.random.default_rng([seed, 24, page_index]).uniform(-2.5, 2.5, (6, 1)).astype('f')
    x += amount * cv2.resize(drift, (1, h), interpolation=cv2.INTER_CUBIC)
    return x, y


def scan_notebook(sheet, spacing, power, seed, mask, ink, skew=DEFAULT_SKEW, *,
                  offset=DEFAULT_OFFSET, page_index=0):
    """The printed rules and ink share page geometry, but not edge softness."""
    w, h = sheet.size
    rng = np.random.default_rng([seed + page_index, 1])
    x, y = scan_map(w, h, skew, seed, offset=offset, page_index=page_index)

    def field(rows, cols):
        grid = rng.standard_normal((rows, cols), dtype=np.float32)
        return cv2.resize(grid, (w, h), interpolation=cv2.INTER_CUBIC)

    # Broad, correlated page curl; adjacent lines follow the same contour.
    curl = power * min(1, skew / DEFAULT_SKEW)
    y += curl*(1.60*field(8, 6) + .39*field(12, 17))
    x += curl*1.35*field(7, 4)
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
    # Bound rule coverage using actual displacement, including the page corners.
    radius = int(np.ceil(np.abs(y - np.arange(h, dtype='f')[:, None]).max())) + 4
    for i in range(count):
        centre = NOTE_TOP + spacing*i
        band = slice(max(0, centre-radius), min(h, centre+radius+1))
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
