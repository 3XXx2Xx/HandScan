"""Local engine settings and explicit checks; no account or network required."""
from pathlib import Path
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .config import external_runtime, ENGINE_FILE, PATH_LABELS, ROOT, engine_paths, save_json
from .engines.handwriting_web import FONTS, local_api
from .engines.trajectory import WORKER


def check_engines(paths):
    web = '已检测到运行中的后端' if local_api() else (
        '程序存在，生成时启动' if paths['web'].is_file() else '请选择程序，或先手动打开桌面版')
    fonts = [name for name in FONTS if (paths['fonts'] / (name + '.ttf')).is_file()]
    project, python = paths['math'], paths['python']
    ready = False
    if not (project / 'src/markdown_to_handwrite/renderer.py').is_file():
        math = '找不到项目，请选择包含 src 和 examples 的目录'
    elif not python.is_file():
        math = '找不到解释器，请选择独立环境的 python.exe'
    else:
        try:
            with external_runtime():
                proc = subprocess.run([str(python), '-I', '-B', '-X', 'utf8', str(WORKER), '--check'],
                                      cwd=project, capture_output=True, timeout=25,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            ready = proc.returncode == 0 and proc.stdout.strip() == b'OK'
            errors = proc.stderr.decode('utf8', 'replace').strip().splitlines()
            math = '模块与 SDT 轨迹库可用' if ready else (errors[-1] if errors else '解释器检测失败')
        except (OSError, subprocess.TimeoutExpired) as exc:
            math = str(exc)
    mixed = '、'.join(fonts) or '未找到匹配的 TTF 字体'
    if not ready:
        mixed = '需先配置轨迹引擎；' + mixed
    return f'字体手写：{web}\n轨迹手写：{math[:140]}\n混合手写：{mixed}'


def settings_dialog(parent, pool):
    dialog = tk.Toplevel(parent)
    dialog.title('墨笺 · 引擎设置')
    dialog.transient(parent)
    dialog.resizable(True, False)
    frame = ttk.Frame(dialog, padding=18)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(1, weight=1)
    info = tk.StringVar(value='只选择可信的程序与项目。检测会调用所选 Python 加载上游模块，不发送文案。')
    values = {k: tk.StringVar(value=str(v)) for k,v in engine_paths().items()}

    def browse(key):
        if key in ('math', 'fonts'):
            path = filedialog.askdirectory(parent=dialog, title=PATH_LABELS[key])
        else:
            path = filedialog.askopenfilename(parent=dialog, title=PATH_LABELS[key],
                                              filetypes=[('程序', '*.exe'), ('所有文件', '*')])
        if path:
            values[key].set(path)

    def paths():
        return {k: (ROOT / Path(v.get().strip()).expanduser()).resolve() for k,v in values.items()}

    def save():
        try:
            save_json(ENGINE_FILE, {k: str(v) for k,v in paths().items() if values[k].get().strip()})
        except (ValueError, OSError) as exc:
            messagebox.showerror('保存失败', str(exc), parent=dialog)
            return
        dialog.destroy()

    def check():
        future = pool.submit(check_engines, paths())
        detect.config(state='disabled')
        info.set('正在检测本机依赖…')
        def poll():
            if not future.done():
                dialog.after(120, poll)
                return
            detect.config(state='normal')
            info.set(str(future.exception()) if future.exception() else future.result())
        poll()

    for row,(key,title) in enumerate(PATH_LABELS.items()):
        ttk.Label(frame, text=title).grid(row=row, column=0, sticky='w', pady=6)
        ttk.Entry(frame, textvariable=values[key], width=46).grid(row=row, column=1, padx=10, sticky='ew')
        ttk.Button(frame, text='浏览', width=6, command=lambda k=key: browse(k)).grid(row=row, column=2)
    ttk.Label(frame, textvariable=info, wraplength=640, foreground='#196254', justify='left').grid(
        row=4, column=0, columnspan=3, sticky='w', pady=14)
    ttk.Label(frame, text='路径只保存在本机；环境变量优先于此处设置。').grid(
        row=5, column=0, columnspan=3, sticky='w')
    actions = ttk.Frame(frame)
    actions.grid(row=6, column=0, columnspan=3, sticky='ew', pady=(14,0))
    detect = ttk.Button(actions, text='检测引擎', command=check)
    detect.pack(side='left')
    ttk.Button(actions, text='保存', command=save).pack(side='right')
    ttk.Button(actions, text='取消', command=dialog.destroy).pack(side='right', padx=8)
    dialog.grab_set()
