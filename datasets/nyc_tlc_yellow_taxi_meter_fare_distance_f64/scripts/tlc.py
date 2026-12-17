#!/usr/bin/env python3
"""NYC TLC yellow taxi fare_amount / trip_distance extractor (pure stdlib).

Subcommands
  pin <tail_file> <header_file> <month>
        print one resources.tsv row from a footer tail fetched by discover.sh
  plan <resources.tsv> <download_dir> <month>
        print "name<TAB>start<TAB>end<TAB>length" for every fare_amount and
        trip_distance column chunk of that month (from the pinned footer)
  check-month <resources.tsv> <download_dir> <month>
        decode both columns of one month and validate them against the footer
  build <resources.tsv> <data_root> <dataset_id>
        write one little-endian float64 sample per month per series + index
  verify <resources.tsv> <data_root> <dataset_id> <manifest.toml>
        re-decode every sample from the downloaded chunks and check the output

Every column value is emitted bit-exactly as the stored Parquet DOUBLE (PLAIN
little-endian bytes, never re-encoded). Nulls (definition level 0) are skipped
and counted; there is no other filtering.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tlcpq  # noqa: E402

COLUMNS = ("fare_amount", "trip_distance")
SERIES = {"fare_amount": "fare_amount_usd_f64", "trip_distance": "trip_distance_mi_f64"}
URL_FMT = "https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_{month}.parquet"
TSV_FIELDS = ("month", "size", "etag", "footer_len", "footer_sha256", "num_rows",
              "num_row_groups", "fare_chunk_bytes", "distance_chunk_bytes")


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def load_resources(path):
    rows = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(TSV_FIELDS):
                die(f"{path}: malformed row {line!r}")
            r = dict(zip(TSV_FIELDS, parts))
            for k in ("size", "footer_len", "num_rows", "num_row_groups", "fare_chunk_bytes", "distance_chunk_bytes"):
                r[k] = int(r[k])
            rows[r["month"]] = r
    if not rows:
        die(f"{path}: no resources")
    return rows


def parse_footer_bytes(tail):
    meta, flen = tlcpq.read_footer(tail)
    leaves = tlcpq.schema_leaves(meta)
    rgs = tlcpq.row_groups(meta)
    return meta, flen, leaves, rgs


def check_schema(month, meta, leaves, rgs):
    for c in COLUMNS:
        lf = leaves.get(c)
        if lf is None:
            raise tlcpq.ParquetError(f"{month}: column {c} missing from schema")
        if lf["type"] != 5:
            raise tlcpq.ParquetError(f"{month}: {c} physical type {lf['type']} is not DOUBLE (5)")
        if lf["max_rep"] != 0 or lf["max_def"] > 1:
            raise tlcpq.ParquetError(f"{month}: {c} is not a flat REQUIRED/OPTIONAL column")
        for i, rg in enumerate(rgs):
            cc = rg["columns"].get(c)
            if cc is None:
                raise tlcpq.ParquetError(f"{month}: row group {i} lacks {c}")
            if cc["type"] != 5 or cc["codec"] not in tlcpq.CODEC_NAMES:
                raise tlcpq.ParquetError(f"{month}: rg{i} {c} type/codec {cc['type']}/{cc['codec']} unsupported")
            if cc["num_values"] != rg["num_rows"]:
                raise tlcpq.ParquetError(f"{month}: rg{i} {c} num_values {cc['num_values']} != rows {rg['num_rows']}")
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        raise tlcpq.ParquetError(f"{month}: row-group rows do not sum to file num_rows")


def load_month_footer(res, download_dir, month):
    r = res[month]
    path = os.path.join(download_dir, month, "footer.bin")
    with open(path, "rb") as fh:
        tail = fh.read()
    if len(tail) != r["footer_len"] + 8:
        die(f"{month}: footer.bin holds {len(tail)} bytes, pinned {r['footer_len'] + 8}")
    if hashlib.sha256(tail).hexdigest() != r["footer_sha256"]:
        die(f"{month}: footer.bin sha256 differs from the pinned value")
    meta, flen, leaves, rgs = parse_footer_bytes(tail)
    check_schema(month, meta, leaves, rgs)
    if meta[3] != r["num_rows"] or len(rgs) != r["num_row_groups"]:
        die(f"{month}: footer rows/row groups {meta[3]}/{len(rgs)} != pinned {r['num_rows']}/{r['num_row_groups']}")
    for c, key in (("fare_amount", "fare_chunk_bytes"), ("trip_distance", "distance_chunk_bytes")):
        tot = sum(rg["columns"][c]["compressed"] for rg in rgs)
        if tot != r[key]:
            die(f"{month}: {c} chunk bytes {tot} != pinned {r[key]}")
    return meta, leaves, rgs


def chunk_plan(rgs, size, footer_len):
    out = []
    data_end = size - footer_len - 8
    for i, rg in enumerate(rgs):
        for c in COLUMNS:
            cc = rg["columns"][c]
            start, ln = cc["chunk_start"], cc["compressed"]
            if start < 4 or start + ln > data_end:
                raise tlcpq.ParquetError(f"rg{i} {c} chunk [{start},{start + ln}) outside the data region")
            out.append((f"{c}.rg{i}.bin", start, start + ln - 1, ln, i, c))
    return out


def stat_double(st, fid):
    v = st.get(fid)
    if isinstance(v, bytes) and len(v) == 8:
        return struct.unpack("<d", v)[0]
    return None


def decode_month(res, download_dir, month, pagestats=None):
    """Return {column: (values_bytes, null_count, rg_info)} for one month, validated."""
    r = res[month]
    meta, leaves, rgs = load_month_footer(res, download_dir, month)
    plan = chunk_plan(rgs, r["size"], r["footer_len"])
    parts = {c: [] for c in COLUMNS}
    nulls = {c: 0 for c in COLUMNS}
    stat_checks = {c: 0 for c in COLUMNS}
    for name, _s, _e, ln, i, c in plan:
        with open(os.path.join(download_dir, month, name), "rb") as fh:
            buf = fh.read()
        if len(buf) != ln:
            die(f"{month}: {name} holds {len(buf)} bytes, expected {ln}")
        cc = rgs[i]["columns"][c]
        _reps, defs, vals = tlcpq.read_column_chunk(buf, cc, leaves[c], pagestats)
        n_rows = rgs[i]["num_rows"]
        if len(defs) != n_rows:
            die(f"{month}: rg{i} {c} decoded {len(defs)} level slots for {n_rows} rows")
        present = defs.count(leaves[c]["max_def"]) if leaves[c]["max_def"] else n_rows
        if len(vals) != present * 8:
            die(f"{month}: rg{i} {c} value bytes {len(vals)} != 8 x {present}")
        nnull = n_rows - present
        st = cc["statistics"] or {}
        if 3 in st:
            if st[3] != nnull:
                die(f"{month}: rg{i} {c} decoded {nnull} nulls, footer null_count {st[3]}")
            stat_checks[c] += 1
        mn, mx = stat_double(st, 6), stat_double(st, 5)
        if present and (mn is not None or mx is not None):
            a = array("d")
            a.frombytes(vals)
            if sys.byteorder != "little":
                a.byteswap()
            if mn is not None and min(a) != mn:
                die(f"{month}: rg{i} {c} decoded min {min(a)!r} != footer min {mn!r}")
            if mx is not None and max(a) != mx:
                die(f"{month}: rg{i} {c} decoded max {max(a)!r} != footer max {mx!r}")
            stat_checks[c] += 1
        parts[c].append(vals)
        nulls[c] += nnull
    out = {}
    for c in COLUMNS:
        vals = b"".join(parts[c])
        a = array("d")
        a.frombytes(vals)
        if sys.byteorder != "little":
            a.byteswap()
        bad = sum(1 for v in a if not math.isfinite(v))
        if bad:
            die(f"{month}: {c} holds {bad} non-finite values (policy: fatal)")
        out[c] = (vals, nulls[c], stat_checks[c])
    return out


def as_doubles(vals):
    a = array("d")
    a.frombytes(vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def lattice_share(a):
    """Share of values v with v*100 within 1e-6 of an integer (cents / hundredths of a mile)."""
    hits = 0
    for v in a:
        x = v * 100.0
        if abs(x - round(x)) <= 1e-6 * max(1.0, abs(x)):
            hits += 1
    return hits / len(a)


def sample_stats(vals):
    a = as_doubles(vals)
    cnt = Counter(vals[i:i + 8] for i in range(0, len(vals), 8))
    top_bits, top_n = cnt.most_common(1)[0]
    return {
        "min": min(a),
        "max": max(a),
        "distinct_values": len(cnt),
        "top_value": struct.unpack("<d", top_bits)[0],
        "top_value_share": round(top_n / len(a), 6),
        "negative_count": sum(1 for v in a if v < 0),
        "zero_count": sum(1 for v in a if v == 0),
        "cent_lattice_share": round(lattice_share(a), 6),
    }


# ------------------------------------------------------------------ commands --


def cmd_pin(tail_file, hdr_file, month):
    with open(tail_file, "rb") as fh:
        tail = fh.read()
    hdr = open(hdr_file, encoding="latin-1").read().replace("\r", "").lower().splitlines()
    size = etag = None
    for line in hdr:
        if line.startswith("content-range:"):
            size = int(line.split("/")[-1])
        elif line.startswith("etag:"):
            etag = line.split(":", 1)[1].strip().strip('"')
    if size is None or etag is None:
        die(f"{month}: range response lacks Content-Range or ETag")
    meta, flen, leaves, rgs = parse_footer_bytes(tail)
    check_schema(month, meta, leaves, rgs)
    footer = tail[-flen:]
    fare = sum(rg["columns"]["fare_amount"]["compressed"] for rg in rgs)
    dist = sum(rg["columns"]["trip_distance"]["compressed"] for rg in rgs)
    print("\t".join(str(x) for x in (month, size, etag, flen - 8, hashlib.sha256(footer).hexdigest(),
                                     meta[3], len(rgs), fare, dist)))


def cmd_plan(res_path, download_dir, month):
    res = load_resources(res_path)
    r = res[month]
    _meta, _leaves, rgs = load_month_footer(res, download_dir, month)
    for name, s, e, ln, _i, _c in chunk_plan(rgs, r["size"], r["footer_len"]):
        print(f"{name}\t{s}\t{e}\t{ln}")


def cmd_check_month(res_path, download_dir, month):
    res = load_resources(res_path)
    pstats = {}
    out = decode_month(res, download_dir, month, pstats)
    msg = " ".join(f"{c}_values={len(out[c][0]) // 8} {c}_nulls={out[c][1]} {c}_stat_checks={out[c][2]}" for c in COLUMNS)
    pages = ",".join(f"{k}:{v}" for k, v in sorted(pstats.items()))
    print(f"check_month {month} ok rows={res[month]['num_rows']} {msg} pages={pages}")


def cmd_build(res_path, data_root, dataset_id):
    res = load_resources(res_path)
    download_dir = os.path.join(data_root, "downloads", dataset_id)
    sample_root = os.path.join(data_root, "samples", dataset_id)
    index_dir = os.path.join(data_root, "index", dataset_id)
    os.makedirs(index_dir, exist_ok=True)
    for c in COLUMNS:
        os.makedirs(os.path.join(sample_root, SERIES[c]), exist_ok=True)
    rows = []
    totals = {c: [0, 0, 0] for c in COLUMNS}  # samples, bytes, nulls
    pstats = {}
    for month in sorted(res):
        out = decode_month(res, download_dir, month, pstats)
        for c in COLUMNS:
            vals, nnull, _sc = out[c]
            series = SERIES[c]
            rel = f"samples/{dataset_id}/{series}/yellow_tripdata_{month}.f64"
            tmp = os.path.join(data_root, rel + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(vals)
            os.replace(tmp, os.path.join(data_root, rel))
            st = sample_stats(vals)
            row = {
                "dataset_id": dataset_id,
                "series_id": series,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(vals),
                "value_count": len(vals) // 8,
                "source_url": URL_FMT.format(month=month),
                "source_etag": res[month]["etag"],
                "source_field": c,
                "month": month,
                "source_rows": res[month]["num_rows"],
                "null_count": nnull,
                "sha256": hashlib.sha256(vals).hexdigest(),
            }
            row.update(st)
            rows.append(row)
            t = totals[c]
            t[0] += 1
            t[1] += len(vals)
            t[2] += nnull
            print(f"sample {series} {month} values={len(vals) // 8} nulls={nnull} distinct={st['distinct_values']} "
                  f"min={st['min']!r} max={st['max']!r} top={st['top_value']!r}@{st['top_value_share']}")
    idx = os.path.join(index_dir, "samples.jsonl")
    with open(idx + ".tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
    os.replace(idx + ".tmp", idx)
    for c in COLUMNS:
        s, b, n = totals[c]
        print(f"series {SERIES[c]} samples={s} bytes={b} values={b // 8} nulls={n}")
    print("page_kinds " + ",".join(f"{k}:{v}" for k, v in sorted(pstats.items())))
    print(f"total samples={len(rows)} bytes={sum(t[1] for t in totals.values())}")


def cmd_verify(res_path, data_root, dataset_id, manifest_path):
    res = load_resources(res_path)
    download_dir = os.path.join(data_root, "downloads", dataset_id)
    with open(manifest_path, "rb") as fh:
        manifest = tomllib.load(fh)
    idx = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    with open(idx, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    by_key = {}
    for row in rows:
        key = (row["series_id"], row["month"])
        if key in by_key:
            die(f"duplicate index row {key}")
        by_key[key] = row
    expected = {(SERIES[c], m) for c in COLUMNS for m in res}
    if set(by_key) != expected:
        die(f"index rows {len(by_key)} do not match the expected {len(expected)} (series, month) pairs")
    # no stray files in the sample tree
    for c in COLUMNS:
        d = os.path.join(data_root, "samples", dataset_id, SERIES[c])
        names = set(os.listdir(d))
        want = {f"yellow_tripdata_{m}.f64" for m in res}
        if names != want:
            die(f"{d}: files {sorted(names ^ want)[:5]} differ from the expected sample set")
    totals = {SERIES[c]: [0, 0] for c in COLUMNS}
    for month in sorted(res):
        out = decode_month(res, download_dir, month)
        for c in COLUMNS:
            series = SERIES[c]
            row = by_key[(series, month)]
            vals, nnull, _sc = out[c]
            path = os.path.join(data_root, row["sample_path"])
            with open(path, "rb") as fh:
                got = fh.read()
            if got != vals:
                die(f"{row['sample_path']}: bytes differ from the re-decoded {c} column")
            checks = {
                "dataset_id": dataset_id, "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "float_format": "ieee754", "sample_size_bytes": len(vals),
                "value_count": len(vals) // 8, "null_count": nnull, "source_field": c,
                "sha256": hashlib.sha256(vals).hexdigest(), "source_rows": res[month]["num_rows"],
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    die(f"{row['sample_path']}: index {k}={row.get(k)!r}, expected {v!r}")
            if len(vals) // 8 + nnull != res[month]["num_rows"]:
                die(f"{row['sample_path']}: values + nulls != file rows")
            st = sample_stats(vals)
            for k, v in st.items():
                rv = row.get(k)
                same = (rv == v) if not isinstance(v, float) else (rv == v and math.copysign(1, rv) == math.copysign(1, v))
                if not same:
                    die(f"{row['sample_path']}: index {k}={rv!r}, recomputed {v!r}")
            # degeneracy / plausibility
            if len(vals) // 8 < 1000:
                die(f"{row['sample_path']}: only {len(vals) // 8} values")
            if st["distinct_values"] < 200 or st["min"] == st["max"]:
                die(f"{row['sample_path']}: degenerate ({st['distinct_values']} distinct values)")
            if st["top_value_share"] >= 0.5:
                die(f"{row['sample_path']}: one value holds {st['top_value_share']:.1%} of the sample")
            if st["cent_lattice_share"] < 0.999:
                die(f"{row['sample_path']}: only {st['cent_lattice_share']:.4%} of values sit on the 0.01 lattice")
            if nnull * 1000 > res[month]["num_rows"]:
                die(f"{row['sample_path']}: {nnull} nulls exceed 0.1% of rows")
            if c == "fare_amount" and not (st["min"] < 0 < st["max"] and st["negative_count"] < 0.05 * (len(vals) // 8)):
                die(f"{row['sample_path']}: fare sign profile implausible")
            totals[series][0] += 1
            totals[series][1] += len(vals)
        print(f"verify {month} ok")
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    for series, (n, b) in totals.items():
        s = mseries.get(series)
        if s is None:
            die(f"manifest lacks series {series}")
        if s.get("sample_count") != n or s.get("total_size_bytes") != b:
            die(f"manifest {series}: sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                f"!= realized {n}/{b}")
        print(f"series {series} samples={n} bytes={b} matches manifest")
    total = sum(b for _n, b in totals.values())
    if total > 1_000_000_000:
        die(f"primary output {total} bytes exceeds the 1,000,000,000-byte cap")
    print(f"verify ok samples={len(rows)} bytes={total}")


def main(argv):
    if len(argv) < 2:
        die(__doc__)
    cmd, args = argv[1], argv[2:]
    try:
        if cmd == "pin" and len(args) == 3:
            cmd_pin(*args)
        elif cmd == "plan" and len(args) == 3:
            cmd_plan(*args)
        elif cmd == "check-month" and len(args) == 3:
            cmd_check_month(*args)
        elif cmd == "build" and len(args) == 3:
            cmd_build(*args)
        elif cmd == "verify" and len(args) == 4:
            cmd_verify(*args)
        else:
            die(__doc__)
    except tlcpq.ParquetError as exc:
        die(f"parquet: {exc}")


if __name__ == "__main__":
    main(sys.argv)
