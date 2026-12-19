"""Clipboard and offline diagram regressions, without accessing the system clipboard."""
import re
import unittest
from unittest.mock import Mock, patch
from PIL import Image

from handscan.app import DEFAULT_STYLE, Studio, validate_preset
from handscan.guide import BASIC_GUIDE
from handscan.engines.figure import render_figure
from handscan.engines.worker import blocks


class GuideTests(unittest.TestCase):
    def test_copy_only_the_guide(self):
        self.assertEqual(Studio().guide(), BASIC_GUIDE)
        self.assertTrue(BASIC_GUIDE.startswith('《基本指导》'))
        self.assertIn('手写扫描工具', BASIC_GUIDE)

    def test_failed_generation_keeps_previous_pages(self):
        studio = Studio()
        studio._pages = [b'previous']
        cfg = dict(DEFAULT_STYLE, 随机种子=143, 页数=1)
        with patch('handscan.app.render_trajectory', return_value=[]) as render:
            with self.assertRaisesRegex(ValueError, '没有生成页面'):
                studio.generate('新稿', cfg, True)
            self.assertEqual(render.call_args.args[-1], 143)
            self.assertEqual(studio._pages, [b'previous'])

    def test_actual_example(self):
        sample = BASIC_GUIDE.split("格式示例（仅示范写法）：\n")[1]
        parts = list(blocks(sample))
        self.assertEqual([kind for _, kind, _ in parts], ["line", "figure", "line", "display"])
        label = Mock(return_value=Image.new("RGBA", (10, 12), "black"))
        image = render_figure(parts[1][2], 800, 1100, 40, 68, 42, label)
        self.assertEqual([c.args[0] for c in label.call_args_list], ["$A$", "$B$", "$C$"])
        self.assertIsNotNone(image.getbbox())

    def test_guide_data_snippets(self):
        # Use the actual inline examples that the assistant will copy.
        notes = BASIC_GUIDE.split("格式示例（仅示范写法）：")[0]
        markers = re.findall(r'<circle [^>]+/>', notes)
        self.assertEqual(len(markers), 2)
        for marker in markers:
            svg = f'<svg viewBox="0 0 360 240">{marker}</svg>'
            alpha = render_figure(svg, 720, 480, 38, 68, 42, None).getchannel('A')
            self.assertGreater(alpha.getpixel((320, 240)), 200)
        cell = re.search(r'<text [^>]+>.*?</text>', notes)[0]
        label = Mock(return_value=Image.new('RGBA', (32, 24), 'black'))
        svg = f'<svg viewBox="0 0 360 240">{cell}</svg>'
        image = render_figure(svg, 720, 480, 38, 68, 42, label)
        self.assertEqual(image.getbbox(), (144, 68, 176, 92))

    def test_repeatable_strokes(self):
        art = ('<svg viewBox="0 0 360 180"><path d="M 10 40 H 350"/>'
               '<circle cx="200" cy="110" r="50"/>'
               '<path d="M 10 80 H 130" stroke-dasharray="5 3"/></svg>')
        def draw(strength, seed):
            return render_figure(art, 720, 500, 38, strength, seed, None).tobytes()
        self.assertEqual(draw(0, 1), draw(0, 2))
        self.assertEqual(draw(68, 1), draw(68, 1))
        self.assertNotEqual(draw(68, 1), draw(68, 2))

    def test_preserve_junctions(self):
        art = ('<svg viewBox="0 0 360 180"><path d="M 10 90 H 350"/>'
               '<path d="M 180 30 V 90 H 200 V 70"/></svg>')
        ink = render_figure(art, 720, 500, 38, 100, 143, None).getchannel('A')
        for x,y in [(20,180), (700,180), (360,180), (400,180), (400,140)]:
            self.assertGreater(ink.getpixel((x,y)), 90)
        # The horizontal edge must also reach the junction from the left.
        self.assertGreater(ink.getpixel((355,180)), 90)

    def test_drawing_precedence(self):
        art = ('<svg viewBox="0 0 300 180">'
               '<path d="M 25 30 H 275"/><circle cx="160" cy="105" r="48"/></svg>')
        ruler = art.replace('<svg ', '<svg data-tool="ruler" ')
        mixed = ruler.replace('<circle ', '<circle data-tool="freehand" ')

        def draw(source, mode='自动', amount=68, seed=143):
            return render_figure(source, 640, 400, 36, amount, seed, None, mode).getchannel('A')

        free = draw(art).tobytes()
        guided = draw(ruler).tobytes()
        self.assertNotEqual(free, guided)
        self.assertEqual(free, draw(mixed, '纯手绘').tobytes())
        self.assertEqual(guided, draw(mixed, '尺规辅助').tobytes())
        self.assertEqual(guided, draw(art, '尺规辅助').tobytes())
        self.assertNotIn(draw(mixed).tobytes(), (free, guided))
        self.assertEqual(draw(art, amount=0).tobytes(), draw(mixed, amount=0, seed=82).tobytes())
        with self.assertRaisesRegex(ValueError, 'data-tool'):
            draw(ruler.replace('ruler', 'typo'))

    def test_small_compass_circle_and_preset(self):
        svg = '<svg viewBox="0 0 120 80"><circle cx="60" cy="40" r="2"/></svg>'
        image = render_figure(svg, 360, 240, 40, 68, 55, None, '尺规辅助')
        self.assertIsNotNone(image.getbbox())
        old = dict(DEFAULT_STYLE, 随机种子=143, 页数=1)
        del old['作图方式']
        validate_preset(old)
        for mode in ('自动', '纯手绘', '尺规辅助'):
            validate_preset(dict(old, 作图方式=mode))
        with self.assertRaisesRegex(ValueError, '作图方式'):
            validate_preset(dict(old, 作图方式='其他'))

    def test_handwritten_markers(self):
        def draw(attr, seed=33, variation=68, mode='自动'):
            svg = f'<svg viewBox="0 0 100 80"><circle cx="50" cy="40" r="3" {attr}/></svg>'
            return render_figure(svg, 300, 240, 60, variation, seed, None, mode).getchannel('A')

        dot = 'data-marker="dot"'
        cross = 'data-marker="cross"'
        self.assertEqual(draw('fill="black"').tobytes(), draw(dot).tobytes())
        self.assertNotEqual(draw(dot).tobytes(), draw(cross).tobytes())
        self.assertEqual(draw('').getpixel((150,120)), 0)
        for attr in (dot, cross):
            self.assertGreater(draw(attr).getpixel((150,120)), 200)
            self.assertNotEqual(draw(attr).tobytes(), draw(attr, 34).tobytes())
            self.assertEqual(draw(attr, 33, 0).tobytes(), draw(attr, 34, 0).tobytes())
            for mode in ('纯手绘', '尺规辅助'):
                self.assertEqual(draw(attr, mode=mode).tobytes(), draw(attr, mode=mode).tobytes())
        with self.assertRaisesRegex(ValueError, 'data-marker'):
            draw('data-marker="square"')

    def test_invalid_figures(self):
        with self.assertRaisesRegex(ValueError, "第 2 行"):
            list(blocks("正文\n:::svg\n<svg/>"))
        for node in ('<script/>', '<image href="file:example"/>', '<path d="M 1"/>',
                     '<path d="M 0 0 L 10 10" transform="scale(2)"/>'):
            with self.subTest(node=node), self.assertRaises(ValueError):
                render_figure(f'<svg viewBox="0 0 200 200">{node}</svg>', 500, 500, 32, 60, 42, None)
