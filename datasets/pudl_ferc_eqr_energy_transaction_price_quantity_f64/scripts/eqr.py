"""PUDL FERC EQR transactions -> per seller-quarter ENERGY ($/MWH) price and
transaction_quantity float64 samples.

Subcommands (all local except that `describe` is fed by discover.sh's curl):
  describe QUARTER KEY SIZE ETAG FOOTER      print one resources.tsv row
  plan RESOURCES DOWNLOADS QUARTER           print "name<TAB>start<TAB>end<TAB>len" per needed chunk
  check-quarter RESOURCES DOWNLOADS QUARTER  decode + validate a downloaded quarter
  build ...                                  emit samples, index and ingest stats
  verify ...                                 independent re-derivation and checks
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
import eqrpq  # noqa: E402

DATASET_ID = "pudl_ferc_eqr_energy_transaction_price_quantity_f64"
SELLER, PRODUCT, UNITS, PRICE, QTY = (
    "seller_company_id_ferc",
    "product_name",
    "rate_units",
    "price",
    "transaction_quantity",
)
COLUMNS = [SELLER, PRODUCT, UNITS, PRICE, QTY]
EXPECTED_TYPES = {SELLER: eqrpq.BYTE_ARRAY, PRODUCT: eqrpq.BYTE_ARRAY, UNITS: eqrpq.BYTE_ARRAY,
                  PRICE: eqrpq.DOUBLE, QTY: eqrpq.DOUBLE}
KEEP_PRODUCT = b"ENERGY"
KEEP_UNITS = b"$/MWH"
MIN_ROWS = 1000
SERIES = [("price", PRICE), ("transaction_quantity", QTY)]
LITTLE = sys.byteorder == "little"
OUTLIER_THRESHOLDS = (1e3, 1e4, 1e5, 1e6)


def die(msg):
    raise SystemExit(f"ERROR: {msg}")


# ------------------------------------------------------------- resources ----


def load_resources(path):
    rows = {}
    order = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != 9:
                die(f"bad resources.tsv line: {line!r}")
            q = f[0]
            rows[q] = {
                "quarter": q, "key": f[1], "size": int(f[2]), "etag": f[3], "footer_len": int(f[4]),
                "footer_sha256": f[5], "num_rows": int(f[6]), "num_row_groups": int(f[7]), "chunk_bytes": int(f[8]),
            }
            order.append(q)
    if not order:
        die("resources.tsv lists no quarters")
    return order, rows


def footer_meta(path, expect=None):
    tail = open(path, "rb").read()
    meta = eqrpq.read_footer(tail)
    leaves = eqrpq.schema_leaves(meta)
    for name, ptype in EXPECTED_TYPES.items():
        if name not in leaves:
            die(f"{path}: schema lacks column {name}")
        if leaves[name][0] != ptype:
            die(f"{path}: column {name} has physical type {leaves[name][0]}, expected {ptype}")
        if leaves[name][1] not in (0, 1):
            die(f"{path}: column {name} is repeated")
    chunks = eqrpq.column_chunks(meta, COLUMNS)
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
    print(f"# {a.quarter} created_by={meta.get(6, b'').decode(errors='replace')} codecs={codecs}", file=sys.stderr)
    print("\t".join(str(x) for x in (a.quarter, a.key, a.size, a.etag, len(tail) - 8,
                                      hashlib.sha256(tail).hexdigest(), meta[3], len(chunks), cb)))


def cmd_plan(a):
    _, res = load_resources(a.resources)
    r = res[a.quarter]
    _, chunks, _ = footer_meta(os.path.join(a.downloads, a.quarter, "footer.bin"), r)
    for rg, (_, cols) in enumerate(chunks):
        for col in COLUMNS:
            c = cols[col]
            if c["start"] + c["length"] > r["size"] - r["footer_len"] - 8:
                die(f"{a.quarter} rg{rg} {col}: chunk range overlaps the footer")
            print(f"{chunk_name(rg, col)}\t{c['start']}\t{c['start'] + c['length'] - 1}\t{c['length']}")


# ---------------------------------------------------------------- decode ----


def iter_row_groups(downloads, quarter, res, stats=None):
    """Yield per row group a dict col -> list of per-row values (None = null)."""
    qdir = os.path.join(downloads, quarter)
    _, chunks, max_def = footer_meta(os.path.join(qdir, "footer.bin"), res)
    for rg, (nr, cols) in enumerate(chunks):
        out = {}
        for col in COLUMNS:
            with open(os.path.join(qdir, chunk_name(rg, col)), "rb") as fh:
                buf = fh.read()
            defs, vals = eqrpq.decode_chunk(buf, cols[col], max_def[col], stats)
            if len(defs) != nr:
                die(f"{quarter} rg{rg} {col}: decoded {len(defs)} rows, expected {nr}")
            if len(vals) == nr:
                out[col] = vals
            else:
                it = iter(vals)
                out[col] = [next(it) if d else None for d in defs]
        yield rg, nr, out


def new_counters():
    return {
        "rows_total": 0, "rows_energy_mwh": 0, "rows_null_seller_dropped": 0,
        "rows_null_price_or_quantity_dropped": 0, "rows_nonfinite_dropped": 0, "rows_kept_candidate": 0,
    }


# ----------------------------------------------------------------- build ----


def collect_quarter(downloads, quarter, res, decode_stats=None):
    """Filter one quarter; returns (counters, {seller: (price array, qty array)}, runs per seller)."""
    cnt = new_counters()
    per = {}
    runs = {}
    last = None
    isfinite = math.isfinite
    for _rg, nr, d in iter_row_groups(downloads, quarter, res, decode_stats):
        cnt["rows_total"] += nr
        for s, pn, u, p, q in zip(d[SELLER], d[PRODUCT], d[UNITS], d[PRICE], d[QTY]):
            if pn != KEEP_PRODUCT or u != KEEP_UNITS:
                continue
            cnt["rows_energy_mwh"] += 1
            if s is None:
                cnt["rows_null_seller_dropped"] += 1
                continue
            if p is None or q is None:
                cnt["rows_null_price_or_quantity_dropped"] += 1
                continue
            if not (isfinite(p) and isfinite(q)):
                cnt["rows_nonfinite_dropped"] += 1
                continue
            cnt["rows_kept_candidate"] += 1
            e = per.get(s)
            if e is None:
                e = per[s] = (array("d"), array("d"))
            e[0].append(p)
            e[1].append(q)
            if s != last:
                runs[s] = runs.get(s, 0) + 1
                last = s
    return cnt, per, runs


def select_filings(per):
    """Apply the filing policy; returns (kept sorted seller list, dropped_small, dropped_constant)."""
    kept, small, const = [], {}, {}
    for s in sorted(per):
        p, q = per[s]
        if len(p) < MIN_ROWS:
            small[s] = len(p)
            continue
        degenerate = [name for name, arr in (("price", p), ("transaction_quantity", q)) if min(arr) == max(arr)]
        if degenerate:
            const[s.decode()] = {"rows": len(p), "constant_series": degenerate}
            continue
        kept.append(s)
    return kept, small, const


def to_le_bytes(arr):
    if LITTLE:
        return arr.tobytes()
    b = array("d", arr)
    b.byteswap()
    return b.tobytes()


def stored_minmax(arr):
    return min(arr), max(arr)


def cmd_build(a):
    order, res = load_resources(a.resources)
    samples_root = os.path.join(a.data_root, "samples", DATASET_ID)
    for sid, _ in SERIES:
        os.makedirs(os.path.join(samples_root, sid), exist_ok=True)
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "filter": {"product_name": "ENERGY", "rate_units": "$/MWH"},
             "min_rows_per_filing": MIN_ROWS, "quarters": {}}
    for quarter in order:
        dstats = {}
        cnt, per, runs = collect_quarter(a.downloads, quarter, res[quarter], dstats)
        if cnt["rows_total"] != res[quarter]["num_rows"]:
            die(f"{quarter}: decoded {cnt['rows_total']} rows, pinned {res[quarter]['num_rows']}")
        kept, small, const = select_filings(per)
        qs = dict(cnt)
        qs["decode"] = dstats
        qs["sellers_with_energy_mwh_rows"] = len(per)
        qs["filings_kept"] = len(kept)
        qs["filings_dropped_below_min_rows"] = len(small)
        qs["rows_dropped_below_min_rows"] = sum(small.values())
        qs["filings_dropped_constant"] = const
        qs["rows_kept"] = sum(len(per[s][0]) for s in kept)
        qs["noncontiguous_kept_sellers"] = {s.decode(): runs[s] for s in kept if runs[s] > 1}
        outl = {}
        for thr in OUTLIER_THRESHOLDS:
            outl[f"price_abs_gt_{thr:g}"] = sum(1 for s in kept for x in per[s][0] if abs(x) > thr)
        qs["price_outlier_rows_kept"] = outl
        stats["quarters"][quarter] = qs
        print(f"quarter={quarter} rows={cnt['rows_total']} energy_mwh={cnt['rows_energy_mwh']} "
              f"kept_filings={len(kept)} kept_rows={qs['rows_kept']} dropped_small={len(small)} "
              f"dropped_constant={len(const)} noncontig={len(qs['noncontiguous_kept_sellers'])}", flush=True)
        for s in kept:
            sname = s.decode("ascii")
            if not sname.isalnum():
                die(f"{quarter}: unexpected seller id {s!r}")
            for k, (sid, _col) in enumerate(SERIES):
                arr = per[s][k]
                data = to_le_bytes(arr)
                rel = f"samples/{DATASET_ID}/{sid}/{quarter}_{sname}.f64"
                with open(os.path.join(a.data_root, rel), "wb") as fh:
                    fh.write(data)
                mn, mx = stored_minmax(arr)
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                    "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
                    "value_count": len(arr), "quarter": quarter, "seller_company_id_ferc": sname,
                    "min": mn, "max": mx, "sha256": hashlib.sha256(data).hexdigest(),
                })
        del per
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    tot = {}
    for sid, _ in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        tot[sid] = {"sample_count": len(rows), "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
                    "values": sum(r["value_count"] for r in rows)}
    stats["series_totals"] = tot
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("series_totals " + json.dumps(tot, sort_keys=True))


# ---------------------------------------------------------- check-quarter ----


def cmd_check_quarter(a):
    """Download-time semantic validation of one quarter."""
    _, res = load_resources(a.resources)
    r = res[a.quarter]
    dstats = {}
    cnt, per, _runs = collect_quarter(a.downloads, a.quarter, r, dstats)
    if cnt["rows_total"] != r["num_rows"]:
        die(f"{a.quarter}: decoded {cnt['rows_total']} rows, pinned {r['num_rows']}")
    kept, _small, _const = select_filings(per)
    rows = sum(len(per[s][0]) for s in kept)
    if len(kept) < 100 or rows < 1_000_000:
        die(f"{a.quarter}: only {len(kept)} filings / {rows} rows pass the filing policy; payload looks wrong")
    print(f"check_quarter={a.quarter} ok rows={cnt['rows_total']} energy_mwh={cnt['rows_energy_mwh']} "
          f"filings={len(kept)} kept_rows={rows} decode={json.dumps(dstats, sort_keys=True)}")


# ---------------------------------------------------------------- verify ----


def rederive_quarter(downloads, quarter, res):
    """Independent re-derivation: flat kept-row arrays + counting sort by seller.

    Unlike build (per-seller append dicts), this keeps the kept rows of the
    whole quarter in file order with a seller code per row, then places them
    into per-seller slices with a stable counting sort.
    """
    codes = {}
    seller_of = array("I")
    fp = array("d")
    fq = array("d")
    total = 0
    for _rg, nr, d in iter_row_groups(downloads, quarter, res):
        total += nr
        s_col, p_col, u_col, pr, qt = d[SELLER], d[PRODUCT], d[UNITS], d[PRICE], d[QTY]
        for i in range(nr):
            if p_col[i] != KEEP_PRODUCT or u_col[i] != KEEP_UNITS:
                continue
            s, p, q = s_col[i], pr[i], qt[i]
            if s is None or p is None or q is None:
                continue
            if p != p or q != q or p in (math.inf, -math.inf) or q in (math.inf, -math.inf):
                continue
            c = codes.get(s)
            if c is None:
                c = codes[s] = len(codes)
            seller_of.append(c)
            fp.append(p)
            fq.append(q)
    if total != res["num_rows"]:
        die(f"verify {quarter}: decoded {total} rows, pinned {res['num_rows']}")
    n = len(codes)
    counts = [0] * n
    for c in seller_of:
        counts[c] += 1
    offs = [0] * n
    acc = 0
    for c in range(n):
        offs[c] = acc
        acc += counts[c]
    start = list(offs)
    sp = array("d", bytes(8 * len(fp)))
    sq = array("d", bytes(8 * len(fq)))
    for i, c in enumerate(seller_of):
        j = offs[c]
        sp[j] = fp[i]
        sq[j] = fq[i]
        offs[c] = j + 1
    out = {}
    for s, c in codes.items():
        out[s] = (sp[start[c] : start[c] + counts[c]], sq[start[c] : start[c] + counts[c]])
    return out


def cmd_verify(a):
    order, res = load_resources(a.resources)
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
    expected_paths = set()
    errors = 0
    for quarter in order:
        per = rederive_quarter(a.downloads, quarter, res[quarter])
        nkept = 0
        for s in sorted(per):
            p, q = per[s]
            if len(p) < MIN_ROWS or min(p) == max(p) or min(q) == max(q):
                continue  # same filing policy as build: <1000 rows or a constant series -> dropped
            nkept += 1
            sname = s.decode("ascii")
            for sid, arr in (("price", p), ("transaction_quantity", q)):
                rel = f"samples/{DATASET_ID}/{sid}/{quarter}_{sname}.f64"
                expected_paths.add(rel)
                row = by_path.get(rel)
                if row is None:
                    die(f"missing index row for {rel}")
                with open(os.path.join(a.data_root, rel), "rb") as fh:
                    data = fh.read()
                want = arr.tobytes() if LITTLE else None
                if want is None:
                    b = array("d", arr)
                    b.byteswap()
                    want = b.tobytes()
                if data != want:
                    die(f"{rel}: bytes differ from the re-derived filing")
                stored = array("d")
                stored.frombytes(data)
                if not LITTLE:
                    stored.byteswap()
                vmin, vmax = min(stored), max(stored)
                if vmin == vmax:
                    die(f"{rel}: constant sample")
                if len(set(stored)) < 2:
                    die(f"{rel}: degenerate sample")
                checks = {
                    "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "float", "bit_width": 64,
                    "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": len(data), "value_count": len(data) // 8, "quarter": quarter,
                    "seller_company_id_ferc": sname, "min": vmin, "max": vmax,
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                for k, v in checks.items():
                    if row.get(k) != v:
                        die(f"{rel}: index field {k}={row.get(k)!r}, expected {v!r}")
                if len(data) // 8 < MIN_ROWS:
                    die(f"{rel}: below {MIN_ROWS} values")
        print(f"verify_quarter={quarter} filings={nkept}", flush=True)
        if nkept < 100:
            die(f"{quarter}: only {nkept} filings")
        del per
    extra = set(by_path) - expected_paths
    if extra:
        die(f"index has {len(extra)} unexpected rows, e.g. {sorted(extra)[:3]}")
    for sid, _ in SERIES:
        sdir = os.path.join(a.data_root, "samples", DATASET_ID, sid)
        on_disk = {f"samples/{DATASET_ID}/{sid}/{f}" for f in os.listdir(sdir)}
        want = {p for p in expected_paths if p.split("/")[2] == sid}
        if on_disk != want:
            die(f"series {sid}: {len(on_disk ^ want)} stray or missing sample files")
    # paired series must share sample boundaries
    for r in idx:
        if r["series_id"] == "price":
            twin = by_path[r["sample_path"].replace("/price/", "/transaction_quantity/")]
            if twin["value_count"] != r["value_count"]:
                die(f"{r['sample_path']}: price/quantity value counts differ")
    series_m = {s["id"]: s for s in manifest.get("series", [])}
    all_counts = []
    total_values = 0
    total_bytes = 0
    for sid, _ in SERIES:
        rows = [r for r in idx if r["series_id"] == sid]
        sm = series_m.get(sid)
        if sm is None:
            die(f"manifest lacks series {sid}")
        if sm.get("role") != "primary":
            die(f"manifest series {sid} is not primary")
        size = sum(r["sample_size_bytes"] for r in rows)
        if sm.get("sample_count") != len(rows) or sm.get("total_size_bytes") != size:
            die(f"manifest {sid}: sample_count/total_size_bytes {sm.get('sample_count')}/{sm.get('total_size_bytes')} "
                f"!= realized {len(rows)}/{size}")
        vals = sorted(r["value_count"] for r in rows)
        all_counts += vals
        total_values += sum(vals)
        total_bytes += size
        print(f"series={sid} samples={len(rows)} values={sum(vals)} bytes={size} median={vals[len(vals) // 2]}")
    all_counts.sort()
    n = len(all_counts)
    median = all_counts[n // 2] if n % 2 else (all_counts[n // 2 - 1] + all_counts[n // 2]) / 2
    if not ((total_values >= 10_000 or total_bytes >= 100_000) and median >= 1000):
        die(f"acceptance floor not met: values={total_values} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        die(f"primary output {total_bytes} exceeds 1 GB")
    if errors:
        die(f"{errors} errors")
    print(f"verify_ok samples={n} primary_values={total_values} primary_bytes={total_bytes} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("describe")
    for k in ("quarter", "key", "size", "etag", "footer"):
        p.add_argument(k)
    p = sub.add_parser("plan")
    p.add_argument("resources"); p.add_argument("downloads"); p.add_argument("quarter")
    p = sub.add_parser("check-quarter")
    p.add_argument("resources"); p.add_argument("downloads"); p.add_argument("quarter")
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
    {"describe": cmd_describe, "plan": cmd_plan, "check-quarter": cmd_check_quarter,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
