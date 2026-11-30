#!/usr/bin/env python3
"""Parsing helpers for discover.sh (all network I/O stays in curl).

Subcommands:
  shots <listing.xml>...           print shot numbers from S3 CommonPrefixes
  token <listing.xml>              print NextContinuationToken (or nothing)
  range                            print the pinned shot range
  windows <eligible.txt>           print NBINS equal-rank windows over eligible shots
  attrs-quiet <rgb.zattrs>         exit 0 iff pinned settings match (no output)
  attr-fields <rgb.zattrs>         print date_time, codex, lens, pre_exp, uuid
  check-attrs <rgb.zattrs>         exit 0 iff the pinned camera settings match
  check-zarray <data.zarray>       exit 0 iff the pinned array layout matches
  chunks <shot> <listing.xml>      print source rows for the 64 chunk objects
  probe <chunk>                    exit 0 iff the decoded centre chunk is not dark
"""
from __future__ import annotations

import html
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

BASE = "https://s3.echo.stfc.ac.uk/mast"
RANGE_LO, RANGE_HI, NBINS = 24000, 29500, 15
SHAPE = [99, 480, 640]
CHUNKS = [25, 120, 160]
GRID = [-(-s // c) for s, c in zip(SHAPE, CHUNKS)]  # [4, 4, 4]
PINNED_ATTRS = {
    "name": "rgb",
    "shape": SHAPE,
    "n_frames": 99,
    "height": 480,
    "width": 640,
    "depth": 12,
    "exposure": 9090.0,
    "gain": [6.0, 0.0],
    "filter": "SW/B/B",
    "view": "Sector9U",
    "is_color": 0,
    "hbin": 0,
    "vbin": 0,
    "units": "pixels",
    "offset": [202.0, 208.0],  # black-level offset; [100, 72] shots clip ~25% of pixels to 0
}
CAMERA_PREFIX = "IPX-VGA210LCFN"
DARK_MAX_MIN = 2048   # centre chunk must reach at least this DN
DARK_MEAN_MIN = 50.0   # and average at least this DN (dark frames sit near 7-10 DN)


def keys(xml: str, tag: str) -> list[str]:
    return [html.unescape(m) for m in re.findall(rf"<{tag}>([^<]*)</{tag}>", xml)]


def check_attrs(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        attrs = json.load(fh)
    for k, v in PINNED_ATTRS.items():
        if attrs.get(k) != v:
            print(f"attr_mismatch {k}={attrs.get(k)!r} want {v!r}")
            return 1
    if not str(attrs.get("camera", "")).startswith(CAMERA_PREFIX):
        print(f"attr_mismatch camera={attrs.get('camera')!r}")
        return 1
    print(f"attrs_ok shot={attrs.get('shot')} date_time={attrs.get('date_time')} "
          f"codex={attrs.get('codex')} uuid={attrs.get('uuid')}")
    return 0


def check_zarray(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        z = json.load(fh)
    comp = z.get("compressor") or {}
    ok = (z.get("zarr_format") == 2 and z.get("dtype") == "<u2" and z.get("shape") == SHAPE
          and z.get("chunks") == CHUNKS and z.get("order") == "C" and z.get("filters") is None
          and comp.get("id") == "blosc" and comp.get("cname") == "lz4"
          and comp.get("shuffle") == 1)
    if not ok:
        print(f"zarray_mismatch {json.dumps(z, sort_keys=True)}")
        return 1
    print("zarray_ok")
    return 0


def chunk_rows(shot: str, path: str) -> int:
    xml = open(path, encoding="utf-8").read()
    if "<IsTruncated>true</IsTruncated>" in xml:
        print("listing truncated", file=sys.stderr)
        return 1
    blocks = re.findall(r"<Contents>(.*?)</Contents>", xml, flags=re.S)
    group = f"level1/shots/{shot}.zarr/rgb/"
    prefix = group + "data/"
    found = {}
    meta = {}
    for b in blocks:
        key = keys(b, "Key")[0]
        size = int(keys(b, "Size")[0])
        etag = keys(b, "ETag")[0].strip('"')
        if key in (group + ".zattrs", prefix + ".zarray"):
            meta[key[len(group):]] = (size, etag)
            continue
        if not key.startswith(prefix):
            continue
        name = key[len(prefix):]
        if not re.fullmatch(r"\d+\.\d+\.\d+", name):
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            print(f"non-md5 etag {key} {etag}", file=sys.stderr)
            return 1
        found[name] = (size, etag)
    if sorted(meta) != [".zattrs", "data/.zarray"]:
        print(f"metadata objects missing: {sorted(meta)}", file=sys.stderr)
        return 1
    for name in (".zattrs", "data/.zarray"):
        size, etag = meta[name]
        print(f"meta\t{shot}\t{name}\t{size}\t{etag}\t{BASE}/{group}{name}")
    want = [f"{t}.{y}.{x}" for t in range(GRID[0]) for y in range(GRID[1]) for x in range(GRID[2])]
    if sorted(found) != sorted(want):
        print(f"chunk set mismatch: {len(found)} found", file=sys.stderr)
        return 1
    for name in want:
        size, etag = found[name]
        print(f"chunk\t{shot}\tdata/{name}\t{size}\t{etag}\t{BASE}/{prefix}{name}")
    return 0


def probe(path: str) -> int:
    raw, _ = blosc_lz4.decode(open(path, "rb").read())
    v = struct.unpack(f"<{len(raw) // 2}H", raw)
    mx, mean = max(v), sum(v) / len(v)
    verdict = "ok" if (mx <= 4095 and mx >= DARK_MAX_MIN and mean >= DARK_MEAN_MIN) else "dark_or_invalid"
    print(f"probe_{verdict} max={mx} mean={mean:.1f}")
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
    if cmd == "range":
        print(RANGE_LO, RANGE_HI)
        return 0
    if cmd == "windows":
        # args: <eligible.txt>; NBINS windows of equal rank width over the
        # attribute-eligible shots; prints "bin first_rank shot..." per window.
        elig = [int(x) for x in open(args[0], encoding="utf-8").read().split()]
        n = len(elig)
        for i in range(NBINS):
            lo, hi = (i * n) // NBINS, ((i + 1) * n) // NBINS
            print(i, *elig[lo:hi])
        return 0
    if cmd == "attrs-quiet":
        with open(args[0], encoding="utf-8") as fh:
            attrs = json.load(fh)
        ok = all(attrs.get(k) == v for k, v in PINNED_ATTRS.items()) and str(
            attrs.get("camera", "")).startswith(CAMERA_PREFIX)
        return 0 if ok else 1
    if cmd == "attr-fields":
        with open(args[0], encoding="utf-8") as fh:
            attrs = json.load(fh)
        print("\t".join(str(attrs.get(k)) for k in ("date_time", "codex", "lens", "pre_exp", "uuid")))
        return 0
    if cmd == "check-attrs":
        return check_attrs(args[0])
    if cmd == "check-zarray":
        return check_zarray(args[0])
    if cmd == "chunks":
        return chunk_rows(args[0], args[1])
    if cmd == "probe":
        return probe(args[0])
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    sys.exit(main())
