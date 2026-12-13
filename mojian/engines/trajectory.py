"""Local MarkdownToHandwrite adapter. Only the worker imports its Python 3.12 stack."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import json
import subprocess

from ..config import external_runtime, engine_paths
from .handwriting_web import SIZE, NOTE_MARGIN, NOTE_TOP, TOP

WORKER = Path(__file__).with_name('worker.py')


def body_font(name, directory):
    path = directory / (name + '.ttf')
    if not path.is_file():
        raise RuntimeError(f'找不到 {name}.ttf，请在「引擎设置」检查字体目录，或选择轨迹手写。')
    return str(path)


DENSITIES = ('紧凑', '自然', '宽松')
DRAWING_MODES = ('自动', '纯手绘', '尺规辅助')


def render(text, size, spacing, variation, seed, *, notebook, font=None, density='自然',
           correction='关闭', rate=5, drawing='自动', report=lambda message: None):
    paths = engine_paths()
    python, root = paths['python'], paths['math']
    if not python.is_file() or not (root / 'src/markdown_to_handwrite/renderer.py').is_file():
        raise RuntimeError('请在「引擎设置」检查轨迹项目目录和它的 Python 解释器。')
    report('正在绘制笔画、排版公式和分页…')
    options = dict(text=text, size=size, spacing=spacing, variation=variation, seed=seed,
                   font_path=body_font(font, paths['fonts']) if font else None, density=density,
                   correction=correction, rate=rate, drawing=drawing,
                   dimensions=SIZE, margin=NOTE_MARGIN if notebook else 112,
                   top=NOTE_TOP if notebook else TOP+9, bottom=80 if notebook else 65)
    with external_runtime():
        job = subprocess.run([str(python), '-I', '-B', '-X', 'utf8', str(WORKER)],
                             input=json.dumps(options, ensure_ascii=False).encode(), cwd=root,
                             capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if job.returncode:
        msg = job.stderr.decode('utf8', 'replace').strip().splitlines()
        raise RuntimeError(msg[-1] if msg else '轨迹引擎异常退出，请检查本地依赖。')
    with ZipFile(BytesIO(job.stdout)) as pages:
        return [pages.read(name) for name in pages.namelist()]
