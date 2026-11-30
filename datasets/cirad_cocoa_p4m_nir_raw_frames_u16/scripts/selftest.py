"""Synthetic self-test of both parse paths (p4m_lib via tarfile, verify_lib via zlib).

Builds a small tar.gz shaped like a MK2ZRG plot archive: directory entries,
P4M-like band TIFFs (1600x1300 uint16, single strip at offset 8, IFD after
the strip, XMP in tag 700), an RGB JPEG stand-in, and a long (GNU) name, then
checks that both readers agree on members, bands and pixel bytes.
Usage: python3 -I selftest.py <scripts_dir> <scratch_dir>
"""
import io
import random
import struct
import sys
import tarfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import p4m_lib as L
import verify_lib as V

W, H = L.WIDTH, L.HEIGHT


def make_tiff(band: str, idx: int, seed: int) -> tuple[bytes, bytes]:
    rnd = random.Random(seed)
    vals = [(rnd.randrange(64, 1024) << 6) for _ in range(W * H // 64)] * 64
    strip = struct.pack(f"<{W*H}H", *vals)
    xmp = (f'<x:xmpmeta><rdf:Description drone-dji:RelativeAltitude="+80.00" '
           f'drone-dji:BandName="{band}" drone-dji:SensorIndex="{idx}" '
           f'drone-dji:ExposureTime="961" drone-dji:SensorGain="1.000" '
           f'drone-dji:CaptureUUID="abc" drone-dji:DroneID="d1" xmp:CreateDate="2022-05-05">'
           f'<Camera:BandName>{band}</Camera:BandName><Camera:BlackCurrent>4096</Camera:BlackCurrent>'
           f'</rdf:Description></x:xmpmeta>').encode()
    ifd_off = 8 + len(strip)
    entries = [
        (256, 3, 1, W), (257, 3, 1, H), (258, 3, 1, 16), (259, 3, 1, 1), (262, 3, 1, 1),
        (273, 3, 1, 8), (277, 3, 1, 1), (278, 4, 1, H), (279, 4, 1, len(strip)),
        (700, 1, len(xmp), None), (50714, 3, 1, 4096),
    ]
    n = len(entries)
    extra_off = ifd_off + 2 + 12 * n + 4
    ifd = struct.pack("<H", n)
    for tag, typ, cnt, val in entries:
        if val is None:
            ifd += struct.pack("<HHII", tag, typ, cnt, extra_off)
        else:
            ifd += struct.pack("<HHII", tag, typ, cnt, val)
    ifd += b"\0\0\0\0"
    data = b"II*\x00" + struct.pack("<I", ifd_off) + strip + ifd + xmp
    return data, strip


def main():
    scratch = Path(sys.argv[2])
    scratch.mkdir(parents=True, exist_ok=True)
    tgz = scratch / "plot_B99.tar.gz"
    bands = ["Blue", "Green", "Red", "RedEdge", "NIR"]
    expect = {}
    with tarfile.open(tgz, "w:gz", format=tarfile.GNU_FORMAT) as tf:
        for d in ["plot_B99", "plot_B99/Image multi"]:
            ti = tarfile.TarInfo(d); ti.type = tarfile.DIRTYPE; tf.addfile(ti)
        for cap in (1, 2):
            for bi, band in enumerate(bands, 1):
                data, strip = make_tiff(band, bi, cap * 10 + bi)
                name = f"plot_B99/Image multi/DJI_00{cap}{bi}.TIF"
                ti = tarfile.TarInfo(name); ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
                if band == "NIR":
                    expect[name] = strip
        jpg = b"\xff\xd8" + b"x" * 1000 + b"\xff\xd9"
        ti = tarfile.TarInfo("plot_B99/Image RGB/" + "L" * 120 + ".JPG"); ti.size = len(jpg)
        tf.addfile(ti, io.BytesIO(jpg))

    got_a = {}
    with tarfile.open(tgz, "r|gz") as tf:
        for m in tf:
            if not m.isfile() or not L.MEMBER_RE.match(m.name):
                continue
            data = tf.extractfile(m).read()
            hdr = L.frame_header(data)
            if hdr["xmp"]["band_name"] != "NIR":
                continue
            off, cnt = L.validate_nir_layout(data, hdr["tags"])
            got_a[m.name] = data[off:off + cnt]
            st = L.frame_stats(L.strip_values(got_a[m.name]))
            assert st["low6_nonzero"] == 0 and L.degenerate_reason(st, W * H) is None, st

    got_b = {}
    names = []
    for name, typ, size, data in V.walk_tar_gz(tgz, lambda n: n.endswith(".TIF")):
        names.append(name)
        if data is None:
            continue
        ifd = V.read_ifd(data)
        if V.band_from_xmp(data, ifd) != ("NIR", "NIR"):
            continue
        off = ifd[273][2]; cnt = ifd[279][2]
        got_b[name] = data[off:off + cnt]
    assert any(n.endswith("L" * 120 + ".JPG") for n in names), "GNU long name not resolved"
    assert got_a == expect == got_b, "parse paths disagree"
    # Degeneracy rules.
    const = L.frame_stats([4096 * 4] * 1000)
    assert L.degenerate_reason(const, 1000) == "constant"
    sat = L.frame_stats([1023 << 6] * 200 + [4096] * 300 + list(range(0, 32000, 64)))
    assert L.degenerate_reason(sat, 1000) == "saturated", sat
    odd = L.frame_stats([4112, 4096])  # multiple of 16 but not of 64
    assert odd["low6_nonzero"] == 1
    print(f"selftest ok nir_frames={len(got_a)} members={len(names)}")


main()
