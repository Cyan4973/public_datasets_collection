"""PUDL out_vcerare__hourly_available_capacity_factor -> one float64 sample per
place-year: the 8,760-hour capacity_factor_solar_pv profile of one county (or
lake) of report year 2023, ordered by hour_of_year.

Subcommands (all local; discover.sh feeds `describe` with curl output):
  describe KEY SIZE ETAG FOOTER         print the resources.tsv row
  plan RESOURCES DOWNLOADS              print "name<TAB>start<TAB>end<TAB>len" per needed chunk
  check RESOURCES DOWNLOADS             decode + validate the downloaded chunks
  build ...                             emit samples, index and ingest stats
  verify ...                            independent re-derivation and checks
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vcepq  # noqa: E402

DATASET_ID = "pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64"
SERIES_ID = "capacity_factor_solar_pv"
YEAR, HOUR, STATE, PLACE, FIPS, CF = (
    "report_year",
    "hour_of_year",
    "state",
    "place_name",
    "county_id_fips",
    "capacity_factor_solar_pv",
)
COLUMNS = [YEAR, HOUR, STATE, PLACE, FIPS, CF]
KEY_COLUMNS = (YEAR, HOUR, STATE, PLACE)  # a null in these is fatal
EXPECTED_TYPES = {YEAR: vcepq.INT64, HOUR: vcepq.INT64, STATE: vcepq.BYTE_ARRAY, PLACE: vcepq.BYTE_ARRAY,
                  FIPS: vcepq.BYTE_ARRAY, CF: vcepq.DOUBLE}
TARGET_YEAR = 2023
HOURS = 8760
MAX_TOP_SHARE = 0.8  # place-years where one value covers >= 80% of the hours are dropped as degenerate
LITTLE = sys.byteorder == "little"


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
            if len(f) != 10:
                die(f"bad resources.tsv line: {line!r}")
            rows.append({"key": f[0], "size": int(f[1]), "etag": f[2], "footer_len": int(f[3]),
                         "footer_sha256": f[4], "num_rows": int(f[5]), "num_row_groups": int(f[6]),
                         "report_year": int(f[7]), "selected_row_groups": int(f[8]), "chunk_bytes": int(f[9])})
    if len(rows) != 1:
        die("resources.tsv must list exactly one object")
    if rows[0]["report_year"] != TARGET_YEAR:
        die(f"resources.tsv report_year {rows[0]['report_year']} != {TARGET_YEAR}")
    return rows[0]


def _year_range(meta, rg):
    """(min, max) report_year of a row group from its column-chunk statistics."""
    for cc in meta[4][rg][1]:
        md = cc[3]
        if [p.decode() for p in md[3]] == [YEAR]:
            st = md.get(12) or {}
            lo = st.get(6, st.get(2))  # min_value (fallback: deprecated min)
            hi = st.get(5, st.get(1))  # max_value (fallback: deprecated max)
            if lo is None or hi is None or len(lo) != 8 or len(hi) != 8:
                die(f"rg{rg}: report_year chunk lacks INT64 min/max statistics")
            return struct.unpack("<q", lo)[0], struct.unpack("<q", hi)[0]
    die(f"rg{rg}: no report_year column chunk")


def footer_meta(path, expect=None):
    """Parse the footer; return (meta, selected, max_def) where selected is a
    list of (rg, num_rows, {col: chunk info}) for the row groups whose
    report_year statistics cover TARGET_YEAR."""
    tail = open(path, "rb").read()
    meta = vcepq.read_footer(tail)
    leaves = vcepq.schema_leaves(meta)
    for name, ptype in EXPECTED_TYPES.items():
        if name not in leaves:
            die(f"{path}: schema lacks column {name}")
        if leaves[name][0] != ptype:
            die(f"{path}: column {name} has physical type {leaves[name][0]}, expected {ptype}")
        if leaves[name][1] not in (0, 1):
            die(f"{path}: column {name} is repeated")
    chunks = vcepq.column_chunks(meta, COLUMNS)
    if sum(nr for nr, _ in chunks) != meta[3]:
        die(f"{path}: row-group rows do not sum to num_rows")
    selected = []
    for rg, (nr, cols) in enumerate(chunks):
        lo, hi = _year_range(meta, rg)
        if lo > hi:
            die(f"rg{rg}: report_year min {lo} > max {hi}")
        if not lo <= TARGET_YEAR <= hi:
            continue
        for name, c in cols.items():
            if c["num_values"] != nr:
                die(f"{path}: rg{rg} {name} chunk has {c['num_values']} values for a {nr}-row group")
            if c["type"] != EXPECTED_TYPES[name]:
                die(f"{path}: rg{rg} {name} chunk type {c['type']}")
        selected.append((rg, nr, cols))
    if not selected:
        die(f"{path}: no row group covers report_year {TARGET_YEAR}")
    rgs = [s[0] for s in selected]
    if rgs != list(range(rgs[0], rgs[-1] + 1)):
        die(f"{path}: row groups covering {TARGET_YEAR} are not contiguous")
    if expect is not None:
        if len(tail) != expect["footer_len"] + 8:
            die(f"{path}: footer length {len(tail) - 8} != pinned {expect['footer_len']}")
        if hashlib.sha256(tail).hexdigest() != expect["footer_sha256"]:
            die(f"{path}: footer sha256 differs from pinned value")
        if meta[3] != expect["num_rows"] or len(chunks) != expect["num_row_groups"]:
            die(f"{path}: rows/row groups {meta[3]}/{len(chunks)} != pinned")
        if len(selected) != expect["selected_row_groups"]:
            die(f"{path}: {len(selected)} row groups cover {TARGET_YEAR}, pinned {expect['selected_row_groups']}")
        cb = sum(c["length"] for _, _, cols in selected for c in cols.values())
        if cb != expect["chunk_bytes"]:
            die(f"{path}: needed column-chunk bytes {cb} != pinned {expect['chunk_bytes']}")
    max_def = {name: leaves[name][1] for name in COLUMNS}  # repetition 1 = OPTIONAL -> max_def 1
    return meta, selected, max_def


def chunk_name(rg, col):
    return f"rg{rg:04d}.{col}.bin"


def cmd_describe(a):
    meta, selected, _ = footer_meta(a.footer)
    tail = open(a.footer, "rb").read()
    cb = sum(c["length"] for _, _, cols in selected for c in cols.values())
    per_col = {n: sum(cols[n]["length"] for _, _, cols in selected) for n in COLUMNS}
    print(f"# created_by={meta.get(6, b'').decode(errors='replace')} row_groups={selected[0][0]}..{selected[-1][0]} "
          f"rows={sum(nr for _, nr, _ in selected)} per_column_bytes={per_col}", file=sys.stderr)
    print("\t".join(str(x) for x in (a.key, a.size, a.etag, len(tail) - 8, hashlib.sha256(tail).hexdigest(),
                                      meta[3], len(meta[4]), TARGET_YEAR, len(selected), cb)))


def cmd_plan(a):
    r = load_resources(a.resources)
    _, selected, _ = footer_meta(os.path.join(a.downloads, "footer.bin"), r)
    for rg, _nr, cols in selected:
        for col in COLUMNS:
            c = cols[col]
            if c["start"] < 4 or c["start"] + c["length"] > r["size"] - r["footer_len"] - 8:
                die(f"rg{rg} {col}: chunk range outside the data region")
            print(f"{chunk_name(rg, col)}\t{c['start']}\t{c['start'] + c['length'] - 1}\t{c['length']}")


# ---------------------------------------------------------------- decode ----


def decode_rg(downloads, rg, nr, cols, max_def, stats=None):
    out = {}
    for col in COLUMNS:
        with open(os.path.join(downloads, chunk_name(rg, col)), "rb") as fh:
            buf = fh.read()
        defs, vals = vcepq.decode_chunk(buf, cols[col], max_def[col], stats)
        if len(defs) != nr:
            die(f"rg{rg} {col}: decoded {len(defs)} rows, expected {nr}")
        if len(vals) == nr:
            out[col] = vals
        else:
            if col in KEY_COLUMNS:
                die(f"rg{rg}: key column {col} has {nr - len(vals)} nulls")
            it = iter(vals)
            out[col] = [next(it) if d else None for d in defs]
    return out


def iter_row_groups(downloads, res, stats=None):
    """Yield per selected row group (rg, nr, {col: per-row sequence, None = null})."""
    _, selected, max_def = footer_meta(os.path.join(downloads, "footer.bin"), res)
    for rg, nr, cols in selected:
        yield rg, nr, decode_rg(downloads, rg, nr, cols, max_def, stats)


def bad_value(x):
    """True for values the policy rejects (NaN, infinities, negatives; -0.0 is not negative)."""
    return x != x or x < 0 or x == math.inf


def top_share(v):
    counts = {}
    for x in v:
        counts[x] = counts.get(x, 0) + 1
    return max(counts.values()) / len(v)


def policy(nulls, v):
    """None if the place-year is kept, else the drop reason (duplicates are handled after)."""
    if nulls:
        return "contains_null"
    if any(bad_value(x) for x in v):
        return "invalid_value"
    if min(v) == max(v):
        return "constant"
    if top_share(v) >= MAX_TOP_SHARE:
        return "dominant_value"
    return None


def safe(b):
    out = []
    for byte in b:
        ch = chr(byte)
        if ch.isascii() and (ch.isalnum() or ch == "-"):
            out.append(ch)
        else:
            out.append(f"~{byte:02X}")
    return "".join(out) or "~"


def rel_path(state, place, fips):
    f = fips.decode("ascii") if fips is not None else "nofips"
    return f"samples/{DATASET_ID}/{SERIES_ID}/{TARGET_YEAR}_{safe(state)}_{safe(f.encode())}_{safe(place)}.f64"


def to_le_bytes(arr):
    if LITTLE:
        return arr.tobytes()
    b = array(arr.typecode, arr)
    b.byteswap()
    return b.tobytes()


def txt(b):
    return None if b is None else b.decode("utf-8", "replace")


# ----------------------------------------------------------------- build ----


def collect(downloads, res, decode_stats=None):
    """Return (counters, {(state, place): group}); a group holds the hours and
    values of report_year TARGET_YEAR in file order, its fips values and null count."""
    cnt = {"rows_decoded": 0, "rows_other_year": 0, "rows_target_year": 0, "rows_null_cf": 0,
           "row_groups_decoded": 0, "row_groups_mixed_year": 0}
    groups = {}
    for _rg, nr, d in iter_row_groups(downloads, res, decode_stats):
        cnt["rows_decoded"] += nr
        cnt["row_groups_decoded"] += 1
        years = d[YEAR]
        if min(years) != max(years):
            cnt["row_groups_mixed_year"] += 1
        for y, h, s, p, f, v in zip(years, d[HOUR], d[STATE], d[PLACE], d[FIPS], d[CF]):
            if y != TARGET_YEAR:
                cnt["rows_other_year"] += 1
                continue
            cnt["rows_target_year"] += 1
            k = (s, p)
            g = groups.get(k)
            if g is None:
                g = groups[k] = {"h": array("q"), "v": array("d"), "nulls": 0, "fips": set()}
            g["fips"].add(f)
            g["h"].append(h)
            if v is None:
                g["nulls"] += 1
                g["v"].append(0.0)  # placeholder; place-years with nulls are dropped
                cnt["rows_null_cf"] += 1
            else:
                g["v"].append(v)
    return cnt, groups


def order_group(key, g):
    """Order a place-year by hour_of_year (stable); require hours exactly 1..8760."""
    h, v = g["h"], g["v"]
    reordered = any(h[i] <= h[i - 1] for i in range(1, len(h)))
    if reordered:
        perm = sorted(range(len(h)), key=h.__getitem__)
        h = array("q", (h[i] for i in perm))
        v = array("d", (v[i] for i in perm))
    if len(h) != HOURS or h[0] != 1 or h[-1] != HOURS or any(h[i] != i + 1 for i in range(HOURS)):
        die(f"{key}: hours are not exactly 1..{HOURS} (n={len(h)}, first={h[0] if h else None}, "
            f"last={h[-1] if h else None})")
    if len(g["fips"]) != 1:
        die(f"{key}: place-year has several county_id_fips values {sorted(map(str, g['fips']))}")
    return v, reordered


def cmd_build(a):
    res = load_resources(a.resources)
    os.makedirs(os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID), exist_ok=True)
    dstats = {}
    cnt, groups = collect(a.downloads, res, dstats)
    dropped = {"contains_null": [], "invalid_value": [], "constant": [], "dominant_value": [],
               "duplicate_profile": []}
    reordered = 0
    kept = []  # (key, fips, values, bytes)
    first_by_sha = {}
    for key in sorted(groups):
        g = groups[key]
        v, ro = order_group(key, g)
        reordered += ro
        fips = next(iter(g["fips"]))
        label = {"state": txt(key[0]), "place_name": txt(key[1]), "county_id_fips": txt(fips)}
        why = policy(g["nulls"], v)
        if why is not None:
            dropped[why].append(dict(label, null_hours=g["nulls"]))
            continue
        data = to_le_bytes(v)
        sha = hashlib.sha256(data).hexdigest()
        if sha in first_by_sha:
            k0 = kept[first_by_sha[sha]]
            dropped["duplicate_profile"].append(dict(label, duplicate_of=rel_path(k0[0][0], k0[0][1], k0[1])))
            k0[4].append(dict(label))
            continue
        first_by_sha[sha] = len(kept)
        kept.append((key, fips, v, data, []))
    index_rows = []
    for (state, place), fips, v, data, dups in kept:
        rel = rel_path(state, place, fips)
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(data)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
            "value_count": len(v), "report_year": TARGET_YEAR, "state": txt(state), "place_name": txt(place),
            "county_id_fips": txt(fips), "first_hour_of_year": 1, "last_hour_of_year": HOURS,
            "zero_count": sum(1 for x in v if x == 0.0), "above_one_count": sum(1 for x in v if x > 1.0),
            "min": min(v), "max": max(v), "sha256": hashlib.sha256(data).hexdigest(),
            "identical_profile_places_dropped": [f"{d['state']}/{d['place_name']}" for d in dups],
        })
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    zero_share = sorted(r["zero_count"] / r["value_count"] for r in index_rows)
    total_vals = sum(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID, "report_year": TARGET_YEAR, "hours_per_sample": HOURS,
        "max_top_value_share": MAX_TOP_SHARE, "counters": cnt, "decode": dstats,
        "place_years_total": len(groups), "place_years_kept": len(index_rows),
        "place_years_dropped": {k: len(v) for k, v in dropped.items()}, "dropped_detail": dropped,
        "place_years_reordered_by_hour": reordered,
        "place_years_without_fips": sum(1 for g in groups.values() if None in g["fips"]),
        "series_totals": {"sample_count": len(index_rows), "values": total_vals,
                          "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
                          "zero_values": sum(r["zero_count"] for r in index_rows),
                          "above_one_values": sum(r["above_one_count"] for r in index_rows),
                          "max": max(r["max"] for r in index_rows) if index_rows else None,
                          "max_zero_share": zero_share[-1] if zero_share else None,
                          "median_zero_share": zero_share[len(zero_share) // 2] if zero_share else None},
    }
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("counters " + json.dumps(cnt, sort_keys=True))
    print("dropped " + json.dumps(stats["place_years_dropped"], sort_keys=True) + f" reordered={reordered}")
    print("series_totals " + json.dumps(stats["series_totals"], sort_keys=True))


# ----------------------------------------------------------------- check ----


def cmd_check(a):
    """Download-time semantic validation: every selected chunk decodes and
    the target year looks like a full 8,760-hour panel of US places.
    Chunks that fail to decode are deleted so the next run refetches them."""
    res = load_resources(a.resources)
    _, selected, max_def = footer_meta(os.path.join(a.downloads, "footer.bin"), res)
    bad = []
    places = set()
    rows_y = 0
    nulls = 0
    vmax = 0.0
    invalid = 0
    dstats = {}
    for rg, nr, cols in selected:
        try:
            d = decode_rg(a.downloads, rg, nr, cols, max_def, dstats)
        except vcepq.ParquetError as exc:
            print(f"rg{rg}: decode failed: {exc}")
            bad.append(rg)
            continue
        for y, s, p, h, v in zip(d[YEAR], d[STATE], d[PLACE], d[HOUR], d[CF]):
            if y != TARGET_YEAR:
                continue
            if not 1 <= h <= HOURS:
                die(f"rg{rg}: hour_of_year {h} outside 1..{HOURS}")
            rows_y += 1
            places.add((s, p))
            if v is None:
                nulls += 1
            elif bad_value(v):
                invalid += 1
            elif v > vmax:
                vmax = v
    if bad:
        for rg in bad:
            for col in COLUMNS:
                try:
                    os.remove(os.path.join(a.downloads, chunk_name(rg, col)))
                except FileNotFoundError:
                    pass
        die(f"{len(bad)} row groups failed to decode (chunks removed): {bad[:10]}")
    if rows_y != len(places) * HOURS:
        die(f"{rows_y} rows of {TARGET_YEAR} for {len(places)} places, expected {HOURS} hours each")
    if len(places) < 3000:
        die(f"only {len(places)} places in {TARGET_YEAR}; payload looks wrong")
    if not 0.5 < vmax < 1.2:
        die(f"maximum capacity factor {vmax} outside the expected range")
    print(f"check=ok rows_{TARGET_YEAR}={rows_y} places={len(places)} null_cf={nulls} invalid_cf={invalid} "
          f"max_cf={vmax} decode={json.dumps(dstats, sort_keys=True)}")


# ---------------------------------------------------------------- verify ----


def rederive(downloads, res):
    """Independent re-derivation: each (state, place) of the target year gets
    an 8,760-slot array filled by hour_of_year (build instead appends in file
    order and sorts). A repeated or out-of-range hour is fatal. Same
    missing-value policy: a null capacity factor marks the place-year."""
    slots = {}
    nulls = {}
    fips = {}
    for _rg, nr, d in iter_row_groups(downloads, res):
        yc, hc, sc, pc, fc, vc = d[YEAR], d[HOUR], d[STATE], d[PLACE], d[FIPS], d[CF]
        for i in range(nr):
            if yc[i] != TARGET_YEAR:
                continue
            k = (sc[i], pc[i])
            s = slots.get(k)
            if s is None:
                s = slots[k] = [array("d", bytes(8 * HOURS)), bytearray(HOURS)]
                nulls[k] = 0
                fips[k] = set()
            h = hc[i]
            if not 1 <= h <= HOURS:
                die(f"verify: {k} hour {h} out of range")
            if s[1][h - 1]:
                die(f"verify: {k} hour {h} repeated")
            s[1][h - 1] = 1
            fips[k].add(fc[i])
            v = vc[i]
            if v is None:
                nulls[k] += 1
            else:
                s[0][h - 1] = v
    for k, s in slots.items():
        if s[1].count(1) != HOURS:
            die(f"verify: {k} covers {s[1].count(1)} of {HOURS} hours")
        if len(fips[k]) != 1:
            die(f"verify: {k} has several fips values")
    return slots, nulls, fips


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
    slots, nulls, fips = rederive(a.downloads, res)
    expected = {}
    seen_sha = {}
    for key in sorted(slots):
        v = slots[key][0]
        if nulls[key]:
            continue
        if any(x != x or x < 0 or x == math.inf for x in v):
            continue
        if min(v) == max(v):
            continue
        cnts = {}
        for x in v:
            cnts[x] = cnts.get(x, 0) + 1
        if max(cnts.values()) / HOURS >= MAX_TOP_SHARE:
            continue
        data = to_le_bytes(v)
        sha = hashlib.sha256(data).hexdigest()
        f = next(iter(fips[key]))
        if sha in seen_sha:
            expected[seen_sha[sha]]["dups"].append(f"{txt(key[0])}/{txt(key[1])}")
            continue
        rel = rel_path(key[0], key[1], f)
        if rel in expected:
            die(f"verify: sample path collision {rel}")
        seen_sha[sha] = rel
        expected[rel] = {"key": key, "fips": f, "data": data, "sha": sha, "dups": []}
    for rel, e in expected.items():
        row = by_path.get(rel)
        if row is None:
            die(f"missing index row for {rel}")
        with open(os.path.join(a.data_root, rel), "rb") as fh:
            data = fh.read()
        if data != e["data"]:
            die(f"{rel}: bytes differ from the re-derived place-year")
        stored = array("d")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        if len(stored) != HOURS:
            die(f"{rel}: {len(stored)} values, expected {HOURS}")
        vmin, vmax = min(stored), max(stored)
        if vmin == vmax or len(set(stored)) < 2:
            die(f"{rel}: constant sample")
        zeros = sum(1 for x in stored if x == 0.0)
        if zeros / HOURS >= MAX_TOP_SHARE:
            die(f"{rel}: zero share {zeros / HOURS:.3f}")
        if vmin < 0 or any(x != x for x in stored):
            die(f"{rel}: negative or NaN value")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data), "value_count": len(data) // 8, "report_year": TARGET_YEAR,
            "state": txt(e["key"][0]), "place_name": txt(e["key"][1]), "county_id_fips": txt(e["fips"]),
            "first_hour_of_year": 1, "last_hour_of_year": HOURS, "zero_count": zeros,
            "above_one_count": sum(1 for x in stored if x > 1.0), "min": vmin, "max": vmax,
            "sha256": hashlib.sha256(data).hexdigest(), "identical_profile_places_dropped": e["dups"],
        }
        for k, want in checks.items():
            if row.get(k) != want:
                die(f"{rel}: index field {k}={row.get(k)!r}, expected {want!r}")
    extra = set(by_path) - set(expected)
    if extra:
        die(f"index has {len(extra)} unexpected rows, e.g. {sorted(extra)[:3]}")
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in os.listdir(sdir)}
    if on_disk != set(expected):
        die(f"{len(on_disk ^ set(expected))} stray or missing sample files")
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
    total_values = sum(r["value_count"] for r in idx)
    all_zero = sum(r["zero_count"] for r in idx)
    if all_zero / total_values >= MAX_TOP_SHARE:
        die(f"series zero share {all_zero / total_values:.3f}")
    if not ((total_values >= 10_000 or size >= 100_000) and HOURS >= 1000) or len(idx) < 50:
        die(f"acceptance floor not met: values={total_values} bytes={size} samples={len(idx)}")
    if size > 1_000_000_000:
        die(f"primary output {size} exceeds 1 GB")
    print(f"verify_ok samples={len(idx)} primary_values={total_values} primary_bytes={size} "
          f"zero_share={all_zero / total_values:.4f}")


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
