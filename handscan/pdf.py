"""Lossless, page-at-a-time A4 export of the same pixels as PNG export."""
from pathlib import Path
from tempfile import NamedTemporaryFile
import zlib

from .gel import DEFAULT_OFFSET, DEFAULT_SKEW
from .paper import DEFAULT_STAGGER, scan


def _write_pdf(out, images, count):
    # Catalog, page tree, then one page/content/RGB image triple per sheet.
    offsets = []
    def obj(dictionary, data=None):
        offsets.append(out.tell())
        out.write(f'{len(offsets)} 0 obj\n<< {dictionary}'.encode('ascii'))
        if data is not None:
            out.write(f' /Length {len(data)} >>\nstream\n'.encode('ascii'))
            out.write(data)
            out.write(b'\nendstream')
        else:
            out.write(b' >>')
        out.write(b'\nendobj\n')

    out.write(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    obj('/Type /Catalog /Pages 2 0 R')
    kids = ' '.join(f'{3+i*3} 0 R' for i in range(count))
    obj(f'/Type /Pages /Count {count} /Kids [{kids}]')
    w, h = 210*72/25.4, 297*72/25.4
    for image in images:
        page = len(offsets) + 1
        iw, ih = image.size
        scale = min(w/iw, h/ih)
        x, y = (w-iw*scale)/2, (h-ih*scale)/2
        obj(f'/Type /Page /Parent 2 0 R /MediaBox [0 0 {w:.4f} {h:.4f}] '
            f'/Resources << /XObject << /Im {page+2} 0 R >> >> /Contents {page+1} 0 R')
        obj('', f'q {iw*scale:.4f} 0 0 {ih*scale:.4f} {x:.4f} {y:.4f} cm /Im Do Q'.encode('ascii'))
        obj(f'/Type /XObject /Subtype /Image /Width {iw} /Height {ih} '
            '/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode',
            zlib.compress(image.tobytes(), level=4))
    start = out.tell()
    size = len(offsets) + 1
    out.write(f'xref\n0 {size}\n0000000000 65535 f \n'.encode('ascii'))
    for offset in offsets:
        out.write(f'{offset:010d} 00000 n \n'.encode('ascii'))
    out.write(f'trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode('ascii'))


def export_pdf(path, pages, spacing, paper, ink, strength, seed, size=78, variation=0,
               report=lambda message: None, *, skew=DEFAULT_SKEW, offset=DEFAULT_OFFSET,
               stagger=DEFAULT_STAGGER):
    if not pages:
        raise ValueError('没有可导出的页面。')
    path = Path(path)
    def images():
        for i, raw in enumerate(pages):
            report(f'正在导出 PDF · 第 {i+1} / {len(pages)} 页…')
            yield scan(raw, spacing, paper, ink, strength, seed, size, variation,
                       skew=skew, offset=offset, stagger=stagger, page_index=i)

    # Keep an existing file intact if rendering or writing fails.
    stream = NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            _write_pdf(stream, images(), len(pages))
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return path
