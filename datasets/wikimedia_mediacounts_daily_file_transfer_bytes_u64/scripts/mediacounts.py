#!/usr/bin/env python3
"""Wikimedia mediacounts leading-range decoder (pure standard library).

Subcommands
  check-prefix <prefix.bz2>     semantic validation used by download.sh
  build  --data-root D --recipe R
  verify --data-root D --recipe R

Decode rule (identical for every sample, fixed in advance):
  * the input is the pinned leading byte range 0..16777215 (16 MiB) of one
    daily mediacounts.YYYY-MM-DD.v00.tsv.bz2 file;
  * bz2.BZ2Decompressor().decompress(prefix) is called exactly once. It returns
    the decoded text of every complete bz2 block in the prefix; the truncated
    final block yields nothing and the missing stream end is expected (the
    decompressor must report eof == False);
  * the trailing partial line (text after the last b"\\n") is dropped;
  * every remaining line must split on b"\\t" into exactly 25 fields, field 1
    must be a non-empty base_name starting with "/" (optionally double-quoted),
    and field 2 must match [0-9]+ and fit in uint64; anything else is fatal;
  * int(field2) is stored unscaled as little-endian uint64, one value per row,
    in file order, zero rows kept.
"""
from __future__ import annotations

import argparse
import bz2
import hashlib
import json
import re
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

DATASET_ID = "wikimedia_mediacounts_daily_file_transfer_bytes_u64"
SERIES_ID = "mediacounts_file_transfer_bytes_u64"
PREFIX_BYTES = 16 * 1024 * 1024
N_FIELDS = 25
U32_LIMIT = 1 << 32
U64_LIMIT = 1 << 64
MIN_ROWS = 400_000
BASE_URL = "https://dumps.wikimedia.org/other/mediacounts/daily"
DIGITS = re.compile(rb"[0-9]+")


def load_resources(recipe: Path) -> list[dict]:
    rows = []
    lines = (recipe / "scripts" / "resources.tsv").read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    if header != ["date", "total_bytes", "etag", "last_modified", "prefix_sha256"]:
        raise SystemExit(f"unexpected resources.tsv header {header}")
    for ln in lines[1:]:
        if not ln.strip():
            continue
        f = ln.split("\t")
        f += [""] * (5 - len(f))
        rows.append({"date": f[0], "total_bytes": int(f[1]), "etag": f[2],
                     "last_modified": f[3], "prefix_sha256": f[4].strip()})
    return rows


def prefix_name(date: str) -> str:
    return f"mediacounts.{date}.v00.tsv.bz2.prefix_0_{PREFIX_BYTES - 1}"


def source_url(date: str) -> str:
    return f"{BASE_URL}/{date[:4]}/mediacounts.{date}.v00.tsv.bz2"


def sample_rel(date: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/mediacounts_{date}_prefix16MiB_bytes_u64le.bin"


def decode_prefix(data: bytes) -> tuple[list[int], dict]:
    """Primary decode path (one-shot decompress, split-based parse)."""
    if len(data) != PREFIX_BYTES:
        raise ValueError(f"prefix length {len(data)} != {PREFIX_BYTES}")
    if not (data[:3] == b"BZh" and data[3:4] in b"123456789" and data[4:10] == b"\x31\x41\x59\x26\x53\x59"):
        raise ValueError("prefix does not start with a bzip2 stream header and block magic")
    dec = bz2.BZ2Decompressor()
    text = dec.decompress(data)
    if dec.eof:
        raise ValueError("bz2 stream ended inside the 16 MiB prefix (file shorter than expected?)")
    cut = text.rfind(b"\n")
    if cut < 0:
        raise ValueError("no complete line decoded")
    body = text[:cut]
    values: list[int] = []
    zero = big = math_rows = commons_rows = 0
    first_name = last_name = b""
    for lineno, line in enumerate(body.split(b"\n"), 1):
        f = line.split(b"\t")
        if len(f) != N_FIELDS:
            raise ValueError(f"line {lineno}: {len(f)} fields != {N_FIELDS}: {line[:160]!r}")
        name = f[0]
        bare = name[1:] if name.startswith(b'"') else name
        if not bare.startswith(b"/"):
            raise ValueError(f"line {lineno}: base_name does not start with '/': {name[:160]!r}")
        if not DIGITS.fullmatch(f[1]):
            raise ValueError(f"line {lineno}: field 2 is not a decimal integer: {f[1][:60]!r}")
        v = int(f[1])
        if v >= U64_LIMIT:
            raise ValueError(f"line {lineno}: field 2 exceeds uint64: {v}")
        values.append(v)
        if v == 0:
            zero += 1
        elif v >= U32_LIMIT:
            big += 1
        if bare.startswith(b"/math/"):
            math_rows += 1
        elif bare.startswith(b"/wikipedia/commons/"):
            commons_rows += 1
        if lineno == 1:
            first_name = name
        last_name = name
    stats = {
        "decoded_text_bytes": len(text),
        "kept_text_bytes": cut + 1,
        "dropped_partial_line_bytes": len(text) - cut - 1,
        "row_count": len(values),
        "zero_count": zero,
        "count_ge_2_32": big,
        "math_png_rows": math_rows,
        "commons_rows": commons_rows,
        "first_base_name": first_name.decode("utf-8", "replace"),
        "last_base_name": last_name.decode("utf-8", "replace"),
    }
    return values, stats


def cmd_check_prefix(args) -> int:
    data = Path(args.prefix).read_bytes()
    values, stats = decode_prefix(data)
    if stats["row_count"] < MIN_ROWS:
        raise SystemExit(f"only {stats['row_count']} complete rows (< {MIN_ROWS})")
    if len(set(values)) < 1000:
        raise SystemExit("degenerate field-2 values")
    print(f"prefix_semantic_ok rows={stats['row_count']} max={max(values)} "
          f"ge_2_32={stats['count_ge_2_32']} first={stats['first_base_name'][:60]!r}")
    return 0


def paths(args):
    root = Path(args.data_root)
    recipe = Path(args.recipe)
    return root, recipe, root / "downloads" / DATASET_ID, root / "index" / DATASET_ID / "samples.jsonl"


def cmd_build(args) -> int:
    root, recipe, dl, index = paths(args)
    res = load_resources(recipe)
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    index.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    g_vals = g_big = g_zero = 0
    g_max = 0
    for r in res:
        p = dl / prefix_name(r["date"])
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if r["prefix_sha256"] and sha != r["prefix_sha256"]:
            raise SystemExit(f"{p.name}: sha256 {sha} != pinned {r['prefix_sha256']}")
        values, st = decode_prefix(data)
        if st["row_count"] < MIN_ROWS:
            raise SystemExit(f"{r['date']}: only {st['row_count']} rows")
        payload = struct.pack(f"<{len(values)}Q", *values)
        rel = sample_rel(r["date"])
        (root / rel).write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "date": r["date"],
            "source_url": source_url(r["date"]),
            "source_total_bytes": r["total_bytes"],
            "source_etag": r["etag"],
            "source_last_modified": r["last_modified"],
            "prefix_bytes": PREFIX_BYTES,
            "prefix_sha256": sha,
            "min": min(values),
            "max": max(values),
            "distinct_count": len(set(values)),
            "fraction_ge_2_32": st["count_ge_2_32"] / len(values),
            "count_lt_1024": sum(1 for v in values if v < 1024),
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
            **st,
        }
        rows.append(row)
        g_vals += len(values)
        g_big += st["count_ge_2_32"]
        g_zero += st["zero_count"]
        g_max = max(g_max, row["max"])
        print(f"{r['date']} rows={len(values)} min={row['min']} max={row['max']} "
              f"ge_2_32={st['count_ge_2_32']} zeros={st['zero_count']} math={st['math_png_rows']} "
              f"commons={st['commons_rows']} last={st['last_base_name'][:50]!r}", flush=True)
    with index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "sample_count": len(rows),
        "total_values": g_vals,
        "total_size_bytes": 8 * g_vals,
        "count_ge_2_32": g_big,
        "fraction_ge_2_32": g_big / g_vals,
        "zero_count": g_zero,
        "global_max": g_max,
        "global_max_bits": g_max.bit_length(),
    }
    fdir = root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print("summary " + json.dumps(summary, sort_keys=True))
    return 0


def verify_decode(data: bytes) -> list[int]:
    """Independent path: streaming 1 MiB feeds, regex row parse."""
    dec = bz2.BZ2Decompressor()
    parts = []
    for off in range(0, len(data), 1 << 20):
        parts.append(dec.decompress(data[off:off + (1 << 20)]))
    if dec.eof:
        raise SystemExit("verify: stream unexpectedly complete")
    text = b"".join(parts)
    text = text[: text.rfind(b"\n") + 1]
    row_re = re.compile(rb'^("?/[^\t\n]*)\t([0-9]+)((?:\t[^\t\n]*){23})$', re.M)
    vals = [int(m.group(2)) for m in row_re.finditer(text)]
    n_lines = text.count(b"\n")
    if len(vals) != n_lines:
        raise SystemExit(f"verify: {n_lines - len(vals)} lines failed the 25-field row regex")
    return vals, text


def cmd_verify(args) -> int:
    root, recipe, dl, index = paths(args)
    res = load_resources(recipe)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    ms = series[0]
    rows = [json.loads(l) for l in index.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(res):
        raise SystemExit(f"index has {len(rows)} rows, resources.tsv has {len(res)} dates")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*"))
    expected = sorted(Path(sample_rel(r["date"])).name for r in res)
    if on_disk != expected:
        raise SystemExit("sample directory contents differ from the expected file set")
    total_bytes = total_vals = g_big = 0
    g_max = 0
    sizes = []
    for r, row in zip(res, rows):
        if row["date"] != r["date"] or row["sample_path"] != sample_rel(r["date"]):
            raise SystemExit(f"index row order/path mismatch at {r['date']}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8)):
            if row.get(k) != v:
                raise SystemExit(f"{r['date']}: index {k}={row.get(k)!r} != {v!r}")
        data = (dl / prefix_name(r["date"])).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != row["prefix_sha256"] or (r["prefix_sha256"] and sha != r["prefix_sha256"]):
            raise SystemExit(f"{r['date']}: prefix sha256 mismatch")
        vals, text = verify_decode(data)
        # Third check: the system bzip2 decoder must agree byte-for-byte on its
        # (block-flushed, possibly shorter) output.
        proc = subprocess.run(["bzip2", "-dc"], input=data, capture_output=True)
        cli = proc.stdout
        if proc.returncode == 0:
            raise SystemExit(f"{r['date']}: bzip2 CLI unexpectedly accepted a truncated stream")
        common = min(len(cli), len(text))
        if len(cli) < len(text) - 1_000_000 or cli[:common] != text[:common]:
            raise SystemExit(f"{r['date']}: bzip2 CLI output disagrees with python bz2 output")
        payload = (root / row["sample_path"]).read_bytes()
        if len(payload) != 8 * len(vals) or payload != struct.pack(f"<{len(vals)}Q", *vals):
            raise SystemExit(f"{r['date']}: stored sample differs from independent re-derivation")
        stored = struct.unpack(f"<{len(payload) // 8}Q", payload)
        n = len(stored)
        mn, mx = min(stored), max(stored)
        big = sum(1 for v in stored if v >= U32_LIMIT)
        zeros = stored.count(0)
        distinct = len(set(stored))
        lt1k = sum(1 for v in stored if v < 1024)
        checks = {
            "value_count": n, "sample_size_bytes": len(payload), "min": mn, "max": mx,
            "count_ge_2_32": big, "zero_count": zeros, "distinct_count": distinct,
            "count_lt_1024": lt1k,
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                raise SystemExit(f"{r['date']}: index {k}={row.get(k)!r} != recomputed {v!r}")
        if n < MIN_ROWS or mn == mx or distinct < 0.1 * n or zeros > 0.05 * n:
            raise SystemExit(f"{r['date']}: degenerate sample n={n} distinct={distinct} zeros={zeros}")
        # Regime guard: up to 2025-01-01 field 2 counts response body bytes only
        # (bytes/transfer of unchanged /math/ PNGs is identical across quarters)
        # and 3-6% of rows are < 1 KiB. From 2025-04-01 upstream changed the
        # definition (+~1.2 KB per transfer, zeros and the sub-1 KiB tail vanish),
        # so a sample with almost no sub-1 KiB rows belongs to the other regime.
        if lt1k < 0.01 * n:
            raise SystemExit(f"{r['date']}: only {lt1k} of {n} values < 1024: this looks like the post-2025-04-01 "
                             f"upstream field-2 definition (per-response overhead included), not the body-byte regime")
        print(f"verify_ok {r['date']} n={n} max={mx} ge_2_32={big} ({big / n:.2e}) distinct={distinct} zeros={zeros} "
              f"lt_1024={lt1k} ({lt1k / n:.2%})")
        total_bytes += len(payload)
        total_vals += n
        g_big += big
        g_max = max(g_max, mx)
        sizes.append(n)
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total_bytes}")
    if ms.get("numeric_kind") != "uint" or ms.get("bit_width") != 64:
        raise SystemExit("manifest series must be uint 64")
    sizes.sort()
    if sizes[len(sizes) // 2] < 1000 or total_vals < 10_000:
        raise SystemExit("acceptance floor not met")
    print(f"verify_summary samples={len(rows)} values={total_vals} bytes={total_bytes} "
          f"ge_2_32={g_big} fraction_ge_2_32={g_big / total_vals:.3e} global_max={g_max} "
          f"global_max_bits={g_max.bit_length()}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-prefix")
    c.add_argument("prefix")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--recipe", required=True)
    args = ap.parse_args()
    return {"check-prefix": cmd_check_prefix, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
