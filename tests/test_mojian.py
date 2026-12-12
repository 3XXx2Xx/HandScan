"""Offline regression tests. No network, external handwriting tools or personal files."""
from io import BytesIO
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image, ImageChops

from build_windows import include_templates, TEMPLATES
from mojian import config
from mojian.app import SAMPLE, read_sample, validate_preset
from mojian.engines.worker import blocks
from mojian.paper import export, scan


class Templates(unittest.TestCase):
    def test_portable_templates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            include_templates(root)
            for name in TEMPLATES:
                folder = root / '示例' / name
                text, cfg, pages = read_sample(folder)
                self.assertTrue(text)
                self.assertEqual(pages, [])
                self.assertEqual({p.name for p in folder.iterdir()}, {'原文.txt','配置.json'})
                self.assertNotIn('python', cfg)
                validate_preset(cfg)

    def test_bad_preset(self):
        _, cfg, _ = read_sample(SAMPLE / TEMPLATES[0])
        for key, value in [('字号', 103), ('引擎','不支持'), ('页数',0), ('笔迹变化',True)]:
            with self.assertRaises(ValueError):
                validate_preset({**cfg, key:value})

    def test_inline_block_and_page_break(self):
        body = '解 $x$\n$$\nx=2\n$$\n---\n结论'
        self.assertEqual([v[1] for v in blocks(body)], ['line','display','page','line'])
        with self.assertRaisesRegex(ValueError,'第 2 行'):
            list(blocks('题目\n$x'))

    def test_preferences_do_not_depend_on_cwd(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True):
            path = Path(temp) / 'engines.json'
            with patch.object(config, 'ENGINE_FILE', path):
                config.save_json(path, {'web':'custom/程序.exe'})
                self.assertEqual(config.engine_paths()['web'], config.ROOT / 'custom/程序.exe')
                with patch.dict(os.environ, {'MOJIAN_ENGINE':'override.exe'}):
                    self.assertEqual(config.engine_paths()['web'], config.ROOT / 'override.exe')

    def test_export_source_opt_in_and_pixels(self):
        buf = BytesIO()
        Image.new('L',(1440,1920),255).save(buf,'PNG')
        raw = buf.getvalue()
        style = (52,'课堂笔记','中性笔黑',0,2026,40,0)
        with tempfile.TemporaryDirectory() as temp:
            dest = export(temp,[raw],*style)
            self.assertFalse((dest / '原文.txt').exists())
            self.assertFalse((dest / '配置.json').exists())
            cfg = config.read_json(SAMPLE / TEMPLATES[0] / '配置.json')
            dest = export(temp,[raw],*style,source=('示例',cfg))
            self.assertEqual(config.read_json(dest/'配置.json'),cfg)
            self.assertEqual((dest/'原文.txt').read_text(encoding='utf8'),'示例')
            self.assertEqual((dest/'原图/001.png').read_bytes(),raw)
            with Image.open(dest/'001.png') as final:
                self.assertIsNone(ImageChops.difference(scan(raw,*style), final).getbbox())


if __name__ == '__main__':
    unittest.main()
