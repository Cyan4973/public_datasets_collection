"""PUDL core_epamats__hourly_emissions -> per emissions-unit-year hourly
hg_mass_lbs float64 samples (measured hours only).

Subcommands (all local; discover.sh feeds `describe` with curl output):
  describe KEY SIZE ETAG FOOTER         print the resources.tsv row
  plan RESOURCES DOWNLOADS              print "name<TAB>start<TAB>end<TAB>len" per needed chunk
  check RESOURCES DOWNLOADS             decode + validate the downloaded chunks
  build ...                             emit samples, index and ingest stats
  verify ...                            independent re-derivation and checks
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import matspq  # noqa: E402

DATASET_ID = "pudl_epamats_hourly_unit_mercury_mass_lbs_f64"
SERIES_ID = "hg_mass_lbs"
PLANT, UNIT, YEAR, TIME, HG, CODE = (
    "plant_id_epa",
    "emissions_unit_id_epa",
    "year",
    "operating_datetime_utc",
    "hg_mass_lbs",
    "hg_mass_measurement_code",
)
COLUMNS = [PLANT, UNIT, YEAR, TIME, HG, CODE]
EXPECTED_TYPES = {PLANT: matspq.INT64, UNIT: matspq.BYTE_ARRAY, YEAR: matspq.INT64, TIME: matspq.INT64,
                  HG: matspq.DOUBLE, CODE: matspq.BYTE_ARRAY}
KEEP_CODE = b"Measured"
MIN_VALUES = 1000
MAX_TOP_SHARE = 0.5  # unit-years where one value is >= 50% of kept hours are dropped as degenerate
HOUR_US = 3_600_000_000
LITTLE = sys.byteorder == "little"
EPOCH = datetime.datetime(1970, 1, 1)


def die(msg):
    raise SystemExit(f"ERROR: {msg}")


# ------------------------------------------------------------- resources ----


def load_resources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != 8:
                die(f"bad resources.tsv line: {line!r}")
            rows.append({"key": f[0], "size": int(f[1]), "etag": f[2], "footer_len": int(f[3]),
                         "footer_sha256": f[4], "num_rows": int(f[5]), "num_row_groups": int(f[6]),
                         "chunk_bytes": int(f[7])})
    if len(rows) != 1:
        die("resources.tsv must list exactly one object")
    return rows[0]


def footer_meta(path, expect=None):
    tail = open(path, "rb").read()
    meta = matspq.read_footer(tail)
    leaves = matspq.schema_leaves(meta)
    for name, ptype in EXPECTED_TYPES.items():
        if name not in leaves:
            die(f"{path}: schema lacks column {name}")
        if leaves[name][0] != ptype:
            die(f"{path}: column {name} has physical type {leaves[name][0]}, expected {ptype}")
        if leaves[name][1] not in (0, 1):
            die(f"{path}: column {name} is repeated")
    chunks = matspq.column_chunks(meta, COLUMNS)
    if sum(nr for nr, _ in chunks) != meta[3]:
        die(f"{path}: row-group rows do not sum to num_rows")
    for nr, cols in chunks:
        for name, c in cols.items():
            if c["num_values"] != nr:
                die(f"{path}: {name} chunk has {c['num_values']} values for a {nr}-row group")
            if c["type"] != EXPECTED_TYPES[name]:
                die(f"{path}: {name} chunk type {c['type']}")
    if expect is not None:
        if len(tail) != expect["footer_len"] + 8:
            die(f"{path}: footer length {len(tail) - 8} != pinned {expect['footer_len']}")
        if hashlib.sha256(tail).hexdigest() != expect["footer_sha256"]:
            die(f"{path}: footer sha256 differs from pinned value")
        if meta[3] != expect["num_rows"] or len(chunks) != expect["num_row_groups"]:
            die(f"{path}: rows/row groups {meta[3]}/{len(chunks)} != pinned")
        cb = sum(c["length"] for _, cols in chunks for c in cols.values())
        if cb != expect["chunk_bytes"]:
            die(f"{path}: needed column-chunk bytes {cb} != pinned {expect['chunk_bytes']}")
    max_def = {name: leaves[name][1] for name in COLUMNS}  # repetition 1 = OPTIONAL -> max_def 1
    return meta, chunks, max_def


def chunk_name(rg, col):
    return f"rg{rg:03d}.{col}.bin"


def cmd_describe(a):
    meta, chunks, _ = footer_meta(a.footer)
    tail = open(a.footer, "rb").read()
    cb = sum(c["length"] for _, cols in chunks for c in cols.values())
    codecs = sorted({c["codec"] for _, cols in chunks for c in cols.values()})
    per_col = {n: sum(cols[n]["length"] for _, cols in chunks) for n in COLUMNS}
    print(f"# created_by={meta.get(6, b'').decode(errors='replace')} codecs={codecs} per_column_bytes={per_col}",
          file=sys.stderr)
    print("\t".join(str(x) for x in (a.key, a.size, a.etag, len(tail) - 8, hashlib.sha256(tail).hexdigest(),
                                      meta[3], len(chunks), cb)))


def cmd_plan(a):
    r = load_resources(a.resources)
    _, chunks, _ = footer_meta(os.path.join(a.downloads, "footer.bin"), r)
    for rg, (_, cols) in enumerate(chunks):
        for col in COLUMNS:
            c = cols[col]
            if c["start"] < 4 or c["start"] + c["length"] > r["size"] - r["footer_len"] - 8:
                die(f"rg{rg} {col}: chunk range outside the data region")
            print(f"{chunk_name(rg, col)}\t{c['start']}\t{c['start'] + c['length'] - 1}\t{c['length']}")


# ---------------------------------------------------------------- decode ----


def iter_row_groups(downloads, res, stats=None):
    """Yield per row group a dict col -> per-row sequence (None = null)."""
    _, chunks, max_def = footer_meta(os.path.join(downloads, "footer.bin"), res)
    for rg, (nr, cols) in enumerate(chunks):
        out = {}
        for col in COLUMNS:
            with open(os.path.join(downloads, chunk_name(rg, col)), "rb") as fh:
                buf = fh.read()
            defs, vals = matspq.decode_chunk(buf, cols[col], max_def[col], stats)
            if len(defs) != nr:
                die(f"rg{rg} {col}: decoded {len(defs)} rows, expected {nr}")
            if len(vals) == nr:
                out[col] = vals
            else:
                if col in (PLANT, UNIT, YEAR, TIME):
                    die(f"rg{rg}: primary-key column {col} has {nr - len(vals)} nulls")
                it = iter(vals)
                out[col] = [next(it) if d else None for d in defs]
        yield rg, nr, out


def code_label(c):
    return "<null>" if c is None else c.decode("utf-8", "replace")


def collect(downloads, res, decode_stats=None):
    """Return (counters, {(plant, unit, year): group}) where group holds the
    kept times/values in file order plus per-unit-year row/drop counts."""
    cnt = {"rows_total": 0, "rows_by_code_and_hg": {}, "rows_kept_measured": 0,
           "rows_measured_null_hg_dropped": 0, "rows_nonfinite_dropped": 0, "rows_negative_kept": 0,
           "row_groups": 0}
    groups = {}
    by_code = {}
    isfinite = math.isfinite
    for _rg, nr, d in iter_row_groups(downloads, res, decode_stats):
        cnt["rows_total"] += nr
        cnt["row_groups"] += 1
        for p, u, y, t, h, c in zip(d[PLANT], d[UNIT], d[YEAR], d[TIME], d[HG], d[CODE]):
            k = (p, u, y)
            g = groups.get(k)
            if g is None:
                g = groups[k] = {"t": array("q"), "v": array("d"), "rows": 0, "null_hg": 0, "other_code": 0}
            g["rows"] += 1
            bk = (code_label(c), h is None)
            by_code[bk] = by_code.get(bk, 0) + 1
            if h is None:
                g["null_hg"] += 1
                if c == KEEP_CODE:
                    cnt["rows_measured_null_hg_dropped"] += 1
                continue
            if c != KEEP_CODE:
                g["other_code"] += 1
                continue
            if not isfinite(h):
                cnt["rows_nonfinite_dropped"] += 1
                g["other_code"] += 1
                continue
            if h < 0:
                cnt["rows_negative_kept"] += 1
            g["t"].append(t)
            g["v"].append(h)
            cnt["rows_kept_measured"] += 1
    cnt["rows_by_code_and_hg"] = {f"{code}|{'null_hg' if isnull else 'hg'}": n
                                  for (code, isnull), n in sorted(by_code.items())}
    return cnt, groups


def order_group(g):
    """Sort a group's kept hours by time (stable); reject duplicate timestamps."""
    t, v = g["t"], g["v"]
    out_of_order = sum(1 for i in range(1, len(t)) if t[i] <= t[i - 1])
    if out_of_order:
        perm = sorted(range(len(t)), key=t.__getitem__)
        t = array("q", (t[i] for i in perm))
        v = array("d", (v[i] for i in perm))
    for i in range(1, len(t)):
        if t[i] == t[i - 1]:
            die(f"duplicate timestamp {t[i]} within a unit-year")
    return t, v, out_of_order


def top_share(v):
    counts = {}
    for x in v:
        counts[x] = counts.get(x, 0) + 1
    return max(counts.values()) / len(v)


def policy(v):
    """None if the unit-year is kept, else the drop reason."""
    if len(v) < MIN_VALUES:
        return "below_min_values"
    if min(v) == max(v):
        return "constant"
    if top_share(v) >= MAX_TOP_SHARE:
        return "dominant_value"
    return None


def safe_unit(u):
    out = []
    for b in u:
        ch = chr(b)
        if ch.isascii() and (ch.isalnum() or ch == "-"):
            out.append(ch)
        else:
            out.append(f"~{b:02X}")
    return "".join(out) or "~"


def rel_path(plant, unit, year):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{year}_p{plant}_u{safe_unit(unit)}.f64"


def iso(us):
    return (EPOCH + datetime.timedelta(microseconds=us)).isoformat()


def to_le_bytes(arr):
    if LITTLE:
        return arr.tobytes()
    b = array(arr.typecode, arr)
    b.byteswap()
    return b.tobytes()


# ----------------------------------------------------------------- build ----


def cmd_build(a):
    res = load_resources(a.resources)
    os.makedirs(os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID), exist_ok=True)
    dstats = {}
    cnt, groups = collect(a.downloads, res, dstats)
    if cnt["rows_total"] != res["num_rows"]:
        die(f"decoded {cnt['rows_total']} rows, pinned {res['num_rows']}")
    dropped = {"below_min_values": 0, "constant": 0, "dominant_value": 0}
    dropped_rows = {"below_min_values": 0, "constant": 0, "dominant_value": 0}
    dominant = []
    reordered = 0
    index_rows = []
    per_year = {}
    for (plant, unit, year) in sorted(groups):
        g = groups[(plant, unit, year)]
        t, v, ooo = order_group(g)
        why = policy(v)
        if why is not None:
            dropped[why] += 1
            dropped_rows[why] += len(v)
            if why == "dominant_value":
                dominant.append({"plant_id_epa": plant, "emissions_unit_id_epa": unit.decode("utf-8", "replace"),
                                 "year": year, "values": len(v), "top_share": round(top_share(v), 4)})
            continue
        if ooo:
            reordered += 1
        data = to_le_bytes(v)
        rel = rel_path(plant, unit, year)
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(data)
        zeros = sum(1 for x in v if x == 0.0)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
            "value_count": len(v), "plant_id_epa": plant, "emissions_unit_id_epa": unit.decode("utf-8", "replace"),
            "year": year, "first_hour_utc": iso(t[0]), "last_hour_utc": iso(t[-1]),
            "unit_year_rows": g["rows"], "null_hg_rows_dropped": g["null_hg"],
            "non_measured_rows_dropped": g["other_code"], "zero_count": zeros,
            "min": min(v), "max": max(v), "sha256": hashlib.sha256(data).hexdigest(),
        })
        py = per_year.setdefault(str(year), {"samples": 0, "values": 0})
        py["samples"] += 1
        py["values"] += len(v)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    counts = sorted(r["value_count"] for r in index_rows)
    zero_share = sorted(r["zero_count"] / r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID, "kept_measurement_code": KEEP_CODE.decode(), "min_values_per_sample": MIN_VALUES,
        "max_top_value_share": MAX_TOP_SHARE, "counters": cnt, "decode": dstats,
        "unit_years_total": len(groups), "unit_years_kept": len(index_rows),
        "unit_years_dropped": dropped, "kept_hours_in_dropped_unit_years": dropped_rows,
        "dominant_value_unit_years": dominant, "kept_unit_years_reordered_by_time": reordered,
        "per_year": per_year,
        "series_totals": {"sample_count": len(index_rows), "values": sum(counts),
                          "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
                          "median_values": counts[len(counts) // 2] if counts else 0,
                          "max_zero_share": zero_share[-1] if zero_share else None,
                          "median_zero_share": zero_share[len(zero_share) // 2] if zero_share else None},
    }
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("counters " + json.dumps(cnt, sort_keys=True))
    print("dropped " + json.dumps(dropped, sort_keys=True) + f" reordered={reordered}")
    print("series_totals " + json.dumps(stats["series_totals"], sort_keys=True))


# ----------------------------------------------------------------- check ----


def cmd_check(a):
    """Download-time semantic validation of the fetched column chunks."""
    res = load_resources(a.resources)
    dstats = {}
    cnt, groups = collect(a.downloads, res, dstats)
    if cnt["rows_total"] != res["num_rows"]:
        die(f"decoded {cnt['rows_total']} rows, pinned {res['num_rows']}")
    kept = 0
    vals = 0
    for g in groups.values():
        if len(g["v"]) >= MIN_VALUES and min(g["v"]) != max(g["v"]):
            kept += 1
            vals += len(g["v"])
    if kept < 1000 or vals < 5_000_000:
        die(f"only {kept} unit-years / {vals} measured hours pass the size policy; payload looks wrong")
    print(f"check=ok rows={cnt['rows_total']} measured_kept={cnt['rows_kept_measured']} unit_years={len(groups)} "
          f"unit_years_ge_min={kept} decode={json.dumps(dstats, sort_keys=True)}")


# ---------------------------------------------------------------- verify ----


def rederive(downloads, res):
    """Independent re-derivation: flat kept-row arrays with a unit-year code
    per row, a stable counting sort by code, then an argsort by time inside
    each unit-year (build instead appends per-key arrays and reorders only
    when needed). Same missing-value policy: only rows whose measurement code
    is exactly b'Measured' with a non-null finite hg_mass_lbs are kept."""
    codes = {}
    rows_per = {}
    nullhg_per = {}
    code_of = array("I")
    ft = array("q")
    fv = array("d")
    total = 0
    for _rg, nr, d in iter_row_groups(downloads, res):
        total += nr
        pc, uc, yc, tc, hc, cc = d[PLANT], d[UNIT], d[YEAR], d[TIME], d[HG], d[CODE]
        for i in range(nr):
            k = (pc[i], uc[i], yc[i])
            c = codes.get(k)
            if c is None:
                c = codes[k] = len(codes)
                rows_per[c] = 0
                nullhg_per[c] = 0
            rows_per[c] += 1
            h = hc[i]
            if h is None:
                nullhg_per[c] += 1
                continue
            if cc[i] != KEEP_CODE or h != h or h in (math.inf, -math.inf):
                continue
            code_of.append(c)
            ft.append(tc[i])
            fv.append(h)
    if total != res["num_rows"]:
        die(f"verify: decoded {total} rows, pinned {res['num_rows']}")
    n = len(codes)
    counts = [0] * n
    for c in code_of:
        counts[c] += 1
    offs = [0] * n
    acc = 0
    for c in range(n):
        offs[c] = acc
        acc += counts[c]
    start = list(offs)
    st = array("q", bytes(8 * len(ft)))
    sv = array("d", bytes(8 * len(fv)))
    for i, c in enumerate(code_of):
        j = offs[c]
        st[j] = ft[i]
        sv[j] = fv[i]
        offs[c] = j + 1
    del code_of, ft, fv
    return codes, counts, start, st, sv, rows_per, nullhg_per


def cmd_verify(a):
    res = load_resources(a.resources)
    with open(a.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    idx = []
    with open(a.index, encoding="utf-8") as fh:
        for line in fh:
            idx.append(json.loads(line))
    by_path = {}
    for r in idx:
        if r["sample_path"] in by_path:
            die(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r
    codes, counts, start, st, sv, rows_per, nullhg_per = rederive(a.downloads, res)
    expected = set()
    for key in sorted(codes):
        c = codes[key]
        lo, n = start[c], counts[c]
        t = st[lo : lo + n]
        v = sv[lo : lo + n]
        perm = sorted(range(n), key=lambda i: (t[i], i))
        t = array("q", (t[i] for i in perm))
        v = array("d", (v[i] for i in perm))
        for i in range(1, n):
            if t[i] <= t[i - 1]:
                die(f"{key}: duplicate timestamp {t[i]}")
        if n < MIN_VALUES or min(v) == max(v):
            continue
        cnts = {}
        for x in v:
            cnts[x] = cnts.get(x, 0) + 1
        if max(cnts.values()) / n >= MAX_TOP_SHARE:
            continue
        plant, unit, year = key
        rel = rel_path(plant, unit, year)
        expected.add(rel)
        row = by_path.get(rel)
        if row is None:
            die(f"missing index row for {rel}")
        with open(os.path.join(a.data_root, rel), "rb") as fh:
            data = fh.read()
        if data != to_le_bytes(v):
            die(f"{rel}: bytes differ from the re-derived unit-year")
        stored = array("d")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        vmin, vmax = min(stored), max(stored)
        if vmin == vmax or len(set(stored)) < 2:
            die(f"{rel}: constant sample")
        zeros = sum(1 for x in stored if x == 0.0)
        if zeros / len(stored) >= MAX_TOP_SHARE:
            die(f"{rel}: zero share {zeros / len(stored):.3f}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data), "value_count": len(data) // 8, "plant_id_epa": plant,
            "emissions_unit_id_epa": unit.decode("utf-8", "replace"), "year": year,
            "first_hour_utc": iso(t[0]), "last_hour_utc": iso(t[-1]), "unit_year_rows": rows_per[c],
            "null_hg_rows_dropped": nullhg_per[c], "non_measured_rows_dropped": rows_per[c] - nullhg_per[c] - n,
            "zero_count": zeros, "min": vmin, "max": vmax, "sha256": hashlib.sha256(data).hexdigest(),
        }
        for k, want in checks.items():
            if row.get(k) != want:
                die(f"{rel}: index field {k}={row.get(k)!r}, expected {want!r}")
        if len(stored) < MIN_VALUES:
            die(f"{rel}: below {MIN_VALUES} values")
    extra = set(by_path) - expected
    if extra:
        die(f"index has {len(extra)} unexpected rows, e.g. {sorted(extra)[:3]}")
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in os.listdir(sdir)}
    if on_disk != expected:
        die(f"{len(on_disk ^ expected)} stray or missing sample files")
    sdirs = os.listdir(os.path.join(a.data_root, "samples", DATASET_ID))
    if sdirs != [SERIES_ID]:
        die(f"unexpected series directories {sdirs}")
    series_m = {s["id"]: s for s in manifest.get("series", [])}
    sm = series_m.get(SERIES_ID)
    if sm is None or sm.get("role") != "primary":
        die(f"manifest lacks primary series {SERIES_ID}")
    size = sum(r["sample_size_bytes"] for r in idx)
    if sm.get("sample_count") != len(idx) or sm.get("total_size_bytes") != size:
        die(f"manifest: sample_count/total_size_bytes {sm.get('sample_count')}/{sm.get('total_size_bytes')} "
            f"!= realized {len(idx)}/{size}")
    vals = sorted(r["value_count"] for r in idx)
    n = len(vals)
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    total_values = sum(vals)
    if not ((total_values >= 10_000 or size >= 100_000) and median >= 1000):
        die(f"acceptance floor not met: values={total_values} bytes={size} median={median}")
    if size > 1_000_000_000:
        die(f"primary output {size} exceeds 1 GB")
    print(f"verify_ok samples={n} primary_values={total_values} primary_bytes={size} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("describe")
    for k in ("key", "size", "etag", "footer"):
        p.add_argument(k)
    for name in ("plan", "check"):
        p = sub.add_parser(name)
        p.add_argument("resources")
        p.add_argument("downloads")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"describe": cmd_describe, "plan": cmd_plan, "check": cmd_check,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
