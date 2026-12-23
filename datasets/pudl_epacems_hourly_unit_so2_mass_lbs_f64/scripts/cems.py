"""PUDL core_epacems__hourly_emissions -> per emissions-unit-year hourly
so2_mass_lbs float64 samples (EPA Part 75 SO2 CEMS regime only).

Subcommands (all local; discover.sh / download.sh feed them curl output):
  describe KEY SIZE ETAG FOOTER         print the resources.tsv row
  plan RESOURCES DOWNLOADS              print "name<TAB>start<TAB>end<TAB>len" per needed byte span
  accept BATCH DOWNLOADS ETAG SIZE      validate one curl batch (headers + lengths), keep good spans
  check RESOURCES DOWNLOADS             decode + validate the downloaded spans
  build ...                             emit samples, index and ingest stats
  verify ...                            independent re-derivation and checks

Record: (plant_id_epa, emissions_unit_id_epa, year) for reporting years
YEAR_LO..YEAR_HI. Row policy: keep hours with so2_mass_measurement_code ==
b'Measured' and a non-null finite so2_mass_lbs. Unit-year policy (pre-declared,
see README): >= MIN_VALUES kept hours; not constant; at least half of the kept
hours carry heat_content_mmbtu > 0; median hourly SO2 rate so2/heat >=
MIN_RATE lb/mmBtu (the Part 75 Appendix D pipeline-gas default is 0.0006
lb/mmBtu); constant-rate persistence < MAX_PERSIST (share of consecutive heat
hours whose SO2 equals the previous hour's so2/heat rate times this hour's heat
within 0.06 lb + 0.2%, the signature of Appendix D fuel-based calculation);
no single value covering >= MAX_TOP_SHARE of the kept hours; and, applied last,
lattice_0p1_share (share of kept values x with round(x, 1) == x) >=
MIN_LATTICE_0P1_SHARE, so the series is one 0.1-lb reporting lattice
(unit-years reported on the 0.001-lb lattice, purely or in blocks, are dropped
as fine_or_mixed_reporting_lattice).
"""

from __future__ import annotations

import argparse
import datetime
import decimal
import hashlib
import itertools
import json
import math
import os
import statistics
import struct
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cemspq  # noqa: E402

DATASET_ID = "pudl_epacems_hourly_unit_so2_mass_lbs_f64"
SERIES_ID = "so2_mass_lbs"
PLANT, UNIT, YEAR, TIME, SO2, CODE, HEAT = (
    "plant_id_epa",
    "emissions_unit_id_epa",
    "year",
    "operating_datetime_utc",
    "so2_mass_lbs",
    "so2_mass_measurement_code",
    "heat_content_mmbtu",
)
COLUMNS = [PLANT, UNIT, YEAR, TIME, SO2, CODE, HEAT]
KEYCOLS = (PLANT, UNIT, YEAR, TIME)
EXPECTED_TYPES = {PLANT: cemspq.INT64, UNIT: cemspq.BYTE_ARRAY, YEAR: cemspq.INT64, TIME: cemspq.INT64,
                  SO2: cemspq.DOUBLE, CODE: cemspq.BYTE_ARRAY, HEAT: cemspq.DOUBLE}
YEAR_LO, YEAR_HI = 2018, 2025
MAX_SPAN_GAP = 16384  # needed chunks of a row group closer than this are fetched as one range
KEEP_CODE = b"Measured"
MIN_VALUES = 1000
MIN_HEAT_SHARE = 0.5
MIN_RATE = 0.01  # lb SO2 per mmBtu (median over heat hours)
MAX_PERSIST = 0.5
MAX_TOP_SHARE = 0.5
MIN_LATTICE_0P1_SHARE = 0.95  # share of kept values on the 0.1-lb reporting lattice
LITTLE = sys.byteorder == "little"
EPOCH = datetime.datetime(1970, 1, 1)
DROP_REASONS = ("below_min_values", "constant", "insufficient_heat_input", "low_so2_rate_default_regime",
                "constant_rate_calculated", "dominant_value", "fine_or_mixed_reporting_lattice")


def die(msg):
    raise SystemExit(f"ERROR: {msg}")


# ------------------------------------------------------------- resources ----

RES_FIELDS = ("key", "size", "etag", "footer_len", "footer_sha256", "num_rows", "num_row_groups", "year_lo",
              "year_hi", "selected_row_groups", "selected_rows", "span_count", "span_bytes")


def load_resources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != len(RES_FIELDS):
                die(f"bad resources.tsv line: {line!r}")
            r = dict(zip(RES_FIELDS, f))
            for k in RES_FIELDS[1:]:
                if k not in ("etag", "footer_sha256"):
                    r[k] = int(r[k])
            rows.append(r)
    if len(rows) != 1:
        die("resources.tsv must list exactly one object")
    r = rows[0]
    if (r["year_lo"], r["year_hi"]) != (YEAR_LO, YEAR_HI):
        die("resources.tsv year range differs from the code constants")
    return r


def footer_meta(path, expect=None):
    """Parse and validate the footer; return (meta, selected, max_def) where
    selected is a list of (rg, num_rows, cols, spans) for the row groups whose
    year statistics intersect YEAR_LO..YEAR_HI."""
    tail = open(path, "rb").read()
    meta = cemspq.read_footer(tail)
    leaves = cemspq.schema_leaves(meta)
    for name, ptype in EXPECTED_TYPES.items():
        if name not in leaves:
            die(f"{path}: schema lacks column {name}")
        if leaves[name][0] != ptype:
            die(f"{path}: column {name} has physical type {leaves[name][0]}, expected {ptype}")
        if leaves[name][1] not in (0, 1):
            die(f"{path}: column {name} is repeated")
    chunks = cemspq.column_chunks(meta, COLUMNS)
    if sum(nr for nr, _ in chunks) != meta[3]:
        die(f"{path}: row-group rows do not sum to num_rows")
    prev_max = None
    selected = []
    for rg, (nr, cols) in enumerate(chunks):
        for name, c in cols.items():
            if c["num_values"] != nr:
                die(f"{path}: rg{rg} {name} chunk has {c['num_values']} values for a {nr}-row group")
            if c["type"] != EXPECTED_TYPES[name]:
                die(f"{path}: rg{rg} {name} chunk type {c['type']}")
        y = cols[YEAR]
        if "stat_min" not in y:
            die(f"{path}: rg{rg} year chunk has no statistics")
        ymin, ymax = y["stat_min"], y["stat_max"]
        if ymin > ymax or (prev_max is not None and ymin < prev_max):
            die(f"{path}: rg{rg} year range {ymin}..{ymax} breaks the file's year ordering")
        prev_max = ymax
        if ymax < YEAR_LO or ymin > YEAR_HI:
            continue
        order = sorted(COLUMNS, key=lambda n: cols[n]["start"])
        spans = []
        for name in order:
            c = cols[name]
            if spans and c["start"] - (spans[-1]["start"] + spans[-1]["length"]) <= MAX_SPAN_GAP:
                s = spans[-1]
                if c["start"] < s["start"] + s["length"]:
                    die(f"{path}: rg{rg} overlapping column chunks")
                s["length"] = c["start"] + c["length"] - s["start"]
                s["cols"].append(name)
            else:
                spans.append({"start": c["start"], "length": c["length"], "cols": [name]})
        selected.append((rg, nr, cols, spans))
    if not selected:
        die(f"{path}: no row group covers {YEAR_LO}..{YEAR_HI}")
    if expect is not None:
        if len(tail) != expect["footer_len"] + 8:
            die(f"{path}: footer length {len(tail) - 8} != pinned {expect['footer_len']}")
        if hashlib.sha256(tail).hexdigest() != expect["footer_sha256"]:
            die(f"{path}: footer sha256 differs from pinned value")
        if meta[3] != expect["num_rows"] or len(chunks) != expect["num_row_groups"]:
            die(f"{path}: rows/row groups {meta[3]}/{len(chunks)} != pinned")
        got = (len(selected), sum(nr for _, nr, _, _ in selected), sum(len(s) for *_, s in selected),
               sum(sp["length"] for *_, s in selected for sp in s))
        want = (expect["selected_row_groups"], expect["selected_rows"], expect["span_count"], expect["span_bytes"])
        if got != want:
            die(f"{path}: selected row groups/rows/spans/bytes {got} != pinned {want}")
        for _, _, _, spans in selected:
            for sp in spans:
                if sp["start"] < 4 or sp["start"] + sp["length"] > expect["size"] - expect["footer_len"] - 8:
                    die("span outside the data region")
    max_def = {name: leaves[name][1] for name in COLUMNS}
    return meta, selected, max_def


def span_name(rg, k):
    return f"rg{rg:05d}.s{k}.bin"


def cmd_describe(a):
    meta, selected, _ = footer_meta(a.footer)
    tail = open(a.footer, "rb").read()
    per_col = {n: sum(cols[n]["length"] for _, _, cols, _ in selected) for n in COLUMNS}
    span_bytes = sum(sp["length"] for *_, s in selected for sp in s)
    spans = sum(len(s) for *_, s in selected)
    layouts = sorted({"|".join("+".join(sp["cols"]) for sp in s) for *_, s in selected})
    print(f"# created_by={meta.get(6, b'').decode(errors='replace')} rgs={selected[0][0]}..{selected[-1][0]} "
          f"needed_column_bytes={sum(per_col.values())} per_column={per_col} span_layouts={layouts}", file=sys.stderr)
    print("\t".join(str(x) for x in (
        a.key, a.size, a.etag, len(tail) - 8, hashlib.sha256(tail).hexdigest(), meta[3], len(meta[4]),
        YEAR_LO, YEAR_HI, len(selected), sum(nr for _, nr, _, _ in selected), spans, span_bytes)))


def cmd_accept(a):
    """Validate one curl batch: for every planned span whose <name>.part and
    <name>.hdr exist, the last response must be 206 with the pinned ETag and a
    Content-Range of exactly start-end/object_size, and the body must hold
    exactly len bytes; accepted parts are renamed, rejected ones deleted.
    Prints accepted/rejected counts; exit status 0 even when some fail (the
    caller retries the missing spans)."""
    ok = bad = 0
    with open(a.batch, encoding="utf-8") as fh:
        for line in fh:
            name, start, end, ln = line.rstrip("\n").split("\t")
            dest = os.path.join(a.downloads, name)
            part, hdr = dest + ".part", dest + ".hdr"
            why = None
            try:
                with open(hdr, encoding="latin-1") as h:
                    blocks = h.read().replace("\r", "").strip().split("\n\n")
                lines = blocks[-1].split("\n")
                status = lines[0].split()
                fields = {}
                for x in lines[1:]:
                    if ":" in x:
                        k, v = x.split(":", 1)
                        fields[k.strip().lower()] = v.strip()
                if len(status) < 2 or status[1] != "206":
                    why = f"status {lines[0]!r}"
                elif fields.get("etag", "").strip('"') != a.etag:
                    why = f"etag {fields.get('etag')!r}"
                elif fields.get("content-range") != f"bytes {start}-{end}/{a.size}":
                    why = f"content-range {fields.get('content-range')!r}"
                elif os.path.getsize(part) != int(ln):
                    why = f"length {os.path.getsize(part)} != {ln}"
            except (OSError, IndexError) as e:
                why = f"missing response ({e.__class__.__name__})"
            if why is None:
                os.replace(part, dest)
                ok += 1
            else:
                bad += 1
                if bad <= 5:
                    print(f"reject {name}: {why}", file=sys.stderr)
                for p in (part,):
                    if os.path.exists(p):
                        os.remove(p)
            if os.path.exists(hdr):
                os.remove(hdr)
    print(f"accepted={ok} rejected={bad}")


def cmd_plan(a):
    r = load_resources(a.resources)
    _, selected, _ = footer_meta(os.path.join(a.downloads, "footer.bin"), r)
    for rg, _, _, spans in selected:
        for k, sp in enumerate(spans):
            print(f"{span_name(rg, k)}\t{sp['start']}\t{sp['start'] + sp['length'] - 1}\t{sp['length']}")


# ---------------------------------------------------------------- decode ----


def iter_row_groups(downloads, res, stats=None):
    """Yield (rg, num_rows, next_rg_year_min or None, cols) per selected row
    group; cols maps column -> (defs bytearray, present values)."""
    _, selected, max_def = footer_meta(os.path.join(downloads, "footer.bin"), res)
    for i, (rg, nr, cols, spans) in enumerate(selected):
        out = {}
        for k, sp in enumerate(spans):
            with open(os.path.join(downloads, span_name(rg, k)), "rb") as fh:
                buf = fh.read()
            if len(buf) != sp["length"]:
                die(f"{span_name(rg, k)}: {len(buf)} bytes, expected {sp['length']}")
            for col in sp["cols"]:
                c = cols[col]
                off = c["start"] - sp["start"]
                defs, vals = cemspq.decode_chunk(buf[off : off + c["length"]], c, max_def[col], stats)
                if len(defs) != nr:
                    die(f"rg{rg} {col}: decoded {len(defs)} rows, expected {nr}")
                out[col] = (defs, vals)
        for col in KEYCOLS:
            if len(out[col][1]) != nr:
                die(f"rg{rg}: primary-key column {col} has {nr - len(out[col][1])} nulls")
        nxt = selected[i + 1][2][YEAR]["stat_min"] if i + 1 < len(selected) else None
        yield rg, nr, nxt, out


def aligned(ref_defs, defs, vals):
    """Values of a column at the rows where ref_defs is set (None where null)."""
    if defs == ref_defs:
        return vals
    out = []
    j = 0
    for r, d in zip(ref_defs, defs):
        if d:
            if r:
                out.append(vals[j])
            j += 1
        elif r:
            out.append(None)
    return out


def code_label(c):
    return "<null>" if c is None else c.decode("utf-8", "replace")


def stream_unit_years(downloads, res, cnt, decode_stats=None):
    """Yield (key, group) for every unit-year of YEAR_LO..YEAR_HI, a reporting
    year at a time, once the file has moved past that year. group: kept
    times/values/heat (NaN = no heat) in file order and per-unit-year counts."""
    groups = {}
    by_code = {}
    isfinite = math.isfinite
    nan = math.nan
    for rg, nr, next_ymin, d in iter_row_groups(downloads, res, decode_stats):
        cnt["rows_total_selected_row_groups"] += nr
        cnt["row_groups"] += 1
        pl, un, yr, tm = d[PLANT][1], d[UNIT][1], d[YEAR][1], d[TIME][1]
        sdefs, svals = d[SO2]
        codes = aligned(sdefs, *d[CODE])
        heats = aligned(sdefs, *d[HEAT])
        pos = 0
        for (p, u, y), run in itertools.groupby(zip(pl, un, yr)):
            n = sum(1 for _ in run)
            if YEAR_LO <= y <= YEAR_HI:
                k = (p, u, y)
                g = groups.get(k)
                if g is None:
                    g = groups[k] = {"t": array("q"), "v": array("d"), "h": array("d"), "rows": 0, "null_so2": 0,
                                     "other_code": 0}
                g["rows"] += n
            else:
                cnt["rows_outside_years"] += n
            pos += n
        j = 0
        for i, present in enumerate(sdefs):
            if not present:
                y = yr[i]
                if YEAR_LO <= y <= YEAR_HI:
                    groups[(pl[i], un[i], y)]["null_so2"] += 1
                    by_code[("<so2 null>", True)] = by_code.get(("<so2 null>", True), 0) + 1
                continue
            s = svals[j]
            c = codes[j]
            h = heats[j]
            j += 1
            y = yr[i]
            if not (YEAR_LO <= y <= YEAR_HI):
                continue
            g = groups[(pl[i], un[i], y)]
            bk = (code_label(c), False)
            by_code[bk] = by_code.get(bk, 0) + 1
            if c != KEEP_CODE:
                g["other_code"] += 1
                continue
            if not isfinite(s):
                cnt["rows_nonfinite_dropped"] += 1
                g["other_code"] += 1
                continue
            if s < 0:
                cnt["rows_negative_kept"] += 1
            g["t"].append(tm[i])
            g["v"].append(s)
            g["h"].append(h if h is not None else nan)
            cnt["rows_kept_measured"] += 1
        if next_ymin is not None:
            done = sorted(k for k in groups if k[2] < next_ymin)
        else:
            done = sorted(groups)
        for k in done:
            yield k, groups.pop(k)
    cnt["rows_by_code"] = {f"{code}|{'so2_null' if isnull else 'so2'}": n for (code, isnull), n in sorted(by_code.items())}
    if groups:
        die("unit-years left after the last row group")


def order_group(g):
    """Sort a group's kept hours by time (stable); reject duplicate timestamps."""
    t, v, h = g["t"], g["v"], g["h"]
    out_of_order = sum(1 for i in range(1, len(t)) if t[i] <= t[i - 1])
    if out_of_order:
        perm = sorted(range(len(t)), key=t.__getitem__)
        t = array("q", (t[i] for i in perm))
        v = array("d", (v[i] for i in perm))
        h = array("d", (h[i] for i in perm))
    for i in range(1, len(t)):
        if t[i] == t[i - 1]:
            die(f"duplicate timestamp {t[i]} within a unit-year")
    return t, v, h, out_of_order


def rate_stats(v, h):
    """(heat_hours, median so2/heat rate, constant-rate persistence) over kept
    hours with heat_content_mmbtu > 0, in time order."""
    pairs = [(s, q) for s, q in zip(v, h) if q > 0]  # NaN > 0 is False
    if not pairs:
        return 0, None, None
    rates = sorted(s / q for s, q in pairs)
    n = len(rates)
    med = rates[n // 2] if n % 2 else (rates[n // 2 - 1] + rates[n // 2]) / 2
    if n < 2:
        return n, med, 0.0
    hits = 0
    for (s0, q0), (s1, q1) in zip(pairs, pairs[1:]):
        if abs(s1 - (s0 / q0) * q1) <= 0.06 + 0.002 * s1:
            hits += 1
    return n, med, hits / (n - 1)


def top_share(v):
    counts = {}
    for x in v:
        counts[x] = counts.get(x, 0) + 1
    return max(counts.values()) / len(v)


def policy(v, h):
    """(reason or None, heat_hours, median_rate, persistence)."""
    if len(v) < MIN_VALUES:
        return "below_min_values", None, None, None
    if min(v) == max(v):
        return "constant", None, None, None
    nh, med, per = rate_stats(v, h)
    if nh < MIN_HEAT_SHARE * len(v):
        return "insufficient_heat_input", nh, med, per
    if med < MIN_RATE:
        return "low_so2_rate_default_regime", nh, med, per
    if per >= MAX_PERSIST:
        return "constant_rate_calculated", nh, med, per
    if top_share(v) >= MAX_TOP_SHARE:
        return "dominant_value", nh, med, per
    return None, nh, med, per


def lattice_stats(v):
    """(lattice_0p1_share, off-lattice run lengths in time order). A value is
    on the 0.1-lb lattice when Python's correctly rounded round(x, 1) == x."""
    on = 0
    runs = []
    cur = 0
    for x in v:
        if round(x, 1) == x:
            on += 1
            if cur:
                runs.append(cur)
                cur = 0
        else:
            cur += 1
    if cur:
        runs.append(cur)
    return on / len(v), runs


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


def f32_exact(x):
    return struct.unpack("<f", struct.pack("<f", x))[0] == x if abs(x) < 3.0e38 else False


def run_summary(runs):
    """Distribution of consecutive off-lattice run lengths (nearest-rank quantiles)."""
    if not runs:
        return {"runs": 0}
    s = sorted(runs)
    q = lambda p: s[min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))]  # noqa: E731
    return {"runs": len(s), "values": sum(s), "median": q(0.5), "q90": q(0.9), "q99": q(0.99), "max": s[-1]}


def new_counters():
    return {"rows_total_selected_row_groups": 0, "rows_outside_years": 0, "rows_kept_measured": 0,
            "rows_nonfinite_dropped": 0, "rows_negative_kept": 0, "row_groups": 0}


# ----------------------------------------------------------------- build ----


def cmd_build(a):
    res = load_resources(a.resources)
    os.makedirs(os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID), exist_ok=True)
    dstats = {}
    cnt = new_counters()
    dropped = {r: 0 for r in DROP_REASONS}
    dropped_rows = {r: 0 for r in DROP_REASONS}
    dropped_examples = {r: [] for r in DROP_REASONS[2:]}
    reordered = 0
    kept_runs = []
    kept_longest = []
    index_rows = []
    per_year = {}
    unit_years = 0
    f32n = 0
    vals_total = 0
    for (plant, unit, year), g in stream_unit_years(a.downloads, res, cnt, dstats):
        unit_years += 1
        if not g["v"]:
            dropped["below_min_values"] += 1
            continue
        t, v, h, ooo = order_group(g)
        why, nh, med, per = policy(v, h)
        lat = runs = None
        if why is None:
            lat, runs = lattice_stats(v)
            if lat < MIN_LATTICE_0P1_SHARE:
                why = "fine_or_mixed_reporting_lattice"
        if why == "fine_or_mixed_reporting_lattice":
            dropped[why] += 1
            dropped_rows[why] += len(v)
            if len(dropped_examples[why]) < 400:
                dropped_examples[why].append({
                    "plant_id_epa": plant, "emissions_unit_id_epa": unit.decode("utf-8", "replace"), "year": year,
                    "values": len(v), "lattice_0p1_share": lat, "longest_off_lattice_run": max(runs, default=0)})
            continue
        if why is not None:
            dropped[why] += 1
            dropped_rows[why] += len(v)
            if why in dropped_examples and len(dropped_examples[why]) < 400:
                dropped_examples[why].append({
                    "plant_id_epa": plant, "emissions_unit_id_epa": unit.decode("utf-8", "replace"), "year": year,
                    "values": len(v), "heat_hours": nh, "median_rate": med, "persistence": per,
                    "top_share": round(top_share(v), 4), "median_value": sorted(v)[len(v) // 2]})
            continue
        if ooo:
            reordered += 1
        kept_runs.extend(runs)
        kept_longest.append(max(runs, default=0))
        data = to_le_bytes(v)
        rel = rel_path(plant, unit, year)
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(data)
        stored = array("d")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        zeros = sum(1 for x in stored if x == 0.0)
        f32n += sum(1 for x in stored if f32_exact(x))
        vals_total += len(stored)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
            "value_count": len(stored), "plant_id_epa": plant, "emissions_unit_id_epa": unit.decode("utf-8", "replace"),
            "year": year, "first_hour_utc": iso(t[0]), "last_hour_utc": iso(t[-1]),
            "unit_year_rows": g["rows"], "null_so2_rows_dropped": g["null_so2"],
            "non_measured_rows_dropped": g["other_code"], "heat_hours": nh,
            "median_so2_rate_lb_per_mmbtu": med, "constant_rate_persistence": per, "zero_count": zeros,
            "lattice_0p1_share": lat,
            "min": min(stored), "max": max(stored), "sha256": hashlib.sha256(data).hexdigest(),
        })
        py = per_year.setdefault(str(year), {"samples": 0, "values": 0})
        py["samples"] += 1
        py["values"] += len(v)
    index_rows.sort(key=lambda r: r["sample_path"])
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    counts = sorted(r["value_count"] for r in index_rows)
    zero_share = sorted(r["zero_count"] / r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID, "years": [YEAR_LO, YEAR_HI], "kept_measurement_code": KEEP_CODE.decode(),
        "policy": {"min_values": MIN_VALUES, "min_heat_share": MIN_HEAT_SHARE, "min_median_rate_lb_per_mmbtu": MIN_RATE,
                   "max_constant_rate_persistence": MAX_PERSIST, "max_top_value_share": MAX_TOP_SHARE,
                   "min_lattice_0p1_share": MIN_LATTICE_0P1_SHARE},
        "counters": cnt, "decode": dstats,
        "kept_off_lattice_runs": run_summary(kept_runs),
        "kept_longest_off_lattice_run_per_sample": run_summary(kept_longest),
        "kept_lattice_0p1_share": {
            "min": min((r["lattice_0p1_share"] for r in index_rows), default=None),
            "median": sorted(r["lattice_0p1_share"] for r in index_rows)[len(index_rows) // 2] if index_rows else None,
            "max_constant_rate_persistence": max((r["constant_rate_persistence"] for r in index_rows), default=None)},
        "unit_years_total": unit_years, "unit_years_kept": len(index_rows),
        "unit_years_dropped": dropped, "kept_hours_in_dropped_unit_years": dropped_rows,
        "dropped_unit_year_examples": dropped_examples, "kept_unit_years_reordered_by_time": reordered,
        "per_year": per_year,
        "float32_exact_fraction": (f32n / vals_total) if vals_total else None,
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
    print(f"float32_exact_fraction {stats['float32_exact_fraction']}")
    print("kept_off_lattice_runs " + json.dumps(stats["kept_off_lattice_runs"], sort_keys=True))
    print("kept_longest_off_lattice_run_per_sample "
          + json.dumps(stats["kept_longest_off_lattice_run_per_sample"], sort_keys=True))
    print("kept_lattice " + json.dumps(stats["kept_lattice_0p1_share"], sort_keys=True))
    print("per_year " + json.dumps(per_year, sort_keys=True))
    print("series_totals " + json.dumps(stats["series_totals"], sort_keys=True))


# ----------------------------------------------------------------- check ----


def cmd_check(a):
    """Download-time semantic validation of the fetched spans: every page of
    every needed column decodes, row counts match the footer, and the content
    has the expected scale (reporting years, Measured share, kept unit-years)."""
    res = load_resources(a.resources)
    dstats = {}
    cnt = new_counters()
    years = {}
    big = 0
    vals = 0
    for (_p, _u, y), g in stream_unit_years(a.downloads, res, cnt, dstats):
        years[y] = years.get(y, 0) + 1
        if len(g["v"]) >= MIN_VALUES:
            big += 1
            vals += len(g["v"])
    if cnt["rows_total_selected_row_groups"] != res["selected_rows"]:
        die(f"decoded {cnt['rows_total_selected_row_groups']} rows, pinned {res['selected_rows']}")
    if sorted(years) != list(range(YEAR_LO, YEAR_HI + 1)):
        die(f"reporting years present {sorted(years)}")
    if big < 3000 or vals < 15_000_000:
        die(f"only {big} unit-years / {vals} Measured hours reach {MIN_VALUES} hours; payload looks wrong")
    print(f"check=ok rows={cnt['rows_total_selected_row_groups']} kept_measured={cnt['rows_kept_measured']} "
          f"unit_years_by_year={json.dumps(years, sort_keys=True)} unit_years_ge_min={big} "
          f"decode={json.dumps(dstats, sort_keys=True)}")


# ---------------------------------------------------------------- verify ----


def rederive_year(rows):
    """Independent per-year re-derivation: flat kept-row arrays with a unit
    code per row, a stable counting sort by code, then an argsort by time
    inside each unit-year (build instead appends per-key arrays and reorders
    only when needed)."""
    codes, code_of, ft, fv, fh = rows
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
    sh = array("d", bytes(8 * len(fh)))
    for i, c in enumerate(code_of):
        j = offs[c]
        st[j] = ft[i]
        sv[j] = fv[i]
        sh[j] = fh[i]
        offs[c] = j + 1
    return counts, start, st, sv, sh


def verify_policy(v, h):
    """Same pre-declared policy as build, computed independently
    (statistics.median, explicit index loop for the persistence share)."""
    n = len(v)
    if n < MIN_VALUES or min(v) == max(v):
        return False, None, None, None
    idx = [i for i in range(n) if h[i] > 0]
    nh = len(idx)
    if nh < MIN_HEAT_SHARE * n:
        return False, None, None, None
    med = statistics.median([v[i] / h[i] for i in idx])
    if med < MIN_RATE:
        return False, None, None, None
    hits = 0
    for a, b in zip(idx, idx[1:]):
        if abs(v[b] - (v[a] / h[a]) * h[b]) <= 0.06 + 0.002 * v[b]:
            hits += 1
    per = hits / (nh - 1) if nh > 1 else 0.0
    if per >= MAX_PERSIST:
        return False, None, None, None
    cnts = {}
    for x in v:
        cnts[x] = cnts.get(x, 0) + 1
    if max(cnts.values()) / n >= MAX_TOP_SHARE:
        return False, None, None, None
    return True, nh, med, per


def verify_lattice_share(v):
    """Independent 0.1-lb lattice test (verify): a finite double is on the
    lattice when its shortest round-trip decimal string (repr) has at most one
    fractional digit, i.e. Decimal(repr(x)) has exponent >= -1."""
    on = 0
    for x in v:
        if decimal.Decimal(repr(x)).as_tuple().exponent >= -1:
            on += 1
    return on / len(v)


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
    expected = set()
    total_rows = 0
    per_year_rows = {}

    def flush(year, st):
        codes, code_of, ft, fv, fh, rows_per, null_per = st
        counts, start, srt_t, srt_v, srt_h = rederive_year((codes, code_of, ft, fv, fh))
        for key in sorted(codes):
            c = codes[key]
            lo, n = start[c], counts[c]
            t = srt_t[lo : lo + n]
            perm = sorted(range(n), key=lambda i: (t[i], i))
            t = array("q", (t[i] for i in perm))
            v = array("d", (srt_v[lo + i] for i in perm))
            hh = array("d", (srt_h[lo + i] for i in perm))
            for i in range(1, n):
                if t[i] <= t[i - 1]:
                    die(f"{key}: duplicate timestamp {t[i]}")
            keep, nh, med, per = verify_policy(v, hh)
            if not keep:
                continue
            lat = verify_lattice_share(v)
            if lat < MIN_LATTICE_0P1_SHARE:
                continue
            plant, unit, yr = key
            rel = rel_path(plant, unit, yr)
            expected.add(rel)
            row = by_path.get(rel)
            if row is None:
                die(f"missing index row for {rel}")
            with open(os.path.join(a.data_root, rel), "rb") as fh_:
                data = fh_.read()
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
                "emissions_unit_id_epa": unit.decode("utf-8", "replace"), "year": yr,
                "first_hour_utc": iso(t[0]), "last_hour_utc": iso(t[-1]), "unit_year_rows": rows_per[c],
                "null_so2_rows_dropped": null_per[c], "non_measured_rows_dropped": rows_per[c] - null_per[c] - n,
                "heat_hours": nh, "median_so2_rate_lb_per_mmbtu": med, "constant_rate_persistence": per,
                "zero_count": zeros, "min": vmin, "max": vmax, "sha256": hashlib.sha256(data).hexdigest(),
                "lattice_0p1_share": lat,
            }
            for k, want in checks.items():
                got = row.get(k)
                if k in ("median_so2_rate_lb_per_mmbtu", "constant_rate_persistence", "lattice_0p1_share"):
                    ok = got is not None and abs(got - want) <= 1e-12 * max(1.0, abs(want))
                else:
                    ok = got == want
                if not ok:
                    die(f"{rel}: index field {k}={got!r}, expected {want!r}")

    state = {}
    for rg, nr, next_ymin, d in iter_row_groups(a.downloads, res):
        total_rows += nr
        pl, un, yr, tm = d[PLANT][1], d[UNIT][1], d[YEAR][1], d[TIME][1]
        sdefs, svals = d[SO2]
        cdefs, cvals = d[CODE]
        hdefs, hvals = d[HEAT]
        si = ci = hi = 0
        for i in range(nr):
            s = c = h = None
            if sdefs[i]:
                s = svals[si]
                si += 1
            if cdefs[i]:
                c = cvals[ci]
                ci += 1
            if hdefs[i]:
                h = hvals[hi]
                hi += 1
            y = yr[i]
            if y < YEAR_LO or y > YEAR_HI:
                continue
            st = state.get(y)
            if st is None:
                st = state[y] = ({}, array("I"), array("q"), array("d"), array("d"), {}, {})
            codes, code_of, ft, fv, fh, rows_per, null_per = st
            key = (pl[i], un[i], y)
            cc = codes.get(key)
            if cc is None:
                cc = codes[key] = len(codes)
                rows_per[cc] = 0
                null_per[cc] = 0
            rows_per[cc] += 1
            if s is None:
                null_per[cc] += 1
                continue
            if c != KEEP_CODE or s != s or s in (math.inf, -math.inf):
                continue
            per_year_rows[y] = per_year_rows.get(y, 0) + 1
            code_of.append(cc)
            ft.append(tm[i])
            fv.append(s)
            fh.append(h if h is not None else math.nan)
        if si != len(svals) or ci != len(cvals) or hi != len(hvals):
            die(f"rg{rg}: definition levels and value counts disagree")
        # the footer check guarantees year-ordered row groups: years below the
        # next row group's minimum are complete
        for oy in sorted(k for k in state if next_ymin is not None and k < next_ymin):
            flush(oy, state.pop(oy))
    for oy in sorted(state):
        flush(oy, state.pop(oy))
    if total_rows != res["selected_rows"]:
        die(f"verify: decoded {total_rows} rows, pinned {res['selected_rows']}")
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
    if len([s for s in manifest.get("series", []) if s.get("role") == "primary"]) != 1:
        die("manifest must declare exactly one primary series")
    size = sum(r["sample_size_bytes"] for r in idx)
    if sm.get("sample_count") != len(idx) or sm.get("total_size_bytes") != size:
        die(f"manifest: sample_count/total_size_bytes {sm.get('sample_count')}/{sm.get('total_size_bytes')} "
            f"!= realized {len(idx)}/{size}")
    vals = sorted(r["value_count"] for r in idx)
    n = len(vals)
    if n == 0:
        die("no samples")
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    total_values = sum(vals)
    if not ((total_values >= 10_000 or size >= 100_000) and median >= 1000):
        die(f"acceptance floor not met: values={total_values} bytes={size} median={median}")
    if size > 1_000_000_000:
        die(f"primary output {size} exceeds 1 GB")
    years = sorted({r["year"] for r in idx})
    print(f"verify_ok samples={n} primary_values={total_values} primary_bytes={size} median_values={median} "
          f"years={years[0]}..{years[-1]} measured_rows_by_year={json.dumps(per_year_rows, sort_keys=True)}")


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
    p = sub.add_parser("accept")
    for k in ("batch", "downloads", "etag", "size"):
        p.add_argument(k)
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
    {"describe": cmd_describe, "plan": cmd_plan, "check": cmd_check, "accept": cmd_accept,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
