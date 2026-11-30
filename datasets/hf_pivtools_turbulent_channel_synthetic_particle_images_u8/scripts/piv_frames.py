#!/usr/bin/env python3
"""PIVtools TurbulentChannel planar_clean particle frames -> raw uint8 rasters.

Pure standard library. Subcommands:

  check-file  validate one downloaded resource (size, sha256, TIFF layout)
  build       decode every pinned frame and write samples + index + stats
  verify      re-derive every frame from the TIFFs and audit the outputs
  selftest    exercise the TIFF parser on synthetic inputs

Every frame must be a little-endian baseline TIFF holding exactly one
2048x2048 8-bit min-is-black grayscale image, uncompressed, stored as one
strip of 4,194,304 bytes. The raster (strip) bytes are the sample; the TIFF
header, IFD and tag values are not.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_pivtools_turbulent_channel_synthetic_particle_images_u8"
SERIES_ID = "planar_clean_particle_image_u8"
WIDTH = 2048
HEIGHT = 2048
RASTER_BYTES = WIDTH * HEIGHT
FILE_BYTES = 4_194_560

# Tags observed on the pinned files. Unknown tags are rejected so that a
# format drift (tiles, predictor, extra samples, ...) cannot slip through.
ALLOWED_TAGS = {
    256, 257, 258, 259, 262, 270, 273, 274, 277, 278, 279, 282, 283, 284, 296, 305, 339,
}
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 16: 8}

# Per-frame degeneracy bounds, calibrated on 1 MiB range probes of
# B00001_A (rows 0-511: 71.1% zeros, 249 distinct, max 255, mean 7.8) and
# B00001_B (rows 1536-2047: 71.7% zeros, 250 distinct, max 255, mean 7.7).
MIN_ZERO_FRACTION = 0.40
MAX_ZERO_FRACTION = 0.95
MIN_DISTINCT = 128
MIN_MAX_VALUE = 200
MIN_MEAN = 2.0
MAX_MEAN = 40.0


class TiffError(ValueError):
    pass


def read_pins(path: Path) -> list[tuple[str, int, str]]:
    pins = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        repo_path, size, sha = line.split("\t")
        pins.append((repo_path, int(size), sha))
    return pins


def frame_pins(pins):
    frames = [p for p in pins if p[0].startswith("planar_clean/")]
    expected = [f"planar_clean/B{i:05d}_{f}.tif" for i in range(1, 51) for f in "AB"]
    if [p[0] for p in frames] != expected:
        raise SystemExit("pins.tsv frame list is not B00001_A..B00050_B in pair order")
    return frames


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_tiff(data: bytes) -> tuple[int, int]:
    """Return (strip_offset, strip_bytes) after validating the layout."""
    if len(data) < 16 or data[:4] != b"II*\x00":
        raise TiffError("not a little-endian classic TIFF (II*\\0)")
    ifd = struct.unpack_from("<I", data, 4)[0]
    if ifd < 8 or ifd + 2 > len(data):
        raise TiffError(f"IFD offset {ifd} out of range")
    count = struct.unpack_from("<H", data, ifd)[0]
    end = ifd + 2 + 12 * count
    if count == 0 or end + 4 > len(data):
        raise TiffError("truncated IFD")
    tags: dict[int, list[int]] = {}
    previous = -1
    for i in range(count):
        tag, typ, n, raw = struct.unpack_from("<HHI4s", data, ifd + 2 + 12 * i)
        if tag <= previous:
            raise TiffError("IFD tags not in ascending order")
        previous = tag
        if tag not in ALLOWED_TAGS:
            raise TiffError(f"unsupported TIFF tag {tag}")
        if typ not in TYPE_SIZES:
            raise TiffError(f"tag {tag}: unsupported field type {typ}")
        if typ in (3, 4):
            size = TYPE_SIZES[typ] * n
            if size <= 4:
                blob = raw[:size]
            else:
                off = struct.unpack("<I", raw)[0]
                if off + size > len(data):
                    raise TiffError(f"tag {tag}: value out of range")
                blob = data[off:off + size]
            fmt = "<%d%s" % (n, "H" if typ == 3 else "I")
            tags[tag] = list(struct.unpack(fmt, blob))
    if struct.unpack_from("<I", data, end)[0] != 0:
        raise TiffError("more than one IFD (multi-page TIFF)")

    def one(tag: int, default: int | None = None) -> int:
        if tag not in tags:
            if default is None:
                raise TiffError(f"missing required tag {tag}")
            return default
        values = tags[tag]
        if len(values) != 1:
            raise TiffError(f"tag {tag}: expected one value, got {len(values)}")
        return values[0]

    checks = {
        "ImageWidth": (one(256), WIDTH),
        "ImageLength": (one(257), HEIGHT),
        "BitsPerSample": (one(258), 8),
        "Compression": (one(259), 1),
        "PhotometricInterpretation": (one(262), 1),
        "SamplesPerPixel": (one(277, 1), 1),
        "PlanarConfiguration": (one(284, 1), 1),
        "SampleFormat": (one(339, 1), 1),
        "Orientation": (one(274, 1), 1),
    }
    for name, (got, want) in checks.items():
        if got != want:
            raise TiffError(f"{name}={got}, expected {want}")
    if one(278, HEIGHT) < HEIGHT:
        raise TiffError("RowsPerStrip < image height (multiple strips)")
    offsets = tags.get(273)
    counts = tags.get(279)
    if not offsets or not counts or len(offsets) != 1 or len(counts) != 1:
        raise TiffError("expected exactly one strip")
    offset, nbytes = offsets[0], counts[0]
    if nbytes != RASTER_BYTES:
        raise TiffError(f"StripByteCounts={nbytes}, expected {RASTER_BYTES}")
    if offset < end + 4 or offset + nbytes > len(data):
        raise TiffError(f"strip [{offset}, {offset + nbytes}) outside file of {len(data)} bytes")
    return offset, nbytes


def frame_stats(raster: bytes) -> dict:
    hist = [0] * 256
    for value, n in collections.Counter(raster).items():
        hist[value] = n
    total = len(raster)
    distinct = sum(1 for n in hist if n)
    mean = sum(v * n for v, n in enumerate(hist)) / total
    return {
        "hist": hist,
        "zero_fraction": hist[0] / total,
        "distinct": distinct,
        "min": min(v for v, n in enumerate(hist) if n),
        "max": max(v for v, n in enumerate(hist) if n),
        "mean": mean,
    }


def degenerate_reasons(stats: dict) -> list[str]:
    reasons = []
    if stats["distinct"] < 2:
        reasons.append("constant frame")
    if not MIN_ZERO_FRACTION <= stats["zero_fraction"] <= MAX_ZERO_FRACTION:
        reasons.append(f"zero fraction {stats['zero_fraction']:.4f} outside [{MIN_ZERO_FRACTION}, {MAX_ZERO_FRACTION}]")
    if stats["distinct"] < MIN_DISTINCT:
        reasons.append(f"only {stats['distinct']} distinct values")
    if stats["max"] < MIN_MAX_VALUE:
        reasons.append(f"max {stats['max']} < {MIN_MAX_VALUE}")
    if not MIN_MEAN <= stats["mean"] <= MAX_MEAN:
        reasons.append(f"mean {stats['mean']:.3f} outside [{MIN_MEAN}, {MAX_MEAN}]")
    return reasons


def entropy(counter) -> float:
    total = sum(counter)
    return -sum(n / total * math.log2(n / total) for n in counter if n)


def delta_hist(raster: bytes) -> list[int]:
    """Histogram of row-wise horizontal differences (mod 256)."""
    hist = [0] * 256
    for row in range(HEIGHT):
        line = raster[row * WIDTH:(row + 1) * WIDTH]
        shifted = bytes((b - a) & 255 for a, b in zip(line, line[1:]))
        for value, n in collections.Counter(shifted).items():
            hist[value] += n
    return hist


def load_frame(path: Path, size: int, sha: str) -> bytes:
    data = path.read_bytes()
    if len(data) != size:
        raise SystemExit(f"{path}: size {len(data)} != pinned {size}")
    if hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"{path}: sha256 mismatch")
    return data


def sample_name(repo_path: str) -> str:
    return Path(repo_path).stem + ".u8"


# --------------------------------------------------------------- commands


def cmd_check_file(args) -> int:
    path = Path(args.path)
    size = path.stat().st_size
    if size != args.size:
        print(f"{path}: size {size} != pinned {args.size}", file=sys.stderr)
        return 1
    digest = sha256_file(path)
    if digest != args.sha256:
        print(f"{path}: sha256 {digest} != pinned {args.sha256}", file=sys.stderr)
        return 1
    if args.kind == "tif":
        data = path.read_bytes()
        try:
            offset, nbytes = parse_tiff(data)
        except TiffError as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            return 1
        reasons = degenerate_reasons(frame_stats(data[offset:offset + nbytes]))
        if reasons:
            print(f"{path}: degenerate raster: {'; '.join(reasons)}", file=sys.stderr)
            return 1
    elif args.kind == "license":
        text = path.read_text(encoding="utf-8")
        for needle in ("Creative Commons Attribution 4.0 International", "Taylor", "Johns Hopkins Turbulence"):
            if needle not in text:
                print(f"{path}: license text lacks {needle!r}", file=sys.stderr)
                return 1
    elif args.kind == "card":
        text = path.read_text(encoding="utf-8")
        for needle in ("license: cc-by-4.0", "8-bit TIFF", "85 000 particles"):
            if needle not in text:
                print(f"{path}: dataset card lacks {needle!r}", file=sys.stderr)
                return 1
    print(f"ok {path.name} bytes={size} sha256={digest[:16]}")
    return 0


def cmd_build(args) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    series_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    pins = read_pins(Path(args.pins))
    frames = frame_pins(pins)
    for repo_path, size, sha in pins:
        if not repo_path.startswith("planar_clean/"):
            load_frame(downloads / repo_path, size, sha)
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    expected_names = {sample_name(p[0]) for p in frames}
    for stale in series_dir.iterdir():
        if stale.name not in expected_names:
            stale.unlink()
    rows = []
    total_hist = [0] * 256
    total_delta = [0] * 256
    seen: dict[str, str] = {}
    for repo_path, size, sha in frames:
        data = load_frame(downloads / repo_path, size, sha)
        offset, nbytes = parse_tiff(data)
        raster = data[offset:offset + nbytes]
        stats = frame_stats(raster)
        reasons = degenerate_reasons(stats)
        if reasons:
            raise SystemExit(f"{repo_path}: degenerate raster: {'; '.join(reasons)}")
        digest = hashlib.sha256(raster).hexdigest()
        if digest in seen:
            raise SystemExit(f"{repo_path}: raster identical to {seen[digest]}")
        seen[digest] = repo_path
        out = series_dir / sample_name(repo_path)
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(raster)
        os.replace(tmp, out)
        for v in range(256):
            total_hist[v] += stats["hist"][v]
        dh = delta_hist(raster)
        for v in range(256):
            total_delta[v] += dh[v]
        stem = Path(repo_path).stem
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": nbytes,
            "value_count": nbytes,
            "shape": [HEIGHT, WIDTH],
            "axes": ["image_y", "image_x"],
            "pair": stem.split("_")[0],
            "frame": stem.split("_")[1],
            "source_path": repo_path,
            "source_sha256": sha,
            "strip_offset": offset,
            "sample_sha256": digest,
            "min": stats["min"],
            "max": stats["max"],
            "mean": round(stats["mean"], 6),
            "zero_fraction": round(stats["zero_fraction"], 6),
            "distinct_values": stats["distinct"],
        })
        print(f"wrote {out.name} zero={stats['zero_fraction']:.4f} distinct={stats['distinct']} max={stats['max']} mean={stats['mean']:.3f}")
    with index_path.with_suffix(".tmp").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path.with_suffix(".tmp"), index_path)
    total = sum(total_hist)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "zero_fraction": total_hist[0] / total,
        "value_255_fraction": total_hist[255] / total,
        "order0_entropy_bits": entropy(total_hist),
        "horizontal_delta_entropy_bits": entropy(total_delta),
        "delta_zero_fraction": total_delta[0] / sum(total_delta),
        "histogram": total_hist,
    }
    stats_path.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "histogram"}))
    return 0


def cmd_verify(args) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    pins = read_pins(Path(args.pins))
    frames = frame_pins(pins)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    series = series[0]
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(frames):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(frames)}")
    failures = []
    digests = set()
    for (repo_path, size, sha), row in zip(frames, rows):
        data = load_frame(downloads / repo_path, size, sha)
        # Independent decode path: walk the IFD for StripOffsets/StripByteCounts
        # only, then cross-check against the strict parser.
        ifd = struct.unpack_from("<I", data, 4)[0]
        n = struct.unpack_from("<H", data, ifd)[0]
        entries = {}
        for i in range(n):
            tag, typ, cnt, val = struct.unpack_from("<HHII", data, ifd + 2 + 12 * i)
            entries[tag] = val & 0xFFFF if typ == 3 else val
        offset, nbytes = entries[273], entries[279]
        if (offset, nbytes) != parse_tiff(data):
            failures.append(f"{repo_path}: decode paths disagree")
            continue
        if data[:2] != b"II" or entries[256] != WIDTH or entries[257] != HEIGHT or entries[258] != 8:
            failures.append(f"{repo_path}: header mismatch")
        raster = data[offset:offset + nbytes]
        sample = data_root / row["sample_path"]
        expected_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(repo_path)}"
        if row["sample_path"] != expected_rel:
            failures.append(f"{repo_path}: sample_path {row['sample_path']} != {expected_rel}")
        if not sample.is_file():
            failures.append(f"missing sample {sample}")
            continue
        if sample.read_bytes() != raster:
            failures.append(f"{sample.name}: bytes differ from re-derived raster")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                 "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": RASTER_BYTES,
                 "value_count": RASTER_BYTES, "source_path": repo_path, "source_sha256": sha}
        for key, want in fixed.items():
            if row.get(key) != want:
                failures.append(f"{sample.name}: index {key}={row.get(key)!r} != {want!r}")
        stats = frame_stats(raster)
        reasons = degenerate_reasons(stats)
        if reasons:
            failures.append(f"{sample.name}: degenerate: {'; '.join(reasons)}")
        for key, want in (("min", stats["min"]), ("max", stats["max"]), ("distinct_values", stats["distinct"]),
                          ("zero_fraction", round(stats["zero_fraction"], 6)), ("mean", round(stats["mean"], 6))):
            if row.get(key) != want:
                failures.append(f"{sample.name}: index {key}={row.get(key)!r} != recomputed {want!r}")
        digest = hashlib.sha256(raster).hexdigest()
        if row.get("sample_sha256") != digest:
            failures.append(f"{sample.name}: sample_sha256 mismatch")
        if digest in digests:
            failures.append(f"{sample.name}: duplicate raster")
        digests.add(digest)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    extra = sorted({p.name for p in series_dir.iterdir()} - {sample_name(p[0]) for p in frames})
    if extra:
        failures.append(f"unexpected files in {series_dir}: {extra[:5]}")
    total = sum(r["sample_size_bytes"] for r in rows)
    if series.get("sample_count") != len(rows):
        failures.append(f"manifest sample_count {series.get('sample_count')} != {len(rows)}")
    if series.get("total_size_bytes") != total:
        failures.append(f"manifest total_size_bytes {series.get('total_size_bytes')} != {total}")
    if total > 1_000_000_000:
        failures.append("primary output exceeds 1,000,000,000 bytes")
    if failures:
        for failure in failures[:50]:
            print("FAIL", failure, file=sys.stderr)
        return 1
    print(f"verify ok: {len(rows)} frames, {total} bytes, all byte-identical to re-derived TIFF rasters")
    return 0


def make_tiff(width=WIDTH, height=HEIGHT, bps=8, compression=1, photometric=1, extra_ifd=False,
              strips=1, raster=None, extra_tag=None) -> bytes:
    raster = raster if raster is not None else bytes((x * 7 + y * 13) % 256 for y in range(height) for x in range(width))
    entries = [(256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, bps), (259, 3, 1, compression),
               (262, 3, 1, photometric), (273, 4, 1, 256), (277, 3, 1, 1), (278, 4, 1, height if strips == 1 else 1),
               (279, 4, 1, len(raster))]
    if extra_tag:
        entries.append(extra_tag)
        entries.sort()
    ifd = struct.pack("<H", len(entries)) + b"".join(struct.pack("<HHII", *e) for e in entries)
    ifd += struct.pack("<I", 1 if extra_ifd else 0)
    head = b"II*\x00" + struct.pack("<I", 8) + ifd
    return head + b"\x00" * (256 - len(head)) + raster


def cmd_selftest(_args) -> int:
    good = make_tiff()
    offset, nbytes = parse_tiff(good)
    assert (offset, nbytes) == (256, RASTER_BYTES)
    assert len(good) == FILE_BYTES
    assert good[offset:offset + nbytes] == bytes((x * 7 + y * 13) % 256 for y in range(HEIGHT) for x in range(WIDTH))
    bad_cases = {
        "big-endian": b"MM" + good[2:],
        "width": make_tiff(width=1024),
        "bps16": make_tiff(bps=16),
        "lzw": make_tiff(compression=5),
        "rgb": make_tiff(photometric=2),
        "multipage": make_tiff(extra_ifd=True),
        "strips": make_tiff(strips=2),
        "truncated": good[:-1],
        "unknown_tag": make_tiff(extra_tag=(317, 3, 1, 2)),
    }
    for name, blob in bad_cases.items():
        try:
            parse_tiff(blob)
        except TiffError:
            continue
        raise AssertionError(f"parser accepted bad case {name}")
    sparse = bytearray(RASTER_BYTES)
    for i in range(0, RASTER_BYTES, 4):
        sparse[i] = (i // 4) % 256
    assert not degenerate_reasons(frame_stats(bytes(sparse))), degenerate_reasons(frame_stats(bytes(sparse)))
    assert degenerate_reasons(frame_stats(bytes(RASTER_BYTES)))
    assert degenerate_reasons(frame_stats(bytes([5]) * RASTER_BYTES))
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--path", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--kind", choices=["tif", "license", "card"], required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--pins", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--samples-dir", required=True)
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    return {"check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
