#!/usr/bin/env python3
"""TfL Santander Cycles journey extracts -> per-file uint32 'Total duration (ms)'.

Subcommands
  check-file  validate one downloaded CSV (size, S3 ETag, header) for download.sh
  build       emit one little-endian uint32 sample per extract file + index
  verify      independently re-derive every sample and check index/manifest

Pure standard library.
"""
import argparse
import array
import csv
import hashlib
import io
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "tfl_santander_cycles_journey_duration_ms_u32"
SERIES_ID = "journey_duration_ms_u32"
EXPECTED_COLUMNS = frozenset([
    "Number", "Start date", "Start station number", "Start station",
    "End date", "End station number", "End station", "Bike number",
    "Bike model", "Total duration", "Total duration (ms)",
])
MS_COL = "Total duration (ms)"
TEXT_COL = "Total duration"
U32_LIMIT = 1 << 32
# A file may lose at most this fraction of rows to blank or >= 2^32 durations,
# and at most this fraction may disagree with the text duration by > 1 s.
MAX_DROP_FRACTION = 0.001
MAX_TEXT_MISMATCH_FRACTION = 0.001
MIN_DISTINCT = 1000
TEXT_RE = re.compile(r"(?:(\d+)d )?(?:(\d+)h )?(?:(\d+)m )?(\d+)s")

csv.field_size_limit(1 << 20)


# ---------------------------------------------------------------- helpers
def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def read_sources(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["part_size"] = int(r["part_size"])
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate filenames in sources.tsv")
    return rows


def s3_etag(path: Path, part_size: int) -> str:
    """S3 ETag: plain MD5 for single-part uploads, MD5-of-part-MD5s-N otherwise."""
    if part_size <= 0:
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        return h.hexdigest()
    digests = []
    with open(path, "rb") as fh:
        while True:
            part = fh.read(part_size)
            if not part:
                break
            digests.append(hashlib.md5(part).digest())
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def text_seconds(text: str):
    m = TEXT_RE.fullmatch(text.strip())
    if not m:
        return None
    d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def open_csv(path: Path):
    # Only numeric columns are used; station names are decoded leniently.
    fh = open(path, newline="", encoding="utf-8-sig", errors="replace")
    return fh, csv.reader(fh)


def check_header(header: list[str], name: str) -> tuple[int, int]:
    cols = [c.strip() for c in header]
    if len(cols) != 11 or frozenset(cols) != EXPECTED_COLUMNS or len(set(cols)) != 11:
        raise SystemExit(f"{name}: unexpected header {cols!r}")
    return cols.index(MS_COL), cols.index(TEXT_COL)


def extract(path: Path, name: str):
    """Return (array('I') of durations in file row order, stats dict)."""
    fh, reader = open_csv(path)
    try:
        header = next(reader)
        i_ms, i_txt = check_header(header, name)
        out = array.array("I")
        st = {"rows": 0, "blank_lines": 0, "dropped_blank_ms": 0,
              "dropped_ge_2pow32": 0, "max_dropped_ms": 0, "text_mismatch": 0,
              "text_unparsed": 0, "zero_values": 0,
              "header_order": [c.strip() for c in header]}
        for lineno, row in enumerate(reader, start=2):
            if not row:
                st["blank_lines"] += 1
                continue
            st["rows"] += 1
            if len(row) != 11:
                raise SystemExit(f"{name}:{lineno}: {len(row)} fields, expected 11")
            field = row[i_ms].strip()
            if field == "":
                st["dropped_blank_ms"] += 1
                continue
            if not field.isdigit():
                raise SystemExit(f"{name}:{lineno}: non-integer duration {field!r}")
            v = int(field)
            if v >= U32_LIMIT:
                st["dropped_ge_2pow32"] += 1
                st["max_dropped_ms"] = max(st["max_dropped_ms"], v)
                continue
            if v == 0:
                st["zero_values"] += 1
            t = text_seconds(row[i_txt])
            if t is None:
                st["text_unparsed"] += 1
                st["text_mismatch"] += 1
            elif abs(t - v / 1000.0) > 1.0:
                st["text_mismatch"] += 1
            out.append(v)
    finally:
        fh.close()
    rows = st["rows"]
    if rows == 0:
        raise SystemExit(f"{name}: no data rows")
    dropped = st["dropped_blank_ms"] + st["dropped_ge_2pow32"]
    if dropped > MAX_DROP_FRACTION * rows:
        raise SystemExit(f"{name}: too many dropped rows {dropped}/{rows}")
    if st["text_mismatch"] > MAX_TEXT_MISMATCH_FRACTION * rows:
        raise SystemExit(f"{name}: text/ms disagreement {st['text_mismatch']}/{rows}")
    st["kept"] = len(out)
    return out, st


def to_le_bytes(a: array.array) -> bytes:
    if a.itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    if sys.byteorder != "little":
        a = array.array("I", a)
        a.byteswap()
    return a.tobytes()


def check_nondegenerate(a: array.array, name: str) -> dict:
    lo, hi = min(a), max(a)
    distinct = len(set(a))
    if lo == hi or distinct < MIN_DISTINCT:
        raise SystemExit(f"{name}: degenerate sample (min={lo} max={hi} distinct={distinct})")
    if len(a) < 1000:
        raise SystemExit(f"{name}: below 1000 values ({len(a)})")
    return {"min": lo, "max": hi, "distinct": distinct}


def rederive_independent(path: Path, name: str) -> array.array:
    """Verify-side re-derivation via csv.DictReader (by column name), applying
    the same missing-value policy as extract(): blank rows skipped, blank or
    >= 2^32 durations dropped, anything else non-integer is fatal."""
    out = array.array("I")
    kept = dropped = rows = 0
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        reader = csv.DictReader(fh)
        if frozenset(c.strip() for c in reader.fieldnames or []) != EXPECTED_COLUMNS:
            raise SystemExit(f"{name}: verify header mismatch")
        key = next(c for c in reader.fieldnames if c.strip() == MS_COL)
        for rec in reader:
            if None in rec or any(v is None for v in rec.values()):
                raise SystemExit(f"{name}: verify ragged row {reader.line_num}")
            rows += 1
            text = rec[key].strip()
            if not text:
                dropped += 1
                continue
            value = int(text, 10)
            if value < 0:
                raise SystemExit(f"{name}: negative duration")
            if value >= U32_LIMIT:
                dropped += 1
                continue
            out.append(value)
            kept += 1
    if rows == 0 or dropped > MAX_DROP_FRACTION * rows:
        raise SystemExit(f"{name}: verify drop policy violated {dropped}/{rows}")
    return out


# ---------------------------------------------------------------- check-file
def cmd_check_file(args) -> int:
    path = Path(args.path)
    size = path.stat().st_size
    if size != args.size:
        raise SystemExit(f"size mismatch {path.name}: {size} != {args.size}")
    etag = s3_etag(path, args.part_size)
    if etag != args.etag:
        raise SystemExit(f"ETag mismatch {path.name}: {etag} != {args.etag}")
    with open(path, "rb") as fh:
        first = fh.readline(8192).decode("utf-8-sig", errors="replace")
    header = next(csv.reader(io.StringIO(first)))
    check_header(header, path.name)
    print(sha256_file(path))
    return 0


# ---------------------------------------------------------------- build
def cmd_build(args) -> int:
    repo = Path(args.repo_root)
    root = data_root(repo, args.data_dir)
    sources = read_sources(Path(args.sources))
    dl = root / "downloads" / DATASET_ID / "csv"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()

    index_rows, stats = [], []
    totals = {"files": 0, "rows": 0, "kept": 0, "dropped_blank_ms": 0,
              "dropped_ge_2pow32": 0, "text_mismatch": 0, "bytes": 0}
    for src in sources:
        path = dl / src["filename"]
        if not path.is_file() or path.stat().st_size != src["size_bytes"]:
            raise SystemExit(f"missing or truncated download: {path}")
        values, st = extract(path, src["filename"])
        nd = check_nondegenerate(values, src["filename"])
        data = to_le_bytes(values)
        stem = src["filename"][:-4]
        out = sdir / f"{stem}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(data)
        tmp.replace(out)
        rel = out.relative_to(root).as_posix()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data),
            "value_count": len(values), "min": nd["min"], "max": nd["max"],
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_key": src["key"], "source_etag": src["etag"],
            "period_start": src["period_start"], "period_end": src["period_end"],
        })
        st.update({"filename": src["filename"], **nd})
        stats.append(st)
        totals["files"] += 1
        totals["bytes"] += len(data)
        for k in ("rows", "kept", "dropped_blank_ms", "dropped_ge_2pow32", "text_mismatch"):
            totals[k] += st[k]
        print(f"built {stem} values={len(values)} rows={st['rows']} "
              f"dropped_blank={st['dropped_blank_ms']} dropped_ge_2^32={st['dropped_ge_2pow32']} "
              f"text_mismatch={st['text_mismatch']} min={nd['min']} max={nd['max']}", flush=True)

    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(fdir / "ingest_stats.json", "w", encoding="utf-8") as fh:
        json.dump({"totals": totals, "files": stats}, fh, indent=1, sort_keys=True)
    print("totals " + json.dumps(totals, sort_keys=True))
    return 0


# ---------------------------------------------------------------- verify
def cmd_verify(args) -> int:
    repo = Path(args.repo_root)
    root = data_root(repo, args.data_dir)
    recipe = Path(args.recipe_dir)
    sources = read_sources(Path(args.sources))
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    ser = series[0]
    for key, want in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little")):
        if ser.get(key) != want:
            raise SystemExit(f"manifest series {key}={ser.get(key)!r}, expected {want!r}")

    dl = root / "downloads" / DATASET_ID / "csv"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in index")
    expected_paths = set()
    total_bytes = total_values = 0
    digests = set()
    for src in sources:
        stem = src["filename"][:-4]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"
        expected_paths.add(rel)
        r = by_path.get(rel)
        if r is None:
            raise SystemExit(f"index missing {rel}")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID),
                          ("numeric_kind", "uint"), ("bit_width", 32),
                          ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(key) != want:
                raise SystemExit(f"{rel}: index {key}={r.get(key)!r}")
        path = root / rel
        data = path.read_bytes()
        if len(data) != r["sample_size_bytes"] or len(data) != 4 * r["value_count"]:
            raise SystemExit(f"{rel}: size disagrees with index")
        # Independent re-derivation from the source CSV.
        values = rederive_independent(dl / src["filename"], src["filename"])
        if to_le_bytes(values) != data:
            raise SystemExit(f"{rel}: bytes differ from re-derived source durations")
        stored = array.array("I")
        stored.frombytes(data)
        if sys.byteorder != "little":
            stored.byteswap()
        nd = check_nondegenerate(stored, rel)
        if nd["min"] != r["min"] or nd["max"] != r["max"]:
            raise SystemExit(f"{rel}: min/max disagree with index")
        digest = hashlib.sha256(data).hexdigest()
        if digest != r["sha256"]:
            raise SystemExit(f"{rel}: sha256 disagrees with index")
        if digest in digests:
            raise SystemExit(f"{rel}: duplicate sample content")
        digests.add(digest)
        total_bytes += len(data)
        total_values += len(stored)
        print(f"ok {stem} values={len(stored)} min={nd['min']} max={nd['max']} distinct={nd['distinct']}", flush=True)

    if set(by_path) != expected_paths:
        raise SystemExit(f"index has unexpected rows: {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {p.relative_to(root).as_posix() for p in sdir.iterdir()}
    if on_disk != expected_paths:
        raise SystemExit(f"sample directory has unexpected files: {sorted(on_disk ^ expected_paths)[:5]}")
    if ser.get("sample_count") != len(sources) or ser.get("total_size_bytes") != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/"
                         f"{ser.get('total_size_bytes')} != realized {len(sources)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    print(f"verify totals samples={len(sources)} values={total_values} bytes={total_bytes}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-file")
    c.add_argument("--path", required=True)
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--etag", required=True)
    c.add_argument("--part-size", type=int, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    return {"check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
