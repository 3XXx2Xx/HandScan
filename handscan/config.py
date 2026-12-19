"""Local paths and preferences. Public presets never contain executable paths."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys

ROOT = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1]


def setting(key):
    return os.getenv('HANDSCAN_' + key) or os.getenv('MOJIAN_' + key)


APP_DATA = Path(os.getenv('LOCALAPPDATA') or Path.home())
USER_DIR = Path(setting('CONFIG_DIR') or APP_DATA / 'HandScan')
ENGINE_FILE = USER_DIR / 'engines.json'
LAST_FILE = USER_DIR / 'last.json'
PATH_LABELS = {'web': 'Handwriting Web 程序', 'math': 'MarkdownToHandwrite 目录',
               'python': '轨迹 Python 解释器', 'fonts': '混合手写字体目录'}


def saved_path(path):
    # Prefer new files independently: saving a layout must not hide old engine paths.
    if path.is_file() or setting('CONFIG_DIR'):
        return path
    return APP_DATA / 'Mojian' / path.name


def read_json(path):
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('配置必须是 JSON 对象。')
    return data


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


@contextmanager
def external_runtime():
    # PyInstaller redirects the DLL search path. Do not pass its DLLs to
    # an independent Python / Electron interpreter on Windows.
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        yield
        return
    import ctypes
    set_dir = ctypes.windll.kernel32.SetDllDirectoryW
    set_dir(None)
    try:
        yield
    finally:
        set_dir(sys._MEIPASS)


def engine_paths():
    home = Path(setting('MATH_HOME') or ROOT / 'engines')
    legacy = home / 'MarkdownToHandwrite/MarkdownToHandwrite-main'
    default_root = legacy if legacy.is_dir() else home / 'MarkdownToHandwrite'
    defaults = {'web': ROOT / 'engines/HandwritingWeb-portable-1.38.0.exe',
                'math': default_root, 'python': home / '.venv/Scripts/python.exe',
                'fonts': home.parent / 'fonts'}
    path = saved_path(ENGINE_FILE)
    if path.is_file():
        try:
            data = read_json(path)
            defaults.update({k: Path(data[k]) for k in defaults if isinstance(data.get(k), str) and data[k]})
        except (OSError, ValueError):
            pass  # Keep settings accessible even when the local file was edited incorrectly.
    for key, env in [('web','ENGINE'), ('math','MTH_ROOT'),
                     ('python','MATH_PYTHON'), ('fonts','FONT_DIR')]:
        if value := setting(env):
            defaults[key] = Path(value)
    if setting('MATH_HOME'):
        if not setting('MTH_ROOT'):
            defaults['math'] = default_root
        if not setting('MATH_PYTHON'):
            defaults['python'] = home / '.venv/Scripts/python.exe'
    return {k: (ROOT / path.expanduser()).resolve() for k,path in defaults.items()}
