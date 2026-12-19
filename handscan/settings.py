"""Explicit checks for local engines. No document text is passed to the checks."""
import subprocess

from .config import external_runtime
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
