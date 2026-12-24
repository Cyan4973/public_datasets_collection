#!/usr/bin/env python3
"""Independent verification of the WASS Black Sea left-camera frame samples.

Does not import wass_tiff.py. Re-reads every downloaded TIFF with its own
minimal IFD walker and rebuilds each image row by row (row r lives in strip
r // RowsPerStrip at byte (r % RowsPerStrip) * width), then byte-compares the
emitted sample, re-checks the index fields, the degeneracy rule, duplicates,
stray files and the manifest totals.
"""
import argparse
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ifremer_wass_black_sea_stereo_wave_frames_u8"
SERIES_ID = "wass_bs_left_camera_frames_u8"
W, H = 2456, 2058
SIZES = {"BS_2011": 5055949, "BS_2013": 5055496}
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def tag_values(buf: bytes, entry_off: int):
    tag, typ, cnt = struct.unpack_from("<HHI", buf, entry_off)
    width = {3: 2, 4: 4}.get(typ)
    if width is None:
        return tag, None
    fmt = "<%d%s" % (cnt, "H" if typ == 3 else "I")
    start = entry_off + 8 if width * cnt <= 4 else struct.unpack_from("<I", buf, entry_off + 8)[0]
    return tag, list(struct.unpack_from(fmt, buf, start))


def rebuild(buf: bytes, W: int = W, H: int = H) -> bytes:
    if buf[:4] != b"II*\x00":
        fail("bad TIFF magic")
    ifd = struct.unpack_from("<I", buf, 4)[0]
    n = struct.unpack_from("<H", buf, ifd)[0]
    t = {}
    for i in range(n):
        tag, vals = tag_values(buf, ifd + 2 + 12 * i)
        if vals is not None:
            t[tag] = vals
    want = {256: [W], 257: [H], 258: [8], 259: [1], 262: [1], 277: [1], 284: [1]}
    for tag, v in want.items():
        if t.get(tag) != v:
            fail(f"tag {tag} = {t.get(tag)}, expected {v}")
    if struct.unpack_from("<I", buf, ifd + 2 + 12 * n)[0] != 0:
        fail("extra IFD")
    rps = t[278][0]
    offs, cnts = t[273], t[279]
    out = bytearray(W * H)
    for r in range(H):
        s, within = divmod(r, rps)
        rows_in_strip = min(rps, H - s * rps)
        if cnts[s] != rows_in_strip * W:
            fail(f"strip {s} byte count {cnts[s]}")
        src = offs[s] + within * W
        if src + W > len(buf):
            fail("row out of range")
        out[r * W:(r + 1) * W] = buf[src:src + W]
    if len(offs) != (H + rps - 1) // rps:
        fail("strip count")
    return bytes(out)


def stats(px: bytes) -> dict:
    hist = [0] * 256
    for v in range(256):
        hist[v] = px.count(v)
    present = [v for v in range(256) if hist[v]]
    mode = max(range(256), key=lambda v: hist[v])
    return {"min": present[0], "max": present[-1], "distinct": len(present),
            "mode_share": hist[mode] / len(px)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, recipe = Path(args.data_root), Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ms = series[0]
    lines = (recipe / "frames.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    frames = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    pin_lines = (recipe / "sha256.tsv").read_text(encoding="utf-8").splitlines()[1:]
    pins = dict(ln.split("\t") for ln in pin_lines if ln.strip())
    if len(pins) != len(frames):
        fail(f"sha256.tsv pins {len(pins)} != frames.tsv {len(frames)}")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != len(frames):
        fail(f"index rows {len(rows)} != frames.tsv {len(frames)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    expected_names = set()
    total, digests, records = 0, set(), set()
    for fr, row in zip(frames, rows):
        for key in REQUIRED_INDEX:
            if key not in row:
                fail(f"index row missing {key}")
        name = f"{fr['record']}_{fr['frame']}_01.u8"
        expected_names.add(name)
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
               "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": W * H, "value_count": W * H,
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}", "record": fr["record"], "frame": fr["frame"]}
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r}, expected {v!r}")
        tif = root / "downloads" / DATASET_ID / fr["campaign"] / fr["record"] / f"{fr['frame']}_01.tif"
        buf = tif.read_bytes()
        rel = f"{fr['campaign']}/{fr['record']}/{fr['frame']}_01.tif"
        if pins.get(rel) != hashlib.sha256(buf).hexdigest():
            fail(f"{tif}: sha256 does not match sha256.tsv pin")
        if len(buf) != SIZES[fr["campaign"]] or len(buf) != int(fr["size_bytes"]):
            fail(f"{tif}: size {len(buf)}")
        px = rebuild(buf)
        sample = (root / row["sample_path"]).read_bytes()
        if sample != px:
            fail(f"{name}: sample bytes differ from independent rebuild")
        st = stats(px)
        if st["distinct"] < 32 or st["mode_share"] > 0.80 or st["max"] - st["min"] < 32:
            fail(f"{name}: degenerate frame {st}")
        for k in ("min", "max", "distinct"):
            if row.get(k) != st[k]:
                fail(f"{name}: index {k} {row.get(k)} != {st[k]}")
        d = hashlib.sha256(px).hexdigest()
        if d in digests:
            fail(f"{name}: duplicate sample")
        if row.get("sample_sha256") != d or row.get("source_sha256") != hashlib.sha256(buf).hexdigest():
            fail(f"{name}: index sha256 mismatch")
        digests.add(d)
        records.add(fr["record"])
        total += len(sample)
    present = {p.name for p in sample_dir.iterdir()}
    if present != expected_names:
        fail(f"stray or missing sample files: {sorted(present ^ expected_names)[:5]}")
    if len(records) != 7:
        fail(f"expected 7 records, got {len(records)}")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} != {len(rows)}/{total}")
    if ms["numeric_kind"] != "uint" or ms["bit_width"] != 8 or ms["endianness"] != "little":
        fail("manifest numeric type mismatch")
    print(f"verify ok samples={len(rows)} records={len(records)} total_bytes={total}")


if __name__ == "__main__":
    main()
