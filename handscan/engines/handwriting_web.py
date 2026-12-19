"""Handwriting Web 1.38 desktop adapter. Never submit to the public site."""
from io import BytesIO
from time import monotonic, sleep
from zipfile import ZipFile
import os
import re
import subprocess

from PIL import Image
import psutil
import requests

from ..config import external_runtime, engine_paths

FONTS = ('青叶手写体', '华阳手写体', '云烟体', '李国夫手写体', '神韵英子楷书')
SIZE = (1440, 1920)
TOP = 84
NOTE_TOP = 160
NOTE_MARGIN = 132


def local_api():
    for process in psutil.process_iter(['name']):
        if process.info['name'] != 'handwriting-backend.exe':
            continue
        try:
            for sock in process.net_connections(kind='tcp'):
                if sock.status == 'LISTEN' and sock.laddr.ip == '127.0.0.1':
                    return f'http://127.0.0.1:{sock.laddr.port}/api'
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return None


def connect(session, report):
    api = local_api()
    if not api:
        portable = engine_paths()['web']
        if not portable.is_file():
            raise FileNotFoundError('请打开 Handwriting Web 桌面版，或在「引擎设置」选择其程序。')
        report('首次启动本机手写引擎…')
        env = os.environ.copy()
        env.pop('ELECTRON_RUN_AS_NODE', None)
        with external_runtime():
            subprocess.Popen([str(portable)], cwd=portable.parent, env=env)
    until = monotonic() + 55
    while monotonic() < until:
        api = api or local_api()
        if api:
            try:
                info = session.get(api + '/fonts_info', timeout=2)
                info.raise_for_status()
                return api, info.json()
            except (requests.ConnectionError, requests.Timeout):
                api = None
        sleep(.45)
    raise RuntimeError('未能连接本机引擎，请手动打开 Handwriting Web 后再生成。')


def render(text, font, size, spacing, variation, report=lambda message: None, *, notebook=False):
    """Return the unmodified PNG bytes in page order. Only status GETs are polled."""
    if not text.strip():
        raise ValueError('请先输入文案。')
    paper = BytesIO()
    # The upstream engine rasterizes at integer positions. Supersample small notes.
    scale = 2 if notebook and size <= 56 else 1
    Image.new('RGB', tuple(n*scale for n in SIZE), 'white').save(paper, 'PNG')
    sigma = round(size * scale * variation * .00065)
    margin = NOTE_MARGIN if notebook else 112
    fields = dict(text=text, font_option=font+'.ttf', font_size=size*scale, line_spacing=spacing*scale,
                  fill='(0, 0, 0, 255)', left_margin=margin*scale, right_margin=margin*scale,
                  top_margin=NOTE_TOP*scale if notebook else TOP, bottom_margin=86*scale if notebook else 95,
                  word_spacing=0 if notebook else 2,
                  line_spacing_sigma=sigma, word_spacing_sigma=sigma,
                  font_size_sigma=sigma, perturb_x_sigma=round(sigma*.6),
                  perturb_y_sigma=round(sigma*.6), perturb_theta_sigma=variation*.00072,
                  preview='false', full_preview='false', ink_depth_sigma=0)
    with requests.Session() as session:
        session.trust_env = False
        api, fonts = connect(session, report)
        if fields['font_option'] not in fonts:
            raise ValueError('当前引擎没有这个字体，请换一个字体。')
        report('正在写字和分页…')
        url = api + '/generate_handwriting'
        response = session.post(url, data=fields, timeout=30,
                                files={'background_image': ('page.png', paper.getvalue(), 'image/png')},
                                allow_redirects=False)
        response.raise_for_status()
        job = response.json()
        if 'task_id' not in job:
            raise RuntimeError(job.get('message', '手写任务未被接受。'))
        status = url + '/task/' + job['task_id']
        until = monotonic() + 180
        while monotonic() < until:
            sleep(.4)
            response = session.get(status, timeout=10)
            response.raise_for_status()
            state = response.json()
            if state['task_status'] == 'completed':
                break
            if state['task_status'] == 'failed':
                raise RuntimeError(state.get('error_message') or '本机渲染失败。')
            report(state.get('task_message') or '正在生成…')
        else:
            raise TimeoutError('生成时间超过 3 分钟，请把文案分段处理。')
        response = session.get(status + '/result', timeout=60)
        response.raise_for_status()
        if not response.content.startswith(b'PK'):
            raise RuntimeError('本地服务没有返回图片包：' + response.text[:160])
        with ZipFile(BytesIO(response.content)) as bundle:
            pages = [n for n in bundle.namelist() if n.lower().endswith('.png')]
            pages.sort(key=lambda n: [int(x) for x in re.findall(r'[0-9]+', n)])
            if not pages:
                raise RuntimeError('本次未生成图片。')
            return [bundle.read(n) for n in pages]
