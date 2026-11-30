"""Synthetic self-test of both parse paths (ambench_lib and verify_lib).

Usage: python3 -I scripts/selftest.py <scripts_dir> <scratch_dir>

Builds Photron-like TIFFs (II*, 16-bit, uncompressed, 100 contiguous strips
starting at byte 8, IFD after the pixels, strip arrays after the IFD, same
11-tag layout as the FASTCAM files), packs them with the stdlib zipfile
module (deflate) together with a .cih and Thumbs.db, and checks that both
paths recover the exact pixels, the stride/p1 beam-on classification (a
partly shutter-blanked frame with a bright median must be excluded) and the
error paths.
"""
from __future__ import annotations

import random
import struct
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ambench_lib as L  # noqa: E402
import verify_lib as V  # noqa: E402

scratch = Path(sys.argv[2])
scratch.mkdir(parents=True, exist_ok=True)
W, H, NSTRIP = 24, 200, 100
RPS = H // NSTRIP


def make_tiff(vals: list[int], w: int = W, h: int = H) -> bytes:
    pix = struct.pack(f"<{w*h}H", *vals)
    ifd_off = 8 + len(pix)
    ntags = 11
    arrays_off = ifd_off + 2 + 12 * ntags + 4
    offs = [8 + i * 2 * w * RPS for i in range(NSTRIP)]
    cnts = [2 * w * RPS] * NSTRIP
    tags = [
        (256, 3, 1, w), (257, 3, 1, h), (258, 3, 1, 16), (259, 3, 1, 1), (262, 3, 1, 1),
        (273, 4, NSTRIP, arrays_off), (274, 3, 1, 1), (277, 3, 1, 1), (278, 3, 1, RPS),
        (279, 4, NSTRIP, arrays_off + 4 * NSTRIP), (284, 3, 1, 1),
    ]
    ifd = struct.pack("<H", ntags)
    for tag, typ, cnt, val in tags:
        if typ == 3 and cnt == 1:
            ifd += struct.pack("<HHIHH", tag, typ, cnt, val, 0)
        else:
            ifd += struct.pack("<HHII", tag, typ, cnt, val)
    ifd += struct.pack("<I", 0)
    return b"II*\x00" + struct.pack("<I", ifd_off) + pix + ifd + struct.pack(f"<{NSTRIP}I", *offs) + struct.pack(f"<{NSTRIP}I", *cnts)


rng = random.Random(2525)
run = {
    "run": "synth", "filepath": "synth.zip", "dir": "Synth_XrayImages_Raw", "stem": "001_T_",
    "width": W, "height": H, "frames": 8, "has_cih": True,
}
zpath = scratch / "synth.zip"
expect = {}
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr(f"{run['dir']}/{run['stem']}.cih", "#Camera Information Header\nRecord Rate(fps) : 50000\nEffectiveBit Depth : 12\nEND\n")
    for fn in range(1, 9):
        if fn <= 5:
            vals = [rng.randrange(380, 4096) << 4 for _ in range(W * H)]
        elif fn == 6:  # partly blanked by the closing shutter: top/bottom bands dark
            band = int(0.15 * H)
            vals = [(rng.randrange(0, 32) << 4) if (y < band or y >= H - band) else (rng.randrange(400, 4096) << 4)
                    for y in range(H) for _ in range(W)]
        else:  # dark frames after "shutter close"
            vals = [rng.choice([0, 0, 16, 32, 48, 64]) for _ in range(W * H)]
        data = make_tiff(vals)
        z.writestr(f"{run['dir']}/{run['stem']}{fn:05d}.tif", data)
        expect[fn] = struct.pack(f"<{W*H}H", *vals)
    z.writestr(f"{run['dir']}/Thumbs.db", b"\xd0\xcf\x11\xe0" + bytes(60))

# Path A: central directory.
with zpath.open("rb") as fh:
    entries = L.read_central_directory(fh, zpath.stat().st_size)
    frames = L.check_zip_layout(run, entries)
    assert [fn for fn, _ in frames] == list(range(1, 9))
    got_a = {}
    for fn, e in frames:
        pix = L.frame_pixels(L.read_member(fh, e), W, H)
        assert pix == expect[fn], fn
        got_a[fn] = pix
        st = L.frame_stats(pix)
        assert st["lsb_nonzero_values"] == 0
        reason = L.classify(st)
        assert (reason is None) == (fn <= 5), (fn, reason, st["median"], st["p1"])
        if fn == 6:  # median rule would have kept it; p1 rule must not
            assert st["median"] >= 4096 and st["p1"] < L.BEAM_ON_P1_MIN, st
            assert reason == "beam_off_or_shutter_fade", reason
        vals_sorted = sorted(struct.unpack(f"<{W*H}H", pix))
        assert st["p1"] == vals_sorted[(W * H - 1) // 100] and st["median"] == vals_sorted[(W * H - 1) // 2]
    cih = [e for e in entries if e["name"].endswith(".cih")][0]
    meta = L.parse_cih(L.read_member(fh, cih).decode("latin1"))
    assert meta["Record Rate(fps)"] == "50000" and meta["EffectiveBit Depth"] == "12"

# Path B: sequential local headers + strip gathering.
got_b = {}
rx = L.member_regex(run)
for name, data in V.walk_local_headers(zpath, lambda n: bool(rx.match(n))):
    if data is None:
        continue
    w, h, pix = V.tiff_pixels(data)
    assert (w, h) == (W, H)
    got_b[int(rx.match(name).group(1))] = pix
assert got_a == got_b == expect

# Stride lattice.
assert [fn for fn in range(1, 12) if L.selected(fn)] == [1, 4, 7, 10]

# Error paths.
bad = bytearray(make_tiff([16] * (W * H)))
struct.pack_into("<H", bad, 8 + 2 * W * H + 2 + 12 * 3 + 8, 5)  # Compression=5
try:
    L.frame_pixels(bytes(bad), W, H)
    raise AssertionError("compression check failed")
except ValueError:
    pass
try:
    L.frame_pixels(make_tiff([16] * (W * H)), W + 1, H)
    raise AssertionError("geometry check failed")
except ValueError:
    pass
st = L.frame_stats(struct.pack(f"<{W*H}H", *([4096 + 3] * (W * H - 1) + [9008])))
assert st["lsb_nonzero_values"] == 1 and L.classify(st) == "mode_dominated"
run_bad = dict(run, frames=9)
try:
    L.check_zip_layout(run_bad, entries)
    raise AssertionError("frame count check failed")
except ValueError:
    pass
print("selftest ok: both parse paths agree on 8 synthetic frames; stride, p1 beam-on (incl. partly blanked frame) and error paths behave")
