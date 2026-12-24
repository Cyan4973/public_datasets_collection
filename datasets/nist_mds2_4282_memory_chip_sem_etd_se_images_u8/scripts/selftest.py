#!/usr/bin/env python3
"""Synthetic self-test of the FEI TIFF parsing and R-plane extraction.

Writes (in memory) a TIFF with the exact mds2-4282 layout: IFD at 8 with the
same 16 tags, StripOffsets at 206, StripByteCounts at 7754, 1887 contiguous
6144-byte RGB strips from 15302, X/YResolution rationals and the FEI INI
after the pixels.  Pixel bytes are a known pattern with R==G==B except for a
few overlay pixels and a distinct databar.  Checks that check_layout accepts
it, that build's per-strip extraction and verify's contiguous slice agree
with the known R plane, that both R==G==B estimators agree with the known
count, and that wrong detector / ResolutionY / databar / compression /
strip-count variants are rejected.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sem_common as C  # noqa: E402
import build  # noqa: E402
import verify  # noqa: E402

INI_TEMPLATE = (
    "[User]\r\nDate=06/20/2023\r\nTime=11:37:30 AM\r\n\r\n"
    "[System]\r\nType=SEM\r\nSystemType=Quanta FEG\r\n\r\n"
    "[Beam]\r\nHV=30000\r\nSpot=3\r\nScanRotation=4.71239\r\nBeam=EBeam\r\n\r\n"
    "[EBeam]\r\nHFW=1.15628e-006\r\n\r\n"
    "[Scan]\r\nDwelltime=1e-005\r\nPixelWidth=5.64589e-010\r\nPixelHeight=5.64589e-010\r\n\r\n"
    "[Stage]\r\nWorkingDistance=0.0100992\r\n\r\n"
    "[Image]\r\nDigitalContrast=1\r\nDigitalBrightness=0\r\nDigitalGamma=1\r\n"
    "ResolutionX=2048\r\nResolutionY={resy}\r\nPostProcessing=None\r\n\r\n"
    "[Vacuum]\r\nUserMode=High vacuum\r\n\r\n"
    "[Detectors]\r\nNumber=1\r\nName={det}\r\nMode=Custom\r\n\r\n"
    "[ETD]\r\nContrast=65.8973\r\nBrightness=43.0319\r\nMix=100\r\nGrid=250\r\n\r\n"
    "[PrivateFei]\r\nBitShift=0\r\nDatabarHeight={bar}\r\n\r\n"
)


def make_tiff(det="ETD", resy=1768, bar=119, compression=1, nstrips=1887):
    W, H, RB = 2048, 1887, 6144
    ini = INI_TEMPLATE.format(det=det, resy=resy, bar=bar).encode("latin-1") + b"\x00"
    entries = [(254, 4, 1, 0), (256, 3, 1, W), (257, 3, 1, H), (258, 3, 3, 194),
               (259, 3, 1, compression), (262, 3, 1, 2), (273, 4, nstrips, 206), (277, 3, 1, 3),
               (278, 4, 1, 1), (279, 4, nstrips, 7754), (282, 5, 1, 0), (283, 5, 1, 0),
               (284, 3, 1, 1), (296, 3, 1, 3), (C.FEI_TAG, 2, len(ini), 0)]
    first = 15302
    pix_end = first + H * RB
    xres, yres, ini_off = pix_end, pix_end + 8, pix_end + 16
    buf = bytearray(ini_off + len(ini))
    buf[0:8] = b"II*\x00" + struct.pack("<I", 8)
    struct.pack_into("<H", buf, 8, len(entries))
    for i, (tag, typ, cnt, val) in enumerate(entries):
        if tag == 282:
            val = xres
        elif tag == 283:
            val = yres
        elif tag == C.FEI_TAG:
            val = ini_off
        struct.pack_into("<HHII", buf, 10 + 12 * i, tag, typ, cnt, val)
    struct.pack_into("<I", buf, 10 + 12 * len(entries), 0)
    struct.pack_into("<3H", buf, 194, 8, 8, 8)
    struct.pack_into(f"<{nstrips}I", buf, 206, *[first + r * RB for r in range(nstrips)])
    struct.pack_into(f"<{nstrips}I", buf, 7754, *[RB] * nstrips)
    struct.pack_into("<4I", buf, xres, 134, 1, 134, 1)
    buf[ini_off:ini_off + len(ini)] = ini
    expect_r = bytearray()
    overlay = 0
    for r in range(H):
        row = bytearray(RB)
        for x in range(W):
            if r < 1768:
                v = (r * 7 + x * 13 + (x * r) // 97) & 0xFF
                g = b = v
                if (x + r) % 1999 == 0:  # coloured overlay pixel
                    g, b = (v + 50) & 0xFF, v
                    overlay += 1
                expect_r.append(v)
            else:
                v = g = b = 255 if r == 1768 else 0
            row[3 * x:3 * x + 3] = bytes((v, g, b))
        buf[first + r * RB:first + (r + 1) * RB] = row
    assert len(buf) == ini_off + len(ini)
    return bytes(buf), bytes(expect_r), overlay


def expect_reject(label, **kw):
    buf, _, _ = make_tiff(**kw)
    try:
        C.check_layout(buf, label)
    except C.TiffError as exc:
        print(f"selftest: rejected {label}: {exc}")
        return
    raise SystemExit(f"FATAL selftest: {label} variant was accepted")


def main() -> int:
    buf, expect_r, overlay = make_tiff()
    offs, ini = C.check_layout(buf, "synthetic")
    info = C.frame_info(ini)
    assert info["pixel_width_m"] == 5.64589e-10 and info["etd_contrast"] == 65.8973, info
    r, g, b = build.extract_planes(buf, offs)
    if r != expect_r or len(r) != C.VALUES:
        raise SystemExit("FATAL selftest: build R plane differs from the synthetic truth")
    ifd = verify.own_ifd(buf)
    so = struct.unpack_from(f"<{ifd[273][1]}I", buf, ifd[273][2])
    block = buf[so[0]:so[0] + C.IMG_ROWS * C.ROW_BYTES]
    if block[0::3] != expect_r or ifd[256][2] != 2048 or ifd[257][2] != 1887:
        raise SystemExit("FATAL selftest: verify slice differs from the synthetic truth")
    want_grey = 1 - overlay / C.VALUES
    g1 = build.grey_fraction(r, g, b)
    g2 = verify.grey_fraction_interleaved(block)
    if abs(g1 - want_grey) > 1e-12 or abs(g2 - want_grey) > 1e-12:
        raise SystemExit(f"FATAL selftest: grey fraction {g1}/{g2} != {want_grey}")
    st = C.stats(r)
    C.check_policy(st, g1, C.constant_row_count(r), "synthetic")
    print(f"selftest: synthetic FEI TIFF ok (grey={g1:.6f}, overlay={overlay}, {st})")
    expect_reject("detector_bse", det="BSED")
    expect_reject("resolution_y", resy=1886)
    expect_reject("databar", bar=0)
    expect_reject("compressed", compression=5)
    expect_reject("strip_count", nstrips=1886)
    try:
        C.check_policy(C.stats(bytes(C.VALUES)), 1.0, 0, "constant")
    except SystemExit as exc:
        print(f"selftest: rejected constant frame: {exc}")
    else:
        raise SystemExit("FATAL selftest: constant frame accepted")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
