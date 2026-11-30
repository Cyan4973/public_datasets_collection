#!/usr/bin/env python3
"""Pure-stdlib reader for the LCLS MEC line-VISAR streak TIFFs (Dataverse EDIFTX).

Used by download.sh (payload validation) and build.sh (sample emission).
verify.sh uses its own independent parser in verify_visar.py.

Subcommands:
  check-metadata <version.json> <sources.tsv>
  check-tiff <file.tiff>
  build --repo-root R --data-dir D --sources S
  selftest
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "dataverse_lcls_mec_ti_shock_visar_streak_u16"
SERIES_ID = "lcls_mec_line_visar_streak_u16"
PERSISTENT_ID = "doi:10.7910/DVN/EDIFTX"
WIDTH = 1344
HEIGHT = 1024
STRIP_BYTES = WIDTH * HEIGHT * 2  # 2,752,512
FILE_BYTES = 2752634
NEAR_DARK_THRESHOLD = 2500  # counts; camera dark offset sits near 1200-1700
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for row in rows:
        row["run"] = int(row["run"])
        row["file_id"] = int(row["file_id"])
        row["size_bytes"] = int(row["size_bytes"])
    return rows


def parse_ifd(data: bytes) -> dict[int, list[int]]:
    """Parse the first IFD of a little-endian classic TIFF. Returns tag -> values."""
    if len(data) < 8 or data[:4] != b"II*\x00":
        raise ValueError("not a little-endian classic TIFF (expected II*\\0)")
    ifd = struct.unpack_from("<I", data, 4)[0]
    if ifd + 2 > len(data):
        raise ValueError("IFD offset beyond file")
    count = struct.unpack_from("<H", data, ifd)[0]
    tags: dict[int, list[int]] = {}
    for i in range(count):
        base = ifd + 2 + 12 * i
        tag, typ, n = struct.unpack_from("<HHI", data, base)
        size = TYPE_SIZES.get(typ)
        if size is None:
            raise ValueError(f"tag {tag}: unknown TIFF type {typ}")
        total = size * n
        if total <= 4:
            raw = data[base + 8 : base + 8 + total]
        else:
            off = struct.unpack_from("<I", data, base + 8)[0]
            if off + total > len(data):
                raise ValueError(f"tag {tag}: value beyond file")
            raw = data[off : off + total]
        if typ == 3:
            values = list(struct.unpack(f"<{n}H", raw))
        elif typ == 4:
            values = list(struct.unpack(f"<{n}I", raw))
        elif typ in (1, 7):
            values = list(raw)
        else:
            values = []  # ASCII / rational / other: not needed for validation
        tags[tag] = values
    next_ifd = struct.unpack_from("<I", data, ifd + 2 + 12 * count)[0]
    if next_ifd != 0:
        raise ValueError(f"unexpected second IFD at {next_ifd}")
    return tags


def strip_of(data: bytes) -> bytes:
    """Validate the expected layout and return the raw LE uint16 strip bytes."""
    tags = parse_ifd(data)

    def one(tag: int, default: int | None = None) -> int:
        values = tags.get(tag)
        if values is None:
            if default is None:
                raise ValueError(f"missing TIFF tag {tag}")
            return default
        if len(values) != 1:
            raise ValueError(f"tag {tag}: expected one value, got {values}")
        return values[0]

    checks = {
        "ImageWidth": (one(256), WIDTH),
        "ImageLength": (one(257), HEIGHT),
        "BitsPerSample": (one(258), 16),
        "Compression": (one(259), 1),
        "SamplesPerPixel": (one(277, 1), 1),
        "PlanarConfiguration": (one(284, 1), 1),
        "SampleFormat": (one(339, 1), 1),
        "StripByteCounts": (one(279), STRIP_BYTES),
    }
    for name, (got, want) in checks.items():
        if got != want:
            raise ValueError(f"{name}={got}, expected {want}")
    if one(262) not in (0, 1):
        raise ValueError(f"PhotometricInterpretation={one(262)} is not grayscale")
    if 317 in tags and one(317) != 1:
        raise ValueError("Predictor present and not 1")
    rows_per_strip = one(278, HEIGHT)
    if rows_per_strip < HEIGHT:
        raise ValueError(f"RowsPerStrip={rows_per_strip}: more than one strip")
    offset = one(273)
    if offset + STRIP_BYTES > len(data):
        raise ValueError("strip extends beyond file")
    return data[offset : offset + STRIP_BYTES]


def frame_stats(strip: bytes) -> dict:
    values = array.array("H")
    values.frombytes(strip)
    if sys.byteorder != "little":
        values.byteswap()
    hist = [0] * 65536
    for v in values:
        hist[v] += 1
    n = len(values)

    def pct(p: float) -> int:
        target = p * (n - 1)
        acc = 0
        for value, c in enumerate(hist):
            acc += c
            if acc > target:
                return value
        return 65535

    present = [v for v, c in enumerate(hist) if c]
    total = sum(v * c for v, c in enumerate(hist))
    near_dark = sum(hist[:NEAR_DARK_THRESHOLD])
    return {
        "min": present[0],
        "max": present[-1],
        "mean": round(total / n, 3),
        "p01": pct(0.01),
        "p50": pct(0.50),
        "p99": pct(0.99),
        "distinct_values": len(present),
        "zero_count": hist[0],
        "saturated_count": hist[65535],
        "near_dark_fraction": round(near_dark / n, 6),
    }


def cmd_check_metadata(version_json: Path, sources: Path) -> None:
    doc = json.loads(version_json.read_text(encoding="utf-8"))
    if doc.get("status") != "OK":
        raise SystemExit(f"Dataverse API status {doc.get('status')!r}")
    data = doc["data"]
    if data.get("datasetPersistentId") != PERSISTENT_ID:
        raise SystemExit(f"unexpected dataset {data.get('datasetPersistentId')!r}")
    if (data.get("versionNumber"), data.get("versionMinorNumber"), data.get("versionState")) != (1, 0, "RELEASED"):
        raise SystemExit("dataset version is not the pinned released v1.0")
    lic = data.get("license") or {}
    if lic.get("name") != "CC0 1.0" or "publicdomain/zero/1.0" not in str(lic.get("uri")):
        raise SystemExit(f"license changed: {lic!r}")
    by_id = {f["dataFile"]["id"]: f for f in data.get("files", [])}
    rows = read_sources(sources)
    if len(rows) != 68:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected 68")
    for row in rows:
        f = by_id.get(row["file_id"])
        if f is None:
            raise SystemExit(f"file id {row['file_id']} missing from dataset version")
        df = f["dataFile"]
        got = (df["filename"], f.get("directoryLabel"), df["filesize"], df["md5"], f.get("restricted"))
        want = (row["filename"], row["directory_label"], row["size_bytes"], row["md5"], False)
        if got != want:
            raise SystemExit(f"file {row['file_id']} metadata changed: {got} != {want}")
    print(f"metadata_validation=ok pid={PERSISTENT_ID} version=1.0 license=CC0-1.0 files_checked={len(rows)}")


def cmd_check_tiff(path: Path) -> None:
    data = path.read_bytes()
    if len(data) != FILE_BYTES:
        raise SystemExit(f"{path.name}: size {len(data)} != {FILE_BYTES}")
    try:
        strip = strip_of(data)
    except ValueError as exc:
        raise SystemExit(f"{path.name}: {exc}")
    if strip.count(strip[:2]) == STRIP_BYTES // 2:
        raise SystemExit(f"{path.name}: constant frame")
    print(f"tiff_validation=ok file={path.name}")


def sample_name(row: dict) -> str:
    return f"run{row['run']}_{row['leg']}_{row['record_role']}.u16"


def cmd_build(repo_root: Path, data_dir: str, sources: Path) -> None:
    root = repo_root / data_dir
    downloads = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.u16"):
        stale.unlink()
    rows = read_sources(sources)
    index_rows = []
    stats_rows = []
    for row in rows:
        src = downloads / row["directory_label"] / row["filename"]
        data = src.read_bytes()
        if len(data) != row["size_bytes"] or hashlib.md5(data).hexdigest() != row["md5"]:
            raise SystemExit(f"{src}: size/MD5 mismatch; rerun download.sh")
        strip = strip_of(data)
        stats = frame_stats(strip)
        if stats["max"] == stats["min"]:
            raise SystemExit(f"{src.name}: constant frame")
        name = sample_name(row)
        dest = out_dir / name
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(strip)  # TIFF is little-endian already: bytes copied unchanged
        tmp.replace(dest)
        flag = "mostly_dark" if stats["near_dark_fraction"] > 0.9 else ""
        rel = dest.relative_to(root).as_posix()
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": STRIP_BYTES,
                "value_count": WIDTH * HEIGHT,
                "shape": [HEIGHT, WIDTH],
                "axes": ["streak_row", "streak_column"],
                "run": row["run"],
                "leg": row["leg"],
                "record_role": row["record_role"],
                "source_file_id": row["file_id"],
                "source_filename": f"{row['directory_label']}/{row['filename']}",
                "source_md5": row["md5"],
                "sha256": hashlib.sha256(strip).hexdigest(),
                "min": stats["min"],
                "max": stats["max"],
                "flag": flag,
            }
        )
        stats_rows.append({"sample": name, **stats, "flag": flag})
        print(
            f"sample={name} min={stats['min']} p01={stats['p01']} p50={stats['p50']} "
            f"p99={stats['p99']} max={stats['max']} near_dark={stats['near_dark_fraction']} {flag}"
        )
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    (filtered / "frame_stats.json").write_text(json.dumps(stats_rows, indent=1) + "\n", encoding="utf-8")
    flagged = [r["sample"] for r in stats_rows if r["flag"]]
    print(
        f"build_summary samples={len(index_rows)} bytes={len(index_rows) * STRIP_BYTES} "
        f"mostly_dark={len(flagged)} {' '.join(flagged)}"
    )


def make_synthetic(values: list[int], extra_tags: list[tuple] = ()) -> bytes:
    """Build a tiny LE TIFF with the production layout (offset 122) but a
    patched size check; used only by selftest."""
    entries = [
        (256, 4, 1, WIDTH), (257, 4, 1, HEIGHT), (258, 3, 1, 16), (259, 3, 1, 1),
        (262, 3, 1, 1), (273, 4, 1, 122), (278, 4, 1, HEIGHT), (279, 4, 1, STRIP_BYTES),
        (284, 3, 1, 1), *extra_tags,
    ]
    entries.sort()
    head = b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", len(entries))
    for tag, typ, n, v in entries:
        if typ == 3:
            head += struct.pack("<HHIHH", tag, typ, n, v, 0)
        else:
            head += struct.pack("<HHII", tag, typ, n, v)
    head += struct.pack("<I", 0)
    head = head.ljust(122, b"\0")
    body = array.array("H", values)
    if sys.byteorder != "little":
        body.byteswap()
    return head + body.tobytes()


def cmd_selftest() -> None:
    import random

    rng = random.Random(7)
    values = [rng.randrange(1200, 40000) for _ in range(WIDTH * HEIGHT)]
    tiff = make_synthetic(values)
    strip = strip_of(tiff)
    back = array.array("H")
    back.frombytes(strip)
    assert list(back) == values, "strip round trip failed"
    assert strip[:2] == struct.pack("<H", values[0])
    st = frame_stats(strip)
    assert st["min"] == min(values) and st["max"] == max(values), st
    for bad, msg in (
        ([(339, 3, 1, 3)], "SampleFormat"),
        ([(317, 3, 1, 2)], "Predictor"),
    ):
        try:
            strip_of(make_synthetic(values, bad))
        except ValueError as exc:
            assert msg in str(exc), exc
        else:
            raise AssertionError(f"accepted bad tag {msg}")
    try:
        strip_of(b"MM\x00*" + tiff[4:])
    except ValueError:
        pass
    else:
        raise AssertionError("accepted big-endian TIFF")
    print("selftest=ok")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-metadata")
    p.add_argument("version_json", type=Path)
    p.add_argument("sources", type=Path)
    p = sub.add_parser("check-tiff")
    p.add_argument("path", type=Path)
    p = sub.add_parser("build")
    p.add_argument("--repo-root", type=Path, required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--sources", type=Path, required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    if args.cmd == "check-metadata":
        cmd_check_metadata(args.version_json, args.sources)
    elif args.cmd == "check-tiff":
        cmd_check_tiff(args.path)
    elif args.cmd == "build":
        cmd_build(args.repo_root, args.data_dir, args.sources)
    else:
        cmd_selftest()


if __name__ == "__main__":
    main()
