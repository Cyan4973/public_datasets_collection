#!/usr/bin/env python3
"""Xenium transcripts.csv.gz prefix -> per-run float32 qv stream.

Subcommands:
  check-pages   validate the Wayback license snapshots (download.sh)
  check-prefix  validate one downloaded gzip prefix (download.sh)
  build         decode every prefix and emit samples + index + stats
  verify        independently re-derive every sample and check the index
  selftest      exercise the decoder on a synthetic gzip prefix

Pure standard library. The qv column is located by header name. Every qv
string must be the shortest round-trip decimal of a binary32 value, finite,
and inside [0, 40]; anything else is fatal (no silent drops). The trailing
partial line of a truncated gzip stream is discarded.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "tenx_xenium_v1_transcript_qv_f32"
SERIES_ID = "xenium_transcript_qv_f32"
PREFIX_BYTES = 150_000_000
EXPECTED_HEADER = [
    "transcript_id", "cell_id", "overlaps_nucleus", "feature_name",
    "x_location", "y_location", "z_location", "qv",
]
QV_CAP = 40.0
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
MIN_VALUES = 1_000_000
LICENSE_RE = re.compile(
    r"This dataset is licensed under the Creative Commons Attribution 4\.0 "
    r"International \(CC BY 4\.0\) ?license"
)
CHUNK = 1 << 22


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


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def significant_digits(s: str) -> int:
    mant = s.lower().split("e")[0].lstrip("+-").replace(".", "").lstrip("0").rstrip("0")
    return max(1, len(mant))


def shortest_f32_digits(r: float) -> int:
    for k in range(1, 10):
        if f32(float("%.*g" % (k, r))) == r:
            return k
    return 9


class QvError(Exception):
    pass


def validate_qv_string(s: str) -> bytes:
    """Return the packed '<f' bytes of a qv token, or raise QvError."""
    try:
        v = float(s)
    except ValueError as exc:
        raise QvError(f"unparseable qv {s!r}") from exc
    if not math.isfinite(v):
        raise QvError(f"non-finite qv {s!r}")
    if v < 0.0 or v > QV_CAP:
        raise QvError(f"qv out of [0, {QV_CAP}]: {s!r}")
    packed = struct.pack("<f", v)
    r = struct.unpack("<f", packed)[0]
    if significant_digits(s) != shortest_f32_digits(r):
        raise QvError(f"qv {s!r} is not the shortest binary32 decimal of {r!r}")
    return packed


def iter_prefix_lines(path: Path, limit_bytes: int | None = None):
    """Yield complete decoded text lines (bytes, no newline) of a gzip prefix.

    The final partial line (after the last newline) is dropped. Returns the
    number of discarded tail bytes via StopIteration value.
    """
    d = zlib.decompressobj(31)
    pending = b""
    read = 0
    with path.open("rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            read += len(block)
            data = pending + d.decompress(block)
            cut = data.rfind(b"\n")
            if cut < 0:
                pending = data
            else:
                yield from data[:cut].split(b"\n")
                pending = data[cut + 1:]
            if limit_bytes is not None and read >= limit_bytes:
                break
            if d.eof:
                raise QvError(f"{path}: gzip stream ended inside the prefix (expected a truncated stream)")
    return len(pending)


def parse_prefix(path: Path):
    """Decode one prefix with csv.reader; return (packed_list, stats)."""
    gen = iter_prefix_lines(path)
    lines = (b.decode("ascii") for b in gen)
    reader = csv.reader(lines)
    header = next(reader)
    if header != EXPECTED_HEADER:
        raise QvError(f"{path}: unexpected header {header}")
    qi = header.index("qv")
    ncol = len(header)
    cache: dict[str, bytes] = {}
    out: list[bytes] = []
    append = out.append
    rows = 0
    for row in reader:
        if len(row) != ncol:
            raise QvError(f"{path}: row {rows + 1} has {len(row)} fields")
        s = row[qi]
        p = cache.get(s)
        if p is None:
            p = validate_qv_string(s)
            cache[s] = p
        append(p)
        rows += 1
    return out, rows


def stats_of(raw: bytes) -> dict:
    n = len(raw) // 4
    counts: dict[float, int] = {}
    for (v,) in struct.iter_unpack("<f", raw):
        counts[v] = counts.get(v, 0) + 1
    vmin = min(counts)
    vmax = max(counts)
    mode_v, mode_c = max(counts.items(), key=lambda kv: kv[1])
    return {
        "value_count": n,
        "min": vmin,
        "max": vmax,
        "distinct": len(counts),
        "frac_at_40": counts.get(QV_CAP, 0) / n if n else 0.0,
        "mode_value": mode_v,
        "mode_fraction": mode_c / n if n else 0.0,
        "mean": sum(v * c for v, c in counts.items()) / n if n else 0.0,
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


def cmd_check_prefix(args) -> int:
    path = Path(args.prefix)
    size = path.stat().st_size
    if size != args.prefix_bytes:
        raise SystemExit(f"FATAL: {path} has {size} bytes, expected {args.prefix_bytes}")
    with path.open("rb") as fh:
        magic = fh.read(3)
    if magic != b"\x1f\x8b\x08":
        raise SystemExit(f"FATAL: {path} is not a gzip/deflate stream")
    # Semantic check on the leading ~8 MB: header and qv tokens.
    gen = iter_prefix_lines(path, limit_bytes=8 << 20)
    lines = list(gen)
    reader = csv.reader(b.decode("ascii") for b in lines)
    header = next(reader)
    if header != EXPECTED_HEADER:
        raise SystemExit(f"FATAL: {path}: unexpected header {header}")
    qi = header.index("qv")
    n = 0
    for row in reader:
        if len(row) != len(header):
            raise SystemExit(f"FATAL: {path}: malformed row {n + 1}")
        validate_qv_string(row[qi])
        n += 1
    if n < 10_000:
        raise SystemExit(f"FATAL: {path}: only {n} rows in the leading 8 MB")
    digest = sha256_file(path)
    if args.expected_sha256 not in ("", "-") and digest != args.expected_sha256:
        raise SystemExit(f"FATAL: prefix sha256 mismatch run={args.run} expected={args.expected_sha256} actual={digest}")
    pinned = "pinned" if args.expected_sha256 not in ("", "-") else "UNPINNED"
    print(f"prefix_ok run={args.run} bytes={size} leading_rows_checked={n} sha256={digest} ({pinned})")
    return 0


def cmd_build(args) -> int:
    recipe = Path(__file__).resolve().parent
    runs = read_tsv(recipe / "runs.tsv")
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "prefixes"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f32"):
        old.unlink()
    index_rows = []
    per_run = []
    for run, slug, full, etag, psha in runs:
        prefix = dl / f"{run}_transcripts.csv.gz.prefix"
        if not prefix.is_file() or prefix.stat().st_size != PREFIX_BYTES:
            raise SystemExit(f"FATAL: missing or wrong-size prefix for {run}: {prefix}")
        prefix_sha = sha256_file(prefix)
        if psha not in ("", "-") and prefix_sha != psha:
            raise SystemExit(f"FATAL: prefix sha256 mismatch for {run}")
        packed, rows = parse_prefix(prefix)
        raw = b"".join(packed)
        del packed
        st = stats_of(raw)
        if st["frac_at_40"] >= FILL_LIMIT:
            raise SystemExit(f"FATAL: {run} has {st['frac_at_40']:.4f} of values at 40.0 (>= {FILL_LIMIT})")
        if st["distinct"] < MIN_DISTINCT or st["value_count"] < MIN_VALUES:
            raise SystemExit(f"FATAL: {run} degenerate: {st}")
        sample = out_dir / f"{run}.f32"
        sample.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        rel = sample.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "run_id": run,
            "dataset_page": f"https://www.10xgenomics.com/datasets/{slug}",
            "source_url": f"https://cf.10xgenomics.com/samples/xenium/1.0.2/{run}/{run}_transcripts.csv.gz",
            "source_object_bytes": int(full),
            "source_object_etag": etag,
            "source_prefix_bytes": PREFIX_BYTES,
            "source_prefix_sha256": prefix_sha,
            "sha256": digest,
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct"],
            "frac_at_40": round(st["frac_at_40"], 6),
        }
        index_rows.append(row)
        per_run.append({"run_id": run, **st, "rows": rows, "sha256": digest, "prefix_sha256": prefix_sha})
        print(
            f"sample run={run} values={st['value_count']} bytes={len(raw)} frac40={st['frac_at_40']:.4f} "
            f"min={st['min']:.6g} max={st['max']:.6g} distinct={st['distinct']} prefix_sha256={prefix_sha}",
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


def rederive(prefix: Path) -> bytes:
    """Independent decode: wbits=47 (auto header) inflate in 16 MiB blocks,
    header split on bytes, qv taken as the field after the last comma (the
    header check pins qv as the last column), no csv module."""
    d = zlib.decompressobj(47)  # auto-detect gzip/zlib header
    out = bytearray()
    pack = struct.Struct("<f").pack
    seen: dict[bytes, bytes] = {}
    carry = b""
    header = None
    with prefix.open("rb") as fh:
        while True:
            block = fh.read(CHUNK * 4)
            if not block:
                break
            buf = carry + d.decompress(block)
            lines = buf.split(b"\n")
            carry = lines.pop()  # incomplete (or empty) tail
            if header is None:
                header = [h.strip(b'"').decode() for h in lines.pop(0).split(b",")]
                if header != EXPECTED_HEADER or header[-1] != "qv":
                    raise SystemExit(f"FATAL: {prefix}: header {header}")
            ncomma = len(header) - 1
            for line in lines:
                tok = line[line.rfind(b",") + 1:]
                p = seen.get(tok)
                if p is None:
                    if line.count(b",") != ncomma:
                        raise SystemExit(f"FATAL: {prefix}: malformed line {line[:80]!r}")
                    v = float(tok)
                    if not (math.isfinite(v) and 0.0 <= v <= QV_CAP):
                        raise SystemExit(f"FATAL: {prefix}: invalid qv {tok!r}")
                    p = pack(v)
                    seen[tok] = p
                out += p
    if d.eof:
        raise SystemExit(f"FATAL: {prefix}: complete gzip stream (expected truncated prefix)")
    return bytes(out)


def cmd_verify(args) -> int:
    recipe = Path(__file__).resolve().parent
    runs = read_tsv(recipe / "runs.tsv")
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "prefixes"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if [r["run_id"] for r in rows] != [r[0] for r in runs]:
        raise SystemExit("FATAL: index runs differ from pinned run list")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(f"{r[0]}.f32" for r in runs):
        raise SystemExit(f"FATAL: unexpected files in sample dir: {on_disk}")
    total = 0
    sigs = set()
    for row, (run, slug, full, etag, psha) in zip(rows, runs):
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                          ("float_format", "ieee754")):
            if row.get(key) != want:
                raise SystemExit(f"FATAL: {run}: index {key}={row.get(key)!r}")
        sample = data_root / row["sample_path"]
        raw = sample.read_bytes()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 4 * row["value_count"]:
            raise SystemExit(f"FATAL: {run}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL: {run}: sample sha256 mismatch")
        prefix = dl / f"{run}_transcripts.csv.gz.prefix"
        if prefix.stat().st_size != PREFIX_BYTES:
            raise SystemExit(f"FATAL: {run}: prefix size")
        if sha256_file(prefix) != row["source_prefix_sha256"]:
            raise SystemExit(f"FATAL: {run}: prefix sha256 differs from index")
        if psha not in ("", "-") and row["source_prefix_sha256"] != psha:
            raise SystemExit(f"FATAL: {run}: prefix sha256 differs from pinned value")
        again = rederive(prefix)
        if again != raw:
            raise SystemExit(f"FATAL: {run}: re-derived qv stream differs from sample")
        st = stats_of(raw)
        if st["distinct"] < MIN_DISTINCT or st["max"] == st["min"]:
            raise SystemExit(f"FATAL: {run}: degenerate series")
        if st["frac_at_40"] >= FILL_LIMIT:
            raise SystemExit(f"FATAL: {run}: frac at 40.0 = {st['frac_at_40']:.4f}")
        if st["min"] < 0.0 or st["max"] > QV_CAP:
            raise SystemExit(f"FATAL: {run}: range [{st['min']}, {st['max']}]")
        if st["value_count"] < MIN_VALUES:
            raise SystemExit(f"FATAL: {run}: only {st['value_count']} values")
        if st["min"] != row["min"] or st["max"] != row["max"] or st["distinct"] != row["distinct_values"]:
            raise SystemExit(f"FATAL: {run}: index stats differ from recomputed stats")
        sig = hashlib.sha256(raw[: 1 << 20]).hexdigest()
        if sig in sigs:
            raise SystemExit(f"FATAL: {run}: duplicate leading content with another run")
        sigs.add(sig)
        total += len(raw)
        print(f"verified run={run} values={st['value_count']} frac40={st['frac_at_40']:.4f} "
              f"min={st['min']:.6g} distinct={st['distinct']} mean={st['mean']:.4f}", flush=True)
    m_count, m_bytes = toml_series_counts(recipe.parent / "manifest.toml")
    if m_count != len(rows) or m_bytes != total:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {m_count}/{m_bytes} != realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("FATAL: primary output exceeds 1 GB")
    print(f"verify_ok samples={len(rows)} bytes={total}")
    return 0


def cmd_selftest(args) -> int:
    import gzip
    import random
    import tempfile

    rnd = random.Random(7)
    lines = ['"' + '","'.join(EXPECTED_HEADER) + '"']
    expect = bytearray()
    for i in range(50_000):
        if rnd.random() < 0.6:
            v = 40.0
        else:
            v = f32(rnd.uniform(5.0, 39.99))
        s = repr(v) if v == 40.0 else "%.*g" % (shortest_f32_digits(v), v)
        if "." not in s and "e" not in s:
            s += ".0"
        lines.append(f'{281474976710656 + i},{rnd.randint(-1, 9999)},{rnd.randint(0, 1)},"GENE{i % 37}",'
                     f"{rnd.uniform(0, 9000):.3f},{rnd.uniform(0, 9000):.3f},{rnd.uniform(5, 25):.4f},{s}")
        expect += struct.pack("<f", v)
    blob = gzip.compress(("\n".join(lines) + "\n").encode(), compresslevel=6)
    cut = len(blob) * 2 // 3
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.prefix"
        p.write_bytes(blob[:cut])
        packed, rows = parse_prefix(p)
        got = b"".join(packed)
        again = rederive(p)
        if got != again:
            raise SystemExit("selftest: build and verify decoders disagree")
        if got != bytes(expect[: len(got)]):
            raise SystemExit("selftest: decoded values differ from synthetic truth")
        if not (10_000 < rows < 50_000):
            raise SystemExit(f"selftest: unexpected row count {rows}")
        for bad in ("nan", "-1.0", "40.5", "inf", "10.76599503", "abc"):
            try:
                validate_qv_string(bad)
            except QvError:
                continue
            raise SystemExit(f"selftest: {bad!r} was accepted")
        full = Path(td) / "full.gz"
        full.write_bytes(blob)
        try:
            parse_prefix(full)
        except QvError:
            pass
        else:
            raise SystemExit("selftest: complete stream not rejected")
    print(f"selftest_ok rows={rows} bytes={len(got)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-pages")
    a.add_argument("--runs", required=True)
    a.add_argument("--pages-dir", required=True)
    a = sub.add_parser("check-prefix")
    a.add_argument("--prefix", required=True)
    a.add_argument("--prefix-bytes", type=int, required=True)
    a.add_argument("--expected-sha256", default="-")
    a.add_argument("--run", required=True)
    for name in ("build", "verify"):
        a = sub.add_parser(name)
        a.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {
        "check-pages": cmd_check_pages,
        "check-prefix": cmd_check_prefix,
        "build": cmd_build,
        "verify": cmd_verify,
        "selftest": cmd_selftest,
    }[args.cmd](args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except QvError as exc:
        raise SystemExit(f"FATAL: {exc}")
