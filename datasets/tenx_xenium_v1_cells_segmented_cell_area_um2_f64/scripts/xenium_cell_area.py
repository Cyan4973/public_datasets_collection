#!/usr/bin/env python3
"""Xenium Onboard Analysis 1.0.2 cells.csv.gz -> per-run float64 cell_area stream.

Subcommands:
  check-pages   validate the Wayback license snapshots (download.sh)
  check-file    validate one downloaded cells.csv.gz (download.sh)
  build         decode every file and emit samples + index + stats
  verify        independently re-derive every sample and check the index
  selftest      exercise both decoders on a synthetic cells.csv.gz

Pure standard library. The cell_area column is located by header name in an
exact 9-column XOA 1.0.2 header. Every cell_area token must parse, be finite
and > 0, and be exactly the IEEE-754 binary64 product k * 0.04515625 for a
positive integer mask pixel count k (0.04515625 um^2 = (0.2125 um)^2, the
Xenium pixel area). Anything else, including an off-lattice value that would
indicate a different Onboard Analysis version, is fatal. Cells are kept in
stored order; cell_id must be strictly increasing.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import re
import statistics
import struct
import sys
import zlib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "tenx_xenium_v1_cells_segmented_cell_area_um2_f64"
SERIES_ID = "xenium_cell_area_um2_f64"
EXPECTED_HEADER = [
    "cell_id", "x_centroid", "y_centroid", "transcript_counts",
    "control_probe_counts", "control_codeword_counts", "total_counts",
    "cell_area", "nucleus_area",
]
AREA_COL = EXPECTED_HEADER.index("cell_area")
PIXEL_AREA = 0.04515625  # (0.2125 um)^2, as the binary64 literal
PIXEL_AREA_DEC = Decimal("0.04515625")
LATTICE_TOL = 1e-6
FILL_LIMIT = 0.80
MIN_DISTINCT = 1000
MIN_VALUES = 10_000
LICENSE_RE = re.compile(
    r"This dataset is licensed under the Creative Commons Attribution 4\.0 "
    r"International \(CC BY 4\.0\) ?license"
)
CHUNK = 1 << 22
PACK = struct.Struct("<d").pack


class AreaError(Exception):
    pass


def read_tsv(path: Path) -> list[list[str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        rows.append(line.split("\t"))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def validate_area(tok: str) -> tuple[float, int]:
    """Return (value, pixel_count) for a cell_area token, or raise AreaError."""
    try:
        v = float(tok)
    except ValueError as exc:
        raise AreaError(f"unparseable cell_area {tok!r}") from exc
    if not math.isfinite(v) or v <= 0.0:
        raise AreaError(f"cell_area not finite and > 0: {tok!r}")
    q = v / PIXEL_AREA
    k = round(q)
    if k < 1 or abs(q - k) >= LATTICE_TOL:
        raise AreaError(f"cell_area {tok!r} is off the k*{PIXEL_AREA} lattice (q={q!r}); not XOA 1.0.2?")
    if k * PIXEL_AREA != v:
        raise AreaError(f"cell_area {tok!r} != binary64 product {k}*{PIXEL_AREA} = {k * PIXEL_AREA!r}")
    return v, k


def parse_file(path: Path):
    """Decode a complete cells.csv.gz with gzip + csv; return (raw, ks, stats)."""
    out = bytearray()
    ks: list[int] = []
    cache: dict[str, tuple[bytes, int]] = {}
    repr_mismatch = 0
    last_id = None
    consecutive = True
    with gzip.open(path, "rb") as gz:
        reader = csv.reader(io.TextIOWrapper(gz, encoding="ascii", newline=""))
        header = next(reader)
        if header != EXPECTED_HEADER:
            raise AreaError(f"{path}: unexpected header {header}")
        n = 0
        for row in reader:
            n += 1
            if len(row) != len(EXPECTED_HEADER):
                raise AreaError(f"{path}: row {n} has {len(row)} fields")
            try:
                cid = int(row[0])
            except ValueError as exc:
                raise AreaError(f"{path}: row {n} non-integer cell_id {row[0]!r}") from exc
            if last_id is not None:
                if cid <= last_id:
                    raise AreaError(f"{path}: cell_id not strictly increasing at row {n} ({last_id} -> {cid})")
                if cid != last_id + 1:
                    consecutive = False
            elif cid != 1:
                consecutive = False
            last_id = cid
            tok = row[AREA_COL]
            hit = cache.get(tok)
            if hit is None:
                v, k = validate_area(tok)
                if repr(v) != tok:
                    repr_mismatch += 1  # counted once per distinct token
                hit = (PACK(v), k)
                cache[tok] = hit
            out += hit[0]
            ks.append(hit[1])
    if n == 0:
        raise AreaError(f"{path}: no data rows")
    return bytes(out), ks, {"rows": n, "cell_id_consecutive_from_1": consecutive,
                            "distinct_tokens_not_python_repr": repr_mismatch}


def stats_of(raw: bytes) -> dict:
    vals = [v for (v,) in struct.iter_unpack("<d", raw)]
    n = len(vals)
    counts: dict[float, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    mode_v, mode_c = max(counts.items(), key=lambda kv: kv[1])
    return {
        "value_count": n,
        "min": min(counts),
        "max": max(counts),
        "distinct": len(counts),
        "median": statistics.median(vals),
        "mean": math.fsum(vals) / n,
        "mode_value": mode_v,
        "mode_fraction": mode_c / n,
    }


def width_evidence(raw: bytes) -> dict:
    """Counts showing the stored binary64 is the native form."""
    f32_fail = 0
    not_nearest = 0
    seen: dict[float, tuple[bool, bool]] = {}
    for (v,) in struct.iter_unpack("<d", raw):
        r = seen.get(v)
        if r is None:
            a = struct.unpack("<f", struct.pack("<f", v))[0] != v
            k = round(v / PIXEL_AREA)
            b = float(PIXEL_AREA_DEC * k) != v
            r = (a, b)
            seen[v] = r
        f32_fail += r[0]
        not_nearest += r[1]
    n = len(raw) // 8
    return {
        "f32_roundtrip_fail": f32_fail,
        "f32_roundtrip_fail_fraction": f32_fail / n,
        "product_not_nearest_to_exact_decimal": not_nearest,
        "product_not_nearest_fraction": not_nearest / n,
    }


# ------------------------------------------------------------------ commands

def cmd_check_pages(args) -> int:
    runs = read_tsv(Path(args.runs))
    pages_dir = Path(args.pages_dir)
    for run, slug, *_ in runs:
        page = pages_dir / f"{slug}.html"
        text = page.read_text(encoding="utf-8", errors="replace")
        plain = re.sub(r"\s+", " ", re.sub(r"<!--.*?-->|<[^>]*>", "", text))
        if not LICENSE_RE.search(plain) or "https://creativecommons.org/licenses/by/4.0/" not in text:
            raise SystemExit(f"FATAL: CC BY 4.0 statement not found on {slug}")
        if f"samples/xenium/1.0.2/{run}/" not in text:
            raise SystemExit(f"FATAL: page {slug} does not link run directory {run}")
        if "Onboard Analysis 1.0.2" not in text:
            raise SystemExit(f"FATAL: page {slug} does not state Onboard Analysis 1.0.2")
        print(f"license_ok run={run} page={slug} license=CC-BY-4.0 onboard=1.0.2")
    return 0


def cmd_check_file(args) -> int:
    path = Path(args.file)
    size = path.stat().st_size
    if size != args.size:
        raise SystemExit(f"FATAL: {path} has {size} bytes, expected {args.size}")
    with path.open("rb") as fh:
        if fh.read(3) != b"\x1f\x8b\x08":
            raise SystemExit(f"FATAL: {path} is not a gzip/deflate stream")
    raw, ks, info = parse_file(path)  # full semantic check of every row
    digest = sha256_file(path)
    if args.expected_sha256 not in ("", "-") and digest != args.expected_sha256:
        raise SystemExit(f"FATAL: sha256 mismatch run={args.run} expected={args.expected_sha256} actual={digest}")
    pinned = "pinned" if args.expected_sha256 not in ("", "-") else "UNPINNED"
    print(f"file_ok run={args.run} bytes={size} cells={info['rows']} sha256={digest} ({pinned})")
    return 0


def cmd_build(args) -> int:
    recipe = Path(__file__).resolve().parent
    runs = read_tsv(recipe / "runs.tsv")
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "cells"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*"):
        old.unlink()
    index_rows = []
    per_run = []
    for run, slug, size, etag, sha in runs:
        src = dl / f"{run}_cells.csv.gz"
        if not src.is_file() or src.stat().st_size != int(size):
            raise SystemExit(f"FATAL: missing or wrong-size file for {run}: {src}")
        digest_src = sha256_file(src)
        if sha not in ("", "-") and digest_src != sha:
            raise SystemExit(f"FATAL: source sha256 mismatch for {run}")
        raw, ks, info = parse_file(src)
        st = stats_of(raw)
        if st["value_count"] < MIN_VALUES or st["distinct"] < MIN_DISTINCT or st["min"] == st["max"]:
            raise SystemExit(f"FATAL: {run} degenerate: {st}")
        if st["mode_fraction"] >= FILL_LIMIT:
            raise SystemExit(f"FATAL: {run} mode fraction {st['mode_fraction']:.4f}")
        we = width_evidence(raw)
        sample = out_dir / f"{run}.f64"
        sample.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.relative_to(data_root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "run_id": run,
            "dataset_page": f"https://www.10xgenomics.com/datasets/{slug}",
            "source_url": f"https://cf.10xgenomics.com/samples/xenium/1.0.2/{run}/{run}_cells.csv.gz",
            "source_object_bytes": int(size),
            "source_object_etag": etag,
            "source_sha256": digest_src,
            "sha256": digest,
            "min": st["min"],
            "max": st["max"],
            "median": st["median"],
            "distinct_values": st["distinct"],
            "min_pixel_count": min(ks),
            "max_pixel_count": max(ks),
        }
        index_rows.append(row)
        per_run.append({"run_id": run, **st, **info, **we, "sha256": digest, "source_sha256": digest_src,
                        "min_pixel_count": min(ks), "max_pixel_count": max(ks)})
        print(
            f"sample run={run} cells={st['value_count']} bytes={len(raw)} min={st['min']!r} max={st['max']!r} "
            f"median={st['median']:.4f} distinct={st['distinct']} mode_frac={st['mode_fraction']:.5f} "
            f"f32_fail={we['f32_roundtrip_fail_fraction']:.4f} not_nearest={we['product_not_nearest_fraction']:.4f} "
            f"repr_mismatch_tokens={info['distinct_tokens_not_python_repr']} "
            f"consecutive_ids={info['cell_id_consecutive_from_1']} source_sha256={digest_src}",
            flush=True,
        )
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    agg = hashlib.sha256()
    for r in index_rows:
        agg.update(bytes.fromhex(r["sha256"]))
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
        "per_run": per_run,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(index_rows)} values={total_values} bytes={total_bytes} aggregate={agg.hexdigest()}")
    return 0


def toml_series_counts(manifest: Path) -> tuple[int, int]:
    import tomllib

    m = tomllib.loads(manifest.read_text(encoding="utf-8"))
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return int(s["sample_count"]), int(s["total_size_bytes"])
    raise SystemExit("FATAL: series missing from manifest")


def rederive(path: Path) -> bytes:
    """Independent decode: zlib wbits=47 inflate in blocks, byte-level line
    split, the 8th comma-separated field taken directly, no gzip/csv modules.
    Requires a complete gzip stream with no trailing bytes."""
    d = zlib.decompressobj(47)
    out = bytearray()
    seen: dict[bytes, bytes] = {}
    carry = b""
    header = None
    last_id = 0
    with path.open("rb") as fh:
        while True:
            block = fh.read(CHUNK * 4)
            if not block:
                break
            if d.eof:
                raise SystemExit(f"FATAL: {path}: trailing bytes after gzip stream")
            buf = carry + d.decompress(block)
            lines = buf.split(b"\n")
            carry = lines.pop()
            if header is None:
                header = [h.strip(b'"').decode() for h in lines.pop(0).rstrip(b"\r").split(b",")]
                if header != EXPECTED_HEADER or header[7] != "cell_area":
                    raise SystemExit(f"FATAL: {path}: header {header}")
            for line in lines:
                f = line.split(b",")
                if len(f) != 9:
                    raise SystemExit(f"FATAL: {path}: malformed line {line[:80]!r}")
                cid = int(f[0])
                if cid <= last_id:
                    raise SystemExit(f"FATAL: {path}: cell_id order broken at {cid}")
                last_id = cid
                tok = f[7]
                p = seen.get(tok)
                if p is None:
                    v = float(tok)
                    k = int(v / PIXEL_AREA + 0.5)
                    if not (math.isfinite(v) and v > 0.0) or k * PIXEL_AREA != v:
                        raise SystemExit(f"FATAL: {path}: invalid/off-lattice cell_area {tok!r}")
                    p = PACK(v)
                    seen[tok] = p
                out += p
    if not d.eof or d.unused_data or carry.strip():
        raise SystemExit(f"FATAL: {path}: incomplete gzip stream or unterminated last line")
    return bytes(out)


def cmd_verify(args) -> int:
    recipe = Path(__file__).resolve().parent
    runs = read_tsv(recipe / "runs.tsv")
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "cells"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if [r["run_id"] for r in rows] != [r[0] for r in runs]:
        raise SystemExit("FATAL: index runs differ from pinned run list")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(f"{r[0]}.f64" for r in runs):
        raise SystemExit(f"FATAL: unexpected files in sample dir: {on_disk}")
    total = 0
    sigs = set()
    for row, (run, slug, size, etag, sha) in zip(rows, runs):
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                          ("float_format", "ieee754")):
            if row.get(key) != want:
                raise SystemExit(f"FATAL: {run}: index {key}={row.get(key)!r}")
        raw = (data_root / row["sample_path"]).read_bytes()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 8 * row["value_count"]:
            raise SystemExit(f"FATAL: {run}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL: {run}: sample sha256 mismatch")
        src = dl / f"{run}_cells.csv.gz"
        if src.stat().st_size != int(size):
            raise SystemExit(f"FATAL: {run}: source size")
        src_sha = sha256_file(src)
        if src_sha != row["source_sha256"]:
            raise SystemExit(f"FATAL: {run}: source sha256 differs from index")
        if sha not in ("", "-") and src_sha != sha:
            raise SystemExit(f"FATAL: {run}: source sha256 differs from pinned value")
        if rederive(src) != raw:
            raise SystemExit(f"FATAL: {run}: re-derived cell_area stream differs from sample")
        st = stats_of(raw)
        if st["distinct"] < MIN_DISTINCT or st["max"] == st["min"] or st["value_count"] < MIN_VALUES:
            raise SystemExit(f"FATAL: {run}: degenerate series {st}")
        if st["mode_fraction"] >= FILL_LIMIT:
            raise SystemExit(f"FATAL: {run}: mode fraction {st['mode_fraction']:.4f}")
        if st["min"] <= 0.0:
            raise SystemExit(f"FATAL: {run}: non-positive area {st['min']}")
        for key in ("min", "max", "median"):
            if st[key] != row[key]:
                raise SystemExit(f"FATAL: {run}: index {key} {row[key]!r} != recomputed {st[key]!r}")
        if st["distinct"] != row["distinct_values"]:
            raise SystemExit(f"FATAL: {run}: index distinct differs")
        sig = hashlib.sha256(raw[: 1 << 16]).hexdigest()
        if sig in sigs:
            raise SystemExit(f"FATAL: {run}: duplicate leading content with another run")
        sigs.add(sig)
        total += len(raw)
        print(f"verified run={run} cells={st['value_count']} median={st['median']:.4f} "
              f"min={st['min']!r} max={st['max']!r} distinct={st['distinct']} mode_frac={st['mode_fraction']:.5f}",
              flush=True)
    m_count, m_bytes = toml_series_counts(recipe.parent / "manifest.toml")
    if m_count != len(rows) or m_bytes != total:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {m_count}/{m_bytes} != realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("FATAL: primary output exceeds 1 GB")
    print(f"verify_ok samples={len(rows)} bytes={total}")
    return 0


def cmd_selftest(args) -> int:
    import random
    import tempfile

    rnd = random.Random(11)
    lines = ['"' + '","'.join(EXPECTED_HEADER) + '"']
    expect = bytearray()
    for i in range(1, 30_001):
        k = max(1, int(rnd.lognormvariate(8.0, 0.6)))
        v = k * PIXEL_AREA
        kn = max(1, k // 6)
        lines.append(f"{i},{rnd.uniform(0, 9000)!r},{rnd.uniform(0, 9000)!r},{rnd.randint(0, 900)},0,0,"
                     f"{rnd.randint(0, 900)},{v!r},{kn * PIXEL_AREA!r}")
        expect += PACK(v)
    blob = gzip.compress(("\n".join(lines) + "\n").encode(), compresslevel=6)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "cells.csv.gz"
        p.write_bytes(blob)
        raw, ks, info = parse_file(p)
        if raw != bytes(expect) or info["rows"] != 30_000 or not info["cell_id_consecutive_from_1"]:
            raise SystemExit("selftest: build decoder differs from synthetic truth")
        if rederive(p) != raw:
            raise SystemExit("selftest: build and verify decoders disagree")
        we = width_evidence(raw)
        if we["f32_roundtrip_fail"] == 0 or we["product_not_nearest_to_exact_decimal"] == 0:
            raise SystemExit(f"selftest: unexpected width evidence {we}")
        for bad in ("nan", "-45.15625", "0.0", "inf", "151.4089", "400.85203125", "abc"):
            try:
                validate_area(bad)
            except AreaError:
                continue
            raise SystemExit(f"selftest: {bad!r} was accepted")
        validate_area("400.85203125000004")
        validate_area("151.40890625")
        trunc = Path(td) / "trunc.gz"
        trunc.write_bytes(blob[: len(blob) // 2])
        for fn in (parse_file, rederive):
            try:
                fn(trunc)
            except (AreaError, SystemExit, EOFError, OSError):
                continue
            raise SystemExit(f"selftest: truncated stream accepted by {fn.__name__}")
        badhdr = Path(td) / "badhdr.gz"
        badhdr.write_bytes(gzip.compress(("\n".join([lines[0].replace("cell_area", "cell_areaX")] + lines[1:10]) + "\n").encode()))
        for fn in (parse_file, rederive):
            try:
                fn(badhdr)
            except (AreaError, SystemExit):
                continue
            raise SystemExit(f"selftest: bad header accepted by {fn.__name__}")
    print(f"selftest_ok rows={info['rows']} bytes={len(raw)} f32_fail={we['f32_roundtrip_fail_fraction']:.3f} "
          f"not_nearest={we['product_not_nearest_fraction']:.3f}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-pages")
    a.add_argument("--runs", required=True)
    a.add_argument("--pages-dir", required=True)
    a = sub.add_parser("check-file")
    a.add_argument("--file", required=True)
    a.add_argument("--size", type=int, required=True)
    a.add_argument("--expected-sha256", default="-")
    a.add_argument("--run", required=True)
    for name in ("build", "verify"):
        a = sub.add_parser(name)
        a.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {
        "check-pages": cmd_check_pages,
        "check-file": cmd_check_file,
        "build": cmd_build,
        "verify": cmd_verify,
        "selftest": cmd_selftest,
    }[args.cmd](args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AreaError as exc:
        raise SystemExit(f"FATAL: {exc}")
