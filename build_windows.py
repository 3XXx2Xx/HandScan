"""Build a local Windows candidate, without third-party engines or personal data."""
from importlib.metadata import distribution
from pathlib import Path
import hashlib
import shutil
import subprocess
import sys
from handscan import SHORT_NAME, __version__
from handscan.config import setting

ROOT = Path(__file__).resolve().parent
NAME = f'{SHORT_NAME}-{__version__}-windows'
TEMPLATES = ('01-课堂笔记','02-十二月的午后','03-混合公式','04-轨迹公式',
             '05-平面光栅','06-衍射简解','07-光学复习双页','08-同文笔迹对照')


def include_templates(target):
    for name in TEMPLATES:
        folder = target / '示例' / name
        folder.mkdir(parents=True, exist_ok=True)
        for item in ('原文.txt','配置.json'):
            shutil.copyfile(ROOT / '示例' / name / item, folder / item)


def licenses(target):
    target.mkdir()
    prefix = Path(sys.base_prefix)
    shutil.copyfile(prefix / 'LICENSE.txt', target / 'Python.txt')
    for name in ('numpy','pillow','opencv-python-headless','requests','psutil',
                 'certifi','charset-normalizer','idna','urllib3','pywebview','pythonnet',
                 'clr-loader','cffi','pycparser','proxy-tools','bottle','typing-extensions'):
        dist = distribution(name)
        for item in dist.files or []:
            if item.name.lower().startswith(('license','copying','notice')) and '..' not in item.parts:
                dest = target / (name+'-'+dist.version) / item
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dist.locate_file(item), dest)


def build():
    if sys.platform != 'win32':
        raise SystemExit('Build on Windows with WebView2 and requirements-build.txt installed.')
    work = Path(setting('BUILD_DIR') or ROOT / 'build').resolve()
    target = ROOT / 'dist' / NAME
    if target.exists() or Path(str(target)+'.zip').exists():
        raise SystemExit('Output exists. Move the previous build before continuing.')
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--onedir','--windowed','--noupx',
                    '--log-level','WARN','--name',NAME,'--specpath',str(work),
                    '--workpath',str(work / 'work'),'--distpath',str(target.parent),
                    '--icon',str(ROOT / 'handscan/ui/handscan.ico'),
                    '--add-data',str(ROOT / 'handscan/ui')+';handscan/ui',
                    '--add-data',str(ROOT / 'handscan/engines/worker.py')+';handscan/engines',
                    '--add-data',str(ROOT / 'handscan/engines/figure.py')+';handscan/engines',
                    str(ROOT / 'app.py')], check=True, cwd=ROOT)
    include_templates(target)
    for name in ('LICENSE','README.md','THIRD_PARTY_NOTICES.md','CHANGELOG.md'):
        shutil.copyfile(ROOT / name, target / name)
    licenses(target / 'licenses')
    archive = Path(shutil.make_archive(str(target), 'zip', target.parent, target.name))
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    archive.with_suffix('.sha256').write_text(f'{digest}  {archive.name}\n', encoding='utf-8')
    print(archive, digest)


if __name__ == '__main__':
    build()
