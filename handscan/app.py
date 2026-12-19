"""Desktop bridge for the local handwriting and scanning workbench."""
from base64 import b64encode
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import secrets

from PIL import Image
import webview

from . import APP_NAME, SHORT_NAME, __version__
from .config import (ENGINE_FILE, LAST_FILE, PATH_LABELS, ROOT, engine_paths,
                     read_json, save_json, saved_path)
from .engines.handwriting_web import FONTS, render
from .engines.trajectory import DENSITIES, DRAWING_MODES, render as render_trajectory
from .gel import DEFAULT_OFFSET, DEFAULT_SKEW, NOTE
from .guide import BASIC_GUIDE
from .paper import DEFAULT_STAGGER, INKS, PAPERS, scan, export
from .pdf import export_pdf
from .settings import check_engines

SAMPLE = ROOT / '示例'
UI = Path(__file__).with_name('ui')
FONT_MODE, STROKE_MODE, MIXED_MODE = '字体手写', '轨迹手写', '混合手写'
CORRECTIONS = ('关闭', '自然混合', '单横线', '双横线')
DEFAULT_STYLE = {'引擎': MIXED_MODE, '字体': '云烟体', '公式排版': '自然', '作图方式': '自动',
                 '字号': 38, '行距': 56, '笔迹变化': 68, '纸张': NOTE,
                 '每行错落程度': DEFAULT_STAGGER, '错字涂改': '单横线', '每千字次数': 5,
                 '墨色': '中性笔细黑', '扫描强度': 70,
                 '文档偏斜': DEFAULT_SKEW, '位置偏移': DEFAULT_OFFSET}


def validate_preset(cfg):
    choices = {'引擎': (FONT_MODE, STROKE_MODE, MIXED_MODE), '纸张': PAPERS, '墨色': INKS,
               '字体': (None,) if cfg['引擎'] == STROKE_MODE else FONTS,
               '公式排版': (None,) if cfg['引擎'] == FONT_MODE else DENSITIES}
    for key, values in choices.items():
        if cfg[key] not in values:
            raise ValueError(f'{key}选项无效：{cfg[key]}')
    for key, low, high in [('字号',34,104), ('行距',40,184), ('笔迹变化',0,100),
                           ('扫描强度',0,100), ('随机种子',0,2**32-1), ('页数',1,999)]:
        if type(cfg[key]) is not int or not low <= cfg[key] <= high:
            raise ValueError(f'{key}应为 {low} 到 {high} 之间的整数。')
    for key in ('文档偏斜', '位置偏移', '每行错落程度'):
        if key in cfg and (type(cfg[key]) is not int or not 0 <= cfg[key] <= 100):
            raise ValueError(f'{key}应为 0 到 100 之间的整数。')
    if cfg.get('作图方式', '自动') not in DRAWING_MODES:
        raise ValueError('作图方式选项无效。')
    if cfg.get('错字涂改', '关闭') not in CORRECTIONS:
        raise ValueError('错字涂改选项无效。')
    rate = cfg.get('每千字次数', DEFAULT_STYLE['每千字次数'])
    if type(rate) is not int or not 1 <= rate <= 20:
        raise ValueError('每千字次数应为 1 到 20 之间的整数。')
    if cfg['字号'] > cfg['行距']:
        raise ValueError('字号不能大于行距。')


def read_sample(folder):
    """Validate the whole example before replacing the current document."""
    text = (folder / '原文.txt').read_text(encoding='utf-8-sig')
    cfg = read_json(folder / '配置.json')
    if not text.strip() or not isinstance(cfg, dict):
        raise ValueError('示例原文为空或配置格式错误。')
    validate_preset(cfg)
    if not any(folder.glob('原图*.png')):
        return text, cfg, []  # Public source packages contain templates only.
    pages = []
    for i in range(1, cfg['页数']+1):
        name = '原图.png' if cfg['页数'] == 1 else f'原图-{i:03d}.png'
        raw = (folder / name).read_bytes()
        with Image.open(BytesIO(raw)) as image:
            if image.format != 'PNG' or image.size not in ((1440,1920), (2880,3840)):
                raise ValueError(f'{name} 格式或尺寸不正确。')
            image.verify()
        pages.append(raw)
    return text, cfg, pages


def checked_preset(path):
    cfg = read_json(path)
    try:
        validate_preset(cfg)
    except (KeyError, TypeError) as exc:
        raise ValueError(f'预设缺少参数或格式不正确：{exc}') from exc
    return cfg


def scan_options(cfg):
    return dict(spacing=cfg['行距'], paper=cfg['纸张'], ink=cfg['墨色'],
                strength=cfg['扫描强度'], seed=cfg['随机种子'], size=cfg['字号'],
                variation=cfg['笔迹变化'] if cfg['引擎'] == FONT_MODE else 0,
                skew=cfg['文档偏斜'], offset=cfg['位置偏移'], stagger=cfg['每行错落程度'])


class Studio:
    """WebView calls run off the UI thread. Keep original pages on the Python side."""

    def __init__(self):
        self._window = None
        self._pages = []
        self._samples = {p.parent.name: p.parent for p in sorted(SAMPLE.glob('*/配置.json'))}
        self._last = None

    def bootstrap(self):
        last = None
        path = saved_path(LAST_FILE)
        if path.is_file():
            try:
                last = checked_preset(path)
            except (OSError, ValueError):
                pass
        return dict(name=APP_NAME, version=__version__, samples=list(self._samples),
                    last=last, defaults=DEFAULT_STYLE, notebook=NOTE,
                    choices={'引擎': [MIXED_MODE, FONT_MODE, STROKE_MODE], '字体': FONTS,
                             '纸张': list(PAPERS), '墨色': list(INKS), '公式排版': DENSITIES,
                             '作图方式': DRAWING_MODES, '错字涂改': CORRECTIONS,
                             '每千字次数': list(range(1, 21))})

    def remember(self, cfg):
        # Only settings, never the editor text. Flush once at normal shutdown.
        validate_preset(cfg)
        self._last = cfg

    def load_sample(self, name):
        text, cfg, pages = read_sample(self._samples[name])
        self._pages = pages
        return dict(text=text, config=cfg, count=len(pages))

    def open_samples(self):
        os.startfile(SAMPLE)

    def guide(self):
        return BASIC_GUIDE

    def _report(self, message):
        self._window.run_js(f'window.showProgress({json.dumps(message)})')

    def generate(self, text, cfg, reuse_seed):
        validate_preset(cfg)
        if not text.strip():
            raise ValueError('请先输入文案。')
        seed = cfg['随机种子'] if reuse_seed else secrets.randbits(32)
        notebook = cfg['纸张'] == NOTE
        args = cfg['字号'], cfg['行距'], cfg['笔迹变化']
        if cfg['引擎'] == FONT_MODE:
            if any(line.strip() == ':::svg' for line in text.splitlines()):
                raise ValueError('图块需要混合手写或轨迹手写，请切换引擎后再生成。')
            pages = render(text, cfg['字体'], *args, notebook=notebook, report=self._report)
        else:
            pages = render_trajectory(text, *args, seed, notebook=notebook, font=cfg['字体'],
                                      density=cfg['公式排版'], correction=cfg['错字涂改'],
                                      rate=cfg['每千字次数'], drawing=cfg['作图方式'],
                                      report=self._report)
        if not pages:
            raise ValueError('本次没有生成页面，请检查文案。')
        self._pages = pages
        return dict(seed=seed, count=len(pages))

    def preview(self, index, cfg, original):
        raw = self._pages[index]
        if original:
            return 'data:image/png;base64,' + b64encode(raw).decode('ascii')
        image = scan(raw, page_index=index, **scan_options(cfg))
        # Only the display copy is compressed; exports always use the full scan.
        buffer = BytesIO()
        image.save(buffer, 'JPEG', quality=95, subsampling=0)
        return 'data:image/jpeg;base64,' + b64encode(buffer.getvalue()).decode('ascii')

    def _choose(self, mode, types=(), filename=''):
        paths = self._window.create_file_dialog(mode, file_types=types, save_filename=filename)
        return Path(paths[0]) if paths else None

    def preset_file(self, cfg):
        types = (f'{SHORT_NAME}预设 (*.json)',)
        if cfg is None:
            path = self._choose(webview.FileDialog.OPEN, types)
            return checked_preset(path) if path else None
        validate_preset(cfg)
        path = self._choose(webview.FileDialog.SAVE, types, '排版预设.json')
        if path:
            save_json(path, cfg)
            return path.name

    def save_document(self, kind, cfg, source_text):
        validate_preset(cfg)
        options = scan_options(cfg)
        if kind == 'pdf':
            name = datetime.now().strftime(f'{SHORT_NAME}-%Y%m%d-%H%M%S.pdf')
            path = self._choose(webview.FileDialog.SAVE, ('PDF 文档 (*.pdf)',), name)
            if path:
                export_pdf(path, self._pages, report=self._report, **options)
                return path.name
        elif kind == 'png':
            folder = self._choose(webview.FileDialog.FOLDER)
            if folder:
                source = (source_text, cfg) if source_text is not None else None
                path = export(folder, self._pages, report=self._report, source=source, **options)
                os.startfile(path)
                return path.name

    def engine_settings(self):
        return dict(labels=PATH_LABELS, paths={k: str(p) for k, p in engine_paths().items()})

    def browse(self, key):
        if key in ('math', 'fonts'):
            path = self._choose(webview.FileDialog.FOLDER)
        else:
            path = self._choose(webview.FileDialog.OPEN, ('程序 (*.exe)', '所有文件 (*.*)'))
        return str(path) if path else None

    def configure(self, values, check):
        paths = {k: (ROOT / Path(values[k].strip()).expanduser()).resolve() for k in PATH_LABELS}
        if check:
            return check_engines(paths)
        save_json(ENGINE_FILE, {k: str(p) for k, p in paths.items() if values[k].strip()})


def interface():
    # Inline local assets so no HTTP server or external resources are needed.
    page = (UI / 'index.html').read_text(encoding='utf-8')
    for name in ('icons.svg', 'glass.svg', 'studio.css', 'studio.js'):
        page = page.replace('<!-- ' + name + ' -->', (UI / name).read_text(encoding='utf-8'))
    return page


def main():
    width, height = 1380, 900
    if os.name == 'nt':
        from ctypes import byref, windll, wintypes
        area = wintypes.RECT()
        # WinForms takes logical units, including the non-client frame.
        user = windll.user32
        user.SetProcessDPIAware()
        if user.SystemParametersInfoW(48, 0, byref(area), 0):
            scale = user.GetDpiForSystem() / 96
            width = min(width, int((area.right - area.left) / scale) - 16)
            height = min(height, int((area.bottom - area.top) / scale) - 16)
    studio = Studio()
    webview.settings['ALLOW_FILE_URLS'] = False
    studio._window = webview.create_window(
        APP_NAME, html=interface(), js_api=studio, width=width, height=height,
        min_size=(820, 540), background_color='#e6e6e6', text_select=True,
    )
    webview.start(gui='edgechromium', icon=str(UI / 'handscan.ico'))
    if studio._last:
        save_json(LAST_FILE, studio._last)
