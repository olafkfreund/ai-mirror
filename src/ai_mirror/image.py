"""Small in-memory PPM and PNG helpers."""
import struct
import zlib


_FONT = {
    "e": (0b111, 0b100, 0b110, 0b100, 0b111),
    **{str(n): rows for n, rows in zip(range(10), (
        (7,5,5,5,7),(2,6,2,2,7),(7,1,7,4,7),(7,1,7,1,7),
        (5,5,7,1,1),(7,4,7,1,7),(7,4,7,5,7),(7,1,1,1,1),
        (7,5,7,5,7),(7,5,7,1,7)))}
}

# The screenshot max_size also caps 4x region zoom. Limit RGB frames to 3840² pixels.
_MAX_SIDE = 3840


def _valid_dimensions(w, h, max_side):
    return 0 < w <= max_side and 0 < h <= max_side


def _size(img, max_side=_MAX_SIDE):
    if len(img) < 8:
        raise ValueError("invalid image")
    w, h = struct.unpack(">II", img[:8])
    if not _valid_dimensions(w, h, max_side) or len(img) != 8 + w*h*3:
        raise ValueError("invalid image dimensions or data")
    return w, h


def read_ppm(data, max_side=_MAX_SIDE):
    if not isinstance(data, bytes):
        raise ValueError("PPM must be bytes")
    i, tokens = 0, []
    while len(tokens) < 4:
        while i < len(data) and data[i] in b" \t\r\n":
            i += 1
        if i < len(data) and data[i] == 35:
            while i < len(data) and data[i] not in b"\r\n": i += 1
            continue
        start = i
        while i < len(data) and data[i] not in b" \t\r\n#": i += 1
        if start == i: raise ValueError("invalid PPM header")
        tokens.append(data[start:i])
    if tokens[0] != b"P6" or tokens[3] != b"255": raise ValueError("unsupported PPM")
    w, h = int(tokens[1]), int(tokens[2])
    if not _valid_dimensions(w, h, max_side): raise ValueError("invalid image dimensions")
    if i >= len(data) or data[i] not in b" \t\r\n": raise ValueError("invalid PPM separator")
    i += 1
    if len(data) - i != w*h*3: raise ValueError("invalid PPM pixel data")
    return struct.pack(">II", w, h) + data[i:]


def _rect(img, rect):
    w, h = _size(img)
    x, y, rw, rh = rect
    return w, h, max(0,x), max(0,y), min(w,x+rw), min(h,y+rh)


_MARGIN = 3


def fill(img, rect):
    w,h,x0,y0,x1,y1 = _rect(img, rect)
    out = bytearray(img)
    for y in range(y0,y1):
        out[8+(y*w+x0)*3:8+(y*w+x1)*3] = b"\0"*((x1-x0)*3)
    return bytes(out)


def outline(img, rect, width=2):
    x,y,w,h=rect
    result=img
    for r in ((x,y,w,width),(x,y+h-width,w,width),(x,y,width,h),(x+w-width,y,width,h)):
        result=fill(result,r)
    return result


def label(img, x, y, text):
    """White digits in a black box, with a margin: digits at the edge would merge with a light window (#188)."""
    w, h = _size(img)
    for ch in text:
        if ch not in _FONT:
            raise ValueError("label supports e and digits")
    if not text:
        return bytes(img)
    out = bytearray(fill(img, (x, y, len(text) * 12 - 3 + 2 * _MARGIN, 15 + 2 * _MARGIN)))
    x, y = x + _MARGIN, y + _MARGIN
    for n, ch in enumerate(text):
        for row, bits in enumerate(_FONT[ch]):
            for col in range(3):
                if bits & (1 << (2 - col)):
                    for dy in range(3):
                        for dx in range(3):
                            px, py = x + n * 12 + col * 3 + dx, y + row * 3 + dy
                            if 0 <= px < w and 0 <= py < h:
                                off = 8 + (py * w + px) * 3
                                out[off:off + 3] = b"\xff" * 3
    return bytes(out)


def changed_box(a, b, block=8):
    wa, ha = _size(a)
    wb, hb = _size(b)
    if (wa, ha) != (wb, hb) or block <= 0:
        raise ValueError("images must match and block be positive")
    if a == b:
        return None
    stride = wa * 3
    step = block * 3
    nblocks = (wa + block - 1) // block
    min_bx, max_bx = nblocks, -1
    min_by, max_by = ha, -1
    for y in range(ha):
        off = 8 + y * stride
        if a[off:off + stride] == b[off:off + stride]:
            continue
        by = y // block
        if by < min_by:
            min_by = by
        if by > max_by:
            max_by = by
        for bx in range(min_bx):
            boff = off + bx * step
            end = min(off + stride, boff + step)
            if a[boff:end] != b[boff:end]:
                min_bx = bx
                if bx > max_bx:
                    max_bx = bx
                break
        for bx in range(nblocks - 1, max_bx, -1):
            boff = off + bx * step
            end = min(off + stride, boff + step)
            if a[boff:end] != b[boff:end]:
                max_bx = bx
                break
    if max_by < 0:
        return None
    x0 = min_bx * block
    y0 = min_by * block
    x1 = min(wa, (max_bx + 1) * block)
    y1 = min(ha, (max_by + 1) * block)
    return x0, y0, x1 - x0, y1 - y0


def downscale(img, factor):
    if type(factor) is not int or factor not in (1, 2, 3, 4):
        raise ValueError("downscale factor must be an integer from 1 to 4")
    w, h = _size(img, max_side=16384)
    out_w, out_h = w // factor, h // factor
    if not _valid_dimensions(out_w, out_h, _MAX_SIDE):
        raise ValueError("invalid scaled image dimensions")
    if factor == 1:
        return img

    area = factor * factor
    quotients = bytes(v // area for v in range(256))
    remainders = bytes(v % area for v in range(256))
    rounding = bytes((v + area // 2) // area for v in range(256))
    row_bytes = out_w * 3
    plane = bytearray(row_bytes * out_h)
    quotient_sum = remainder_sum = 0
    # Each byte sums at most area quotients or remainders, so neither sum carries.
    for dy in range(factor):
        for dx in range(factor):
            for y in range(out_h):
                src = 8 + ((y * factor + dy) * w + dx) * 3
                dst = y * row_bytes
                for channel in range(3):
                    plane[dst + channel:dst + row_bytes:3] = img[
                        src + channel:src + row_bytes * factor:3 * factor
                    ]
            quotient_sum += int.from_bytes(plane.translate(quotients), "big")
            remainder_sum += int.from_bytes(plane.translate(remainders), "big")
    rounded = remainder_sum.to_bytes(len(plane), "big").translate(rounding)
    pixels = (quotient_sum + int.from_bytes(rounded, "big")).to_bytes(len(plane), "big")
    return struct.pack(">II", out_w, out_h) + pixels


def to_png(img, level=1):
    w,h=_size(img); raw=img[8:]
    rows=b"".join(b"\0"+raw[y*w*3:(y+1)*w*3] for y in range(h))
    def chunk(kind,data):
        return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">2I5B",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(rows,level))+chunk(b"IEND",b"")
