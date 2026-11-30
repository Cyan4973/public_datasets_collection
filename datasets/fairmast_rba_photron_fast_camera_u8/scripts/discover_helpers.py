#!/usr/bin/env python3
"""Parsing helpers for discover.sh and the build (all network I/O stays in curl).

Subcommands:
  shots <listing.xml>...           print shot numbers from S3 CommonPrefixes
  token <listing.xml>              print NextContinuationToken (or nothing)
  attrs-quiet <rba.zattrs>         exit 0 iff the pinned camera settings match (no output)
  config-table <zattrs_dir>        print a count table of (depth, gain, view, exposure, window)
  attr-fields <rba.zattrs>         print n_frames, date_time, codex, uuid
  check-attrs <rba.zattrs>         exit 0 iff the pinned camera settings match
  check-zarray <data.zarray> <rba.zattrs>   exit 0 iff the array layout is |u1, C order,
                                   blosc lz4, shape equal to the attrs shape
  zarray-fields <data.zarray>      print "chunks grid centre" for one shot
  chunks <shot> <listing.xml>      print source rows (meta + every chunk of the grid)
  probe <chunk> <cx>               exit 0 iff the decoded centre chunk is lit and coherent (not no-plasma/garbled)
"""
from __future__ import annotations

import collections
import glob
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

BASE = "https://s3.echo.stfc.ac.uk/mast"
GROUP = "rba"
# One exact Photron bullet camera A configuration (FAIR-MAST level-1 rba/.zattrs).
# n_frames / shape[0] varies with the discharge length and is not pinned.
PINNED_ATTRS = {
    "name": "rba",
    "description": "Photron bullet camera A",
    "view": "HM02 + 25mm lens + HeII 468nm filter",
    "depth": 8,
    "exposure": 1000.0,
    "gain": [4.0, 0.0],
    "offset": [0.0, 0.0],
    "height": 256,
    "width": 512,
    "left": 257,
    "top": 353,
    "right": 768,
    "bottom": 608,
    "hbin": 0,
    "vbin": 0,
    "is_color": 0,
    "orientation": 0,
    "pre_exp": 0.0,
    "trigger": -0.10000000149011612,
    "units": "pixels",
    "file_format": "IPX-1",
    "codex": "JP2",
}
FRAME_H, FRAME_W = 256, 512
LIT_MEAN_MIN = 5.0     # centre chunk mean DN; no-plasma movies sit at ~0.5 DN
LIT_ZERO_MAX = 0.5     # and at most half of its pixels may be 0
# Mean |row-neighbour difference| of the centre chunk (DN). Coherent plasma images
# sit at 1.25-1.81 DN; shot 29017's level-1 movie is a speckle pattern (24.6 DN,
# incompressible chunks, lit at t=1 ms before plasma) and is rejected as garbled.
TEXTURE_DX_MAX = 6.0


def keys(xml: str, tag: str) -> list[str]:
    return [html.unescape(m) for m in re.findall(rf"<{tag}>([^<]*)</{tag}>", xml)]


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def attrs_match(attrs: dict) -> tuple[bool, str]:
    for k, v in PINNED_ATTRS.items():
        if attrs.get(k) != v:
            return False, f"attr_mismatch {k}={attrs.get(k)!r} want {v!r}"
    shape = attrs.get("shape")
    if (not isinstance(shape, list) or len(shape) != 3 or shape[1:] != [FRAME_H, FRAME_W]
            or shape[0] != attrs.get("n_frames") or not isinstance(shape[0], int) or shape[0] < 1):
        return False, f"attr_mismatch shape={shape!r} n_frames={attrs.get('n_frames')!r}"
    return True, "attrs_ok"


def check_attrs(path: str) -> int:
    ok, msg = attrs_match(load(path))
    print(msg)
    return 0 if ok else 1


def zarray_ok(z: dict, attrs: dict) -> tuple[bool, str]:
    comp = z.get("compressor") or {}
    shape = z.get("shape")
    chunks = z.get("chunks")
    ok = (z.get("zarr_format") == 2 and z.get("dtype") == "|u1" and z.get("order") == "C"
          and z.get("filters") is None and z.get("fill_value") is None
          and comp.get("id") == "blosc" and comp.get("cname") == "lz4"
          and isinstance(shape, list) and shape == attrs.get("shape")
          and isinstance(chunks, list) and len(chunks) == 3
          and all(isinstance(c, int) and 0 < c <= s for c, s in zip(chunks, shape)))
    return ok, ("zarray_ok" if ok else f"zarray_mismatch {json.dumps(z, sort_keys=True)}")


def grid(z: dict) -> list[int]:
    return [-(-s // c) for s, c in zip(z["shape"], z["chunks"])]


def chunk_names(z: dict) -> list[str]:
    gt, gy, gx = grid(z)
    return [f"{t}.{y}.{x}" for t in range(gt) for y in range(gy) for x in range(gx)]


def chunk_rows(shot: str, path: str, zpath: str) -> int:
    xml = open(path, encoding="utf-8").read()
    if "<IsTruncated>true</IsTruncated>" in xml:
        print("listing truncated", file=sys.stderr)
        return 1
    z = load(zpath)
    blocks = re.findall(r"<Contents>(.*?)</Contents>", xml, flags=re.S)
    group = f"level1/shots/{shot}.zarr/{GROUP}/"
    prefix = group + "data/"
    found = {}
    meta = {}
    for b in blocks:
        key = keys(b, "Key")[0]
        size = int(keys(b, "Size")[0])
        etag = keys(b, "ETag")[0].strip('"')
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            print(f"non-md5 etag {key} {etag}", file=sys.stderr)
            return 1
        if key in (group + ".zattrs", prefix + ".zarray"):
            meta[key[len(group):]] = (size, etag)
            continue
        if not key.startswith(prefix):
            continue
        name = key[len(prefix):]
        if re.fullmatch(r"\d+\.\d+\.\d+", name):
            found[name] = (size, etag)
    if sorted(meta) != [".zattrs", "data/.zarray"]:
        print(f"metadata objects missing: {sorted(meta)}", file=sys.stderr)
        return 1
    want = chunk_names(z)
    if sorted(found) != sorted(want):
        print(f"chunk set mismatch: {len(found)} found, {len(want)} expected", file=sys.stderr)
        return 1
    for name in (".zattrs", "data/.zarray"):
        size, etag = meta[name]
        print(f"meta\t{shot}\t{name}\t{size}\t{etag}\t{BASE}/{group}{name}")
    for name in want:
        size, etag = found[name]
        print(f"chunk\t{shot}\tdata/{name}\t{size}\t{etag}\t{BASE}/{prefix}{name}")
    return 0


def probe(path: str, cx: int) -> int:
    raw, h = blosc_lz4.decode(open(path, "rb").read())
    if h["typesize"] != 1 or cx < 2 or len(raw) % cx:
        print(f"probe_invalid typesize={h['typesize']} cx={cx}")
        return 1
    mean = sum(raw) / len(raw)
    zero = raw.count(0) / len(raw)
    dx = sum(abs(raw[i] - raw[i + 1]) for r0 in range(0, len(raw), cx)
             for i in range(r0, r0 + cx - 1)) / ((len(raw) // cx) * (cx - 1))
    if not (mean >= LIT_MEAN_MIN and zero <= LIT_ZERO_MAX):
        verdict = "dark"
    elif dx > TEXTURE_DX_MAX:
        verdict = "garbled"
    else:
        verdict = "ok"
    print(f"probe_{verdict} mean={mean:.2f} zero_frac={zero:.3f} max={max(raw)} dx={dx:.2f} "
          f"flags=0x{h['flags']:02x}")
    return 0 if verdict == "ok" else 1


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
    if cmd == "attrs-quiet":
        return 0 if attrs_match(load(args[0]))[0] else 1
    if cmd == "config-table":
        c = collections.Counter()
        for p in glob.glob(os.path.join(args[0], "*", "rba.zattrs")):
            a = load(p)
            c[(a.get("depth"), tuple(a.get("gain") or []), a.get("view"), a.get("exposure"),
               tuple((a.get("shape") or [0, 0, 0])[1:]))] += 1
        for k, n in c.most_common(25):
            print(n, *k, sep="\t")
        return 0
    if cmd == "attr-fields":
        a = load(args[0])
        print("\t".join(str(a.get(k)) for k in ("n_frames", "date_time", "codex", "uuid")))
        return 0
    if cmd == "check-attrs":
        return check_attrs(args[0])
    if cmd == "check-zarray":
        ok, msg = zarray_ok(load(args[0]), load(args[1]))
        print(msg)
        return 0 if ok else 1
    if cmd == "zarray-fields":
        z = load(args[0])
        g = grid(z)
        print(",".join(map(str, z["chunks"])), ",".join(map(str, g)),
              f"{g[0] // 2}.{g[1] // 2}.{g[2] // 2}")
        return 0
    if cmd == "chunks":
        return chunk_rows(args[0], args[1], args[2])
    if cmd == "probe":
        return probe(args[0], int(args[1]))
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    sys.exit(main())
