"""墨笺 · 本地手写工作台"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from io import BytesIO
from pathlib import Path
from queue import SimpleQueue
import ctypes
import os
import secrets
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageTk

from . import __version__
from .config import ROOT, LAST_FILE, read_json, save_json
from .engines.handwriting_web import FONTS, render
from .engines.trajectory import DENSITIES, DRAWING_MODES, render as render_trajectory
from .paper import DEFAULT_STAGGER, INKS, PAPERS, scan, export
from .gel import DEFAULT_OFFSET, DEFAULT_SKEW, NOTE
from .pdf import export_pdf
from .settings import settings_dialog
from .guide import BASIC_GUIDE

SAMPLE = ROOT / '示例'
GREEN, DARK, GRAY = '#196254', '#19322e', '#506960'
PALE, WHITE = '#e9efeb', '#ffffff'
FACE = 'Microsoft YaHei UI'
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


class Studio:
    def __init__(self, window):
        self.win = window
        window.title(f'墨笺  ·  手写文案  {__version__}')
        unit = window.winfo_fpixels('1i') / 96
        px = lambda n: round(unit*n)
        window.geometry(f'{min(px(1100),window.winfo_screenwidth()-60)}x{min(px(790),window.winfo_screenheight()-110)}')
        window.minsize(px(840), px(625))
        window.option_add('*Font', (FACE, 10))
        ttk.Style().configure('TCombobox', padding=px(4))
        window.configure(bg=PALE)
        window.rowconfigure(0, weight=1)
        window.columnconfigure(1, weight=1)
        left = tk.Frame(window, width=px(410), bg=WHITE, padx=px(24), pady=px(18))
        left.grid(sticky='nsew', row=0, column=0)
        left.grid_propagate(False)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        right = tk.Frame(window, bg=PALE, padx=px(24), pady=px(16))
        right.grid(sticky='nsew', row=0, column=1)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.messages = SimpleQueue()
        self.busy = False
        self.pending = None
        self.resize = None
        self.index, self.seed = 0, 2026
        self.pages = []
        self.sample_state = None
        self.sample_name = ''
        self.next_seed = None
        self.include_source = tk.BooleanVar(value=False)
        self.original = tk.BooleanVar(value=False)
        self.image = None
        self.mode = tk.StringVar(value=DEFAULT_STYLE['引擎'])
        self.density = tk.StringVar(value=DEFAULT_STYLE['公式排版'])
        self.drawing = tk.StringVar(value=DEFAULT_STYLE['作图方式'])
        self.textfont = tk.StringVar(value=DEFAULT_STYLE['字体'])
        self.size = tk.IntVar(value=DEFAULT_STYLE['字号'])
        self.spacing = tk.IntVar(value=DEFAULT_STYLE['行距'])
        self.variation = tk.IntVar(value=DEFAULT_STYLE['笔迹变化'])
        self.correction = tk.StringVar(value=DEFAULT_STYLE['错字涂改'])
        self.rate = tk.IntVar(value=DEFAULT_STYLE['每千字次数'])
        self.stagger = tk.IntVar(value=DEFAULT_STYLE['每行错落程度'])
        self.paper = tk.StringVar(value=DEFAULT_STYLE['纸张'])
        self.ink = tk.StringVar(value=DEFAULT_STYLE['墨色'])
        self.notebook = True
        self.layouts = {True: (self.size.get(), self.spacing.get()), False: (78, 130)}
        self.strength = tk.IntVar(value=DEFAULT_STYLE['扫描强度'])
        self.skew = tk.IntVar(value=DEFAULT_STYLE['文档偏斜'])
        self.offset = tk.IntVar(value=DEFAULT_STYLE['位置偏移'])
        self.status = tk.StringVar(value='请输入文案或选择示例')
        self.count = tk.StringVar()
        self.number = tk.StringVar()

        def label(parent, text='', size=10, color=DARK, bold=False, **kw):
            return tk.Label(parent, text=text, fg=color, bg=parent['bg'], anchor='w',
                            font=(FACE, size, 'bold' if bold else 'normal'), **kw)

        def button(parent, name, fn, main=False):
            return tk.Button(parent, text=name, command=fn, relief='flat', bd=0,
                             font=(FACE, 10, 'bold'), bg=GREEN if main else '#d8e6e0',
                             fg=WHITE if main else DARK, activebackground='#287663',
                             activeforeground=WHITE, padx=px(11), pady=px(6), cursor='hand2')

        def row(n):
            frame = tk.Frame(left, bg=WHITE)
            frame.grid(row=n, column=0, sticky='ew', pady=px(4))
            return frame

        def combo(parent, title, var, choices, width):
            label(parent, title, color=GRAY).pack(side='left', padx=(0,px(6)))
            box = ttk.Combobox(parent, textvariable=var, values=tuple(choices), width=width,
                               state='readonly', font=(FACE,10))
            box.pack(side='left', expand=True, fill='x')
            return box

        def slider(n, name, var, low, high):
            bar = row(n)
            bar.grid_configure(pady=px(2))
            label(bar, name, color=GRAY, width=11).pack(side='left')
            label(bar, textvariable=var, width=4).pack(side='right')
            control = tk.Scale(bar, variable=var, from_=low, to=high, showvalue=False, orient='horizontal',
                     highlightthickness=0, bg=WHITE, fg=GREEN, bd=0, width=px(13),
                     troughcolor='#e0eae5', sliderlength=px(21), activebackground=GREEN,
                     relief='flat', sliderrelief='solid', cursor='hand2')
            control.pack(fill='x', expand=True)
            return control

        head = row(0)
        label(head, '墨笺', 20, GREEN, True).pack(side='left')
        self.settings = button(head, '引擎设置', lambda: settings_dialog(window, self.pool))
        self.settings.config(pady=px(3), font=(FACE,9))
        self.settings.pack(side='right')
        self.presets = tk.Menubutton(head, text='预设', indicatoron=True, bg=WHITE, fg=GREEN,
                                     font=(FACE,10,'bold'), relief='flat', cursor='hand2')
        presets = tk.Menu(self.presets, tearoff=False, font=(FACE,10))
        presets.add_command(label='另存当前预设…', command=self.save_preset)
        presets.add_command(label='导入预设…', command=self.import_preset)
        presets.add_command(label='恢复默认排版', command=lambda: self.apply_preset(DEFAULT_STYLE))
        self.presets.config(menu=presets)
        self.presets.pack(side='right', padx=px(8))
        meta = row(1)
        label(meta, '文案', 11, bold=True).pack(side='left')
        self.example = tk.Menubutton(meta, text='示例库', indicatoron=True, relief='flat',
                                     font=(FACE,9,'bold'), fg=DARK, bg='#d8e6e0', cursor='hand2',
                                     activebackground=GREEN, activeforeground=WHITE,
                                     padx=px(8), pady=px(2))
        menu = tk.Menu(self.example, tearoff=False, font=(FACE,10))
        self.example.config(menu=menu)
        samples = sorted(p.parent for p in SAMPLE.glob('*/配置.json'))
        for folder in samples:
            menu.add_command(label=folder.name, command=partial(self.load_sample, folder))
        if samples:
            menu.add_separator()
            menu.add_command(label='打开示例目录', command=lambda: os.startfile(SAMPLE))
        else:
            menu.add_command(label='未安装示例', state='disabled')
        self.example.pack(side='left', padx=px(12))
        guide = button(meta, '复制基本指导', self.copy_guide)
        guide.config(font=(FACE, 9), padx=px(7), pady=px(3))
        guide.pack(side='left')
        label(meta, textvariable=self.count, color=GRAY).pack(side='right')
        self.editor = tk.Text(left, relief='flat', undo=True, wrap='char', height=4, width=20,
                              font=(FACE,11), fg=DARK, bg='#f5f7f5', insertbackground=GREEN,
                              padx=px(10), pady=px(9), spacing1=px(2), highlightthickness=1,
                              highlightbackground='#dce6e1', highlightcolor=GREEN)
        self.editor.grid(row=2, sticky='nsew', pady=(0,px(8)))
        engine_row = row(3)
        combo(engine_row, '引擎', self.mode, (FONT_MODE, STROKE_MODE, MIXED_MODE), 8)
        self.font_options = tk.Frame(engine_row, bg=WHITE)
        combo(self.font_options, '字体', self.textfont, FONTS, 10)
        self.engine_pad = px(9)
        self.font_options.pack(side='left', fill='x', expand=True, padx=(self.engine_pad,0))
        self.math_hint = label(engine_row, '行内 $…$   独立行 $$…$$', 9, GREEN)
        slider(4, '字号  px', self.size, 34, 104)
        slider(5, '行距  px', self.spacing, 40, 184)
        slider(6, '笔迹变化', self.variation, 0, 100)
        self.stagger_control = slider(7, '每行错落程度', self.stagger, 0, 100)
        changes = row(8)
        self.correction_box = combo(changes, '错字涂改', self.correction, CORRECTIONS, 8)
        self.rate_box = combo(changes, '  每千字次数', self.rate, range(1, 21), 3)
        options = row(9)
        label(options, '纸张与墨色', 11, bold=True).pack(side='left', pady=(px(6),0))
        tk.Checkbutton(options, text='PNG 附原文与配置', variable=self.include_source, bg=WHITE, fg=DARK,
                       activebackground=WHITE, cursor='hand2', font=(FACE,9)).pack(side='right')
        opts = row(10)
        combo(opts, '纸张', self.paper, PAPERS, 8)
        combo(opts, '  墨色', self.ink, INKS, 9)
        slider(11, '扫描强度', self.strength, 0, 100)
        self.skew_control = slider(12, '文档偏斜', self.skew, 0, 100)
        self.offset_control = slider(13, '位置偏移', self.offset, 0, 100)
        self.go = button(row(14), '生成手写稿    Ctrl + Enter', self.generate, True)
        self.go.pack(fill='x')
        label(row(15), textvariable=self.status, size=9, color=GRAY, wraplength=px(350)).pack(side='left')

        toolbar = tk.Frame(right, bg=PALE)
        toolbar.grid(row=0, sticky='ew', pady=(0,px(12)))
        toolbar.columnconfigure(1, weight=1)
        title = label(toolbar, '纸面预览', 13, bold=True)
        title.grid(row=0, column=0, sticky='w')
        self.dimensions = label(toolbar, '    1440 × 1920', 9, GRAY)
        self.dimensions.grid(row=0, column=1, sticky='w')
        self.density_bar = tk.Frame(toolbar, bg=PALE)
        combo(self.density_bar, '公式排版', self.density, DENSITIES, 5)
        self.drawing_box = combo(self.density_bar, '  作图方式', self.drawing, DRAWING_MODES, 8)
        original = tk.Checkbutton(toolbar, text='查看原稿', bg=PALE, fg=DARK, activebackground=PALE,
                                  variable=self.original, command=self.refresh, cursor='hand2')
        original.grid(row=0, column=2, sticky='e')

        def fit_toolbar(event=None):
            self.dimensions.grid_remove()
            self.density_bar.grid_remove()
            if self.mode.get() == FONT_MODE:
                self.dimensions.grid()
                return
            needed = sum(w.winfo_reqwidth() for w in (title, self.density_bar, original)) + px(24)
            if toolbar.winfo_width() < needed:
                self.density_bar.grid(row=1, column=0, columnspan=3, sticky='w', pady=(px(6),0), padx=0)
            else:
                self.density_bar.grid(row=0, column=1, columnspan=1, sticky='w', padx=px(10), pady=0)

        self.fit_toolbar = fit_toolbar
        toolbar.bind('<Configure>', fit_toolbar)
        self.canvas = tk.Canvas(right, bg=PALE, highlightthickness=0, width=10, height=10)
        self.canvas.grid(row=1, sticky='nsew')
        self.canvas.bind('<Configure>', self.on_resize)
        foot = tk.Frame(right, bg=PALE)
        foot.grid(row=2, sticky='ew', pady=(px(14),0))
        self.prev = button(foot, '上一页', lambda: self.turn(-1))
        self.prev.pack(side='left')
        label(foot, textvariable=self.number).pack(side='left', padx=px(10))
        self.next = button(foot, '下一页', lambda: self.turn(1))
        self.next.pack(side='left')
        self.pdf = button(foot, '导出 PDF', self.save_pdf, True)
        self.pdf.pack(side='right')
        self.save = button(foot, '导出 PNG', self.save_all)
        self.save.pack(side='right', padx=px(7))
        self.inputs = self.current()
        self.editor.edit_modified(False)
        self.editor.bind('<<Modified>>', self.edit)
        window.bind('<Control-Return>', self.generate)
        self.editor.bind('<Control-Return>', self.generate)
        for var in (self.textfont, self.size, self.spacing, self.variation):
            var.trace_add('write', self.changed)
        self.mode.trace_add('write', self.switch_engine)
        self.density.trace_add('write', self.changed)
        self.drawing.trace_add('write', self.changed)
        self.correction.trace_add('write', self.changed)
        self.rate.trace_add('write', self.changed)
        self.paper.trace_add('write', self.switch_layout)
        for var in (self.stagger, self.ink, self.strength, self.skew, self.offset):
            var.trace_add('write', self.restyle)
        self.buttons()
        window.protocol('WM_DELETE_WINDOW', self.close)
        last = None
        if LAST_FILE.is_file():
            try:
                last = read_json(LAST_FILE)
                validate_preset(last)
            except (OSError, ValueError, KeyError, TypeError):
                last = None
        self.switch_engine()
        if samples and last and last.get('示例'):
            folder = next((p for p in samples if p.name == last['示例']), None)
            if folder:
                self.load_sample(folder)
                self.editor.edit_reset()
        if last:
            self.apply_preset(last)
            if self.current() != self.inputs:
                self.status.set('已恢复上次设置 · 按 Ctrl + Enter 生成')
                self.refresh()

    def preset(self):
        data = self.current()
        return {'引擎': data[6], '字体': data[1], '公式排版': data[7], '字号': data[2],
                '行距': data[3], '笔迹变化': data[4], '纸张': self.paper.get(),
                '每行错落程度': self.stagger.get(), '作图方式': self.drawing.get(),
                '错字涂改': data[8], '每千字次数': self.rate.get(),
                '墨色': self.ink.get(), '扫描强度': self.strength.get(),
                '文档偏斜': self.skew.get(), '位置偏移': self.offset.get(),
                '随机种子': self.seed if self.next_seed is None else self.next_seed,
                '页数': len(self.pages) if self.inputs == data and self.pages else 1}

    def close(self):
        cfg = self.preset()
        cfg['示例'] = self.sample_name
        try:
            validate_preset(cfg)
            save_json(LAST_FILE, cfg)
        except (OSError, ValueError) as exc:
            self.status.set(f'设置未保存：{exc}')
        self.win.destroy()

    def save_preset(self):
        path = filedialog.asksaveasfilename(parent=self.win, title='保存排版预设',
                  defaultextension='.json', filetypes=[('墨笺预设','*.json')])
        if path:
            try:
                cfg = self.preset()
                validate_preset(cfg)
                save_json(Path(path), cfg)
                self.status.set('预设已保存 · 不包含文案或引擎路径')
            except (OSError, ValueError) as exc:
                messagebox.showerror('预设未保存', str(exc), parent=self.win)

    def import_preset(self):
        path = filedialog.askopenfilename(parent=self.win, title='导入排版预设',
                                         filetypes=[('墨笺预设','*.json')])
        if not path:
            return
        try:
            cfg = read_json(Path(path))
            validate_preset(cfg)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            messagebox.showerror('预设无效', str(exc), parent=self.win)
            return
        self.apply_preset(cfg)
        self.next_seed = cfg['随机种子']
        self.seed = self.next_seed
        self.refresh()
        self.status.set('已载入预设 · 文案未变，按 Ctrl + Enter 生成')

    def apply_preset(self, cfg):
        # Paper changes reset the sliders, so restore the sample's values last.
        self.paper.set(cfg['纸张'])
        self.mode.set(cfg['引擎'])
        self.textfont.set(cfg['字体'] or DEFAULT_STYLE['字体'])
        self.density.set(cfg['公式排版'] or '自然')
        self.drawing.set(cfg.get('作图方式', '自动'))
        self.size.set(cfg['字号'])
        self.spacing.set(cfg['行距'])
        self.variation.set(cfg['笔迹变化'])
        self.rate.set(cfg.get('每千字次数', DEFAULT_STYLE['每千字次数']))
        self.correction.set(cfg.get('错字涂改', '关闭'))
        self.stagger.set(cfg.get('每行错落程度', DEFAULT_STAGGER))
        self.ink.set(cfg['墨色'])
        self.strength.set(cfg['扫描强度'])
        self.skew.set(cfg.get('文档偏斜', DEFAULT_SKEW))
        self.offset.set(cfg.get('位置偏移', DEFAULT_OFFSET))

    def document_state(self):
        return (self.current(), self.paper.get(), self.ink.get(), self.strength.get(),
                self.skew.get(), self.offset.get(), self.stagger.get(), self.seed)

    def placement(self):
        return dict(skew=self.skew.get(), offset=self.offset.get(), stagger=self.stagger.get())

    def load_sample(self, folder):
        if self.busy:
            return
        try:
            text, cfg, pages = read_sample(folder)
        except (OSError, ValueError, TypeError, KeyError, SyntaxError) as exc:
            messagebox.showerror('无法载入示例', f'{folder.name}：{exc}', parent=self.win)
            return
        if self.editor.get('1.0','end-1c').strip() and self.document_state() != self.sample_state:
            if not messagebox.askyesno('载入示例', f'用「{folder.name}」替换当前文案、设置和预览？\nCtrl + Z 只能撤销文案。', parent=self.win):
                return
        self.editor.edit_separator()
        self.editor.replace('1.0', 'end-1c', text)
        self.editor.edit_separator()
        self.editor.edit_modified(False)
        self.editor.yview_moveto(0)
        self.apply_preset(cfg)
        self.next_seed = None if pages else cfg['随机种子']
        self.sample_name = folder.name
        self.pages, self.index, self.seed = pages, 0, cfg['随机种子']
        self.inputs = self.current()
        self.sample_state = self.document_state()
        self.status.set(folder.name + (' · 已载入原文、配置和原稿' if pages else ' · 已载入模板，请生成手写稿'))
        self.buttons()
        self.refresh()

    def switch_engine(self, *_):
        self.fit_toolbar()
        self.font_options.pack_forget()
        self.math_hint.pack_forget()
        widget = self.math_hint if self.mode.get() == STROKE_MODE else self.font_options
        widget.pack(side='left', fill='x', expand=True, padx=(self.engine_pad,0))
        self.changed()
        self.restyle()

    def current(self):
        font = None if self.mode.get() == STROKE_MODE else self.textfont.get()
        correction = '关闭' if self.mode.get() == FONT_MODE else self.correction.get()
        return (self.editor.get('1.0','end-1c'), font, self.size.get(),
                self.spacing.get(), self.variation.get(), self.notebook, self.mode.get(),
                self.density.get() if self.mode.get() != FONT_MODE else None,
                correction, self.rate.get() if correction != '关闭' else 0,
                self.drawing.get() if self.mode.get() != FONT_MODE else '自动')

    def style(self):
        # Both math modes vary glyphs before composition. Don't warp subscripts twice.
        variation = self.inputs[4] if self.inputs[6] == FONT_MODE else 0
        return (self.inputs[3], self.paper.get(), self.ink.get(), self.strength.get(),
                self.seed, self.inputs[2], variation)

    def switch_layout(self, *_):
        notebook = self.paper.get() == NOTE
        if notebook != self.notebook:
            self.layouts[self.notebook] = self.size.get(), self.spacing.get()
            self.notebook = notebook
            size, spacing = self.layouts[notebook]
            self.size.set(size)
            self.spacing.set(spacing)
        self.restyle()

    def edit(self, event):
        if self.editor.edit_modified():
            self.editor.edit_modified(False)
            self.changed()

    def changed(self, *_):
        if not self.busy:
            if self.size.get() > self.spacing.get():
                self.status.set('字号超过行距，请减小字号或增大行距')
            else:
                needs_render = not self.pages or self.current() != self.inputs
                self.status.set('请按 Ctrl + Enter 生成手写稿' if needs_render else '当前预览与文案一致')
                if self.pages and self.image is None and not needs_render:
                    self.restyle()
        self.buttons()

    def buttons(self):
        data = self.current()
        self.correction_box.config(state='disabled' if data[6] == FONT_MODE else 'readonly')
        self.rate_box.config(state='disabled' if data[8] == '关闭' else 'readonly')
        self.count.set(f'{len(data[0].strip())} 字符')
        self.number.set(f'{self.index+1} / {len(self.pages)}' if self.pages else '0 / 0')
        for control in (self.example, self.settings, self.presets):
            control.config(state='disabled' if self.busy else 'normal')
        ready = bool(self.pages) and self.inputs == data
        for widget, enabled in ((self.go, data[0].strip() and data[2] <= data[3]),
                                (self.save, ready), (self.pdf, ready),
                                (self.prev, self.index>0), (self.next, self.index+1<len(self.pages))):
            widget.config(state='normal' if enabled and not self.busy else 'disabled')

    def restyle(self, *_):
        for control in (self.skew_control, self.offset_control):
            control.config(state='normal' if self.strength.get() else 'disabled')
        self.original.set(False)
        if self.pending:
            self.win.after_cancel(self.pending)
        self.pending = self.win.after(210, self.refresh)

    def turn(self, delta):
        self.index += delta
        self.buttons()
        self.refresh()

    def refresh(self):
        if self.pending:
            self.win.after_cancel(self.pending)
            self.pending = None
        if not self.pages or self.current() != self.inputs:
            self.image = None
            self.canvas.delete('all')
            hint = '按 Ctrl + Enter 生成手写稿'
            if not self.pages:
                hint = '已载入原文模板' if self.current()[0].strip() else '请在左侧输入文案'
                hint += '\n首次使用请先打开「引擎设置」\n再按 Ctrl + Enter 生成手写稿'
            self.canvas.create_text(self.canvas.winfo_width()//2, self.canvas.winfo_height()//2,
                                    text=hint, justify='center', fill=GREEN, font=(FACE,11))
            return
        raw = self.pages[self.index]
        spacing, paper, ink, strength, seed, size, variation = self.style()
        self.image = (Image.open(BytesIO(raw)).convert('RGB') if self.original.get() else
                      scan(raw, spacing, paper, ink, strength, seed, size, variation,
                           page_index=self.index, **self.placement()))
        self.draw()

    def on_resize(self, event):
        if self.resize:
            self.win.after_cancel(self.resize)
        self.resize = self.win.after(85, self.draw if self.image else self.refresh)

    def draw(self):
        c = self.canvas
        w,h = c.winfo_width(), c.winfo_height()
        if self.image is None or min(w,h) < 20:
            return
        preview = self.image.copy()
        preview.thumbnail((w-10,h-10), Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(preview)
        x,y = (w-preview.width)//2, (h-preview.height)//2
        c.delete('all')
        c.create_rectangle(x+3,y+4,x+preview.width+3,y+preview.height+4,fill='#cbd7d1',outline='')
        c.create_image(x,y,image=self.photo,anchor='nw')

    def run(self, fn, args, done):
        self.busy = True
        self.buttons()
        self.status.set('正在处理…')
        task = self.pool.submit(fn, *args, report=self.messages.put)
        def poll():
            while not self.messages.empty():
                self.status.set(self.messages.get())
            if not task.done():
                self.win.after(120, poll)
                return
            self.busy = False
            try:
                done(task.result())
                if self.inputs != self.current():
                    self.status.set('文案有新修改，请重新生成')
            except Exception as exc:
                self.status.set('处理未完成，调整后可重试')
                messagebox.showerror('墨笺', str(exc), parent=self.win)
            self.buttons()
        poll()

    def copy_guide(self):
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(BASIC_GUIDE)
        except tk.TclError:
            messagebox.showerror('复制失败', '暂时无法访问剪贴板，请稍后重试。', parent=self.win)
            return
        self.status.set('已复制《基本指导》，请粘贴给 AI 并附上题目或材料')

    def generate(self, event=None):
        data = self.current()
        if self.busy or not data[0].strip() or data[2] > data[3]:
            return 'break'
        if data[6] == FONT_MODE and any(line.strip() == ':::svg' for line in data[0].splitlines()):
            self.status.set('图块需要「混合手写」或「轨迹手写」，请切换引擎后再生成')
            return 'break'
        seed = secrets.randbits(32) if self.next_seed is None else self.next_seed
        def show(pages):
            self.next_seed = None
            self.inputs, self.pages = data, pages
            self.index, self.seed = 0, seed
            self.original.set(False)
            self.refresh()
            self.status.set(f'已生成 {len(pages)} 页 · 再次生成可更换笔迹')
        if data[6] != FONT_MODE:
            job = partial(render_trajectory, notebook=data[5], font=data[1], density=data[7],
                          correction=data[8], rate=data[9], drawing=data[10])
            self.run(job, (data[0], *data[2:5], seed), show)
        else:
            self.run(partial(render, notebook=data[5]), data[:5], show)
        return 'break'

    def save_pdf(self):
        path = filedialog.asksaveasfilename(parent=self.win, title='导出全部页面为 PDF',
                    initialfile=datetime.now().strftime('墨笺-%Y%m%d-%H%M%S.pdf'),
                    defaultextension='.pdf', filetypes=[('PDF 文档', '*.pdf')])
        if not path:
            return
        def saved(dest):
            self.status.set(f'已导出 {len(self.pages)} 页 · {dest.name}')
        self.run(partial(export_pdf, **self.placement()), (path, self.pages, *self.style()), saved)

    def save_all(self):
        folder = filedialog.askdirectory(title='选择保存位置，将自动创建独立文件夹',parent=self.win)
        if folder:
            def saved(path):
                self.status.set(f'已导出 {len(self.pages)} 页和对应原稿')
                os.startfile(path)
            source = (self.inputs[0], self.preset()) if self.include_source.get() else None
            self.run(partial(export, source=source, **self.placement()),
                     (folder, self.pages, *self.style()), saved)


def main():
    if os.name == 'nt':
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    studio = Studio(root)
    root.mainloop()
