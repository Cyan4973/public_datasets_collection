#!/usr/bin/env python3
"""Shared constants and parsing helpers for fairmast_xsx_tcam_soft_xray_f32.

All network I/O stays in curl (discover.sh / download.sh); this module only
parses what curl fetched.

Subcommands (used by discover.sh):
  shots <listing.xml>...             print shot numbers from S3 CommonPrefixes
  token <listing.xml>                print NextContinuationToken (or nothing)
  range                              print the pinned shot range
  windows <eligible.txt>             print NBINS equal-rank windows over eligible shots
  check-zarray <tcam.zarray>         exit 0 iff the pinned array layout matches
  check-attrs <tcam.zattrs>          exit 0 iff the pinned signal attributes match
  chunks <shot> <listing.xml>        print source rows (.zarray, .zattrs, 24 chunks)
  extras <shot> <listing.xml>        print the number of ignored out-of-grid objects
  check-heads <rows.tsv> <head dir>  exit 0 iff every pinned chunk's Blosc header
                                     is a tcam header (typesize 4, nbytes 900000,
                                     cbytes == listed size)
  plasma <chunk 3.1>                 exit 0 iff core chord 9 shows a plasma signal
  live <chunk>...                    exit 0 iff every channel in the given
                                     column-1 chunks is finite and not degenerate
  time-last <time.zarray>            print the last chunk index of xsx/time (or exit 1)
  time-fields <time.zarray> <first chunk> <last chunk>
                                     print t_first, dt, t_last of xsx/time
  attr-fields <tcam.zattrs>          print uuid
  step <chunk>...                    exit 0 iff every chord's lattice step in the
                                     given column-1 chunks lies in [STEP_LO, STEP_HI]
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

BASE = "https://s3.echo.stfc.ac.uk/mast"
# MAST 2010-2012 campaigns. From shot ~28800 (2013) on, chord 6 is stuck at a
# constant 0.1583 V (digitizer full scale), so those shots are out of range.
# Below 25500 lies the sparse early-2010 block (24012-24546), whose digitizer
# range is halved (step ~2.4e-6 V, full scale ~0.078 V): a different tick
# lattice, excluded.
RANGE_LO, RANGE_HI, NBINS = 25500, 28500, 40
# The single admitted ADC tick-lattice regime: every chord's step (V) must lie
# in [STEP_LO, STEP_HI] (~4.8e-6 V/step, full scale ~0.158 V).
STEP_LO, STEP_HI = 4.5e-6, 5.1e-6
SHAPE = [18, 300000]
CHUNKS = [3, 75000]
GRID = [SHAPE[0] // CHUNKS[0], SHAPE[1] // CHUNKS[1]]  # [6, 4]
CHUNK_VALUES = CHUNKS[0] * CHUNKS[1]
CHUNK_BYTES = CHUNK_VALUES * 4
PINNED_ATTRS = {
    "name": "tcam",
    "source": "xsx",
    "units": "V",
    "label": "Volt",
    "signal_type": "Raw",
    "rank": 2,
    "shape": SHAPE,
    "dims": ["tcam_channel", "time"],
    "_ARRAY_DIMENSIONS": ["tcam_channel", "time"],
}
CORE_CHANNEL = 9           # mid-array chord; probe chunk 3.1 holds chords 9-11
PLASMA_P2P_MIN = 0.010     # V; no-plasma shots show ~2-6 mV of noise only
LIVE_MIN_DISTINCT = 32     # per channel in a 75,000-sample probe chunk


def keys(xml: str, tag: str) -> list[str]:
    return [html.unescape(m) for m in re.findall(rf"<{tag}>([^<]*)</{tag}>", xml)]


def zarray_ok(z: dict) -> bool:
    comp = z.get("compressor") or {}
    return (z.get("zarr_format") == 2 and z.get("dtype") == "<f4" and z.get("shape") == SHAPE
            and z.get("chunks") == CHUNKS and z.get("order") == "C" and z.get("filters") is None
            and z.get("fill_value") == "NaN" and comp.get("id") == "blosc"
            and comp.get("cname") == "lz4" and comp.get("shuffle") == 1)


def attrs_ok(a: dict, shot: int | None = None) -> bool:
    if any(a.get(k) != v for k, v in PINNED_ATTRS.items()):
        return False
    descs = a.get("channel_descriptions")
    if not isinstance(descs, list) or len(descs) != SHAPE[0]:
        return False
    if not all(str(d).startswith("Soft X-ray camera: tangential camera.") for d in descs):
        return False
    return shot is None or a.get("shot_id") == shot


def decode_chunk(data: bytes, pure_python: bool = False) -> array:
    raw, h = blosc_lz4.decode(data, pure_python=pure_python)
    if h["typesize"] != 4 or len(raw) != CHUNK_BYTES:
        raise blosc_lz4.BloscError(f"unexpected chunk: typesize={h['typesize']} nbytes={len(raw)}")
    v = array("f")
    v.frombytes(raw)
    if sys.byteorder != "little":
        v.byteswap()
    return v


def chunk_names() -> list[str]:
    return [f"{r}.{c}" for r in range(GRID[0]) for c in range(GRID[1])]


def listing_objects(shot: str, path: str) -> dict | None:
    xml = open(path, encoding="utf-8").read()
    if "<IsTruncated>true</IsTruncated>" in xml:
        print("listing truncated", file=sys.stderr)
        return None
    prefix = f"level1/shots/{shot}.zarr/xsx/tcam/"
    found = {}
    for b in re.findall(r"<Contents>(.*?)</Contents>", xml, flags=re.S):
        key = keys(b, "Key")[0]
        if not key.startswith(prefix):
            continue
        name = key[len(prefix):]
        size = int(keys(b, "Size")[0])
        etag = keys(b, "ETag")[0].strip('"')
        found[name] = (size, etag)
    return found


def split_objects(found: dict) -> tuple[list[str], list[str], list[str]]:
    """Return (missing pinned names, out-of-bounds extras, unexpected names).

    Some shots' tcam prefixes also hold `.zmetadata` and chunk keys outside the
    declared [6,4] chunk grid (left over from a differently chunked array,
    Blosc nbytes 750000). A Zarr reader never touches out-of-grid keys, so they
    are ignored; anything else unexpected rejects the shot.
    """
    want = [".zarray", ".zattrs"] + chunk_names()
    missing = [n for n in want if n not in found]
    extras, unexpected = [], []
    for n in found:
        if n in want:
            continue
        m = re.fullmatch(r"(\d+)\.(\d+)", n)
        if n == ".zmetadata" or (m and (int(m.group(1)) >= GRID[0] or int(m.group(2)) >= GRID[1])):
            extras.append(n)
        else:
            unexpected.append(n)
    return missing, extras, unexpected


def chunk_rows(shot: str, path: str) -> int:
    found = listing_objects(shot, path)
    if found is None:
        return 1
    missing, extras, unexpected = split_objects(found)
    if missing or unexpected:
        print(f"object set mismatch: missing={missing} unexpected={unexpected[:8]}", file=sys.stderr)
        return 1
    for name in [".zarray", ".zattrs"] + chunk_names():
        size, etag = found[name]
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            print(f"non-md5 etag {name} {etag}", file=sys.stderr)
            return 1
        kind = "meta" if name.startswith(".") else "chunk"
        print(f"{kind}\t{shot}\t{name}\t{size}\t{etag}\t{BASE}/level1/shots/{shot}.zarr/xsx/tcam/{name}")
    return 0


def check_heads(rows_path: str, head_dir: str) -> int:
    """Every pinned chunk's 16-byte Blosc header must be a tcam chunk header."""
    n = 0
    for line in open(rows_path, encoding="utf-8"):
        kind, shot, name, size, _md5, _url = line.rstrip("\n").split("\t")
        if kind != "chunk":
            continue
        head = open(os.path.join(head_dir, name), "rb").read()
        if len(head) != 16:
            print(f"head_short {name} {len(head)}")
            return 1
        h = blosc_lz4.parse_header(head)
        if (h["version"] != 2 or h["compcode"] != blosc_lz4.LZ4_CODE or h["typesize"] != 4
                or h["nbytes"] != CHUNK_BYTES or h["cbytes"] != int(size)):
            print(f"stale_or_foreign_chunk {name} {h}")
            return 1
        n += 1
    if n != GRID[0] * GRID[1]:
        print(f"heads_incomplete {n}")
        return 1
    print(f"heads_ok {n}")
    return 0


def channel_stats(v: array) -> list[dict]:
    out = []
    n = CHUNKS[1]
    for k in range(CHUNKS[0]):
        seg = v[k * n:(k + 1) * n]
        finite = all(math.isfinite(x) for x in seg)
        out.append({"finite": finite, "distinct": len(set(seg)),
                    "p2p": (max(seg) - min(seg)) if finite else float("nan")})
    return out


def lattice_step(vals) -> float:
    """Smallest gap between distinct values, refined as the mean of all gaps
    below 1.5x that minimum (same method as fairmast_tcam.lattice)."""
    u = sorted(set(vals))
    diffs = [u[i + 1] - u[i] for i in range(len(u) - 1)]
    m = min(diffs)
    small = [d for d in diffs if d < 1.5 * m]
    return sum(small) / len(small)


def main() -> int:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "shots":
        out = set()
        for p in args:
            for k in keys(open(p, encoding="utf-8").read(), "Prefix"):
                m = re.fullmatch(r"level1/shots/(\d+)\.zarr/", k)
                if m:
                    out.add(int(m.group(1)))
        for s in sorted(out):
            print(s)
        return 0
    if cmd == "token":
        t = keys(open(args[0], encoding="utf-8").read(), "NextContinuationToken")
        if t:
            print(t[0])
        return 0
    if cmd == "range":
        print(RANGE_LO, RANGE_HI)
        return 0
    if cmd == "windows":
        elig = [int(x) for x in open(args[0], encoding="utf-8").read().split()]
        n = len(elig)
        for i in range(NBINS):
            lo, hi = (i * n) // NBINS, ((i + 1) * n) // NBINS
            print(i, *elig[lo:hi])
        return 0
    if cmd == "check-zarray":
        try:
            z = json.load(open(args[0], encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"zarray_unreadable {exc}")
            return 1
        if not zarray_ok(z):
            print(f"zarray_mismatch shape={z.get('shape')} chunks={z.get('chunks')} dtype={z.get('dtype')}")
            return 1
        return 0
    if cmd == "check-attrs":
        a = json.load(open(args[0], encoding="utf-8"))
        if not attrs_ok(a):
            print(f"attrs_mismatch {json.dumps({k: a.get(k) for k in PINNED_ATTRS})}")
            return 1
        return 0
    if cmd == "attr-fields":
        a = json.load(open(args[0], encoding="utf-8"))
        print(a.get("uuid"))
        return 0
    if cmd == "chunks":
        return chunk_rows(args[0], args[1])
    if cmd == "extras":
        found = listing_objects(args[0], args[1])
        print(len(split_objects(found)[1]) if found is not None else "NA")
        return 0
    if cmd == "check-heads":
        return check_heads(args[0], args[1])
    if cmd == "plasma":
        st = channel_stats(decode_chunk(open(args[0], "rb").read()))
        core = st[CORE_CHANNEL - 3 * (CORE_CHANNEL // 3)]
        ok = core["finite"] and core["p2p"] >= PLASMA_P2P_MIN
        print(f"plasma_{'ok' if ok else 'absent'} core_p2p={core['p2p']:.5f}")
        return 0 if ok else 1
    if cmd == "live":
        worst = None
        for p in args:
            row = int(os.path.basename(p).split(".")[0])
            for k, s in enumerate(channel_stats(decode_chunk(open(p, "rb").read()))):
                ch = row * 3 + k
                if not s["finite"] or s["distinct"] < LIVE_MIN_DISTINCT:
                    print(f"dead_channel ch={ch} finite={s['finite']} distinct={s['distinct']}")
                    return 1
                if worst is None or s["distinct"] < worst[1]:
                    worst = (ch, s["distinct"])
        print(f"live_ok min_distinct={worst[1]} (ch {worst[0]})")
        return 0
    if cmd == "step":
        steps = []
        for p in args:
            row = int(os.path.basename(p).split(".")[0])
            v = decode_chunk(open(p, "rb").read())
            n = CHUNKS[1]
            for k in range(CHUNKS[0]):
                steps.append((row * 3 + k, lattice_step(v[k * n:(k + 1) * n])))
        steps.sort()
        bad = [(ch, s) for ch, s in steps if not STEP_LO <= s <= STEP_HI]
        lo = min(s for _, s in steps)
        hi = max(s for _, s in steps)
        if bad:
            print(f"step_regime_mismatch chords={[ch for ch, _ in bad]} step_min={lo:.4e} step_max={hi:.4e}")
            return 1
        print(f"step_ok step_min={lo:.4e} step_max={hi:.4e}")
        return 0
    if cmd in ("time-last", "time-fields"):
        z = json.load(open(args[0], encoding="utf-8"))
        fmt = {"<f8": "d", "<f4": "f"}.get(z.get("dtype"))
        if (fmt is None or z.get("shape") != [SHAPE[1]] or not z.get("chunks")
                or SHAPE[1] % z["chunks"][0] or z.get("filters") is not None):
            print(f"time_layout_unsupported {z.get('dtype')} {z.get('shape')} {z.get('chunks')}", file=sys.stderr)
            return 1
        last = SHAPE[1] // z["chunks"][0] - 1
        if cmd == "time-last":
            print(last)
            return 0
        vals = []
        for p in args[1:3]:
            raw, h = blosc_lz4.decode(open(p, "rb").read())
            vals.append(struct.unpack(f"<{len(raw) // struct.calcsize(fmt)}{fmt}", raw))
        first, lastc = vals
        dt = (lastc[-1] - first[0]) / (SHAPE[1] - 1)
        print(f"{first[0]:.6f}\t{dt:.4e}\t{lastc[-1]:.6f}")
        return 0
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    sys.exit(main())
