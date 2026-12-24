#!/usr/bin/env python3
"""WASS Black Sea left-camera TIFF frames: validation, inventory and build.

Pure standard library. Decodes the classic little-endian baseline TIFF written
by the BS_2011 (JAI Vision Library) and BS_2013 (diacam-server) acquisition
software: one IFD, 2456x2058, 8-bit, uncompressed, MinIsBlack, one sample per
pixel, PlanarConfiguration 1. Pixels are obtained by concatenating the strips
listed in StripOffsets/StripByteCounts in strip order (no assumption that they
are contiguous or start at offset 8).
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "ifremer_wass_black_sea_stereo_wave_frames_u8"
SERIES_ID = "wass_bs_left_camera_frames_u8"
WIDTH, HEIGHT = 2456, 2058
PIXELS = WIDTH * HEIGHT  # 5,054,448
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}
EXPECTED_TAGS = (256, 257, 258, 259, 262, 266, 273, 277, 278, 279, 282, 283, 284, 296, 305)
# Per-campaign layout pins (author-time probe of one frame per campaign; the
# download/build re-check every frame against them).
LAYOUTS = {
    "BS_2011": {"size": 5055949, "ifd": 5054456, "rows_per_strip": 13, "strips": 159, "software": "JAI Vision Library"},
    "BS_2013": {"size": 5055496, "ifd": 5054456, "rows_per_strip": 20, "strips": 103, "software": "diacam-server"},
}
# Degeneracy rule shared by download (inventory), build and verify.
MIN_DISTINCT = 32
MAX_MODE_SHARE = 0.80
MIN_RANGE = 32


class TiffError(ValueError):
    pass


def read_ifd(buf: bytes) -> tuple[int, dict]:
    """Return (ifd_offset, {tag: (type, count, values)}) for the single IFD."""
    if len(buf) < 8 or buf[:4] != b"II*\x00":
        raise TiffError("not a little-endian classic TIFF")
    off = struct.unpack_from("<I", buf, 4)[0]
    if off < 8 or off + 2 > len(buf):
        raise TiffError(f"IFD offset {off} out of range")
    n = struct.unpack_from("<H", buf, off)[0]
    end = off + 2 + 12 * n + 4
    if end > len(buf):
        raise TiffError("IFD runs past end of file")
    tags = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHII", buf, off + 2 + 12 * i)
        if typ not in TYPE_SIZE:
            raise TiffError(f"tag {tag}: unsupported type {typ}")
        size = TYPE_SIZE[typ] * cnt
        if size <= 4:
            raw = buf[off + 2 + 12 * i + 8: off + 2 + 12 * i + 8 + size]
        else:
            if val + size > len(buf):
                raise TiffError(f"tag {tag}: value array out of range")
            raw = buf[val: val + size]
        if typ == 3:
            values = struct.unpack("<%dH" % cnt, raw)
        elif typ == 4:
            values = struct.unpack("<%dI" % cnt, raw)
        elif typ == 5:
            values = struct.unpack("<%dI" % (2 * cnt), raw)
        elif typ == 2:
            values = raw.rstrip(b"\x00").decode("latin-1")
        else:
            values = raw
        if tag in tags:
            raise TiffError(f"duplicate tag {tag}")
        tags[tag] = (typ, cnt, values)
    next_ifd = struct.unpack_from("<I", buf, off + 2 + 12 * n)[0]
    if next_ifd != 0:
        raise TiffError("more than one IFD")
    return off, tags


def scalar(tags: dict, tag: int) -> int:
    if tag not in tags:
        raise TiffError(f"missing tag {tag}")
    typ, cnt, values = tags[tag]
    if typ not in (3, 4) or cnt != 1:
        raise TiffError(f"tag {tag}: expected one SHORT/LONG")
    return values[0]


def decode_pixels(buf: bytes, width: int, height: int) -> tuple[bytes, dict]:
    """Generic 8-bit grayscale strip decoder (used by the self-test with small sizes)."""
    off, tags = read_ifd(buf)
    checks = {256: width, 257: height, 258: 8, 259: 1, 262: 1, 277: 1}
    for tag, want in checks.items():
        got = scalar(tags, tag)
        if got != want:
            raise TiffError(f"tag {tag} = {got}, expected {want}")
    if 284 in tags and scalar(tags, 284) != 1:
        raise TiffError("PlanarConfiguration != 1")
    rps = scalar(tags, 278)
    offsets = tags[273][2]
    counts = tags[279][2]
    nstrips = (height + rps - 1) // rps
    if len(offsets) != nstrips or len(counts) != nstrips:
        raise TiffError(f"strip count {len(offsets)}/{len(counts)} != {nstrips}")
    parts = []
    for s, (o, c) in enumerate(zip(offsets, counts)):
        rows = min(rps, height - s * rps)
        if c != rows * width:
            raise TiffError(f"strip {s}: {c} bytes, expected {rows * width}")
        if o + c > len(buf):
            raise TiffError(f"strip {s} out of range")
        parts.append(buf[o: o + c])
    pixels = b"".join(parts)
    if len(pixels) != width * height:
        raise TiffError("pixel count mismatch")
    info = {
        "ifd_offset": off,
        "rows_per_strip": rps,
        "strips": nstrips,
        "software": tags[305][2] if 305 in tags else "",
        "tags": tuple(sorted(tags)),
    }
    return pixels, info


def decode_frame(buf: bytes, campaign: str) -> bytes:
    """Decode one pinned Black Sea frame; reject anything off the campaign layout."""
    lay = LAYOUTS[campaign]
    if len(buf) != lay["size"]:
        raise TiffError(f"file size {len(buf)} != {lay['size']}")
    pixels, info = decode_pixels(buf, WIDTH, HEIGHT)
    if info["tags"] != EXPECTED_TAGS:
        raise TiffError(f"tag set {info['tags']} != {EXPECTED_TAGS}")
    for key in ("ifd", "rows_per_strip", "strips", "software"):
        got = info["ifd_offset"] if key == "ifd" else info[key]
        if got != lay[key]:
            raise TiffError(f"{key} = {got!r}, expected {lay[key]!r}")
    return pixels


def frame_stats(pixels: bytes) -> dict:
    counts = collections.Counter(pixels)
    n = len(pixels)
    mode, mode_n = counts.most_common(1)[0]
    total = sum(v * c for v, c in counts.items())
    sq = sum(v * v * c for v, c in counts.items())
    mean = total / n
    return {
        "min": min(counts),
        "max": max(counts),
        "distinct": len(counts),
        "mode": mode,
        "mode_share": round(mode_n / n, 6),
        "mean": round(mean, 4),
        "std": round(max(sq / n - mean * mean, 0.0) ** 0.5, 4),
        "count_255": counts.get(255, 0),
    }


def degeneracy_problem(stats: dict) -> str:
    if stats["distinct"] < MIN_DISTINCT:
        return f"only {stats['distinct']} distinct values"
    if stats["mode_share"] > MAX_MODE_SHARE:
        return f"value {stats['mode']} covers {stats['mode_share']:.3f} of pixels"
    if stats["max"] - stats["min"] < MIN_RANGE:
        return f"range {stats['min']}..{stats['max']} too narrow"
    return ""


def load_frames(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "frames.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, line.split("\t"))) for line in lines[1:] if line.strip()]
    for r in rows:
        if r["campaign"] not in LAYOUTS:
            raise SystemExit(f"unexpected campaign {r['campaign']}")
        if int(r["size_bytes"]) != LAYOUTS[r["campaign"]]["size"]:
            raise SystemExit(f"frames.tsv size pin mismatch for {r['record']}/{r['frame']}")
    return rows


def local_tif(download_dir: Path, r: dict) -> Path:
    return download_dir / r["campaign"] / r["record"] / f"{r['frame']}_01.tif"


def sample_name(r: dict) -> str:
    return f"{r['record']}_{r['frame']}_01.u8"


def cmd_inventory(args):
    recipe_dir, download_dir = Path(args.recipe_dir), Path(args.download_dir)
    rows = load_frames(recipe_dir)
    pinned = {}
    pin_path = recipe_dir / "sha256.tsv"
    if pin_path.exists():
        for line in pin_path.read_text(encoding="utf-8").splitlines()[1:]:
            if line.strip():
                rel, digest = line.split("\t")
                pinned[rel] = digest
    if len(pinned) != len(rows):
        raise SystemExit(f"sha256.tsv pins {len(pinned)} frames, frames.tsv lists {len(rows)}")
    out = ["campaign\trecord\tframe\tlocal_path\tsize_bytes\tsha256\tpixel_sha256\tmin\tmax\tdistinct\tmode_share\tmean\tstd"]
    seen = set()
    for r in rows:
        path = local_tif(download_dir, r)
        buf = path.read_bytes()
        try:
            pixels = decode_frame(buf, r["campaign"])
        except TiffError as exc:
            raise SystemExit(f"{path}: {exc}")
        st = frame_stats(pixels)
        bad = degeneracy_problem(st)
        if bad:
            raise SystemExit(f"{path}: degenerate frame: {bad}")
        digest = hashlib.sha256(buf).hexdigest()
        rel = str(path.relative_to(download_dir))
        if rel not in pinned:
            raise SystemExit(f"{path}: no pinned sha256 in sha256.tsv")
        if pinned[rel] != digest:
            raise SystemExit(f"{path}: sha256 {digest} != pinned {pinned[rel]}")
        pdig = hashlib.sha256(pixels).hexdigest()
        if pdig in seen:
            raise SystemExit(f"{path}: duplicate pixel payload")
        seen.add(pdig)
        out.append("\t".join(map(str, [r["campaign"], r["record"], r["frame"], rel, len(buf), digest, pdig,
                                       st["min"], st["max"], st["distinct"], st["mode_share"], st["mean"], st["std"]])))
    (download_dir / "inventory.tsv").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"inventory ok frames={len(rows)} pinned_sha256={sum(1 for r in rows if str(local_tif(download_dir, r).relative_to(download_dir)) in pinned)}")


def cmd_build(args):
    recipe_dir, data_root = Path(args.recipe_dir), Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.iterdir():
        stale.unlink()
    rows = load_frames(recipe_dir)
    index_rows, total = [], 0
    for r in rows:
        buf = local_tif(download_dir, r).read_bytes()
        pixels = decode_frame(buf, r["campaign"])
        st = frame_stats(pixels)
        bad = degeneracy_problem(st)
        if bad:
            raise SystemExit(f"{r['record']}/{r['frame']}: degenerate frame: {bad}")
        name = sample_name(r)
        tmp = sample_dir / (name + ".tmp")
        tmp.write_bytes(pixels)
        os.replace(tmp, sample_dir / name)
        total += len(pixels)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(pixels),
            "value_count": len(pixels),
            "shape": [HEIGHT, WIDTH],
            "axes": ["image_row", "image_col"],
            "campaign": r["campaign"],
            "record": r["record"],
            "frame": r["frame"],
            "frame_position_k": int(r["k"]),
            "record_left_frames": int(r["n_left"]),
            "source_url": r["url"],
            "source_size_bytes": len(buf),
            "source_sha256": hashlib.sha256(buf).hexdigest(),
            "sample_sha256": hashlib.sha256(pixels).hexdigest(),
            **{k: st[k] for k in ("min", "max", "distinct", "mode_share", "mean", "std")},
        })
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {"samples": len(index_rows), "total_bytes": total,
               "records": sorted({r["record"] for r in rows})}
    (filtered_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(index_rows)} total_bytes={total}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("inventory")
    inv.add_argument("--download-dir", required=True)
    inv.add_argument("--recipe-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"inventory": cmd_inventory, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
