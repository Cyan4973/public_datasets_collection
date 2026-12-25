#!/usr/bin/env python3
"""Verify: independently re-derive every sample from the downloaded slide archives.

Usage: verify_samples.py <DATA_ROOT> <manifest.toml> <selection.tsv>

Does not import the build helpers: it re-reads each archive with its own minimal TIFF tag
reader, re-applies the same keep rule (AMOR 15-character file name starting with the slide stem,
AMOR/IMAQ writer, 640x480 uint8 BlackIsZero single
uncompressed strip, not constant, not a byte-identical repeat), and checks the emitted files,
the index fields and the manifest totals. Fails on constant or degenerate output.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8"
SERIES_ID = "amor_keel_view_grey_u8"
W, H = 640, 480
N = W * H
NAME_RE = re.compile(r"^\d{3}[0-9A-Z]{6}[a-z]K\d{4}\.tif$", re.ASCII)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def tiff_tags(b: bytes) -> dict[int, tuple[int, int, bytes]]:
    if b[:4] != b"II*\x00":
        fail("TIFF not II")
    off = int.from_bytes(b[4:8], "little")
    n = int.from_bytes(b[off:off + 2], "little")
    tags = {}
    for k in range(n):
        e = b[off + 2 + 12 * k: off + 14 + 12 * k]
        tags[int.from_bytes(e[0:2], "little")] = (int.from_bytes(e[2:4], "little"), int.from_bytes(e[4:8], "little"), e[8:12])
    if int.from_bytes(b[off + 2 + 12 * n: off + 6 + 12 * n], "little") != 0:
        fail("multi-page TIFF")
    return tags


def short_or_long(entry: tuple[int, int, bytes]) -> int:
    typ, cnt, raw = entry
    if cnt != 1 or typ not in (3, 4):
        fail(f"tag entry not a single SHORT/LONG: {entry}")
    return int.from_bytes(raw[:2] if typ == 3 else raw, "little")


def expected_raster(b: bytes) -> tuple[bytes | None, str]:
    t = tiff_tags(b)
    want = {256: W, 257: H, 258: 8, 259: 1, 262: 1, 277: 1, 279: N}
    for tag, v in want.items():
        if tag not in t or short_or_long(t[tag]) != v:
            fail(f"tag {tag} not {v}")
    for tag in (266, 274, 284):
        if tag in t and short_or_long(t[tag]) != 1:
            fail(f"tag {tag} != 1")
    if 278 in t and short_or_long(t[278]) < H:
        fail("multi-strip")
    for tag in (317, 320, 338):
        if tag in t and not (tag == 317 and short_or_long(t[tag]) == 1):
            fail(f"unexpected tag {tag}")
    so = short_or_long(t[273])
    raster = b[so:so + N]
    if len(raster) != N:
        fail("strip truncated")
    sw = b""
    if 305 in t:
        typ, cnt, raw = t[305]
        sw = raw[:cnt] if cnt <= 4 else b[int.from_bytes(raw, "little"):int.from_bytes(raw, "little") + cnt]
    sw = sw.rstrip(b"\x00 ")
    if sw != b"National Instruments IMAQ":
        return None, "foreign_writer:" + sw.decode("latin-1")
    return raster, ""


def main() -> int:
    data_root, manifest_path, selection = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]
    downloads = data_root / "downloads" / DATASET_ID
    sel_lines = selection.read_text(encoding="utf-8").splitlines()
    header = sel_lines[0].split("\t")
    pins = [dict(zip(header, line.split("\t"))) for line in sel_lines[1:]]
    if len(pins) != 35 or {p["event"] for p in pins} != {"154-925B", "154-926A"}:
        fail("selection must hold 35 slides from both holes")

    # Independent re-derivation.
    expected: list[tuple[str, bytes, str]] = []
    excluded: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    for pin in pins:
        zpath = downloads / pin["zip_name"]
        if zpath.stat().st_size != int(pin["size"]):
            fail(f"{zpath.name} size changed")
        h = hashlib.sha256()
        with zpath.open("rb") as fh:
            while chunk := fh.read(1 << 20):
                h.update(chunk)
        if len(pin.get("sha256", "")) != 64 or h.hexdigest() != pin["sha256"]:
            fail(f"{zpath.name}: sha256 {h.hexdigest()} != selection.tsv pin {pin.get('sha256')!r}")
        with zipfile.ZipFile(zpath) as zf:
            if zf.testzip() is not None:
                fail(f"{zpath.name}: CRC error")
            members = sorted((n for n in zf.namelist() if n.lower().endswith(".tif")), key=lambda n: n.rsplit("/", 1)[-1])
            if len(members) != int(pin["n_tif"]):
                fail(f"{zpath.name}: TIFF member count changed")
            for m in members:
                raster, reason = expected_raster(zf.read(m))
                base = m.rsplit("/", 1)[-1][:-4]
                fname = m.rsplit("/", 1)[-1]
                if not (NAME_RE.fullmatch(fname) and fname.startswith(pin["zip_name"][:-len("_Tiff.zip")])):
                    raster, reason = None, "nonstandard_name:" + fname
                if raster is not None:
                    d = hashlib.sha256(raster).hexdigest()
                    if len(set(raster)) == 1:
                        raster, reason = None, "constant"
                    elif d in seen:
                        raster, reason = None, "duplicate"
                    else:
                        seen[d] = base
                if raster is None:
                    excluded.append((m, reason))
                else:
                    expected.append((base, raster, pin["zip_name"]))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, re-derivation gives {len(expected)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if on_disk != sorted(f"{b}.bin" for b, _, _ in expected):
        fail("sample directory contents differ from re-derived set")

    total = 0
    zero_fracs = []
    hist = [0] * 256
    for row, (base, raster, zname) in zip(rows, expected):
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N,
                "slide_zip": zname, "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{base}.bin"}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{base}: index {k}={row.get(k)!r}, expected {v!r}")
        data = (data_root / row["sample_path"]).read_bytes()
        if data != raster:
            fail(f"{base}: sample bytes differ from source strip")
        lo, hi = min(data), max(data)
        if (row["min"], row["max"]) != (lo, hi) or row["sha256"] != hashlib.sha256(data).hexdigest():
            fail(f"{base}: index min/max/sha256 mismatch")
        if hi - lo < 32 or len(set(data)) < 32:
            fail(f"{base}: degenerate image (range {lo}..{hi})")
        zero_fracs.append(data.count(0) / N)
        for v in data[::97]:
            hist[v] += 1
        total += len(data)

    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total}")
    if len(rows) < 1000:
        fail("fewer than 1000 samples")
    zero_fracs.sort()
    med = zero_fracs[len(zero_fracs) // 2]
    if not 0.15 < med < 0.5:
        fail(f"median zero fraction {med:.3f} outside the AMOR black-mount regime")
    if sum(1 for h in hist if h) < 200:
        fail("dataset uses fewer than 200 distinct grey levels")
    reasons = {}
    for _m, r in excluded:
        reasons[r.split(":")[0]] = reasons.get(r.split(":")[0], 0) + 1
    print(f"verify ok: samples={len(rows)} bytes={total} slides={len(pins)} excluded={len(excluded)} {reasons} "
          f"zero_frac min/med/max={zero_fracs[0]:.3f}/{med:.3f}/{zero_fracs[-1]:.3f}")
    for m, r in excluded:
        print(f"  excluded {m}: {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
