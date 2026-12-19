"""Offline regression tests. No network, external handwriting tools or personal files."""
from io import BytesIO
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image, ImageChops
from handscan.gel import page_pose, scan_map

from build_windows import include_templates, TEMPLATES
from handscan import config
from handscan.app import SAMPLE, read_sample, validate_preset
from handscan.engines.worker import blocks, corrections, strike
from handscan.paper import export, scan, stagger_lines
from handscan.pdf import export_pdf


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
        for key, value in [('字号', 103), ('引擎','不支持'), ('页数',0), ('笔迹变化',True),
                           ('每行错落程度',101), ('每行错落程度',False), ('错字涂改','涂黑'),
                           ('每千字次数',0), ('每千字次数',True), ('每千字次数',21)]:
            with self.assertRaises(ValueError):
                validate_preset({**cfg, key:value})

    def test_corrected_glyph_selection(self):
        text = '下午的实验课上，我们先记录室内的温度。'
        chosen = list(corrections(text, 567, 1, 0, 20))
        self.assertEqual([(i, c, text[i]) for i, c, _ in chosen], [(11, '计', '记')])
        self.assertEqual(chosen, list(corrections(text, 567, 1, 0, 20)))
        for token in ('13.8', '3.2 kPa', '1千克', '第二节', '第十三题', '10米每秒'):
            self.assertFalse(list(corrections(token, 567, 1, 0, 1000)))

    def test_strike_count_and_replay(self):
        def stroke(style, seed):
            image = Image.new('RGBA', (92, 80))
            strike(image, 76, style, seed)
            column = np.asarray(image.getchannel('A'))[:,46] > 0
            return image, int(np.count_nonzero(column[1:] & ~column[:-1]))
        self.assertEqual(stroke('单横线', 10)[1], 1)
        self.assertEqual(stroke('双横线', 10)[1], 2)
        self.assertEqual(stroke('双横线', 10), stroke('双横线', 10))
        self.assertEqual({stroke('自然混合', i)[1] for i in range(20)}, {1, 2})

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

    def test_skew_presets_and_geometry(self):
        _, cfg, _ = read_sample(SAMPLE / TEMPLATES[0])
        cfg.pop('文档偏斜', None)
        cfg.pop('位置偏移', None)
        validate_preset(cfg)
        for invalid in (-1, 101, True, 1.5):
            with self.assertRaises(ValueError):
                validate_preset(dict(cfg, 文档偏斜=invalid))
            with self.assertRaises(ValueError):
                validate_preset(dict(cfg, 位置偏移=invalid))
        def drop(seed, amount):
            _, y = scan_map(1440, 1920, amount, seed)
            return float(y[960, 132] - y[960, -132])
        self.assertEqual(drop(2026, 0), 0)
        self.assertGreater(abs(drop(57, 55)), 12)
        self.assertGreater(abs(drop(2026, 100)), abs(drop(2026, 55)))
        self.assertNotEqual(drop(2026, 55), drop(2027, 55))

    def test_stack_is_nearly_level_with_occasional_outliers(self):
        poses = np.array([[page_pose(seed, i) for i in range(10)] for seed in range(512)])
        # Small average bias is distinct from the per-page long tail.
        for series, threshold in zip(poses.transpose(2, 0, 1), (.7, 15, 11)):
            self.assertLess(np.median(np.abs(series.mean(axis=1))), threshold * .4)
            self.assertLess(abs(series.mean()), .18 * series.std())
            large = np.abs(series) > threshold
            self.assertTrue(.025 < large.mean() < .14)
            # Compare every pair, not just adjacent sheets. Reversals are rare,
            # not impossible. A high correlation for *all* sheets is undesirable.
            i, j = np.triu_indices(10, 1)
            both = large[:,i] & large[:,j]
            agree = series[:,i] * series[:,j] > 0
            self.assertGreater(agree[both].mean(), .80)
            self.assertLess(np.mean((both & ~agree)[:,j == i+1]), .002)
            adjacent = np.corrcoef(series[:,:-1].ravel(), series[:,1:].ravel())[0,1]
            self.assertTrue(.02 < adjacent < .6)

    def test_loose_feed_has_real_mass_near_and_across_zero(self):
        tilts, travel = [], []
        for seed in range(256):
            stack = np.random.default_rng([seed, 21])
            bias = np.clip(stack.normal(0, .045, 3), -.09, .09)
            turn = stack.choice([-1, 1])
            heading = stack.uniform(-np.pi, np.pi)
            for i in range(12):
                if np.random.default_rng([seed, 25, i]).random() >= .18:
                    continue
                angle = page_pose(seed, i, 100, 0)[0]
                _, dx, dy = page_pose(seed, i, 0, 100)
                tilts.append(turn * (angle/2.6 - bias[0]))
                travel.append((dx/60 - bias[1])*np.cos(heading)
                              + (dy/44 - bias[2])*np.sin(heading))
        for values in map(np.asarray, (tilts, travel)):
            self.assertTrue(.38 < values.mean() < .54)
            self.assertTrue(.25 < values.std() < .38)
            self.assertTrue(.03 < (values < 0).mean() < .14)
            self.assertGreater((np.abs(values) < .15).mean(), .07)

    def test_independent_placement_and_random_access(self):
        expected = page_pose(57, 7, 100, 100)
        for i in (2, 49, 0, 1):
            pose = page_pose(57, i, 100, 100)
            self.assertTrue((np.abs(pose) <= [2.6, 60, 44]).all())
        self.assertEqual(page_pose(57, 7, 100, 100), expected)
        self.assertEqual(page_pose(2026, 3, 0, 0), (0, 0, 0))
        self.assertEqual(page_pose(2026, 3, 100, 0)[1:], (0, 0))
        self.assertEqual(page_pose(2026, 3, 0, 100)[0], 0)
        self.assertGreater(abs(page_pose(143, 0, 0, 100)[1]), 15)
        # No tilt: outward shift is identical at both ends of the paper.
        x, y = scan_map(1440, 1920, 0, 2026, offset=100)
        _, dx, dy = page_pose(2026, 0, 0, 100)
        for u,v in [(100,200), (1250,1800)]:
            self.assertAlmostEqual(float(x[v,u]), u-dx, places=3)
            self.assertAlmostEqual(float(y[v,u]), v-dy, places=3)

    def test_skew_does_not_cut_notebook_rules(self):
        buf = BytesIO()
        Image.new('L',(1440,1920),255).save(buf, 'PNG')
        args = (buf.getvalue(), 56, '课堂笔记', '中性笔黑')
        self.assertEqual(scan(*args, 0, 2026, skew=100), scan(*args, 0, 2026, skew=0))
        tilted = scan(*args, 55, 57, skew=100, offset=0).convert('L')
        # Empty mid-page rule: both ends must survive even past the old ±18 px band.
        y = 160 + 14*56
        strip = np.asarray(tilted)[y-28:y+29, 180:1260]
        self.assertLess(strip.min(axis=0).max(), 100)
        self.assertGreater(abs(int(strip[:,0].argmin()) - int(strip[:,-1].argmin())), 35)

    def test_stagger_preserves_ink_equations_and_margins(self):
        page = Image.new('L', (1440, 1920), 255)
        page.info['mojian.lines'] = '[[160,216],[216,328],[384,440],[440,496]]'
        page.paste(0, (132, 172, 780, 214))
        page.paste(0, (198, 223, 510, 318))  # tall inline math
        page.paste(0, (251, 338, 870, 380))  # separate display
        page.paste(0, (132, 390, 1400, 435))
        page.paste(0, (0, 448, 1440, 490))
        def shifted(amount, index=0):
            return stagger_lines(page, 56, 38, True, 2026, index, amount)
        full = shifted(100)
        self.assertEqual(page, shifted(0))
        self.assertEqual(full, shifted(100))
        self.assertNotEqual(full, shifted(100, 1))
        self.assertNotEqual(page, full)
        for rect in [(0,328,1440,384), (0,440,1440,496)]:
            self.assertEqual(page.crop(rect), full.crop(rect))
        self.assertTrue(np.array_equal(np.asarray(full).sum(axis=1), np.asarray(page).sum(axis=1)))
        for img in (shifted(45), full):
            edges = (np.asarray(img)[223:318] == 0).argmax(axis=1)
            self.assertEqual(np.ptp(edges), 0)
            self.assertLessEqual(abs(int(edges[0])-198), 38)
        self.assertLess(abs(int(np.argmin(np.asarray(shifted(45))[240]))-198),
                        abs(int(np.argmin(np.asarray(full)[240]))-198))

    def test_legacy_text_stagger_without_scanner(self):
        page = Image.new('L', (1440, 1920), 255)
        for i in range(8):
            page.paste(0, (132, 170+56*i, 780, 208+56*i))
        page.paste(0, (132, 640, 410, 850))  # unbroken drawing
        buf = BytesIO()
        page.save(buf, 'PNG')
        args = (buf.getvalue(), 56, '课堂笔记', '中性笔细黑', 0, 2026, 38)
        a, b = (scan(*args, stagger=n) for n in (0, 100))
        self.assertNotEqual(a, b)
        self.assertEqual(a.crop((0,620,1440,900)), b.crop((0,620,1440,900)))
        self.assertEqual(a.crop((0,0,1440,162)), b.crop((0,0,1440,162)))
        self.assertEqual(a.crop((0,214,1440,219)), b.crop((0,214,1440,219)))
        starts = [np.argmin(np.asarray(b)[184+56*i,:,0]) for i in range(8)]
        self.assertLess(min(starts), 132)
        self.assertGreater(max(starts), 132)

    def test_pdf_order_and_failed_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / '整稿.pdf'
            style = (56, '课堂笔记', '中性笔黑', 55, 2026, 42, 0)
            with patch('handscan.pdf.scan', return_value=Image.new('RGB',(3,4))) as render:
                export_pdf(dest, [b'a', b'b'], *style, skew=83, offset=37, stagger=76)
                self.assertEqual([c.kwargs['stagger'] for c in render.call_args_list], [76, 76])
                self.assertEqual([c.kwargs['offset'] for c in render.call_args_list], [37, 37])
                self.assertEqual([c.kwargs['skew'] for c in render.call_args_list], [83, 83])
                self.assertEqual([(c.args[0], c.args[5], c.kwargs['page_index'])
                                  for c in render.call_args_list], [(b'a', 2026, 0), (b'b', 2026, 1)])
            pdf = dest.read_bytes()
            self.assertTrue(pdf.startswith(b'%PDF-'))
            self.assertEqual(pdf.count(b'/Type /Page '), 2)
            self.assertIn(b'/Kids [3 0 R 6 0 R]', pdf)
            with self.assertRaises(ValueError):
                export_pdf(dest, [], *style)
            with self.assertRaises(OSError):
                export_pdf(dest, [b'bad PNG'], *style)
            self.assertEqual(dest.read_bytes(), pdf)
            self.assertEqual(list(Path(temp).iterdir()), [dest])

    def test_export_source_opt_in_and_pixels(self):
        buf = BytesIO()
        sheet = Image.new('L',(1440,1920),255)
        sheet.paste(0, (132, 222, 900, 260))
        sheet.paste(0, (132, 280, 900, 310))
        sheet.save(buf,'PNG')
        raw = buf.getvalue()
        style = (52,'课堂笔记','中性笔黑',55,2026,40,0)
        with tempfile.TemporaryDirectory() as temp:
            dest = export(temp,[raw],*style)
            self.assertFalse((dest / '原文.txt').exists())
            self.assertFalse((dest / '配置.json').exists())
            cfg = config.read_json(SAMPLE / TEMPLATES[0] / '配置.json')
            cfg['文档偏斜'] = 80
            cfg['位置偏移'] = 39
            cfg['每行错落程度'] = 86
            dest = export(temp,[raw],*style,source=('示例',cfg),skew=80,offset=39,stagger=86)
            self.assertEqual(config.read_json(dest/'配置.json'),cfg)
            self.assertEqual((dest/'原文.txt').read_text(encoding='utf8'),'示例')
            self.assertEqual((dest/'原图/001.png').read_bytes(),raw)
            with Image.open(dest/'001.png') as final:
                self.assertIsNone(ImageChops.difference(scan(raw,*style,skew=80,offset=39,stagger=86), final).getbbox())


if __name__ == '__main__':
    unittest.main()
