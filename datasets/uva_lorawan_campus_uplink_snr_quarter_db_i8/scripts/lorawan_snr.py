"""UVA LoRaWAN campus deployment: per-link gateway packet SNR as int8 quarter-dB codes.

Subcommands
  validate <path> <name> --resources R   parse a downloaded parquet file and check it
                                         against its pinned row / non-null SNR counts
  build   ...                            per-pair parquet -> one int8 sample per link
  verify  ...                            independent re-derivation + combined-file check

Conversion (build path): SNR (dB) float64 -> q = v * 4.0; q must be finite, an exact
integer and in -128..127; code = int(q) stored as one signed byte. Rows with a null SNR
are dropped (never imputed). Rows are emitted in Timestamp order (stable sort on the
int64 microsecond UTC timestamp; the pinned files are already strictly increasing).

Verify uses a different arithmetic path (exact rational v.as_integer_ratio()) on a
fresh decode of each per-pair file, then cross-checks every link against the separate
lorawan_combined_dataset.parquet file (grouped by its Sensor/Gateway Alias columns).
"""

from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import math
import os
import shutil
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "uva_lorawan_campus_uplink_snr_quarter_db_i8"
SERIES_ID = "gateway_packet_snr_quarter_db_i8"
MIN_VALUES = 1000
TS_COL = "Timestamp"
SNR_COL = "SNR (dB)"
SENSOR_COL = "Sensor Alias"
GATEWAY_COL = "Gateway Alias"
EXPECTED_CREATED_BY = "parquet-cpp-arrow version 11.0.0"


class LayoutError(SystemExit):
    pass


# ------------------------------------------------------------- resources ----


def load_resources(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            name, fid, size, md5, rows, nonnull, role = line.rstrip("\n").split("\t")
            out.append(
                {
                    "name": name,
                    "datafile_id": int(fid),
                    "size": int(size),
                    "md5": md5,
                    "rows": int(rows),
                    "snr_nonnull": int(nonnull),
                    "role": role,
                }
            )
    roles = collections.Counter(r["role"] for r in out)
    if set(roles) - {"link", "excluded", "crosscheck"} or roles["crosscheck"] != 1:
        raise LayoutError(f"bad resources roles {dict(roles)}")
    for r in out:
        if r["role"] == "link" and r["snr_nonnull"] < MIN_VALUES:
            raise LayoutError(f"{r['name']}: link with {r['snr_nonnull']} < {MIN_VALUES} values")
        if r["role"] == "excluded" and r["snr_nonnull"] >= MIN_VALUES:
            raise LayoutError(f"{r['name']}: excluded link with {r['snr_nonnull']} >= {MIN_VALUES} values")
    return out


def pair_of(name):
    """sensor01_gatewayA.parquet -> ('sensor01', 'gatewayA')."""
    stem = name[: -len(".parquet")]
    s, g = stem.split("_")
    if not (s.startswith("sensor") and g.startswith("gateway")):
        raise LayoutError(f"unexpected per-pair file name {name}")
    return s, g


# --------------------------------------------------------------- parquet ----


def open_parquet(fh, size, need_alias=True):
    fh.seek(0)
    if fh.read(4) != minipq.MAGIC:
        raise LayoutError("missing leading PAR1 magic")
    tail_len = min(size, 1 << 20)
    fh.seek(size - tail_len)
    tail = fh.read(tail_len)
    meta, _ = minipq.read_footer(tail, size)
    created = meta.get(6, b"").decode(errors="replace")
    if created != EXPECTED_CREATED_BY:
        raise LayoutError(f"unexpected writer {created!r}")
    schema = {el[4].decode(): el for el in meta[2][1:]}
    ts = schema.get(TS_COL)
    # INT64, optional, TIMESTAMP(isAdjustedToUTC=true, unit=MICROS)
    if ts is None or ts.get(1) != 2 or ts.get(3) != 1 or ts.get(10) != {8: {1: True, 2: {2: {}}}}:
        raise LayoutError(f"Timestamp is not an optional INT64 TIMESTAMP(MICROS, UTC): {ts}")
    snr = schema.get(SNR_COL)
    if snr is None or snr.get(1) != 5 or snr.get(3) != 1 or snr.get(5):
        raise LayoutError(f"'SNR (dB)' is not a flat optional DOUBLE: {snr}")
    if need_alias:
        for c in (SENSOR_COL, GATEWAY_COL):
            el = schema.get(c)
            if el is None or el.get(1) != 6 or el.get(3) != 1:
                raise LayoutError(f"{c!r} is not an optional BYTE_ARRAY")
    rgs = minipq.row_group_columns(meta)
    if sum(n for n, _ in rgs) != meta[3]:
        raise LayoutError("row-group rows do not add up")
    for n, cols in rgs:
        for c in (TS_COL, SNR_COL) + ((SENSOR_COL, GATEWAY_COL) if need_alias else ()):
            if cols[c]["num_values"] != n:
                raise LayoutError(f"{c}: {cols[c]['num_values']} values != {n} rows")
            if cols[c]["codec"] not in (0, 1):
                raise LayoutError(f"{c}: unsupported codec {cols[c]['codec']}")
    return meta, rgs


def snr_null_count_from_stats(meta):
    nulls = 0
    for rg in meta[4]:
        for cc in rg[1]:
            md = cc[3]
            if md[3] == [SNR_COL.encode()]:
                st = md.get(12)
                if st is None or 3 not in st:
                    return None
                nulls += st[3]
    return nulls


def read_columns(path, size, with_alias, stats=None):
    """Return dict of full-file column lists (row order) for the needed columns."""
    out = {TS_COL: [], SNR_COL: []}
    if with_alias:
        out[SENSOR_COL] = []
        out[GATEWAY_COL] = []
    with open(path, "rb") as fh:
        meta, rgs = open_parquet(fh, size, need_alias=with_alias)
        for _, cols in rgs:
            out[TS_COL].extend(minipq.read_flat_fixed_chunk(fh, cols[TS_COL], 1, stats))
            out[SNR_COL].extend(minipq.read_flat_fixed_chunk(fh, cols[SNR_COL], 1, stats))
            if with_alias:
                for c in (SENSOR_COL, GATEWAY_COL):
                    intern = {}  # few distinct aliases: share one object per value
                    out[c].extend(intern.setdefault(v, v) for v in minipq.iter_byte_array_column(fh, cols[c], 1))
    n = meta[3]
    for c, v in out.items():
        if len(v) != n:
            raise LayoutError(f"{path}: column {c} decoded {len(v)} rows != {n}")
    return meta, out


# ------------------------------------------------------------ conversion ----


def code_build(v):
    """Build path: float arithmetic. Fatal if off the 0.25 dB lattice or outside int8."""
    if not math.isfinite(v):
        raise LayoutError(f"non-finite SNR {v!r}")
    q = v * 4.0
    if q != math.floor(q):
        raise LayoutError(f"SNR {v!r} dB is not on the 0.25 dB lattice")
    c = int(q)
    if not -128 <= c <= 127:
        raise LayoutError(f"SNR {v!r} dB -> code {c} outside int8")
    return c


def code_verify(v):
    """Verify path: exact rational arithmetic (independent of the float multiply)."""
    if v != v or v in (float("inf"), float("-inf")):
        raise LayoutError(f"non-finite SNR {v!r}")
    num, den = v.as_integer_ratio()
    if (4 * num) % den:
        raise LayoutError(f"SNR {v!r} dB is not on the 0.25 dB lattice")
    c = (4 * num) // den
    if c < -128 or c > 127:
        raise LayoutError(f"SNR {v!r} dB -> code {c} outside int8")
    return c


def iso(us):
    return datetime.datetime.fromtimestamp(us / 1e6, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def link_payload(res, cols, mode):
    """Return (payload bytes, sorted timestamps, info dict) for one per-pair file."""
    ts, snr = cols[TS_COL], cols[SNR_COL]
    sensor, gateway = pair_of(res["name"])
    for c, want in ((SENSOR_COL, sensor), (GATEWAY_COL, gateway)):
        got = set(cols[c])
        if got != {want.encode()}:
            raise LayoutError(f"{res['name']}: {c} values {sorted(got)[:5]} != {{{want}}}")
    if any(t is None for t in ts):
        raise LayoutError(f"{res['name']}: null Timestamp")
    kept = [(t, v) for t, v in zip(ts, snr) if v is not None]
    if len(kept) != res["snr_nonnull"] or len(ts) != res["rows"]:
        raise LayoutError(f"{res['name']}: rows/non-null {len(ts)}/{len(kept)} != pinned {res['rows']}/{res['snr_nonnull']}")
    if mode == "build":
        inversions = sum(1 for a, b in zip(kept, kept[1:]) if b[0] < a[0])
        order = sorted(range(len(kept)), key=lambda i: kept[i][0])  # stable
        codes = [code_build(kept[i][1]) for i in order]
        payload = struct.pack(f"<{len(codes)}b", *codes)
    else:
        inversions = 0
        prev = None
        for t, _ in kept:
            if prev is not None and t < prev:
                inversions += 1
            prev = t
        order = sorted(range(len(kept)), key=lambda i: (kept[i][0], i))
        payload = bytes((code_verify(kept[i][1]) & 0xFF) for i in order)
    tsorted = [kept[i][0] for i in order]
    ties = sum(1 for a, b in zip(tsorted, tsorted[1:]) if a == b)
    info = {
        "rows": len(ts),
        "snr_null_rows": len(ts) - len(kept),
        "timestamp_inversions": inversions,
        "timestamp_ties": ties,
        "first_timestamp": iso(tsorted[0]),
        "last_timestamp": iso(tsorted[-1]),
    }
    return payload, tsorted, info


def signed(payload):
    return struct.unpack(f"<{len(payload)}b", payload)


def sample_rel(res):
    stem = res["name"][: -len(".parquet")]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"


def index_row(res, payload, info, rel):
    vals = signed(payload)
    hist = collections.Counter(vals)
    mode_code, mode_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    sensor, gateway = pair_of(res["name"])
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "int",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(payload),
        "value_count": len(payload),
        "source_file": f"dataset/lorawan_metadata/{res['name']}",
        "source_datafile_id": res["datafile_id"],
        "sensor_alias": sensor,
        "gateway_alias": gateway,
        "min": min(vals),
        "max": max(vals),
        "distinct_codes": len(hist),
        "mode_code": mode_code,
        "mode_share": round(mode_n / len(vals), 6),
        "non_integer_db_share": round(sum(n for c, n in hist.items() if c % 4) / len(vals), 6),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    row.update(info)
    return row


def manifest_series(path):
    with open(path, "rb") as fh:
        man = tomllib.load(fh)
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return man, s
    raise LayoutError(f"manifest has no series {SERIES_ID}")


# -------------------------------------------------------------- commands ----


def cmd_validate(args):
    res = next((r for r in load_resources(args.resources) if r["name"] == args.name), None)
    if res is None:
        raise LayoutError(f"{args.name} is not a pinned resource")
    size = os.path.getsize(args.path)
    if size != res["size"]:
        raise LayoutError(f"{args.name}: size {size} != pinned {res['size']}")
    with open(args.path, "rb") as fh:
        meta, rgs = open_parquet(fh, size, need_alias=True)
    nulls = snr_null_count_from_stats(meta)
    if meta[3] != res["rows"]:
        raise LayoutError(f"{args.name}: {meta[3]} rows != pinned {res['rows']}")
    if nulls is None or meta[3] - nulls != res["snr_nonnull"]:
        raise LayoutError(f"{args.name}: footer non-null SNR {None if nulls is None else meta[3] - nulls} != pinned {res['snr_nonnull']}")
    print(f"parquet_validation=ok {args.name} rows={meta[3]} snr_nonnull={res['snr_nonnull']} row_groups={len(rgs)}")


def cmd_build(args):
    resources = [r for r in load_resources(args.resources) if r["role"] == "link"]
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "links": {}}
    pages = {}
    hist = collections.Counter()
    total = n = 0
    tmp_index = args.index + ".tmp"
    with open(tmp_index, "w", encoding="utf-8") as idx:
        for res in resources:
            path = os.path.join(args.downloads, res["name"])
            _, cols = read_columns(path, res["size"], True, pages)
            payload, _, info = link_payload(res, cols, "build")
            rel = sample_rel(res)
            with open(os.path.join(args.data_root, rel), "wb") as fh:
                fh.write(payload)
            row = index_row(res, payload, info, rel)
            idx.write(json.dumps(row, sort_keys=True) + "\n")
            stats["links"][res["name"]] = {k: row[k] for k in ("value_count", "snr_null_rows", "min", "max", "distinct_codes", "mode_code", "mode_share", "non_integer_db_share", "timestamp_inversions", "timestamp_ties", "first_timestamp", "last_timestamp")}
            print(f"{res['name']}: values={len(payload)} nulls_dropped={info['snr_null_rows']} range={row['min']}..{row['max']} mode={row['mode_code']} ({row['mode_share']:.3f}) non_integer_db={row['non_integer_db_share']:.4f} inversions={info['timestamp_inversions']} ties={info['timestamp_ties']}")
            hist.update(signed(payload))
            total += len(payload)
            n += 1
    os.replace(tmp_index, args.index)
    sizes = sorted(v["value_count"] for v in stats["links"].values())
    stats.update(
        {
            "samples": n,
            "total_bytes": total,
            "values_min": sizes[0],
            "values_median": sizes[len(sizes) // 2],
            "values_max": sizes[-1],
            "page_types": pages.get("page_types"),
            "value_encodings": pages.get("value_encodings"),
            "code_histogram": {str(k): hist[k] for k in sorted(hist)},
            "zero_code_count": hist.get(0, 0),
            "top_code_share": round(max(hist.values()) / total, 6),
            "links_mode_share_ge_0_8": sorted(k for k, v in stats["links"].items() if v["mode_share"] >= 0.8),
        }
    )
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: stats[k] for k in ("samples", "total_bytes", "values_min", "values_median", "values_max", "zero_code_count", "top_code_share", "links_mode_share_ge_0_8", "page_types", "value_encodings")}))
    _, ser = manifest_series(args.manifest)
    if ser["sample_count"] != n or ser["total_size_bytes"] != total:
        raise LayoutError(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {n}/{total}")
    print(f"build ok samples={n} bytes={total}")


def cmd_verify(args):
    resources = load_resources(args.resources)
    links = [r for r in resources if r["role"] == "link"]
    rows = {}
    with open(args.index, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r["sample_path"] in rows:
                raise LayoutError(f"duplicate index row {r['sample_path']}")
            rows[r["sample_path"]] = r
    n = total = 0
    hist = collections.Counter()
    derived = {}
    for res in links:
        path = os.path.join(args.downloads, res["name"])
        _, cols = read_columns(path, res["size"], True)
        payload, tsorted, info = link_payload(res, cols, "verify")
        rel = sample_rel(res)
        r = rows.pop(rel, None)
        if r is None:
            raise LayoutError(f"missing index row for {rel}")
        exp = index_row(res, payload, info, rel)
        if r != exp:
            diff = {k: (r.get(k), exp.get(k)) for k in set(r) | set(exp) if r.get(k) != exp.get(k)}
            raise LayoutError(f"index row mismatch for {rel}: {diff}")
        with open(os.path.join(args.data_root, rel), "rb") as fh:
            disk = fh.read()
        if disk != payload:
            raise LayoutError(f"{rel}: bytes differ from the independently re-derived link")
        vals = signed(payload)
        if len(vals) < MIN_VALUES or min(vals) == max(vals) or len(set(vals)) < 4:
            raise LayoutError(f"{rel}: degenerate sample ({len(vals)} values, {len(set(vals))} distinct)")
        derived[pair_of(res["name"])] = sorted(zip(tsorted, vals))
        hist.update(vals)
        n += 1
        total += len(payload)
    if rows:
        raise LayoutError(f"{len(rows)} stale index rows, e.g. {next(iter(rows))}")
    series_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for _, _, fs in os.walk(series_dir) for f in fs)
    if len(on_disk) != n:
        raise LayoutError(f"{len(on_disk)} files on disk != {n} samples")
    print(f"per-pair re-derivation ok samples={n} values={total}")

    # ---- cross-check against the separately published combined file ----
    cres = next(r for r in resources if r["role"] == "crosscheck")
    _, cc = read_columns(os.path.join(args.downloads, cres["name"]), cres["size"], True)
    if len(cc[TS_COL]) != cres["rows"]:
        raise LayoutError("combined file row count mismatch")
    groups = collections.defaultdict(list)
    nonnull = collections.Counter()
    rowcount = collections.Counter()
    for t, v, s, g in zip(cc[TS_COL], cc[SNR_COL], cc[SENSOR_COL], cc[GATEWAY_COL]):
        if s is None or g is None or t is None:
            raise LayoutError("combined file has a null Timestamp/alias")
        key = (s.decode(), g.decode())
        rowcount[key] += 1
        if v is None:
            continue
        nonnull[key] += 1
        groups[key].append((t, v))
    del cc
    pinned = {pair_of(r["name"]): r for r in resources if r["role"] != "crosscheck"}
    if set(rowcount) != set(pinned):
        raise LayoutError(f"combined pairs {sorted(rowcount)} != pinned per-pair files")
    for key, r in pinned.items():
        if rowcount[key] != r["rows"] or nonnull[key] != r["snr_nonnull"]:
            raise LayoutError(f"combined {key}: rows/non-null {rowcount[key]}/{nonnull[key]} != per-pair {r['rows']}/{r['snr_nonnull']}")
    for key, seq in derived.items():
        comb = sorted((t, code_verify(v)) for t, v in groups[key])
        if comb != seq:
            raise LayoutError(f"combined file disagrees with sample for {key}")
    if sum(nonnull.values()) != cres["snr_nonnull"]:
        raise LayoutError("combined non-null SNR total mismatch")
    print(f"combined-file cross-check ok pairs={len(rowcount)} links_compared={len(derived)}")

    man, ser = manifest_series(args.manifest)
    if ser["sample_count"] != n or ser["total_size_bytes"] != total:
        raise LayoutError(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {n}/{total}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"], ser["role"]) != ("int", 8, "little", "primary"):
        raise LayoutError("manifest series typing mismatch")
    top = max(hist.values()) / total
    if len(hist) < 8 or top >= 0.8:
        raise LayoutError(f"degenerate series: {len(hist)} distinct codes, top share {top:.3f}")
    print(f"verify ok samples={n} bytes={total} distinct_codes={len(hist)} top_share={top:.4f} zero_code_count={hist.get(0, 0)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("name")
    v.add_argument("--resources", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
