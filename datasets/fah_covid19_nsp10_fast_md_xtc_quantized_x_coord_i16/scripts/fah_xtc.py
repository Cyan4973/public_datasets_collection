#!/usr/bin/env python3
"""Folding@home nsp10 FAST XTC trajectories -> int16 X lattice coordinates.

Subcommands:
  validate-download <file> <size> <etag>   semantic + integrity check of one .xtc
  validate-listing <listing.xml> <sources.tsv>
  build   --sources TSV --downloads DIR --data-root DIR
  verify  --sources TSV --downloads DIR --data-root DIR --manifest TOML
"""

from __future__ import annotations

import argparse
import array
import concurrent.futures
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xtc_decode as X  # noqa: E402

DATASET_ID = "fah_covid19_nsp10_fast_md_xtc_quantized_x_coord_i16"
SERIES_ID = "nsp10_fast_xtc_x_lattice_i16"
NATOMS = 1866
PRECISION = 1000.0
FRAMES = 2001
STEP_STRIDE = 5000
TIME_STRIDE_PS = 20.0
INT16_MIN, INT16_MAX = -32768, 32767


def read_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(header, line.split("\t"))))
    if len(rows) != 60:
        raise SystemExit(f"sources.tsv must pin 60 objects, found {len(rows)}")
    return rows


def local_name(key: str) -> str:
    return key.rsplit("/", 1)[1]


def multipart_etag(path: Path, nparts: int) -> set[str]:
    data = path.read_bytes()
    size = len(data)
    tags = set()
    if nparts <= 1:
        tags.add(hashlib.md5(data).hexdigest())
        return tags
    candidates = [8 * 1024 * 1024] + [k * 1024 * 1024 for k in range(5, 65)]
    for ps in candidates:
        if -(-size // ps) != nparts:
            continue
        digests = b"".join(hashlib.md5(data[i:i + ps]).digest() for i in range(0, size, ps))
        tags.add(f"{hashlib.md5(digests).hexdigest()}-{nparts}")
    return tags


def last_frame_header(buf: bytes) -> tuple:
    pat = struct.pack(">ii", X.MAGIC, NATOMS)
    window = buf[-64 * 1024:]
    base = len(buf) - len(window)
    pos = window.rfind(pat)
    while pos >= 0:
        off = base + pos
        if off + 92 <= len(buf):
            nbytes = struct.unpack_from(">i", buf, off + 88)[0]
            if off + 92 + ((nbytes + 3) & ~3) == len(buf):
                return X.HEAD.unpack_from(buf, off)
        pos = window.rfind(pat, 0, pos)
    raise SystemExit("could not locate a final frame that ends exactly at EOF")


def cmd_validate_download(args) -> int:
    path = Path(args.file)
    size = int(args.size)
    etag = args.etag
    if path.stat().st_size != size:
        raise SystemExit(f"{path.name}: size {path.stat().st_size} != pinned {size}")
    nparts = int(etag.rsplit("-", 1)[1]) if "-" in etag else 1
    if etag not in multipart_etag(path, nparts):
        raise SystemExit(f"{path.name}: content does not reproduce pinned S3 ETag {etag}")
    buf = path.read_bytes()
    h = X.HEAD.unpack_from(buf, 0)
    c = X.COORD_HEAD.unpack_from(buf, X.HEAD.size)
    if h[0] != X.MAGIC or h[1] != NATOMS or h[13] != NATOMS or h[2] != 0 or h[3] != 0.0:
        raise SystemExit(f"{path.name}: unexpected first frame header {h[:4]}")
    if c[0] != PRECISION:
        raise SystemExit(f"{path.name}: precision {c[0]} != {PRECISION}")
    last = last_frame_header(buf)
    want_step = (FRAMES - 1) * STEP_STRIDE
    if last[2] != want_step or last[3] != (FRAMES - 1) * TIME_STRIDE_PS:
        raise SystemExit(f"{path.name}: final frame step/time {last[2]}/{last[3]} != {want_step}")
    sha = hashlib.sha256(buf).hexdigest()
    print(f"valid {path.name} bytes={size} etag={etag} sha256={sha}")
    return 0


def cmd_validate_listing(args) -> int:
    text = Path(args.listing).read_text(encoding="utf-8")
    if "<IsTruncated>false</IsTruncated>" not in text:
        raise SystemExit("S3 listing is truncated or malformed")
    found = {
        k: (int(z), e)
        for k, e, z in re.findall(
            r"<Key>(.*?)</Key>.*?<ETag>(?:&quot;|\")(.*?)(?:&quot;|\")</ETag><Size>(\d+)</Size>", text
        )
    }
    rows = read_sources(Path(args.sources))
    for row in rows:
        got = found.get(row["key"])
        if got is None:
            raise SystemExit(f"pinned object missing from listing: {row['key']}")
        if got != (int(row["size_bytes"]), row["etag"]):
            raise SystemExit(f"pinned object changed upstream: {row['key']} {got}")
    xtc = [k for k in found if k.endswith(".xtc")]
    if len(xtc) != len(rows):
        raise SystemExit(f"listing has {len(xtc)} .xtc objects, sources pins {len(rows)}")
    print(f"listing_validation=ok objects={len(rows)} bytes={sum(int(r['size_bytes']) for r in rows)}")
    return 0


def decode_file_x(path: Path) -> tuple[array.array, dict]:
    """Strictly decode one trajectory; return int16 X array (frame-major) and stats."""
    buf = path.read_bytes()
    xs = array.array("h")
    n = 0
    box_x = []
    for h, coords in X.iter_frames(buf, NATOMS, PRECISION):
        if h["step"] != n * STEP_STRIDE or h["time"] != n * TIME_STRIDE_PS:
            raise SystemExit(f"{path.name}: frame {n} step/time {h['step']}/{h['time']} breaks the 20 ps stride")
        if not all(math.isfinite(v) for v in h["box"]) or h["box"][0] <= 0:
            raise SystemExit(f"{path.name}: frame {n} has an invalid box")
        x = coords[0::3]
        lo, hi = min(x), max(x)
        if lo < INT16_MIN or hi > INT16_MAX:
            raise SystemExit(f"{path.name}: frame {n} X range [{lo},{hi}] does not fit int16")
        xs.extend(x)
        box_x.append(h["box"][0])
        n += 1
    if n != FRAMES:
        raise SystemExit(f"{path.name}: {n} frames, expected {FRAMES}")
    if len(xs) != FRAMES * NATOMS:
        raise SystemExit(f"{path.name}: value count {len(xs)}")
    stats = {
        "frames": n,
        "natoms": NATOMS,
        "box_x_nm_min": round(min(box_x), 5),
        "box_x_nm_max": round(max(box_x), 5),
    }
    return xs, stats


def to_le_bytes(a: array.array) -> bytes:
    if sys.byteorder != "little":
        a = array.array(a.typecode, a)
        a.byteswap()
    return a.tobytes()


def _build_one(task):
    src, dst = Path(task[0]), Path(task[1])
    xs, stats = decode_file_x(src)
    data = to_le_bytes(xs)
    tmp = dst.with_suffix(".bin.part")
    tmp.write_bytes(data)
    tmp.replace(dst)
    stats.update(
        min=min(xs),
        max=max(xs),
        distinct=len(set(xs)),
        sha256=hashlib.sha256(data).hexdigest(),
        source_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),
        sample_size_bytes=len(data),
        value_count=len(xs),
    )
    return task[2], stats


def workers() -> int:
    return max(1, min(16, os.cpu_count() or 1))


def cmd_build(args) -> int:
    rows = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    tasks = []
    for row in rows:
        name = local_name(row["key"])
        src = downloads / name
        if not src.is_file() or src.stat().st_size != int(row["size_bytes"]):
            raise SystemExit(f"missing or wrong-sized local download {src}; run download.sh")
        tasks.append((str(src), str(out_dir / (Path(name).stem + ".bin")), row["key"]))
    results = {}
    with concurrent.futures.ProcessPoolExecutor(workers()) as pool:
        for key, stats in pool.map(_build_one, tasks):
            results[key] = stats
            print(f"built {local_name(key)} frames={stats['frames']} x=[{stats['min']},{stats['max']}] "
                  f"distinct={stats['distinct']}", flush=True)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with index_path.open("w", encoding="utf-8") as fh:
        for row, task in zip(rows, tasks):
            st = results[row["key"]]
            rel = os.path.relpath(task[1], data_root)
            total += st["sample_size_bytes"]
            fh.write(json.dumps({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": st["sample_size_bytes"],
                "value_count": st["value_count"],
                "sample_shape": [st["frames"], st["natoms"]],
                "sample_axes": ["frame", "atom"],
                "min": st["min"],
                "max": st["max"],
                "sha256": st["sha256"],
                "source_key": row["key"],
                "source_size_bytes": int(row["size_bytes"]),
                "source_etag": row["etag"],
                "source_sha256": st["source_sha256"],
                "box_x_nm_min": st["box_x_nm_min"],
                "box_x_nm_max": st["box_x_nm_max"],
            }, sort_keys=True) + "\n")
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps({
        "samples": len(rows),
        "total_size_bytes": total,
        "total_values": total // 2,
        "frames_per_sample": FRAMES,
        "natoms": NATOMS,
        "global_min": min(r["min"] for r in results.values()),
        "global_max": max(r["max"] for r in results.values()),
    }, indent=1), encoding="utf-8")
    print(f"build_summary samples={len(rows)} total_size_bytes={total} values={total // 2}")
    return 0


def _verify_one(task):
    src, dst, expect = Path(task[0]), Path(task[1]), task[2]
    data = dst.read_bytes()
    if len(data) != FRAMES * NATOMS * 2:
        raise SystemExit(f"{dst.name}: size {len(data)}")
    stored = array.array("h")
    stored.frombytes(data)
    if sys.byteorder != "little":
        stored.byteswap()
    # independent re-derivation from the local source file
    buf = src.read_bytes()
    if hashlib.sha256(buf).hexdigest() != expect["source_sha256"]:
        raise SystemExit(f"{src.name}: source sha256 changed since build")
    frames = 0
    bond_medians = []
    for h, coords in X.iter_frames(buf, NATOMS, PRECISION):
        n = h["index"]
        if h["step"] != n * STEP_STRIDE or h["time"] != n * TIME_STRIDE_PS:
            raise SystemExit(f"{src.name}: stride break at frame {n}")
        x = coords[0::3]
        if stored[n * NATOMS:(n + 1) * NATOMS] != array.array("h", x):
            raise SystemExit(f"{dst.name}: frame {n} differs from re-decoded source")
        if n % 500 == 0:
            # physical sanity: consecutive atoms in topology order sit ~0.1-0.25 nm apart
            d = sorted(
                math.dist(coords[3 * i:3 * i + 3], coords[3 * i + 3:3 * i + 6]) for i in range(NATOMS - 1)
            )
            bond_medians.append(d[len(d) // 2])
            if len(set(x)) < 500:
                raise SystemExit(f"{dst.name}: frame {n} X is degenerate")
        frames += 1
    if frames != FRAMES:
        raise SystemExit(f"{src.name}: {frames} frames")
    for med in bond_medians:
        if not 100 <= med <= 250:
            raise SystemExit(f"{src.name}: implausible neighbour distance median {med:.1f} lattice units")
    first = stored[:NATOMS]
    if all(stored[k * NATOMS:(k + 1) * NATOMS] == first for k in (1, FRAMES // 2, FRAMES - 1)):
        raise SystemExit(f"{dst.name}: frames are frozen copies")
    lo, hi = min(stored), max(stored)
    if lo == hi:
        raise SystemExit(f"{dst.name}: constant sample")
    if (lo, hi) != (expect["min"], expect["max"]):
        raise SystemExit(f"{dst.name}: index min/max mismatch")
    if hashlib.sha256(data).hexdigest() != expect["sha256"]:
        raise SystemExit(f"{dst.name}: sha256 mismatch")
    return dst.name, lo, hi, [round(m, 1) for m in bond_medians]


def cmd_verify(args) -> int:
    rows = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    ms = series[0]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    entries = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(entries) != len(rows):
        raise SystemExit(f"index has {len(entries)} rows, expected {len(rows)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if on_disk != sorted(Path(local_name(r["key"])).stem + ".bin" for r in rows):
        raise SystemExit("sample directory does not match the pinned source list")
    tasks = []
    total = 0
    for row, e in zip(rows, entries):
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "value_count": FRAMES * NATOMS,
            "sample_size_bytes": FRAMES * NATOMS * 2, "source_key": row["key"],
        }
        for k, v in want.items():
            if e.get(k) != v:
                raise SystemExit(f"index field {k}={e.get(k)!r} != {v!r} for {row['key']}")
        dst = data_root / e["sample_path"]
        if dst.parent != out_dir:
            raise SystemExit(f"unexpected sample path {e['sample_path']}")
        src = downloads / local_name(row["key"])
        total += e["sample_size_bytes"]
        tasks.append((str(src), str(dst), e))
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total}")
    ranges = []
    with concurrent.futures.ProcessPoolExecutor(workers()) as pool:
        for name, lo, hi, meds in pool.map(_verify_one, tasks):
            ranges.append((lo, hi))
            print(f"verified {name} x=[{lo},{hi}] neighbour_median_lattice={meds}", flush=True)
    if len({tuple(r) for r in ranges}) == 1 and len(ranges) > 1:
        print("note: identical ranges across samples")
    shas = {t[2]["sha256"] for t in tasks}
    if len(shas) != len(tasks):
        raise SystemExit("duplicate samples detected")
    print(f"verify_summary samples={len(tasks)} total_size_bytes={total} "
          f"global_x=[{min(r[0] for r in ranges)},{max(r[1] for r in ranges)}]")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate-download")
    p.add_argument("file")
    p.add_argument("size")
    p.add_argument("etag")
    p = sub.add_parser("validate-listing")
    p.add_argument("listing")
    p.add_argument("sources")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {
        "validate-download": cmd_validate_download,
        "validate-listing": cmd_validate_listing,
        "build": cmd_build,
        "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
