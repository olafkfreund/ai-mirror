import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from ai_mirror import image  # noqa: E402


def make(w, h, pixels=None):
    return struct.pack(">II", w, h) + (pixels or b"\0" * w*h*3)


class ImageTests(unittest.TestCase):
    def test_ppm_comments_and_payload(self):
        self.assertEqual(image.read_ppm(b"P6\n# hi\n2 1\n255\nabc123"), make(2, 1, b"abc123"))

    def test_png_roundtrip_and_crcs(self):
        img=make(2,1,b"abcdef"); png=image.to_png(img); pos=8; chunks=[]
        while pos<len(png):
            n=struct.unpack(">I",png[pos:pos+4])[0]; kind=png[pos+4:pos+8]; data=png[pos+8:pos+8+n]
            self.assertEqual(struct.unpack(">I",png[pos+8+n:pos+12+n])[0],zlib.crc32(kind+data)&0xffffffff)
            chunks.append((kind,data)); pos+=12+n
        self.assertEqual([c[0] for c in chunks],[b"IHDR",b"IDAT",b"IEND"])
        self.assertEqual(zlib.decompress(chunks[1][1]),b"\0abcdef")

    def test_changed_box_and_clipped_fill(self):
        a=make(20,20); b=bytearray(a); b[8+(10*20+9)*3]=1
        self.assertEqual(image.changed_box(a,bytes(b)),(8,8,8,8))
        self.assertEqual(image.fill(a,(-3,-3,5,5)), make(20,20))

    def test_dimension_limit(self):
        with self.assertRaises(ValueError): image.to_png(make(3841,1))


if __name__ == "__main__": unittest.main()
