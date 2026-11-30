"""Minimal parser for the NIST AMMT melt-pool ImageJ TIFF stacks (stdlib only).

The MPMcamera_L0xxx.tif files are big-endian ("MM\\0*") ImageJ stacks: the
first IFD (at offset 8) describes one 120x120 8-bit grayscale uncompressed
strip, the ImageDescription carries "images=N", ImageJ metadata (tags
50838/50839, slice labels) follows, and the N frames are stored contiguously
from the first strip offset (frame k at strip0 + k * width * height).  The
remaining IFDs sit after the pixel data at the end of the file and are not
needed to slice frames.
"""

import re
import struct

__all__ = ["TiffError", "parse_header"]

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 16: 8}


class TiffError(ValueError):
    pass


def parse_header(buf):
    if len(buf) < 16 or buf[:4] != b"MM\x00\x2a":
        raise TiffError("not a big-endian classic TIFF")
    ifd = struct.unpack_from(">I", buf, 4)[0]
    if ifd + 2 > len(buf):
        raise TiffError("first IFD beyond buffer")
    n = struct.unpack_from(">H", buf, ifd)[0]
    if not 1 <= n <= 64 or ifd + 2 + 12 * n + 4 > len(buf):
        raise TiffError("implausible IFD entry count %d" % n)
    tags = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from(">HHI", buf, ifd + 2 + 12 * i)
        size = _TYPE_SIZE.get(typ)
        if size is None:
            raise TiffError("unknown TIFF type %d for tag %d" % (typ, tag))
        voff = ifd + 2 + 12 * i + 8
        if size * cnt > 4:
            voff = struct.unpack_from(">I", buf, voff)[0]
        if tag in (256, 257, 258, 259, 262, 273, 277, 278, 279):
            if cnt != 1:
                raise TiffError("tag %d has count %d (expected 1)" % (tag, cnt))
            val = struct.unpack_from(">H" if typ == 3 else ">I", buf, voff)[0]
            tags[tag] = val
        elif tag == 270:
            if voff + cnt > len(buf):
                raise TiffError("ImageDescription beyond buffer")
            tags[270] = bytes(buf[voff:voff + cnt]).rstrip(b"\x00").decode("latin-1")
    for t in (256, 257, 258, 273, 279):
        if t not in tags:
            raise TiffError("missing TIFF tag %d" % t)
    desc = tags.get(270, "")
    m = re.search(r"(?m)^images=(\d+)$", desc)
    if not desc.startswith("ImageJ=") or not m:
        raise TiffError("ImageDescription lacks ImageJ images=N")
    g = {
        "width": tags[256],
        "height": tags[257],
        "bits": tags[258],
        "compression": tags.get(259, 1),
        "photometric": tags.get(262),
        "spp": tags.get(277, 1),
        "rows_per_strip": tags.get(278, tags[257]),
        "strip0": tags[273],
        "strip_bytes": tags[279],
        "images": int(m.group(1)),
        "imagej": desc.split("\n", 1)[0],
        "description": desc,
    }
    g["frame_bytes"] = g["width"] * g["height"] * g["spp"] * g["bits"] // 8
    if g["compression"] != 1:
        raise TiffError("compressed TIFF strips (compression=%d)" % g["compression"])
    if g["strip_bytes"] != g["frame_bytes"]:
        raise TiffError("strip byte count %d != frame bytes %d" % (g["strip_bytes"], g["frame_bytes"]))
    return g
