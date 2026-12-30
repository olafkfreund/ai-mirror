import random
import struct
import sys
import time
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from ai_mirror import image  # noqa: E402


def make(w, h, pixels=None):
    return struct.pack(">II", w, h) + (pixels or b"\0" * w*h*3)

def raw_capture(fake):
    """Stub grim under the downscaled raw path and let only that path's guard seam through."""
    import contextlib
    from unittest.mock import patch
    from ai_mirror import control
    real = control.guard.check

    def check(seam, stub):
        if stub != 'control._capture_unscaled_ppm':
            real(seam, stub)
    stack = contextlib.ExitStack()
    stack.enter_context(patch.object(control, '_capture_timed', side_effect=fake))
    stack.enter_context(patch.object(control.guard, 'check', check))
    return stack


class ImageTests(unittest.TestCase):
    def test_ppm_comments_and_payload(self):
        self.assertEqual(image.read_ppm(b"P6\n# hi\n2 1\n255\nabc123"), make(2, 1, b"abc123"))

    def test_png_roundtrip_and_crcs(self):
        img=make(2,1,b"abcdef"); png=image.to_png(img, level=1); pos=8; chunks=[]
        self.assertEqual(image.to_png(img), png)
        while pos<len(png):
            n=struct.unpack(">I",png[pos:pos+4])[0]; kind=png[pos+4:pos+8]; data=png[pos+8:pos+8+n]
            self.assertEqual(struct.unpack(">I",png[pos+8+n:pos+12+n])[0],zlib.crc32(kind+data)&0xffffffff)
            chunks.append((kind,data)); pos+=12+n
        self.assertEqual([c[0] for c in chunks],[b"IHDR",b"IDAT",b"IEND"])
        self.assertEqual(zlib.decompress(chunks[1][1]),b"\0abcdef")
        self.assertEqual(chunks[1][1], zlib.compress(b"\0abcdef", 1))

    def test_downscale_matches_reference(self):
        rng = random.Random(150)
        samples = (
            (37, 23, rng.randbytes(37 * 23 * 3)),
            (64, 48, rng.randbytes(64 * 48 * 3)),
            (37, 23, bytes(rng.choices((0, 1, 254, 255), k=37 * 23 * 3))),
        )
        for factor in (1, 2, 3, 4):
            colours = b"\xff\x01\xfe", b"\0\0\0", b"\xfe\xff\x01"
            blocks = b"".join(colour * factor for colour in colours) * factor
            for w, h, pixels in (*samples, (3 * factor, factor, blocks)):
                with self.subTest(factor=factor, w=w, h=h):
                    out_w, out_h = w // factor, h // factor
                    area = factor * factor
                    expected = bytearray()
                    for y in range(out_h):
                        for x in range(out_w):
                            for channel in range(3):
                                total = sum(
                                    pixels[((y * factor + dy) * w + x * factor + dx) * 3 + channel]
                                    for dy in range(factor)
                                    for dx in range(factor)
                                )
                                expected.append((total + area // 2) // area)
                    self.assertEqual(image.downscale(make(w, h, pixels), factor),
                                     make(out_w, out_h, bytes(expected)))
            self.assertEqual(image.downscale(make(3 * factor, factor, blocks), factor),
                             make(3, 1, b"".join(colours)))

    def test_downscale_dimensions(self):
        img = make(37, 23)
        self.assertIs(image.downscale(img, 1), img)
        self.assertEqual(image._size(image.downscale(img, 4)), (9, 5))
        self.assertEqual(image.downscale(make(5120, 1440), 4), make(1280, 360))
        for w, h, factor in ((16385, 4, 4), (15364, 4, 4), (1, 4, 4), (3841, 1, 1)):
            with self.subTest(w=w, h=h, factor=factor), self.assertRaises(ValueError):
                image.downscale(make(w, h), factor)
        with self.assertRaises(ValueError):
            image.downscale(img, 5)
        with self.assertRaises(ValueError):
            image.downscale(img, True)

    def test_changed_box_and_clipped_fill(self):
        a=make(20,20); b=bytearray(a); b[8+(10*20+9)*3]=1
        self.assertEqual(image.changed_box(a,bytes(b)),(8,8,8,8))
        self.assertEqual(image.fill(a,(-3,-3,5,5)), make(20,20))

    def test_dimension_limit(self):
        for dimensions in ((3841, 1), (1, 3841)):
            with self.subTest(dimensions=dimensions), self.assertRaises(ValueError):
                image.to_png(make(*dimensions))

    def test_label_white_on_black_box(self):
        img = make(30, 25, b"\xff" * (30 * 25 * 3))
        out = image.label(img, 2, 2, "e1")

        def px(x, y):
            off = 8 + (y * 30 + x) * 3
            return out[off:off + 3]

        # 'e' top-left (1 bit) is white; hollow middle (0 bit) and inter-glyph gap are black.
        self.assertEqual(px(5, 5), b"\xff\xff\xff")
        self.assertEqual(px(9, 9), b"\x00\x00\x00")
        self.assertEqual(px(14, 6), b"\x00\x00\x00")
        # A black margin on every side keeps the digits readable on a light window (#188).
        box = [px(x, y) for y in range(2, 23) for x in range(2, 29)
               if x < 5 or x >= 26 or y < 5 or y >= 20]
        self.assertEqual(set(box), {b"\x00\x00\x00"})
        # Outside the label box remains white.
        self.assertEqual({px(1, 1), px(29, 10), px(10, 23)}, {b"\xff\xff\xff"})
        with self.assertRaises(ValueError):
            image.label(img, 0, 0, "a")

    def test_outline(self):
        img = make(20, 20, b"\xff" * (20 * 20 * 3))
        out = image.outline(img, (2, 3, 10, 8), width=2)

        def px(x, y):
            off = 8 + (y * 20 + x) * 3
            return out[off:off + 3]

        self.assertEqual(px(2, 3), b"\x00\x00\x00")
        self.assertEqual(px(11, 10), b"\x00\x00\x00")
        self.assertEqual(px(5, 6), b"\xff\xff\xff")
        self.assertEqual(px(1, 3), b"\xff\xff\xff")
        clipped = image.outline(img, (-1, -1, 6, 6), width=2)
        self.assertEqual(clipped[8:11], b"\x00\x00\x00")

    def test_changed_box_1280x1280(self):
        a = make(1280, 1280)
        b = bytearray(a)
        b[8 + (17 * 1280 + 9) * 3] = 1
        b[8 + (1270 * 1280 + 1275) * 3] = 2
        self.assertEqual(image.changed_box(a, bytes(b)), (8, 16, 1272, 1256))
        self.assertIsNone(image.changed_box(a, a))

    def test_changed_box_1920x1080_identical_fast(self):
        a = make(1920, 1080)
        b = bytes(a)
        t0 = time.perf_counter()
        res = image.changed_box(a, b)
        elapsed = time.perf_counter() - t0
        self.assertIsNone(res)
        self.assertLess(elapsed, 0.05)

    def test_size_short_input_raises_value_error(self):
        for n in range(8):
            with self.subTest(n=n), self.assertRaises(ValueError):
                image._size(b"\0" * n)

    def test_read_ppm_rejects_zero_and_negative_dimensions(self):
        for data in (
            b"P6\n0 2\n255\n",
            b"P6\n2 0\n255\n",
            b"P6\n-2 2\n255\n",
            b"P6\n-2 -1\n255\nabc123",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                image.read_ppm(data)

    def test_read_ppm_rejects_oversized_header_before_payload(self):
        for dimensions in (b"1000000 1", b"1 1000000", b"1000000 1000000"):
            with self.subTest(dimensions=dimensions), self.assertRaisesRegex(ValueError, "invalid image dimensions"):
                image.read_ppm(b"P6\n" + dimensions + b"\n255\n")

    def test_read_ppm_honours_max_side(self):
        ppm = b"P6\n3841 1\n255\n" + b"\0" * (3841 * 3)
        with self.assertRaises(ValueError):
            image.read_ppm(ppm)
        img = image.read_ppm(ppm, max_side=3841)
        self.assertEqual(img, make(3841, 1))
        self.assertEqual(image._size(img, max_side=3841), (3841, 1))


if __name__ == "__main__": unittest.main()
