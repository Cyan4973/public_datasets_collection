"""Independent verification of hf_grandtour_zed2i_stereo_depth_mm_u16.

Does not import zedlib. For every expected (mission, fraction) window:
  - resync with the stdlib `tarfile` module: try every 512-aligned offset,
    take the first offset where tarfile parses a member (pax applied by
    tarfile itself) named zed2i_depth_image/NNNNNN.png whose data lies wholly
    inside the window;
  - decode the PNG with a separately written decoder (chunk CRCs, IHDR
    contract, column-wise vectorised Sub/Up handling, Average/Paeth per byte);
  - re-apply the build's exclusion rules and compare the kept samples
    byte-for-byte with the sample files and the index rows;
  - check manifest sample_count / total_size_bytes, required index fields,
    no byte-identical samples, no constant / degenerate frames.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import struct
import sys
import tarfile
import tomllib
import zlib
from multiprocessing import Pool
from pathlib import Path

DATASET_ID = "hf_grandtour_zed2i_stereo_depth_mm_u16"
SERIES_ID = "zed2i_depth_mm_u16"
W, H = 1920, 1080
NAME_RE = re.compile(r"^(?:\./)?zed2i_depth_image/\d{6}\.png$")
REQ = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count")


def resync(win: bytes):
    for off in range(0, len(win) - 511, 512):
        blk = win[off:off + 512]
        if blk[257:262] != b"ustar":
            continue
        try:
            tf = tarfile.open(fileobj=io.BytesIO(win[off:]), mode="r:")
            ti = tf.next()
        except (tarfile.TarError, EOFError, ValueError):
            continue
        if ti is None:
            continue
        if ti.isfile() and NAME_RE.match(ti.name):
            if ti.offset_data + ti.size <= len(win) - off:
                return ti.name, off + ti.offset_data, ti.size
            return None
    return None


def decode(png: bytes) -> bytes:
    assert png[:8] == b"\x89PNG\r\n\x1a\n", "signature"
    pos, ihdr, idat = 8, None, bytearray()
    while True:
        ln, = struct.unpack(">I", png[pos:pos + 4])
        typ = png[pos + 4:pos + 8]
        body = png[pos + 8:pos + 8 + ln]
        crc, = struct.unpack(">I", png[pos + 8 + ln:pos + 12 + ln])
        assert zlib.crc32(body, zlib.crc32(typ)) & 0xFFFFFFFF == crc, f"crc {typ}"
        pos += 12 + ln
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat += body
        elif typ == b"IEND":
            break
    assert ihdr == (W, H, 16, 0, 0, 0, 0), f"IHDR {ihdr}"
    raw = zlib.decompress(bytes(idat))
    stride = 2 * W
    assert len(raw) == H * (stride + 1)
    rows = []
    prev = bytearray(stride)
    for y in range(H):
        base = y * (stride + 1)
        ft = raw[base]
        cur = bytearray(raw[base + 1:base + 1 + stride])
        if ft == 1:
            # two interleaved byte lanes, each a running sum mod 256
            for lane in (0, 1):
                acc = 0
                for i in range(lane, stride, 2):
                    acc = (acc + cur[i]) & 0xFF
                    cur[i] = acc
        elif ft == 2:
            cur = bytearray(map(lambda t: (t[0] + t[1]) & 0xFF, zip(cur, prev)))
        elif ft == 3:
            for i in range(stride):
                left = cur[i - 2] if i > 1 else 0
                cur[i] = (cur[i] + (left + prev[i]) // 2) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = cur[i - 2] if i > 1 else 0
                b = prev[i]
                c = prev[i - 2] if i > 1 else 0
                p = a + b - c
                da, db, dc = abs(p - a), abs(p - b), abs(p - c)
                cur[i] = (cur[i] + (a if da <= db and da <= dc else (b if db <= dc else c))) & 0xFF
        else:
            assert ft == 0, f"filter {ft}"
        rows.append(bytes(cur))
        prev = cur
    be = b"".join(rows)
    le = bytearray(len(be))
    le[0::2] = be[1::2]
    le[1::2] = be[0::2]
    return bytes(le)


def check_window(job):
    mission, frac, wpath = job
    win = Path(wpath).read_bytes()
    r = resync(win)
    assert r is not None, f"no member in {wpath}"
    name, doff, size = r
    png = win[doff:doff + size]
    le = decode(png)
    vals = struct.unpack(f"<{W * H}H", le)
    zeros = vals.count(0)
    return {"mission": mission, "frac": frac, "member": name if not name.startswith("./") else name[2:],
            "member_sha256": hashlib.sha256(png).hexdigest(), "sha256": hashlib.sha256(le).hexdigest(),
            "zero_fraction": zeros / len(vals), "distinct": len(set(vals)),
            "min": min(vals), "max": max(vals), "lattice": vals[::97]}


def agree(a, b):
    ok = 0
    for x, y in zip(a, b):
        if x == 0 or y == 0:
            ok += x == y
        else:
            ok += abs(x - y) <= max(5, 0.01 * max(x, y))
    return ok / len(a)


def main():
    recipe = Path(sys.argv[1])
    root = Path(os.environ["DATA_ROOT"])
    wdir = root / "downloads" / DATASET_ID / "windows"
    jobs = []
    for r in csv.DictReader(open(recipe / "sources.tsv"), delimiter="\t"):
        for f in (25, 50, 75):
            jobs.append((r["mission"], f, str(wdir / f"{r['mission']}__p{f}.win")))
    with Pool(min(16, os.cpu_count() or 1)) as pool:
        res = pool.map(check_window, jobs, chunksize=1)

    expected, kept = [], {}
    for x in res:
        if x["zero_fraction"] >= 0.80 or x["distinct"] < 256:
            continue
        if any(agree(x["lattice"], p["lattice"]) >= 0.95 for p in kept.get(x["mission"], [])):
            continue
        kept.setdefault(x["mission"], []).append(x)
        expected.append(x)

    rows = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl")]
    assert len(rows) == len(expected), f"index rows {len(rows)} != re-derived {len(expected)}"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.iterdir())
    assert len(on_disk) == len(rows), "stray files in sample dir"
    total = 0
    for row, x in zip(rows, expected):
        for k in REQ:
            assert k in row, f"missing {k}"
        assert (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"], row["value_count"],
                row["sample_size_bytes"]) == (DATASET_ID, SERIES_ID, "uint", 16, "little", 2, W * H, 2 * W * H)
        assert row["mission"] == x["mission"] and row["fraction_pct"] == x["frac"]
        assert row["source_member"] == x["member"], (row["source_member"], x["member"])
        assert row["source_member_sha256"] == x["member_sha256"]
        p = root / row["sample_path"]
        assert p.name == f"{x['mission']}_{Path(x['member']).stem}.bin"
        blob = p.read_bytes()
        assert len(blob) == 2 * W * H
        assert hashlib.sha256(blob).hexdigest() == x["sha256"] == row["sample_sha256"], f"content mismatch {p}"
        assert row["min"] == x["min"] and row["max"] == x["max"]
        assert x["min"] != x["max"], "constant frame"
        total += len(blob)
    assert len({r["sample_sha256"] for r in rows}) == len(rows), "byte-identical samples"
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    assert ser["sample_count"] == len(rows), f"manifest sample_count {ser['sample_count']} != {len(rows)}"
    assert ser["total_size_bytes"] == total, f"manifest total_size_bytes {ser['total_size_bytes']} != {total}"
    assert total <= 1_000_000_000
    zf = sorted(x["zero_fraction"] for x in expected)
    print(f"verify=ok samples={len(rows)} bytes={total} windows={len(jobs)} missions={len(kept)} "
          f"zero_frac(min/med/max)={zf[0]:.3f}/{zf[len(zf)//2]:.3f}/{zf[-1]:.3f} "
          f"distinct(min)={min(x['distinct'] for x in expected)} max={max(x['max'] for x in expected)}")


if __name__ == "__main__":
    main()
